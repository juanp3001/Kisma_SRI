"""Kisma SRI browser agent — pilot, visible Chromium, no CAPTCHA bypass."""
import base64
import getpass
import os
import re
import sys
import time
import xmlrpc.client
from pathlib import Path
from urllib.parse import urlsplit, parse_qs

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'services'))
from portal_contract import PORTAL_TYPES, row_key, page_manifest, paginator_count, MAX_PDF
from ride_verify import verify_key, RideError

MODEL = 'kisma.sri.portal.job'
ENTRY = 'https://srienlinea.sri.gob.ec/'
PORTAL_HOST = 'srienlinea.sri.gob.ec'
PORTAL_PATH = '/comprobantes-electronicos-internet/pages/consultas/recibidos/comprobantesRecibidos.jsf'
PANEL = 'frmPrincipal:panelListaComprobantes'
TABLE = 'frmPrincipal:tablaCompRecibidos'

class Pause(Exception):
    def __init__(self, code='portal'):
        self.code = code

class RPCTimeout(xmlrpc.client.SafeTransport):
    def make_connection(self, host):
        c = super().make_connection(host)
        c.timeout = 30
        return c

class LocalTransport(xmlrpc.client.Transport):
    def make_connection(self, host):
        c = super().make_connection(host)
        c.timeout = 30
        return c

class RPC:
    def __init__(self):
        url = os.environ['ODOO_URL'].rstrip('/')
        p = urlsplit(url)
        if p.username or p.password or p.query or p.fragment or not p.hostname or (p.scheme != 'https' and not (p.scheme=='http' and p.hostname in ('localhost','127.0.0.1','::1'))):
            raise ValueError('Use HTTPS o HTTP únicamente en localhost.')
        self.db = os.environ['ODOO_DB']
        self.company = int(os.environ['ODOO_COMPANY_ID'])
        self.api_key = getpass.getpass('Clave API de Odoo (no se guardará): ')
        user = os.environ['ODOO_USER']
        cls = RPCTimeout if p.scheme=='https' else LocalTransport
        common = xmlrpc.client.ServerProxy(url+'/xmlrpc/2/common', transport=cls(),allow_none=False)
        self.uid = common.authenticate(self.db,user,self.api_key,{})
        if not self.uid:
            raise ValueError('Autenticación Odoo rechazada.')
        self.proxy = xmlrpc.client.ServerProxy(url+'/xmlrpc/2/object',transport=cls(),allow_none=False)
    def call(self, method, args):
        return self.proxy.execute_kw(self.db,self.uid,self.api_key,MODEL,method,args,{'context':{'allowed_company_ids':[self.company]}})
    def job(self, job, method, *args):
        return self.call(method,[[job['id']],job['lease'],*args])

def is_portal(page):
    url=urlsplit(page.url)
    return (url.scheme=='https' and url.hostname==PORTAL_HOST and url.port in (None,443)
            and not url.username and not url.password and url.path==PORTAL_PATH)

def control(page,name):
    return page.locator('[name="frmPrincipal:'+name+'"]')

def id_locator(page, name):
    return page.locator('[id="'+name+'"]')

def check_context(page):
    if not is_portal(page) or not id_locator(page,'frmPrincipal:btnBuscar').is_visible():
        raise Pause('session')

def search_response(resp):
    url = urlsplit(resp.url)
    if url.scheme!='https' or url.hostname!=PORTAL_HOST or url.path!=PORTAL_PATH or resp.request.method!='POST':
        return False
    # Recognize the normal form response, never save/replay the form or its secrets.
    fields = parse_qs(resp.request.post_data or '')
    return PANEL in fields.get('javax.faces.partial.render',[''])[0]

def select_visible(page, name, value):
    loc=control(page,name)
    if loc.count()!=1 or loc.evaluate('(el) => el.tagName')!='SELECT':
        raise Pause('portal')
    if loc.input_value()==str(value):
        return
    if loc.is_visible():
        loc.select_option(str(value),timeout=10000)
    else:
        # If PrimeFaces wraps the native select, use its visible widget; never force the hidden input.
        option=loc.locator('option[value="'+str(value)+'"]')
        trigger=id_locator(page,'frmPrincipal:'+name)
        panel=id_locator(page,'frmPrincipal:'+name+'_panel')
        if option.count()!=1 or not trigger.is_visible():
            raise Pause('portal')
        label=option.text_content().strip()
        trigger.click(timeout=10000)
        if not panel.is_visible():
            raise Pause('portal')
        choice=panel.get_by_text(label,exact=True)
        if choice.count()!=1 or not choice.is_visible():
            raise Pause('portal')
        choice.click(timeout=10000)
    if loc.input_value()!=str(value):
        raise Pause('portal')

