"""Headless DM login over a native Chrome DevTools Protocol WebSocket.

Why not Playwright: the phase-2 invariants forbid Playwright/Puppeteer/Selenium in the
production collection path. This module talks to the CDP endpoint directly
(``Runtime.evaluate`` / ``Network.getAllCookies`` / ``Page.navigate`` plus
``Network.requestWillBeSent`` events), reusing the mature launch flags from
``workflow/vendor/dm_history_mcp/browser_bootstrap.py`` — separate ``--user-data-dir``, a
free ``--remote-debugging-port`` and the host-resolver rule.

Session contract (learned from the repository's proven ``session.py`` flow):
  * cookies alone are NOT a session;
  * every REST call is signed with ``device_id`` (cookie), ``v`` and ``qIntl`` (request
    query, observed from live traffic);
  * the trade collector additionally sends ``brokerPermissionSet`` (POST body, observed
    from the historical-market page request).
A login that cannot observe ``v/qIntl`` is reported as ``SESSION_METADATA_MISSING``
instead of being stored as a working session.

Every credential value stays in memory; nothing is logged.
"""
from __future__ import annotations

import base64
import json
import os
import socket
import subprocess
import sys
import time
from pathlib import Path
from typing import Any, Literal
from urllib.parse import parse_qs, urlparse

from backend.app.paths import get_data_dir

LOGIN_URL = "https://web.innodealing.com/auth-service/signin"
DASHBOARD_URL = "https://web.innodealing.com/dashboard"
PROFILE_DIRNAME = "dm-chrome-profile"
TRADE_PAGING_PATH = "/onshore-bond-price/api/mix/trade/com/detail/paging"

AuthReason = Literal[
    "HTTP_401", "HTTP_403", "CAPTCHA_CHALLENGE", "HEADLESS_TIMEOUT", "SESSION_EXPIRED",
    "BROWSER_UNAVAILABLE", "SESSION_METADATA_MISSING", "LOGIN_REJECTED",
]


class DMAuthRequiredError(RuntimeError):
    """Raised when only a human can finish authentication (captcha / risk control)."""

    def __init__(self, reason: AuthReason, url: str | None = None, detail: str = ""):
        super().__init__(reason)
        self.reason = reason
        self.url = url
        self.detail = detail


def free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def get_dm_profile_dir() -> Path:
    """A dedicated profile: the user's everyday browser is never touched."""
    path = get_data_dir() / PROFILE_DIRNAME
    path.mkdir(parents=True, exist_ok=True)
    return path


def detect_chromium_executable() -> Path | None:
    """Locate Chrome/Edge on macOS, Windows and Linux without registry tricks."""
    candidates: list[Path] = []
    if sys.platform == "darwin":
        candidates += [
            Path("/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"),
            Path("/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge"),
            Path.home() / "Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
        ]
    elif os.name == "nt":
        for root in (os.environ.get("PROGRAMFILES", r"C:\Program Files"),
                     os.environ.get("PROGRAMFILES(X86)", r"C:\Program Files (x86)"),
                     os.environ.get("LOCALAPPDATA", "")):
            if not root:
                continue
            candidates += [
                Path(root) / "Google/Chrome/Application/chrome.exe",
                Path(root) / "Microsoft/Edge/Application/msedge.exe",
            ]
    else:
        for name in ("google-chrome", "google-chrome-stable", "chromium", "chromium-browser", "microsoft-edge"):
            from shutil import which
            found = which(name)
            if found:
                candidates.append(Path(found))
    for candidate in candidates:
        if candidate.is_file():
            return candidate
    return None


