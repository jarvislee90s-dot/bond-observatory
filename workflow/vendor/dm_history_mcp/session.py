import json
import os
import tempfile
import threading
from urllib.parse import urlparse, parse_qs
from .errors import DmError
from .browser_bootstrap import ensure_browser, cdp_available

_lock = threading.RLock()

def _valid_session(data):
    return (isinstance(data, dict) and isinstance(data.get('cookies'), dict)
            and all(isinstance(k, str) and isinstance(v, str) for k, v in data['cookies'].items())
            and isinstance(data.get('device_id'), str) and bool(data['device_id'])
            and isinstance(data.get('v'), str) and bool(data['v'])
            and isinstance(data.get('qIntl'), str)
            and isinstance(data.get('brokerPermissionSet'), list)
            and all(type(x) is int for x in data['brokerPermissionSet']))

def _dm_domain(domain):
    domain = domain.lstrip('.').lower()
    return domain == 'innodealing.com' or domain.endswith('.innodealing.com')


def _login(page, config):
    """进入登录页；最多提交一次，等待仪表盘真正就绪。"""
    page.goto(
        'https://web.innodealing.com/auth-service/signin',
        wait_until='domcontentloaded',
        timeout=config.timeout * 1000,
    )
    submitted = False
    for _ in range(80):
        if 'dashboard' in page.url and page.frame(name='new-dashboard-frame'):
            return
        if not submitted and page.locator('#inputUsername').is_visible():
            if not config.username or not config.password:
                raise DmError('LOGIN_REQUIRED')
            page.locator('#inputUsername').fill(config.username)
            page.locator('#inputPassword').fill(config.password)
            privacy = page.locator('#approve-privacy')
            if privacy.count() and not privacy.first.is_checked():
                privacy.first.check()
            # 设置标记后再点击，避免提交后页面尚未跳转时重复提交。
            submitted = True
            page.get_by_role('button', name='登录').click()
        page.wait_for_timeout(500)
    raise DmError('LOGIN_FAILED')


