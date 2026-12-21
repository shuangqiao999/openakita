"""Helpers for building sanitized environments for child processes."""

from __future__ import annotations

import os
import re
from collections.abc import Mapping

_SENSITIVE_ENV_RE = re.compile(
    r"(API_?KEY|ACCESS_?KEY|SECRET|TOKEN|PASSWORD|PASSWD|CREDENTIAL|PRIVATE_?KEY|_AUTH\b)",
    re.IGNORECASE,
)

# Variables that must never be removed, as child processes generally need them
# to find executables and basic runtime resources.
_BASELINE_KEYS = frozenset(
    {
        "PATH",
        "PATHEXT",
        "HOME",
        "USERPROFILE",
        "HOMEDRIVE",
        "HOMEPATH",
        "USERNAME",
        "SYSTEMROOT",
        "WINDIR",
        "COMSPEC",
        "TEMP",
        "TMP",
        "TMPDIR",
        "OS",
        "SHELL",
        "LANG",
        "LC_ALL",
        "TERM",
    }
)


def scrub_sensitive_env(
    base: Mapping[str, str] | None = None,
    *,
    allow_keys: set[str] | frozenset[str] | None = None,
) -> dict[str, str]:
    """Return a copy of *base* with credential-like variables removed.

    Non-sensitive variables (PATH, system directories, locale, etc.) are kept so
    scripts keep working. Keys explicitly listed in *allow_keys* are preserved.
    """
    env = dict(os.environ if base is None else base)
    allowed = {k.upper() for k in (allow_keys or set())}
    for key in list(env.keys()):
        if key in _BASELINE_KEYS or key.upper() in allowed:
            continue
        if key.startswith("PYTHON") and key in {
            "PYTHONPATH",
            "PYTHONHOME",
            "PYTHONUSERBASE",
        }:
            continue
        if _SENSITIVE_ENV_RE.search(key):
            env.pop(key, None)
    return env
