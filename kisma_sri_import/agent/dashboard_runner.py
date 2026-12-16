"""Server-local Odoo shell entry point. Never imported into the public RPC API."""
import importlib
import os
from time import monotonic

from .run import Pause
from .browser_process import execute

MODEL = 'kisma.sri.portal.job'
METHODS = frozenset(('agent_heartbeat','agent_page','agent_status','agent_attempt',
                     'agent_store','agent_page_done','agent_error','agent_checkpoint','agent_finish','agent_stage'))


def neutralized(env):
    return str(env['ir.config_parameter'].sudo().get_param('database.is_neutralized','')).strip().lower() in ('true','1','yes')


class LocalRPC:
    def __init__(self, registry, uid, cid, job, seconds=2700):
        self.registry, self.uid, self.cid, self.expected = registry, uid, cid, job
        self.deadline = monotonic() + seconds

    def job(self, job, method, *args):
        if method not in METHODS or job is not self.expected:
            raise Pause('portal')
        if method != 'agent_finish' and monotonic() >= self.deadline:
            raise Pause('timeout')
        from odoo import api
        with self.registry.cursor() as cr:
            env = api.Environment(cr, self.uid, {'allowed_company_ids':[self.cid]})
            if method != 'agent_finish' and neutralized(env):
                raise Pause('session')
            result = getattr(env[MODEL].browse(job['id']), method)(job['lease'], *args)
            cr.commit()
            return result


def run(env):
    """Process at most one queued job. Use a dedicated unprivileged Odoo user."""
    if os.environ.get('KISMA_SRI_DASHBOARD_ENABLED') != '1':
        return 'disabled'
    from odoo import api, SUPERUSER_ID
    try:
        cid = int(os.environ['KISMA_SRI_COMPANY_ID'])
        uid = int(os.environ['KISMA_SRI_USER_ID'])
    except (ValueError, KeyError):
        return 'configuration'
    if cid <= 0 or uid <= 0 or uid == SUPERUSER_ID:
        return 'configuration'
    return run_company(env, cid, uid, dedicated=True)

def run_company(env, cid, uid, *, seconds=2700, dedicated=False, job_id=None):
    from odoo import api, SUPERUSER_ID
    if cid <= 0 or uid <= 0 or uid == SUPERUSER_ID:
        return 'configuration'
    registry = env.registry
    # Dedicated session lock excludes the Dashboard's xact lock until the browser
    # exits. Always unlock explicitly; never return a locked connection to the pool.
    with registry.cursor() as lock_cr:
        lock_cr.execute('SELECT pg_try_advisory_lock(%s,%s)',(873120,cid))
        if not lock_cr.fetchone()[0]:
            return 'busy'
        try:
            lock_cr.commit()
            job = None
            password = None
            try:
                with registry.cursor() as cr:
                    local = api.Environment(cr,uid,{'allowed_company_ids':[cid]})
                    user = local.user
                    if not user.exists() or not user.active or cid not in user.company_ids.ids or not user.has_group('account.group_account_manager') or (dedicated and user.has_group('base.group_system')):
                        return 'configuration'
                    if neutralized(local):
                        return 'neutralized'
                    company = local.company
                    job = local[MODEL]._claim(2,'dashboard',expected_id=job_id)
                    cr.commit()
                if not job:
                    return 'idle'
                rpc = LocalRPC(registry,uid,cid,job,seconds=seconds)
                outcome = 'session'
                try:
                    with registry.cursor() as cr:
                        local = api.Environment(cr,uid,{'allowed_company_ids':[cid]})
                        if neutralized(local) or not local[MODEL]._dashboard_ready(local.company):
                            raise Pause('session')
                        cfg = local['ir.config_parameter'].sudo()
                        try:
                            adapter = importlib.import_module('odoo.addons.kisma_business_dashboard.models.sri_credentials')
                            password = adapter.unseal(cfg.get_param('kisma.sri.credential.%s' % cid,''),
                                                      cr.dbname,cid,job['recipient'])
                        except Exception:
                            raise Pause('credential') from None
                        cr.commit()
                    outcome = 'portal'
                    execute(job,password,rpc,seconds=seconds)
                    outcome = 'done'
                except Pause as err:
                    outcome = err.code if err.code in ('session','portal','file','stop','credential','browser_start','login','received','query','timeout','runner') else 'portal'
                except KeyboardInterrupt:
                    outcome = 'stop'
                except Exception:
                    pass  # fixed outcome only; never print exceptions or credential values
                finally:
                    password = None
                    try:
                        rpc.job(job,'agent_finish',outcome)
                    except Exception:
                        return 'lease_unconfirmed'
                return outcome
            except Exception:
                return 'configuration'
        finally:
            lock_cr.execute('SELECT pg_advisory_unlock(%s,%s)',(873120,cid))
            lock_cr.commit()