class SessionManager:
    def __init__(self, config):
        self.config = config
        self._verified = False
        self._error = None
        self.refresh_attempted = False

    def record_error(self, code):
        """记录业务错误分类，不保存响应内容。"""
        self._verified = False
        self._error = code

    def mark_validated(self):
        """记录业务请求已验证会话。"""
        self._verified = True
        self._error = None

    def status(self):
        return {
            'browser_available': cdp_available(self.config.cdp_url),
            'session_verified': self._verified,
            'last_error': self._error,
        }

    def _validate(self, data, query):
        from .client import DmApiClient
        client = DmApiClient(data, timeout=self.config.timeout)
        try:
            client.search(query)
        finally:
            client.close()

    def get_session(self, force=False, issuer_name=None, bond_code=None):
        query = issuer_name or bond_code
        with _lock:
            path = self.config.runtime_dir / 'session.json'
            if not force and query:
                try:
                    data = json.loads(path.read_text(encoding='utf-8'))
                except (OSError, ValueError, UnicodeError):
                    data = None
                if _valid_session(data):
                    try:
                        self._validate(data, query)
                    except DmError as exc:
                        if exc.code != 'AUTH_EXPIRED':
                            self._verified, self._error = False, exc.code
                            raise
                    else:
                        self._verified, self._error = True, None
                        return data
            try:
                if not query:
                    raise DmError('SESSION_TARGET_REQUIRED')
                if self.refresh_attempted:
                    raise DmError('AUTH_EXPIRED')
                self.refresh_attempted = True
                data = self._refresh(issuer_name, bond_code, force=force)
                if not _valid_session(data):
                    raise DmError('SESSION_METADATA_MISSING')
                self._validate(data, query)
                path.parent.mkdir(parents=True, exist_ok=True)
                fd, name = tempfile.mkstemp(dir=path.parent, prefix='.session-', suffix='.tmp')
                try:
                    with os.fdopen(fd, 'w', encoding='utf-8') as f:
                        json.dump(data, f, ensure_ascii=False)
                    os.replace(name, path)
                finally:
                    if os.path.exists(name):
                        os.unlink(name)
                self._verified, self._error = True, None
                return data
            except DmError as exc:
                self._verified, self._error = False, exc.code
                raise
            except Exception:
                self._verified, self._error = False, 'SESSION_FAILED'
                raise DmError('SESSION_FAILED') from None

    def _refresh(self, issuer_name, bond_code, force=False):
        """观察当前页面请求，取得目标对应的动态认证元数据。"""
        from playwright.sync_api import sync_playwright
        from .client import DmApiClient
        from .resolver import resolve_target
        ensure_browser(self.config)
        with sync_playwright() as p:
            browser = p.chromium.connect_over_cdp(
                self.config.cdp_url, timeout=self.config.timeout * 1000
            )
            if not browser.contexts: raise DmError('BROWSER_UNAVAILABLE')
            ctx = browser.contexts[0]
            page = next(
                (x for x in ctx.pages if 'web.innodealing.com' in x.url), None
            ) or ctx.new_page()
            observed = {}
            def capture(req):
                u = urlparse(req.url)
                if u.hostname != 'rest.innodealing.com': return
                params = parse_qs(u.query, keep_blank_values=True)
                if params.get('v') and 'qIntl' in params:
                    observed['v'], observed['qIntl'] = params['v'][0], params['qIntl'][0]
                if u.path.endswith('/mix/trade/com/detail/paging') and 'target' in observed:
                    try: body = json.loads(req.post_data or '{}')
                    except ValueError: return
                    target = observed['target']
                    if str(body.get('comUniCode')) != str(target['comUniCode']): return
                    if target['kind'] == 'issuer' and body.get('bondUniCode') is not None: return
                    if (target['kind'] == 'bond' and
                            str(body.get('bondUniCode')) != str(target['bondUniCode'])):
                        return
                    permissions = body.get('brokerPermissionSet')
                    if isinstance(permissions, list) and all(
                        type(x) is int for x in permissions
                    ):
                        observed['permissions'] = permissions
            page.on('request', capture)
            try:
                _login(page, self.config)
                for _ in range(80):
                    cookies = {
                        c['name']: c['value']
                        for c in ctx.cookies([
                            'https://web.innodealing.com',
                            'https://rest.innodealing.com',
                        ])
                        if _dm_domain(c['domain'])
                    }
                    device = cookies.get('device_id', '')
                    if device and observed.get('v') and 'qIntl' in observed: break
                    page.wait_for_timeout(500)
                else: raise DmError('SESSION_METADATA_MISSING')
                data = {
                    'cookies': cookies, 'device_id': device,
                    'v': observed['v'], 'qIntl': observed['qIntl'],
                }
                client = DmApiClient(data, timeout=self.config.timeout)
                try: target = resolve_target(client, issuer_name=issuer_name, bond_code=bond_code)
                finally: client.close()
                observed['target'] = target
                frame = page.frame(name='new-dashboard-frame')
                if not frame: raise DmError('BROWSER_PAGE_UNAVAILABLE')
                kind = 'issuer' if issuer_name else 'bond'
                ident = target['comUniCode'] if issuer_name else target['bondUniCode']
                frame.goto(
                    f'https://web.innodealing.com/quote-web/#/bond/detail/{kind}/{ident}/historical-market',
                    wait_until='domcontentloaded',
                )
                for _ in range(80):
                    if 'permissions' in observed: break
                    page.wait_for_timeout(500)
                if 'permissions' not in observed: raise DmError('SESSION_METADATA_MISSING')
                data.update(
                    v=observed['v'], qIntl=observed['qIntl'],
                    brokerPermissionSet=observed['permissions'],
                )
                return data
            finally:
                page.remove_listener('request', capture)

