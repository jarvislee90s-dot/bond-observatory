"""Short-lived, server-signed confirmation of bonds that are not yet in the local library.

The flow the revision requires:
  1. the user searches DM for an issuer / pastes codes;
  2. the UI shows the resolved identities and the user accepts them;
  3. the server signs the accepted list with an HMAC bound to this process;
  4. estimate/create accept the token, so an unverified code can never be collected, and
     create can persist the verified identity without contacting DM again.

The token is deliberately *not* a session credential: it contains only public instrument
identity (code, short name, issuer, DM numeric ids) and an expiry. It is invalidated by a
restart, and it never authorises anything except "these bonds were confirmed by a human in
this session".
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import time
from typing import Any

TTL_SECONDS = 15 * 60
_FIELDS = ("bond_code", "short_name", "issuer", "market", "com_uni_code", "bond_uni_code",
           "remaining_tenor", "issue_size_wan", "issue_date", "maturity_date",
           "callable_flag", "perpetual_flag", "list_date", "issue_tenor", "interest_start",
           "first_exercise_date", "fundamentals_status", "fundamentals_source")


class SelectionTokenError(ValueError):
    """The token is absent, malformed, expired, or was not issued by this process."""


def _b64(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")


def _unb64(text: str) -> bytes:
    padding = "=" * (-len(text) % 4)
    return base64.urlsafe_b64decode(text + padding)


def _mac(secret: bytes, payload: bytes) -> str:
    return _b64(hmac.new(secret, payload, hashlib.sha256).digest())


def issue_selection_token(secret: bytes, bonds: list[dict], *, now: float | None = None) -> str:
    cleaned = []
    for bond in bonds:
        code = str(bond.get("bond_code") or "").strip()
        if not code:
            raise SelectionTokenError("bond_code is required")
        cleaned.append({field: bond.get(field) for field in _FIELDS})
    payload = json.dumps(
        {"b": cleaned, "exp": int((now if now is not None else time.time()) + TTL_SECONDS)},
        ensure_ascii=False, separators=(",", ":"),
    ).encode("utf-8")
    return f"{_b64(payload)}.{_mac(secret, payload)}"


def read_selection_token(secret: bytes, token: str | None, *, now: float | None = None) -> dict[str, dict]:
    """Return code -> verified identity, or '' when no token was supplied.

    A supplied-but-invalid token always raises: silently ignoring it would let a tampered
    list fall through to "already local" handling.
    """
    if not token:
        return {}
    try:
        body_text, mac = token.split(".", 1)
        payload = _unb64(body_text)
    except Exception as exc:
        raise SelectionTokenError("SELECTION_TOKEN_MALFORMED") from exc
    if not hmac.compare_digest(_mac(secret, payload), mac):
        raise SelectionTokenError("SELECTION_TOKEN_SIGNATURE_INVALID")
    try:
        document: dict[str, Any] = json.loads(payload.decode("utf-8"))
    except Exception as exc:
        raise SelectionTokenError("SELECTION_TOKEN_MALFORMED") from exc
    if int(document.get("exp") or 0) < int(now if now is not None else time.time()):
        raise SelectionTokenError("SELECTION_TOKEN_EXPIRED")
    out: dict[str, dict] = {}
    for bond in document.get("b") or []:
        code = str(bond.get("bond_code") or "")
        if not code:
            continue
        identity = {field: bond.get(field) for field in _FIELDS}
        if not identity.get("market"):
            identity["market"] = code.rsplit(".", 1)[-1]
        out[code] = identity
    return out
