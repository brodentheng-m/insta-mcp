"""Multi-account support.

One session file per alias, all in the same directory as the default session:

    ~/.config/insta-cli/session.json          alias "default"
    ~/.config/insta-cli/session-<alias>.json  alias "<alias>"

That keeps the single-account layout from before 0.2.0 working untouched: the
default alias *is* the old file, so nothing has to migrate.

An alias is a name, not a secret. It is validated to `[a-z0-9_-]{1,32}` so it can
never escape the config directory.
"""

from __future__ import annotations

import os
import re
from pathlib import Path
from typing import List, Optional

from .helpers import CONFIG_DIR, SESSION_PATH

DEFAULT_ALIAS = "default"
_ALIAS_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,31}$")


def normalize_alias(alias: Optional[str]) -> str:
    """Validate and lowercase an alias; '' / None means the default account."""
    if alias is None:
        return DEFAULT_ALIAS
    a = str(alias).strip().lower()
    if a in ("", DEFAULT_ALIAS):
        return DEFAULT_ALIAS
    if not _ALIAS_RE.match(a):
        raise ValueError(
            "invalid account alias %r: use 1-32 chars of a-z 0-9 _ - "
            "(it becomes part of a filename)" % (alias,)
        )
    return a


def session_path(alias: Optional[str] = None) -> Path:
    """Session file for an alias. The default alias keeps the original path."""
    a = normalize_alias(alias)
    if a == DEFAULT_ALIAS:
        return SESSION_PATH
    return CONFIG_DIR / ("session-%s.json" % a)


def available_aliases() -> List[str]:
    """Aliases that have a session file on disk, default first if present."""
    found: List[str] = []
    if SESSION_PATH.exists():
        found.append(DEFAULT_ALIAS)
    try:
        entries = sorted(CONFIG_DIR.iterdir())
    except OSError:
        return found
    for p in entries:
        name = p.name
        if name.startswith("session-") and name.endswith(".json") and p.is_file():
            alias = name[len("session-"): -len(".json")]
            if _ALIAS_RE.match(alias):
                found.append(alias)
    return found


def delete_session(alias: Optional[str] = None) -> bool:
    """Remove an alias's session file. Returns True if something was deleted."""
    path = session_path(alias)
    if path.exists():
        path.unlink()
        return True
    return False


def set_mode(path: Path, mode: int = 0o600) -> None:
    """Sessions are credentials: never readable by other users."""
    try:
        os.chmod(path, mode)
    except OSError:
        pass
