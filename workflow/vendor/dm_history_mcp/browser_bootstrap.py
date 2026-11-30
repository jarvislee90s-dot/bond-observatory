import subprocess
import time
from urllib.parse import urlparse
from urllib.request import urlopen
from .errors import DmError


def cdp_available(url):
    try:
        with urlopen(url.rstrip('/') + '/json/version', timeout=2) as response:
            return response.status == 200
    except Exception:
        return False


def ensure_browser(config):
    if not cdp_available(config.cdp_url):
        parsed = urlparse(config.cdp_url)
        if parsed.hostname not in ('127.0.0.1', 'localhost') or not parsed.port:
            raise DmError('BROWSER_UNAVAILABLE')
        config.runtime_dir.mkdir(parents=True, exist_ok=True)
        args = [config.chrome_path, f'--remote-debugging-port={parsed.port}', f'--user-data-dir={config.runtime_dir / "chrome-profile"}', '--no-first-run', '--no-default-browser-check', '--host-resolver-rules=MAP cdn.innodealing.com web.innodealing.com', 'https://web.innodealing.com/dashboard']
        try:
            startup = None
            if hasattr(subprocess, 'STARTUPINFO'):
                startup = subprocess.STARTUPINFO()
                startup.dwFlags |= subprocess.STARTF_USESHOWWINDOW
                startup.wShowWindow = 0
            subprocess.Popen(args, startupinfo=startup, creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
        except OSError:
            raise DmError('BROWSER_UNAVAILABLE') from None
        deadline = time.monotonic() + config.timeout
        while time.monotonic() < deadline and not cdp_available(config.cdp_url):
            time.sleep(.25)
    if not cdp_available(config.cdp_url):
        raise DmError('BROWSER_UNAVAILABLE')
