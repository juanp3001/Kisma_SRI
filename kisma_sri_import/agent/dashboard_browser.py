"""Normal SRI navigation, with an ephemeral browser context and identity check."""
import os
import re
from time import monotonic
from urllib.parse import urlsplit

from .run import Pause, PORTAL_HOST, PORTAL_PATH, check_context, collect

STATUS_URL = 'https://' + PORTAL_HOST + '/sri-en-linea/contribuyente/perfil'
PROFILE_PATH = '/sri-catastro-sujeto-servicio-internet/rest/privado/contribuyente/perfil'
PORTAL_URL = 'https://' + PORTAL_HOST + PORTAL_PATH


def trusted(url):
    try:
        p = urlsplit(url)
        return p.scheme == 'https' and p.hostname == PORTAL_HOST and p.port in (None, 443) and not p.username and not p.password
    except (ValueError, TypeError):
        return False


def profile_matches(data, vat):
    return (isinstance(data, dict) and data.get('codigo') == '200'
            and data.get('identificacion') == vat
            and isinstance(data.get('nombreCompleto'), str)
            and 0 < len(data['nombreCompleto'].strip()) <= 200)


def login(page, vat, password):
    replies = []

    def record(response):
        if (trusted(response.url) and urlsplit(response.url).path == PROFILE_PATH
                and response.request.method == 'GET'):
            replies.append(response)

    page.on('response', record)
    try:
        page.goto(STATUS_URL, wait_until='commit', timeout=15000)
        secret = page.locator('input[type="password"]:visible')
        entry = page.get_by_text(re.compile(r'^\s*(iniciar sesión|ingresar|iniciar sesión SRI)\s*$', re.I))
        secret.or_(entry).first.wait_for(timeout=25000)
        if not trusted(page.url):
            raise Pause('session')
        if not secret.is_visible():
            entry.first.click()
        secret.wait_for(timeout=20000)
        form = secret.locator('xpath=ancestor::form[1]')
        if not trusted(page.url) or not trusted(form.evaluate('f => f.action || location.href')):
            raise Pause('session')
        user = form.locator('input[name="username"]:visible, input#username:visible, input#usuario:visible, input[autocomplete="username"]:visible, input[name="ruc"]:visible, input#ruc:visible')
        user.fill(vat)
        if not trusted(page.url):
            raise Pause('session')
        secret.fill(password)
        submit = form.locator('#kc-login:visible')
        if not submit.count():
            submit = form.locator('button[type="submit"]:visible, input[type="submit"]:visible')
        if not submit.count():
            submit = form.get_by_role('button',name=re.compile(r'^(ingresar|iniciar sesión|acceder)$',re.I))
        if not trusted(submit.evaluate("b => b.formAction && b.hasAttribute('formaction') ? b.formAction : b.form.action")):
            raise Pause('session')
        replies.clear()
        submit.click()
        secret.wait_for(state='hidden', timeout=15000)
        page.wait_for_url(lambda url: trusted(url) and '/auth/' not in urlsplit(url).path,
                          wait_until='commit', timeout=15000)
        if urlsplit(page.url).path != urlsplit(STATUS_URL).path:
            page.goto(STATUS_URL, wait_until='commit', timeout=15000)
        until = monotonic() + 20
        while monotonic() < until:
            while replies:
                response = replies.pop(0)
                if not response.ok:
                    continue
                if len(response.body()) > 262144:
                    raise Pause('session')
                if not profile_matches(response.json(), vat):
                    raise Pause('session')
                return
            page.wait_for_timeout(200)
        raise Pause('session')
    except Exception:
        # Do not return arbitrary browser errors (may include sensitive form data).
        raise Pause('session') from None
    finally:
        page.remove_listener('response', record)


def run_browser(job, password, rpc):
    stage = 'browser_start'
    try:
        from playwright.sync_api import sync_playwright
        engine = os.environ.get('KISMA_SRI_BROWSER','firefox').strip().lower()
        if engine not in ('firefox','chromium'):
            raise Pause('browser_start')
        rpc.job(job,'agent_stage','browser_start')
        with sync_playwright() as api:
            browser = getattr(api, engine).launch(headless=True, timeout=15000)
            try:
                context = browser.new_context(accept_downloads=True, service_workers='block')
                try:
                    # Never send credentials outside the official HTTPS origin.
                    context.route('**/*', lambda route: route.continue_() if trusted(route.request.url) else route.abort())
                    page = context.new_page()
                    page.set_default_timeout(12000)
                    stage = 'login'
                    rpc.job(job,'agent_stage',stage)
                    login(page, job['recipient'], password)
                    password = None
                    stage = 'received'
                    rpc.job(job,'agent_stage',stage)
                    page.goto(PORTAL_URL, wait_until='domcontentloaded', timeout=20000)
                    check_context(page)
                    for i in range(job['checkpoint'], len(job['windows'])):
                        stage = 'query'
                        rpc.job(job,'agent_stage',stage)
                        collect(page, rpc, job, job['windows'][i], i)
                        rpc.job(job,'agent_checkpoint',i+1)
                finally:
                    context.close()
            finally:
                browser.close()
    except Pause as exc:
        if exc.code in ('session','portal') and stage in ('browser_start','login','received','query'):
            raise Pause(stage) from None
        raise
    except Exception:
        raise Pause(stage) from None
