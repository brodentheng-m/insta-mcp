"""Session setup for humans: `insta-mcp-login` and `insta-mcp-logout`.

The MCP server itself never logs in — it reads a saved instagrapi settings file.
These two small commands are the only human-facing surface in the package, and
they exist because an agent cannot (and should not) handle your password or a
browser cookie for you.

`insta-mcp-login` takes a sessionid cookie, validates it against Instagram, and
only then overwrites the saved session — so a bad paste never destroys a working
one. A sessionid is a long-lived credential, so it is read from a masked prompt
or a file, never from argv (argv lands in shell history and `ps`).
"""

from __future__ import annotations

import getpass
import logging
import os
import re
import sys
from pathlib import Path
from typing import Optional

from .helpers import session_path

COOKIE_HELP = (
    "Copy it from a logged-in browser: DevTools -> Application -> Cookies -> "
    "instagram.com -> sessionid"
)


def _fail(msg: str, hint: str = "") -> "NoReturn":  # noqa: F821
    print(f"error: {msg}", file=sys.stderr)
    if hint:
        print(f"hint: {hint}", file=sys.stderr)
    raise SystemExit(1)


def clean_sessionid(raw: str) -> str:
    """Strip whitespace, surrounding quotes and an optional `sessionid=` prefix."""
    s = raw.strip()
    if len(s) >= 2 and s[0] == s[-1] and s[0] in "\"'":
        s = s[1:-1].strip()
    if s.lower().startswith("sessionid="):
        s = s[len("sessionid="):].strip()
    return s


def _read_sessionid(file: Optional[str]) -> str:
    if file:
        try:
            text = Path(file).expanduser().read_text()
        except OSError as exc:
            _fail(f"cannot read session id file: {exc}")
        lines = [
            ln.strip()
            for ln in text.splitlines()
            if ln.strip() and not ln.lstrip().startswith("#")
        ]
        if not lines:
            _fail(f"no session id found in {file}.")
        return clean_sessionid(lines[0])
    if not sys.stdin.isatty():
        lines = sys.stdin.read().strip().splitlines()
        if not lines:
            _fail("no session id on stdin.", "Run: insta-mcp-login")
        return clean_sessionid(lines[0])
    return clean_sessionid(
        getpass.getpass("Instagram sessionid cookie (input hidden): ")
    )


def login(argv: Optional[list] = None) -> None:
    """Entry point for `insta-mcp-login`."""
    import argparse

    parser = argparse.ArgumentParser(
        prog="insta-mcp-login",
        description="Save an Instagram session for insta-mcp (run once).",
        epilog=COOKIE_HELP,
    )
    parser.add_argument(
        "--file",
        help="read the sessionid from this file (keeps it out of shell history)",
    )
    parser.add_argument(
        "--whoami",
        action="store_true",
        help="just print who the saved session belongs to and exit",
    )
    args = parser.parse_args(argv)

    # Fail with one clean line, not an instagrapi fallback traceback.
    logging.getLogger("instagrapi").setLevel(logging.CRITICAL)
    logging.getLogger("private_request").setLevel(logging.CRITICAL)

    try:
        from instagrapi import Client
    except ImportError:
        _fail("instagrapi is not installed.", "Run: pipx install insta-mcp")

    if args.whoami:
        path = session_path()
        if not path.exists():
            _fail(f"no saved session at {path}.", "Run: insta-mcp-login")
        client = Client()
        client.load_settings(path)
        info = client.account_info()
        print(f"{info.username} (pk {info.pk})\nsession: {path}")
        return

    sid = _read_sessionid(args.file)
    if not (len(sid) > 30 and re.match(r"^\d+", sid)):
        _fail(
            "that doesn't look like a sessionid.",
            "It starts with your numeric user id and runs ~100 chars. " + COOKIE_HELP,
        )

    client = Client()
    try:
        client.login_by_sessionid(sid)
        info = client.account_info()
    except Exception as exc:  # noqa: BLE001
        _fail(
            "session id is invalid or expired",
            f"{type(exc).__name__}: {exc}",
        )

    path = session_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    client.dump_settings(path)
    os.chmod(path, 0o600)
    print(f"Logged in as {info.username}. Session saved to {path} (mode 0600).")
    print("insta-mcp will pick it up on its next start.")


def logout(argv: Optional[list] = None) -> None:
    """Entry point for `insta-mcp-logout`."""
    import argparse

    parser = argparse.ArgumentParser(
        prog="insta-mcp-logout",
        description="Delete the saved Instagram session used by insta-mcp.",
    )
    parser.parse_args(argv)
    path = session_path()
    if path.exists():
        path.unlink()
        print(f"Removed session {path}")
    else:
        print(f"Nothing to remove ({path} does not exist).")


if __name__ == "__main__":  # pragma: no cover
    login()
