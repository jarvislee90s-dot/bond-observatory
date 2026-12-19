"""Local, restricted credential storage for the DM account and session.

Rules this module exists to enforce:
  * nothing is ever written in plaintext: values pass through AES-GCM first, so a modified
    or truncated file fails authentication instead of decrypting to garbage;
  * files live under ``get_data_dir()`` and are chmod 0600 on macOS/Linux, and a chmod
    failure aborts the save instead of silently leaving a world-readable file;
  * on Windows the plaintext is additionally wrapped with DPAPI
    (``CryptProtectData``), so copying the file to another user/machine is useless;
  * no ``keyring`` and no third-party secret store dependency;
  * summaries never expose the password, cookies or signature metadata.

The per-install key lives in ``dm.key`` next to the payload. Same-user processes can read
it; the boundary this module enforces is "no plaintext secrets in files, logs, backups,
bug reports or Git", plus tamper detection. It is not claimed as protection from a root
attacker.
"""
from __future__ import annotations

import base64
import json
import os
import secrets
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from backend.app.paths import get_data_dir

CREDENTIALS_FILE = "dm_credentials.enc"
SESSION_FILE = "dm_session.enc"
KEY_FILE = "dm.key"
_MAGIC = b"BOBSEC2"
_AAD_PREFIX = b"bond-observatory:dm:"
_NONCE_BYTES = 12


class CredentialError(RuntimeError):
    """A credential file is missing its key, tampered with, or cannot be secured."""


# --------------------------------------------------------------------- crypto
def _key_path() -> Path:
    return get_data_dir() / KEY_FILE


def _restrict(path: Path) -> None:
    """Enforce 0600 on POSIX; a failure is fatal, not a warning.

    A credential file that cannot be made private must not be written at all: the silent
    ``except OSError: pass`` of the previous implementation left the payload readable by
    every local user while the UI still reported success.
    """
    if os.name == "nt":
        return
    try:
        os.chmod(path, 0o600)
    except OSError as exc:
        raise CredentialError(f"CREDENTIAL_PERMISSION_FAILED: {path.name}") from exc
    mode = path.stat().st_mode & 0o777
    if mode != 0o600:
        raise CredentialError(f"CREDENTIAL_PERMISSION_UNEXPECTED: {path.name} {oct(mode)}")


def _install_key() -> bytes:
    """Read or create the per-install 32-byte key, exclusively and with 0600."""
    path = _key_path()
    if path.exists():
        try:
            key = base64.b64decode(path.read_bytes())
        except Exception as exc:
            raise CredentialError("CREDENTIAL_KEY_CORRUPT") from exc
        if len(key) != 32:
            raise CredentialError("CREDENTIAL_KEY_CORRUPT")
        return key
    key = secrets.token_bytes(32)
    payload = base64.b64encode(key)
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL
    try:
        descriptor = os.open(path, flags, 0o600)
    except FileExistsError:
        # A concurrent first save created it; read the winner's key.
        return _install_key()
    try:
        with os.fdopen(descriptor, "wb") as stream:
            stream.write(payload)
            stream.flush()
            os.fsync(stream.fileno())
    finally:
        pass
    _restrict(path)
    return key


def _drop_key_if_unused() -> None:
    """Remove the key once neither the credentials nor the session remain."""
    directory = get_data_dir()
    if (directory / CREDENTIALS_FILE).exists() or (directory / SESSION_FILE).exists():
        return
    (directory / KEY_FILE).unlink(missing_ok=True)


