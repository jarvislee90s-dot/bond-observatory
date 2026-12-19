"""Runtime mode guards that keep test-only switches out of the packaged application.

The offline fake source exists so automated tests can exercise the real engine without
network credentials.  A frozen PyInstaller sidecar or a packaged desktop build must never
honour that switch: a stray environment variable in a user's shell must not turn a
production install into a fake-data collector.
"""
from __future__ import annotations

import os
import sys


def is_packaged() -> bool:
    """True for a frozen sidecar or an explicitly marked packaged build."""
    return bool(getattr(sys, "frozen", False)) or os.environ.get("BOND_OBS_PACKAGED") == "1"


def offline_source_requested() -> bool:
    return os.environ.get("BOND_OBS_OFFLINE_SOURCE") == "1"


def offline_source_forbidden() -> bool:
    """The fake source was requested in a build where it may never be used."""
    return offline_source_requested() and is_packaged()


def offline_source_enabled() -> bool:
    """Test-only fake source switch; always False inside a packaged application."""
    return offline_source_requested() and not is_packaged()