def query(page, window):
    check_context(page)
    ruc = page.locator('input[name="frmPrincipal:opciones"][value="ruc"]')
    if ruc.count()!=1:
        raise Pause('portal')
    if not ruc.is_checked():
        if not ruc.is_visible():
            raise Pause('portal')
        ruc.check()
    for name,value in [('ano',window['year']),('mes',window['month']),('dia',0),('cmbTipoComprobante',PORTAL_TYPES[window['kind']])]:
        select_visible(page,name,value)
    # Observe the actual DOM update. No token generation, CAPTCHAs or JSF replay.
    page.evaluate("""(id) => {
      if(window.__kismaPanelObserver) window.__kismaPanelObserver.disconnect();
      const old=document.getElementById(id); window.__kismaPanelUpdated=false;
      const initial=old ? old.innerHTML : '';
      window.__kismaPanelObserver=new MutationObserver(() => {
        const current=document.getElementById(id);
        if(current && (current!==old || current.innerHTML!==initial)) window.__kismaPanelUpdated=true;
      });
      if(old && old.parentNode) window.__kismaPanelObserver.observe(old.parentNode,{childList:true,subtree:true,characterData:true});
      else window.__kismaPanelObserver.observe(document.body,{childList:true,subtree:true});
    }""",PANEL)
    try:
        with page.expect_response(search_response,timeout=120000) as event:
            id_locator(page,'frmPrincipal:btnBuscar').click(timeout=10000)
        response=event.value
        if response.status!=200:
            raise Pause('session' if response.status in (401,403) else 'portal')
        body=response.text()
        # Do not log body: potentially fiscal data and state tokens.
        if '<partial-response' not in body or PANEL not in body:
            raise Pause('portal')
        page.wait_for_function("() => window.__kismaPanelUpdated === true",timeout=20000)
    except Pause:
        raise
    except Exception:
        raise Pause('session') from None
    check_context(page)
    table=id_locator(page,TABLE)
    if page.get_by_text(re.compile('No existen datos para los parámetros',re.I)).first.is_visible() and not table.locator('tr[data-ri]').count():
        return 0
    if not table.count():
        raise Pause('portal')
    if not table.locator('tr[data-ri]').count():
        raise Pause('portal')
    current,pages=page_number(table)
    if current!=1:
        raise Pause('portal')
    try:
        return paginator_count(body,pages)
    except ValueError:
        raise Pause('portal') from None

def page_number(table):
    loc=table.locator('.ui-paginator-current').first
    if not loc.count():
        raise Pause('portal')
    m=re.fullmatch(r'\(\s*(\d+)\s+(?:of|de)\s+(\d+)\s*\)',loc.inner_text().strip())
    if not m:
        raise Pause('portal')
    current,total=map(int,m.groups())
    if not 1<=current<=total<=200:
        raise Pause('portal')
    return current,total

def download(page, row, suffix, max_size):
    link=row.locator('a[id$=":'+suffix+'"]')
    if link.count()!=1 or not link.is_visible():
        raise Pause('portal')
    try:
        with page.expect_download(timeout=30000) as event:
            link.click(timeout=10000)
        item=event.value
        try:
            path=Path(item.path())
            if not path.is_file() or not 0<path.stat().st_size<=max_size:
                raise Pause('file')
            return path.read_bytes()
        finally:
            item.delete()
    except Pause:
        raise
    except Exception:
        raise Pause('portal') from None

def report_error(rpc,job,key,fmt,code):
    try:
        rpc.job(job,'agent_error',key,fmt,code)
    except Exception:
        print('No se confirmó el registro del error; se conservará el último intento.',flush=True)

def process_row(page, row, rpc, job, key, status):
    for fmt in ('xml','pdf'):
        if status[fmt] or (fmt=='pdf' and not job['want_pdf']):
            continue
        try:
            check_context(page)
            if row_key(row.locator('td').all_inner_texts())!=key:
                raise Pause('portal')
            rpc.job(job,'agent_attempt',key,fmt)
            raw=download(page,row,'lnkXml' if fmt=='xml' else 'lnkPdf',
                         2*1024*1024 if fmt=='xml' else MAX_PDF)
            if fmt=='pdf' and getattr(rpc,'server_verifies_pdf',False) is not True:
                verify_key(raw,key)
            payload=base64.b64encode(raw).decode('ascii')
            status=rpc.job(job,'agent_store',key,payload if fmt=='xml' else '',payload if fmt=='pdf' else '')
        except RideError:
            report_error(rpc,job,key,fmt,'file')
            raise Pause('file') from None
        except Pause as ex:
            report_error(rpc,job,key,fmt,ex.code)
            raise
        except KeyboardInterrupt:
            report_error(rpc,job,key,fmt,'stop')
            raise
        except Exception:
            report_error(rpc,job,key,fmt,'rpc')
            raise Pause('file') from None
    time.sleep(1) # pacing, not a published SRI limit