class _WebSocket:
    """Tiny RFC6455 client for CDP (text frames, fragmentation, ping/pong).

    The dependency floor matters: the sidecar ships as a frozen binary, and a WS library
    would add megabytes for one control channel. This implements exactly what CDP needs.
    """

    def __init__(self, url: str, timeout: float) -> None:
        parsed = urlparse(url)
        self.timeout = timeout
        port = parsed.port or (443 if parsed.scheme == "wss" else 80)
        self._sock = socket.create_connection((parsed.hostname, port), timeout=timeout)
        if parsed.scheme == "wss":
            import ssl
            self._sock = ssl.create_default_context().wrap_socket(self._sock, server_hostname=parsed.hostname)
        key = base64.b64encode(os.urandom(16)).decode()
        path = parsed.path + (("?" + parsed.query) if parsed.query else "")
        request = (
            f"GET {path} HTTP/1.1\r\nHost: {parsed.hostname}:{port}\r\n"
            "Upgrade: websocket\r\nConnection: Upgrade\r\n"
            f"Sec-WebSocket-Key: {key}\r\nSec-WebSocket-Version: 13\r\n\r\n"
        )
        self._sock.sendall(request.encode())
        response = b""
        while b"\r\n\r\n" not in response:
            chunk = self._sock.recv(4096)
            if not chunk:
                raise DMAuthRequiredError("BROWSER_UNAVAILABLE", detail="websocket handshake closed")
            response += chunk
        status_line = response.split(b"\r\n", 1)[0]
        if b" 101 " not in status_line + b" ":
            raise DMAuthRequiredError("BROWSER_UNAVAILABLE", detail=status_line.decode("latin1", "replace")[:120])
        self._buffer = response.split(b"\r\n\r\n", 1)[1]

    def settimeout(self, timeout: float) -> None:
        self._sock.settimeout(timeout)

    def send(self, text: str) -> None:
        payload = text.encode()
        header = bytearray([0x81])
        length = len(payload)
        mask = os.urandom(4)
        if length < 126:
            header.append(0x80 | length)
        elif length < 65536:
            header.append(0x80 | 126)
            header += length.to_bytes(2, "big")
        else:
            header.append(0x80 | 127)
            header += length.to_bytes(8, "big")
        header += mask
        self._sock.sendall(bytes(header) + bytes(b ^ mask[i % 4] for i, b in enumerate(payload)))

    def _send_control(self, opcode: int, payload: bytes = b"") -> None:
        mask = os.urandom(4)
        self._sock.sendall(bytes([0x80 | opcode, 0x80 | len(payload)]) + mask
                           + bytes(b ^ mask[i % 4] for i, b in enumerate(payload)))

    def recv(self) -> str:
        """Return the next complete text message, answering pings."""
        fragments = bytearray()
        while True:
            fin, opcode, payload = self._read_frame()
            if opcode == 0x9:
                self._send_control(0xA, payload)
                continue
            if opcode == 0xA:
                continue
            if opcode == 0x8:
                raise DMAuthRequiredError("BROWSER_UNAVAILABLE", detail="websocket closed by peer")
            if opcode in (0x1, 0x0):
                fragments += payload
                if fin:
                    return fragments.decode("utf-8", "replace")

    def _read_exact(self, count: int) -> bytes:
        while len(self._buffer) < count:
            chunk = self._sock.recv(65536)
            if not chunk:
                raise DMAuthRequiredError("BROWSER_UNAVAILABLE", detail="websocket closed")
            self._buffer += chunk
        data, self._buffer = self._buffer[:count], self._buffer[count:]
        return data

    def _read_frame(self) -> tuple[bool, int, bytes]:
        header = self._read_exact(2)
        fin = bool(header[0] & 0x80)
        opcode = header[0] & 0x0F
        length = header[1] & 0x7F
        masked = bool(header[1] & 0x80)
        if length == 126:
            length = int.from_bytes(self._read_exact(2), "big")
        elif length == 127:
            length = int.from_bytes(self._read_exact(8), "big")
        mask = self._read_exact(4) if masked else None
        payload = self._read_exact(length)
        if mask:
            payload = bytes(b ^ mask[i % 4] for i, b in enumerate(payload))
        return fin, opcode, payload

    def close(self) -> None:
        try:
            self._send_control(0x8)
        except OSError:
            pass
        try:
            self._sock.close()
        except OSError:
            pass


def _cdp_url(port: int) -> str:
    return f"http://127.0.0.1:{port}"


#: The DevTools endpoint is loopback-only and must never be routed through the user's
#: system HTTP proxy. ``urllib`` reads the macOS proxy settings and, unless bypassed, sends
#: ``http://127.0.0.1:<port>`` to the proxy — the CDP endpoint then "never becomes ready"
#: on any machine with a system proxy configured (observed on this Mac).
_LOOPBACK_OPENER = None