if os.name == "nt":
    import ctypes as _ctypes
    from ctypes import wintypes as _wintypes

    class _DATA_BLOB(_ctypes.Structure):
        _fields_ = [("cbData", _wintypes.DWORD), ("pbData", _ctypes.POINTER(_ctypes.c_char))]

    _P_DATA_BLOB = _ctypes.POINTER(_DATA_BLOB)
    _crypt32 = _ctypes.windll.crypt32
    _kernel32 = _ctypes.windll.kernel32
    _crypt32.CryptProtectData.argtypes = [
        _P_DATA_BLOB,
        _wintypes.LPCWSTR,
        _P_DATA_BLOB,
        _wintypes.LPVOID,
        _wintypes.LPVOID,
        _wintypes.DWORD,
        _P_DATA_BLOB,
    ]
    _crypt32.CryptProtectData.restype = _wintypes.BOOL
    _crypt32.CryptUnprotectData.argtypes = [
        _P_DATA_BLOB,
        _ctypes.POINTER(_wintypes.LPWSTR),
        _P_DATA_BLOB,
        _wintypes.LPVOID,
        _wintypes.LPVOID,
        _wintypes.DWORD,
        _P_DATA_BLOB,
    ]
    _crypt32.CryptUnprotectData.restype = _wintypes.BOOL
    _kernel32.LocalFree.argtypes = [_wintypes.HLOCAL]
    _kernel32.LocalFree.restype = _wintypes.HLOCAL


def _dpapi(data: bytes, protect: bool) -> bytes:
    """Windows DPAPI round-trip; a no-op elsewhere."""
    if os.name != "nt":
        return data

    buffer = _ctypes.create_string_buffer(data, len(data))
    source = _DATA_BLOB(len(data), _ctypes.cast(buffer, _ctypes.POINTER(_ctypes.c_char)))
    target = _DATA_BLOB()
    if protect:
        ok = _crypt32.CryptProtectData(_ctypes.byref(source), None, None, None, None, 0, _ctypes.byref(target))
    else:
        ok = _crypt32.CryptUnprotectData(_ctypes.byref(source), None, None, None, None, 0, _ctypes.byref(target))
    if not ok:
        raise CredentialError("DPAPI_OPERATION_FAILED")
    try:
        _ = buffer
        return _ctypes.string_at(target.pbData, target.cbData)
    finally:
        _kernel32.LocalFree(target.pbData)


def _aad(name: str) -> bytes:
    return _AAD_PREFIX + name.encode("ascii")


def _write(name: str, payload: dict) -> None:
    directory = get_data_dir()
    plaintext = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    key = _install_key()
    nonce = secrets.token_bytes(_NONCE_BYTES)
    sealed = _MAGIC + nonce + AESGCM(key).encrypt(nonce, _dpapi(plaintext, True), _aad(name))
    target = directory / name
    descriptor, temporary = tempfile.mkstemp(prefix=f".{name}-", suffix=".tmp", dir=directory)
    try:
        with os.fdopen(descriptor, "wb") as stream:
            stream.write(base64.b64encode(sealed))
            stream.flush()
            os.fsync(stream.fileno())
        _restrict(Path(temporary))
        os.replace(temporary, target)
    finally:
        Path(temporary).unlink(missing_ok=True)
    _restrict(target)


def _read(name: str) -> dict | None:
    path = get_data_dir() / name
    if not path.exists():
        return None
    raw = path.read_bytes()
    if raw.startswith(b"BOBSEC1"):
        # The first phase-2 prototype wrote the unauthenticated XOR stream *unencoded*, and
        # later the base64 of it. Both are refused: the password must be re-entered so it is
        # repackaged under AES-GCM rather than trusted as-is.
        raise CredentialError("LEGACY_CREDENTIAL_FORMAT")
    try:
        sealed = base64.b64decode(raw, validate=True)
    except Exception as exc:
        raise CredentialError("CREDENTIAL_READ_FAILED") from exc
    if sealed.startswith(b"BOBSEC1"):
        raise CredentialError("LEGACY_CREDENTIAL_FORMAT")
    if not sealed.startswith(_MAGIC) or len(sealed) <= len(_MAGIC) + _NONCE_BYTES:
        raise CredentialError("UNRECOGNISED_CREDENTIAL_FILE")
    nonce = sealed[len(_MAGIC):len(_MAGIC) + _NONCE_BYTES]
    body = sealed[len(_MAGIC) + _NONCE_BYTES:]
    try:
        plaintext = AESGCM(_install_key()).decrypt(nonce, body, _aad(name))
        return json.loads(_dpapi(plaintext, False).decode("utf-8"))
    except InvalidTag as exc:
        raise CredentialError("CREDENTIAL_AUTHENTICATION_FAILED") from exc
    except CredentialError:
        raise
    except Exception as exc:
        raise CredentialError(f"CREDENTIAL_READ_FAILED: {type(exc).__name__}") from exc