def collect(page, rpc, job, window, window_no):
    rpc.job(job,'agent_heartbeat')
    declared=query(page,window)
    if declared==0:
        rpc.job(job,'agent_page',window_no,0,0,0,[])
        rpc.job(job,'agent_page_done',0)
        return
    table=id_locator(page,TABLE)
    seen=set()
    current,total=page_number(table)
    if current!=1:
        raise Pause('portal')
    while True:
        check_context(page)
        rows=table.locator('tr[data-ri]')
        count=rows.count()
        try:
            keys=[row_key(rows.nth(idx).locator('td').all_inner_texts()) for idx in range(count)]
            eligible=page_manifest(window,current,total,declared,keys)
        except ValueError:
            raise Pause('portal') from None
        if seen.intersection(keys):
            raise Pause('portal')
        seen.update(keys)
        recorded=rpc.job(job,'agent_page',window_no,current,total,declared,keys)
        if recorded['eligible']!=eligible:
            raise Pause('portal')
        eligible=set(eligible)
        for idx,key in enumerate(keys):
            if key not in eligible:
                continue
            status=rpc.job(job,'agent_status',key)
            process_row(page,rows.nth(idx),rpc,job,key,status)
        rpc.job(job,'agent_page_done',current)
        print('Página procesada:',current,'/',total,flush=True)
        if current==total:
            if len(seen)!=declared:
                raise Pause('portal')
            break
        rpc.job(job,'agent_heartbeat')
        next_button=table.locator('.ui-paginator-next').first
        if not next_button.is_visible() or 'ui-state-disabled' in (next_button.get_attribute('class') or ''):
            raise Pause('portal')
        first_text=rows.first.inner_text()
        next_button.click(timeout=10000)
        try:
            page.wait_for_function("""([id,n,total,old]) => {const t=document.getElementById(id);
                const p=t && t.querySelector('.ui-paginator-current');
                const row=t && t.querySelector('tr[data-ri]');
                return p && row && row.innerText!==old &&
                  ['('+n+' of '+total+')','('+n+' de '+total+')'].includes(p.textContent.trim()); }""",
                arg=[TABLE,current+1,total,first_text],timeout=20000)
        except Exception:
            raise Pause('portal') from None
        previous=current
        current,new_total=page_number(table)
        if current!=previous+1 or new_total!=total:
            raise Pause('portal')

def main():
    from playwright.sync_api import sync_playwright
    rpc=RPC()
    expected=os.environ['KISMA_SRI_RUC'].strip()
    if not re.fullmatch(r'\d{13}',expected):
        raise ValueError('Configure el RUC autorizado.')
    with sync_playwright() as p:
        browser=p.chromium.launch(headless=False)
        context=browser.new_context(accept_downloads=True)
        page=context.new_page()
        page.goto(ENTRY,wait_until='domcontentloaded')
        print('Inicie sesión normalmente en el SRI y abra Comprobantes electrónicos recibidos.')
        print('Verifique que está en la cuenta RUC autorizada configurada para este agente.')
        input('Presione Enter cuando esté en la pantalla de consulta: ')
        # If portal navigation opens a new tab, select only the known received page.
        matches=[x for x in context.pages if is_portal(x)]
        if len(matches)!=1:
            print('No se identificó una única pantalla de recibidos. Abra esa pantalla y reinicie el agente.')
            return
        page=matches[0]
        print('Agente operativo; revisando cola de Odoo.',flush=True)
        while True:
            job=rpc.call('agent_claim',[2])
            if not job:
                time.sleep(10); continue
            outcome='portal'
            try:
                if job['recipient']!=expected:
                    raise Pause('session')
                check_context(page)
                for i in range(job['checkpoint'],len(job['windows'])):
                    collect(page,rpc,job,job['windows'][i],i)
                    rpc.job(job,'agent_checkpoint',i+1)
                outcome='done'
            except Pause as err:
                outcome=err.code
            except xmlrpc.client.Fault:
                outcome='file'
            except KeyboardInterrupt:
                outcome='stop'
            except Exception:
                outcome='portal'
            finally:
                try:
                    rpc.job(job,'agent_finish',outcome)
                except Exception:
                    print('No se confirmó cierre; la concesión expirará y el lote quedará pausado.',flush=True)
            if outcome!='done':
                print('Lote pausado. Revise portal/Odoo. No se han registrado tokens ni datos del comprobante.',flush=True)
                # Leave the user in control; no automatic repeat on access barriers.
                input('Corrija la sesión si hace falta, reanude el lote en Odoo y pulse Enter (Ctrl+C para salir): ')
                matches=[x for x in context.pages if is_portal(x)]
                if len(matches)==1: page=matches[0]

if __name__=='__main__':
    try:
        main()
    except KeyboardInterrupt:
        print('Agente detenido.')
    except Exception:
        print('No se pudo iniciar o continuar el agente. Revise configuración, conexión, permisos y sesión.')
        sys.exit(1)