def _loopback_json(url: str, timeout: float) -> Any:
    global _LOOPBACK_OPENER
    if _LOOPBACK_OPENER is None:
        from urllib.request import ProxyHandler, build_opener
        _LOOPBACK_OPENER = build_opener(ProxyHandler({}))
    with _LOOPBACK_OPENER.open(url, timeout=timeout) as response:
        return json.loads(response.read().decode("utf-8"))


def _wait_cdp(port: int, timeout: float) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            _loopback_json(f"{_cdp_url(port)}/json/version", 1)
            return
        except Exception:
            time.sleep(0.2)
    raise DMAuthRequiredError("BROWSER_UNAVAILABLE", detail="CDP endpoint never became ready")


def launch_chrome(port: int, headless: bool, extra: list[str] | None = None) -> subprocess.Popen:
    """Launch an isolated Chrome instance.

    Flags mirror ``browser_bootstrap.ensure_browser``: a private profile, a random debugging
    port and the CDN→web host-resolver mapping that DM's login page needs.
    """
    executable = detect_chromium_executable()
    if executable is None:
        raise DMAuthRequiredError("BROWSER_UNAVAILABLE", detail="Chrome/Edge not found")
    args = [
        str(executable),
        f"--remote-debugging-port={port}",
        f"--user-data-dir={get_dm_profile_dir()}",
        "--no-first-run",
        "--no-default-browser-check",
        "--disable-background-networking",
        "--host-resolver-rules=MAP cdn.innodealing.com web.innodealing.com",
    ]
    if headless:
        args.append("--headless=new")
        args.append("--window-size=1440,900")
    if extra:
        args += extra
    args.append("about:blank")
    kwargs: dict[str, Any] = {"stdout": subprocess.DEVNULL, "stderr": subprocess.DEVNULL}
    if os.name == "nt" and headless:
        startup = subprocess.STARTUPINFO()
        startup.dwFlags |= subprocess.STARTF_USESHOWWINDOW
        startup.wShowWindow = 0
        kwargs["startupinfo"] = startup
        kwargs["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    elif os.name != "nt":
        kwargs["start_new_session"] = True
    return subprocess.Popen(args, **kwargs)


def _dm_domain(domain: str) -> bool:
    domain = str(domain or "").lstrip(".").lower()
    return domain == "innodealing.com" or domain.endswith(".innodealing.com")


class CdpClient:
    """Minimal CDP client: one page target, request/response plus observed events."""

    def __init__(self, port: int, timeout: float = 30.0) -> None:
        self.port = port
        self.timeout = timeout
        self._ws: _WebSocket | None = None
        self._id = 0
        self.events: list[dict] = []

    def __enter__(self):
        deadline = time.monotonic() + self.timeout
        target = None
        while time.monotonic() < deadline:
            targets = _loopback_json(f"{_cdp_url(self.port)}/json", 2)
            pages = [item for item in targets if item.get("type") == "page"]
            if pages:
                target = pages[0]
                break
            time.sleep(0.2)
        if target is None:
            raise DMAuthRequiredError("BROWSER_UNAVAILABLE", detail="no page target")
        self._ws = _WebSocket(target["webSocketDebuggerUrl"], self.timeout)
        return self

    def __exit__(self, *exc_info):
        if self._ws is not None:
            try:
                self._ws.close()
            finally:
                self._ws = None

    def call(self, method: str, params: dict | None = None) -> dict:
        assert self._ws is not None
        self._id += 1
        message_id = self._id
        self._ws.send(json.dumps({"id": message_id, "method": method, "params": params or {}}))
        deadline = time.monotonic() + self.timeout
        while time.monotonic() < deadline:
            payload = json.loads(self._ws.recv())
            if payload.get("id") == message_id:
                if "error" in payload:
                    raise DMAuthRequiredError("BROWSER_UNAVAILABLE", detail=str(payload["error"])[:200])
                return payload.get("result", {})
            if payload.get("method"):
                self.events.append(payload)
        raise DMAuthRequiredError("HEADLESS_TIMEOUT", detail=f"{method} timed out")

    def poll(self, seconds: float) -> list[dict]:
        """Collect events for ``seconds`` without issuing a command."""
        assert self._ws is not None
        collected: list[dict] = []
        deadline = time.monotonic() + seconds
        self._ws.settimeout(0.25)
        try:
            while time.monotonic() < deadline:
                try:
                    payload = json.loads(self._ws.recv())
                except socket.timeout:
                    continue
                if payload.get("method"):
                    collected.append(payload)
                    self.events.append(payload)
        finally:
            self._ws.settimeout(self.timeout)
        return collected

    def evaluate(self, expression: str) -> Any:
        result = self.call("Runtime.evaluate", {"expression": expression, "awaitPromise": True, "returnByValue": True})
        if result.get("exceptionDetails"):
            raise DMAuthRequiredError("BROWSER_UNAVAILABLE", detail="page script failed")
        return (result.get("result") or {}).get("value")

    def cookies(self) -> dict[str, str]:
        result = self.call("Network.getAllCookies", {})
        return {item["name"]: item["value"] for item in result.get("cookies", [])
                if _dm_domain(item.get("domain", ""))}

    def navigate(self, url: str) -> None:
        self.call("Page.navigate", {"url": url})

    def current_url(self) -> str:
        return str(self.evaluate("location.href") or "")


_FILL = r"""
(()=>{
  const visible = el => el && el.offsetParent !== null;
  const setValue = (el, value) => {
    const setter = Object.getOwnPropertyDescriptor(window.HTMLInputElement.prototype,'value').set;
    setter.call(el, value);
    el.dispatchEvent(new Event('input',{bubbles:true}));
    el.dispatchEvent(new Event('change',{bubbles:true}));
  };
  const user = document.querySelector('#inputUsername');
  const pass = document.querySelector('#inputPassword');
  if (!visible(user) || !visible(pass)) return 'form_missing';
  setValue(user, USERNAME);
  setValue(pass, PASSWORD);
  const privacy = document.querySelector('#approve-privacy');
  if (privacy && privacy.type === 'checkbox' && !privacy.checked) privacy.click();
  const login = [...document.querySelectorAll('button')].find(b=>(b.textContent||'').trim()==='登录');
  if (!login) return 'button_missing';
  login.click();
  return 'submitted';
})()
"""

_STATE = r"""
(()=>{
  const text = (document.body && document.body.innerText || '').slice(0, 4000);
  const challenge = Boolean(document.querySelector('.captcha, .verify, [class*=captcha], iframe[src*=captcha]'))
    || /验证码|滑块|安全验证|人机验证/.test(text);
  const errorNode = document.querySelector('.ant-message, .el-message, [class*=error]');
  return {
    url: location.href,
    challenge,
    error: errorNode ? String(errorNode.innerText || '').slice(0, 200) : '',
    hasForm: Boolean(document.querySelector('#inputUsername')),
  };
})()
"""


def _fill_script(username: str, password: str) -> str:
    return _FILL.replace("USERNAME", json.dumps(username)).replace("PASSWORD", json.dumps(password))


def _trade_request_metadata(event: dict) -> dict | None:
    """Extract signature metadata + permissions from an observed DM REST request."""
    if event.get("method") != "Network.requestWillBeSent":
        return None
    params = event.get("params") or {}
    request = params.get("request") or {}
    url = str(request.get("url") or "")
    parsed = urlparse(url)
    if not _dm_domain(parsed.hostname or "rest.innodealing.com"):
        return None
    query = parse_qs(parsed.query, keep_blank_values=True)
    found: dict = {}
    if query.get("v") and "qIntl" in query:
        found["v"] = query["v"][0]
        found["qIntl"] = query["qIntl"][0]
    if parsed.path.endswith(TRADE_PAGING_PATH):
        try:
            body = json.loads(request.get("postData") or "{}")
        except ValueError:
            body = {}
        permissions = body.get("brokerPermissionSet")
        if isinstance(permissions, list) and all(type(item) is int for item in permissions):
            found["brokerPermissionSet"] = permissions
        found["saw_trade_paging"] = True
    return found or None


class DMCDPSessionManager:
    """Owns the headless login and the optional visible hand-off."""

    def __init__(self, timeout: float = 45.0, auth_timeout: float = 300.0) -> None:
        self.timeout = timeout
        self.auth_timeout = auth_timeout
        self._process: subprocess.Popen | None = None
        self._port: int | None = None
        self._visible_since: float | None = None

    # ------------------------------------------------------------- lifecycle
    def _start(self, headless: bool) -> int:
        if self._process is None or self._process.poll() is not None:
            port = free_port()
            self._process = launch_chrome(port, headless=headless)
            self._port = port
            _wait_cdp(port, self.timeout)
        return int(self._port)

    def close(self) -> None:
        """Terminate only the instance this manager started."""
        if self._process is not None and self._process.poll() is None:
            self._process.terminate()
            try:
                self._process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                self._process.kill()
        self._process = None
        self._port = None
        self._visible_since = None

    def __enter__(self):
        return self

    def __exit__(self, *exc_info):
        self.close()

    @property
    def visible_running(self) -> bool:
        return self._process is not None and self._process.poll() is None and self._visible_since is not None

    def visible_expired(self) -> bool:
        return self._visible_since is not None and time.monotonic() - self._visible_since > self.auth_timeout

    # ---------------------------------------------------------------- login
    def _observe(self, client: CdpClient, seconds: float) -> dict:
        """Wait for v/qIntl and (optionally) brokerPermissionSet in live traffic.

        The events already buffered on the client count too: a signed request often fires
        while the dashboard is still loading, before this method is called.
        """
        observed: dict = {}

        def absorb(events: list[dict]) -> bool:
            for event in events:
                found = _trade_request_metadata(event) or {}
                for key in ("v", "qIntl", "brokerPermissionSet"):
                    if key in found and key not in observed:
                        observed[key] = found[key]
            return all(key in observed for key in ("v", "qIntl", "brokerPermissionSet"))

        if absorb(client.events):
            return observed
        deadline = time.monotonic() + seconds
        while time.monotonic() < deadline:
            if absorb(client.poll(0.5)):
                return observed
        return observed

    def login_headless(self, username: str, password: str, login_url: str = LOGIN_URL) -> dict:
        port = self._start(headless=True)
        with CdpClient(port, timeout=self.timeout) as client:
            client.call("Page.enable")
            client.call("Network.enable")
            client.navigate(login_url)
            filled = None
            deadline = time.monotonic() + self.timeout
            while time.monotonic() < deadline:
                state = client.evaluate(_STATE) or {}
                if state.get("challenge"):
                    raise DMAuthRequiredError("CAPTCHA_CHALLENGE", url=login_url)
                if state.get("hasForm"):
                    filled = client.evaluate(_fill_script(username, password))
                    if filled == "submitted":
                        break
                client.poll(0.5)
            if filled != "submitted":
                raise DMAuthRequiredError("HEADLESS_TIMEOUT", url=login_url, detail="login form never submitted")
            # Wait for the dashboard; a challenge or an explicit error page stops immediately.
            deadline = time.monotonic() + self.timeout
            while time.monotonic() < deadline:
                state = client.evaluate(_STATE) or {}
                if state.get("challenge"):
                    raise DMAuthRequiredError("CAPTCHA_CHALLENGE", url=str(state.get("url") or login_url))
                if "dashboard" in str(state.get("url") or ""):
                    break
                client.poll(0.5)
            else:
                raise DMAuthRequiredError("LOGIN_REJECTED", url=login_url, detail="dashboard never appeared")
            # The dashboard embeds the quote-web app, which is what actually sets the
            # ``device_id`` cookie and issues the first signed REST calls. Both appear only
            # after that child app boots, so cookies and signature metadata are sampled
            # together until both are present.
            cookies: dict[str, str] = {}
            observed: dict = {}
            deadline = time.monotonic() + max(self.timeout, 30)
            while time.monotonic() < deadline:
                observed = self._observe(client, 1.0) | observed
                cookies = client.cookies()
                if cookies.get("device_id") and observed.get("v") and "qIntl" in observed:
                    break
            if not cookies.get("device_id") or not observed.get("v") or "qIntl" not in observed:
                raise DMAuthRequiredError("SESSION_METADATA_MISSING", url=login_url,
                                          detail="missing device_id/v/qIntl after login")
            return {
                "cookies": cookies,
                "headers": {},
                "device_id": cookies["device_id"],
                "v": observed["v"],
                "qIntl": observed["qIntl"],
                "brokerPermissionSet": [],
                "url": str(client.evaluate("location.href") or ""),
            }

    def capture_permissions(self, session: dict, bond_code: str) -> dict:
        """Open the bond's historical page and observe the account's permission set.

        Permissions are account-level and only appear in the trade-paging POST body, so one
        observed request is enough for every bond. The page is driven through the real web
        app; no signature is fabricated.
        """
        from workflow.dm_source import exact_bond
        from workflow.vendor.dm_history_mcp.client import DmApiClient

        client_api = DmApiClient(dict(session), timeout=self.timeout)
        try:
            results = client_api.search(bond_code).get("onshoreBondWithScore", {}).get("results")
            if not isinstance(results, list):
                raise DMAuthRequiredError("SESSION_METADATA_MISSING", detail="search response shape")
            target = exact_bond(bond_code, results)
        except Exception as exc:  # search failure means the session is not usable
            raise DMAuthRequiredError("SESSION_EXPIRED", detail=f"search failed: {type(exc).__name__}") from exc
        finally:
            client_api.close()
        port = self._start(headless=True)
        with CdpClient(port, timeout=self.timeout) as client:
            client.call("Network.enable")
            client.navigate(
                f"https://web.innodealing.com/quote-web/#/bond/detail/bond/{target['bondUniCode']}/historical-market"
            )
            observed = self._observe(client, min(self.timeout, 30))
        # ``brokerPermissionSet`` is an optional account-level filter. A verified account
        # without broker restrictions legitimately sends an empty list, and the page may not
        # re-issue the trade POST at all on a warm profile. Failing here would reject a
        # working session, so the field is recorded when observed and the real gate stays
        # ``DMProvider.business_probe`` (a signed search plus a valuation page read).
        return {**session, "brokerPermissionSet": observed.get("brokerPermissionSet") or
                list(session.get("brokerPermissionSet") or [])}

    def launch_auth_browser(self, login_url: str = LOGIN_URL) -> dict:
        """Visible hand-off, used only when a human must clear a challenge.

        The caller shows this window to the user and calls :meth:`collect_visible_session`
        once the human confirms. The same private profile is reused, so a cleared challenge
        benefits the next headless attempt too.
        """
        self.close()
        port = free_port()
        self._process = launch_chrome(port, headless=False, extra=[login_url])
        self._port = port
        self._visible_since = time.monotonic()
        _wait_cdp(port, self.timeout)
        return {"port": port, "url": login_url, "started_at": self._visible_since}

    def collect_visible_session(self, bond_code: str | None = None) -> dict:
        if self._port is None:
            raise DMAuthRequiredError("SESSION_EXPIRED", detail="no visible browser running")
        if self.visible_expired():
            self.close()
            raise DMAuthRequiredError("HEADLESS_TIMEOUT", detail="visible browser timed out")
        with CdpClient(self._port, timeout=self.timeout) as client:
            client.call("Network.enable")
            cookies = client.cookies()
            if not cookies.get("device_id"):
                raise DMAuthRequiredError("SESSION_EXPIRED", detail="login not completed")
            observed = self._observe(client, min(self.timeout, 30))
            if not observed.get("v") or "qIntl" not in observed:
                raise DMAuthRequiredError("SESSION_METADATA_MISSING", detail="no signed request observed")
            session = {
                "cookies": cookies, "headers": {},
                "device_id": cookies["device_id"], "v": observed["v"], "qIntl": observed["qIntl"],
                "brokerPermissionSet": observed.get("brokerPermissionSet") or [],
                "url": str(client.evaluate("location.href") or ""),
            }
        if bond_code and not session["brokerPermissionSet"]:
            session = self.capture_permissions(session, bond_code)
        return session

    def ensure_valid_session(self, username: str | None, password: str | None,
                             saved: dict | None, allow_visible_fallback: bool = False,
                             bond_code: str | None = None) -> dict:
        if saved and saved.get("cookies") and saved.get("device_id"):
            return saved
        if not username or not password:
            raise DMAuthRequiredError("SESSION_EXPIRED", detail="no credentials configured")
        try:
            session = self.login_headless(username, password)
            return self.capture_permissions(session, bond_code) if bond_code else session
        except DMAuthRequiredError as exc:
            if exc.reason in ("CAPTCHA_CHALLENGE", "HEADLESS_TIMEOUT", "LOGIN_REJECTED") and allow_visible_fallback:
                self.launch_auth_browser()
            raise
