"""Signing algorithm adapted from APP-scraper dm_web/sign.py; version is supplied by the live session."""

import hashlib
import time


def compute_sign(params, device_id):
    def value(v):
        return "".join(map(str, v)) if isinstance(v, (list, tuple)) else str(v)

    return hashlib.md5(
        ("".join(value(params[k]) for k in sorted(params)) + device_id).encode()
    ).hexdigest()


def make_params(device_id, v, qIntl):
    params = {
        "timestamp": str(int(time.time() * 1000)),
        "v": str(v),
        "qIntl": str(qIntl),
    }
    params["sign"] = compute_sign(params, device_id)
    return params