def _now() -> str:
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


# ------------------------------------------------------------------ public API
def save_dm_credentials(username: str, password: str) -> None:
    if not username or not password:
        raise ValueError("username and password are required")
    _write(CREDENTIALS_FILE, {"username": username.strip(), "password": password, "updated_at": _now()})
    # A different account must never inherit the previous account's cookies/signature.
    clear_dm_session()


def load_dm_credentials() -> tuple[str, str] | None:
    data = _read(CREDENTIALS_FILE)
    if not data or not data.get("username") or not data.get("password"):
        return None
    return data["username"], data["password"]


def clear_dm_credentials() -> None:
    (get_data_dir() / CREDENTIALS_FILE).unlink(missing_ok=True)
    _drop_key_if_unused()


def session_is_complete(value: Any) -> bool:
    """A usable DM session needs cookies *and* the request-signature metadata.

    Cookies alone were the prototype's mistake: every DM REST call is signed with
    device_id/v/qIntl, and the trade collector also sends brokerPermissionSet. Treating a
    cookie-only blob as a valid session made "test connection" pass while every real query
    failed with SESSION_METADATA_MISSING.
    """
    if not isinstance(value, dict):
        return False
    cookies = value.get("cookies")
    if not isinstance(cookies, dict) or not cookies:
        return False
    if not all(isinstance(k, str) and isinstance(v, str) for k, v in cookies.items()):
        return False
    if not isinstance(value.get("device_id"), str) or not value["device_id"]:
        return False
    if not isinstance(value.get("v"), str) or not value["v"]:
        return False
    if not isinstance(value.get("qIntl"), str):
        return False
    permissions = value.get("brokerPermissionSet")
    if not isinstance(permissions, list) or not all(type(item) is int for item in permissions):
        return False
    return True


def save_dm_session(session: dict, updated_at: str | None = None) -> None:
    if not session_is_complete(session):
        raise ValueError("session must contain cookies and signature metadata")
    payload = {
        "cookies": dict(session["cookies"]),
        "headers": dict(session.get("headers") or {}),
        "device_id": session["device_id"],
        "v": session["v"],
        "qIntl": session["qIntl"],
        "brokerPermissionSet": list(session["brokerPermissionSet"]),
        "url": session.get("url"),
        "updated_at": updated_at or _now(),
    }
    if session.get("business_verified_at"):
        payload["business_verified_at"] = str(session["business_verified_at"])
    _write(SESSION_FILE, payload)


def load_dm_session() -> dict | None:
    try:
        data = _read(SESSION_FILE)
    except CredentialError:
        return None
    return data if session_is_complete(data) else None


def clear_dm_session() -> None:
    (get_data_dir() / SESSION_FILE).unlink(missing_ok=True)
    _drop_key_if_unused()


def masked_username(value: str | None) -> str | None:
    if not value:
        return None
    if len(value) <= 2:
        return value[0] + "*"
    return value[0] + "*" * (len(value) - 2) + value[-1]


def get_dm_credential_summary() -> dict:
    """Status for the settings card: masked username, flags, timestamps, profile path.

    Never includes the password, cookies or any token. A corrupt/legacy credential file is
    reported as ``storage_error`` instead of crashing the status card.
    """
    storage_error = None
    credentials = session = None
    try:
        credentials = load_dm_credentials()
    except CredentialError as exc:
        storage_error = str(exc)
    try:
        session = load_dm_session()
    except CredentialError as exc:
        storage_error = storage_error or str(exc)
    profile = get_data_dir() / "dm-chrome-profile"
    return {
        "configured": credentials is not None,
        "username": masked_username(credentials[0]) if credentials else None,
        "has_password": credentials is not None,
        "session_saved_at": (session or {}).get("updated_at"),
        "session_valid": session is not None,
        "business_verified": bool(session and session.get("business_verified_at")),
        "storage_error": storage_error,
        "profile_path": str(profile),
        "storage": "dpapi+aes-gcm" if os.name == "nt" else "aes-gcm-0600",
        "platform": sys.platform,
    }
