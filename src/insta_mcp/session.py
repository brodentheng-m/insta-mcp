"""Session setup for humans: `insta-mcp-login` and `insta-mcp-logout`.

The MCP server never logs in — it reads saved instagrapi settings files. These
two commands are the only human-facing surface in the package, and they exist
because an agent cannot (and should not) handle your password or a browser
cookie for you.

Two ways in:

* **sessionid cookie** (`insta-mcp-login`) — validated against Instagram before
  anything is written, so a bad paste never destroys a working session.
* **username + password + 2FA** (`insta-mcp-login --password`) — for people who
  don't want to open DevTools. Instagram may answer with a challenge; the
  command prompts for the code and retries. A challenge that needs in-app
  approval cannot be completed here — the sessionid route is the fix.

A sessionid is a long-lived credential, so it is read from a masked prompt or a
file, never from argv (argv lands in shell history and `ps`).

Multi-account: every command takes `--account ALIAS`. The default alias uses
`session.json` (so pre-0.2.0 installs keep working); others use
`session-<alias>.json` alongside it.
"""

from __future__ import annotations

import getpass
import logging
import re
import sys
from pathlib import Path
from typing import Optional

from .accounts import (
    DEFAULT_ALIAS,
    available_aliases,
    delete_session,
    normalize_alias,
    session_path,
    set_mode,
)

COOKIE_HELP = (
    "Copy it from a logged-in browser: DevTools -> Application -> Cookies -> "
    "instagram.com -> sessionid"
)


def _fail(msg: str, hint: str = "") -> "NoReturn":  # noqa: F821
    print(f"error: {msg}", file=sys.stderr)
    if hint:
        print(f"hint: {hint}", file=sys.stderr)
    raise SystemExit(1)


def _ok(msg: str) -> None:
    print(msg)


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


def _password_login(alias: str, username: str, path: Path) -> None:
    """Username + password login, prompting for a 2FA code if Instagram asks."""
    from instagrapi import Client
    from instagrapi.exceptions import (
        BadPassword,
        ChallengeRequired,
        TwoFactorRequired,
    )

    if not username:
        username = input("Instagram username: ").strip()
    if not username:
        _fail("username is required")
    password = getpass.getpass("Instagram password (input hidden): ")
    if not password:
        _fail("password is required")

    client = Client()
    client.delay_range = [1, 3]

    def _attempt(use_2fa: bool):
        if use_2fa:
            code = input("2FA code (authenticator app or SMS): ").strip()
            return client.login(username, password, verification_code=code)
        return client.login(username, password)

    try:
        info = _attempt(False)
    except TwoFactorRequired:
        _ok("Instagram wants a two-factor code.")
        try:
            info = _attempt(True)
        except Exception as exc:  # noqa: BLE001
            _fail("two-factor login failed", f"{type(exc).__name__}: {exc}")
    except ChallengeRequired as exc:
        _ok(
            "Instagram raised a challenge for this login. Approve it in the "
            "Instagram app (or on the web) for this account, then run the same "
            "command again. The sessionid method skips challenges entirely."
        )
        _fail("login challenged", f"{type(exc).__name__}: {exc}")
    except BadPassword as exc:
        _fail("wrong username or password", str(exc))
    except Exception as exc:  # noqa: BLE001
        _fail("login failed", f"{type(exc).__name__}: {exc}")

    path.parent.mkdir(parents=True, exist_ok=True)
    client.dump_settings(path)
    set_mode(path)
    _ok(f"Logged in as {getattr(info, 'username', username)} (account: {alias}).")
    _ok(f"Session saved to {path} (mode 0600).")
    _ok("insta-mcp will pick it up on its next start.")


def login(argv: Optional[list] = None) -> None:
    """Entry point for `insta-mcp-login`."""
    import argparse

    parser = argparse.ArgumentParser(
        prog="insta-mcp-login",
        description="Save an Instagram session for insta-mcp (run once per account).",
        epilog=COOKIE_HELP,
    )
    parser.add_argument(
        "--file",
        help="read the sessionid from this file (keeps it out of shell history)",
    )
    parser.add_argument(
        "--account",
        default=DEFAULT_ALIAS,
        help="alias for this account, e.g. 'alt' -> session-alt.json "
        "(default: %(default)s)",
    )
    parser.add_argument(
        "--password",
        dest="use_password",
        action="store_true",
        help="log in with username + password instead of a sessionid cookie "
        "(prompts for a 2FA code if Instagram asks)",
    )
    parser.add_argument(
        "--username",
        default="",
        help="with --password: username (prompted when omitted)",
    )
    parser.add_argument(
        "--whoami",
        action="store_true",
        help="print which account a saved session belongs to and exit",
    )
    parser.add_argument(
        "--list",
        dest="list_accounts",
        action="store_true",
        help="list saved account aliases and exit",
    )
    args = parser.parse_args(argv)

    # Fail with one clean line, not an instagrapi fallback traceback.
    logging.getLogger("instagrapi").setLevel(logging.CRITICAL)
    logging.getLogger("private_request").setLevel(logging.CRITICAL)

    try:
        from instagrapi import Client
    except ImportError:
        _fail("instagrapi is not installed.", "Run: pipx install insta-mcp")

    if args.list_accounts:
        aliases = available_aliases()
        if not aliases:
            _ok("No saved accounts. Run: insta-mcp-login")
            return
        for a in aliases:
            _ok(f"{a}\t{session_path(a)}")
        return

    try:
        alias = normalize_alias(args.account)
    except ValueError as exc:
        _fail(str(exc))

    if args.whoami:
        path = session_path(alias)
        if not path.exists():
            _fail(
                f"no saved session for account {alias!r} at {path}",
                "Run: insta-mcp-login",
            )
        client = Client()
        client.load_settings(path)
        info = client.account_info()
        _ok(
            f"account: {alias}\nusername: {info.username}\npk: {info.pk}\n"
            f"session: {path}"
        )
        return

    path = session_path(alias)

    if args.use_password:
        _password_login(alias, args.username, path)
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
        _fail("session id is invalid or expired", f"{type(exc).__name__}: {exc}")

    path.parent.mkdir(parents=True, exist_ok=True)
    client.dump_settings(path)
    set_mode(path)
    _ok(f"Logged in as {info.username} (account: {alias}).")
    _ok(f"Session saved to {path} (mode 0600).")
    if len(available_aliases()) > 1:
        _ok(
            "Multiple accounts saved. The server uses 'default' unless "
            "INSTA_MCP_ACCOUNT names another alias."
        )


def logout(argv: Optional[list] = None) -> None:
    """Entry point for `insta-mcp-logout`."""
    import argparse

    parser = argparse.ArgumentParser(
        prog="insta-mcp-logout",
        description="Delete a saved Instagram session used by insta-mcp.",
    )
    parser.add_argument(
        "--account",
        default=DEFAULT_ALIAS,
        help="alias to remove (default: %(default)s)",
    )
    parser.add_argument(
        "--all",
        dest="all_accounts",
        action="store_true",
        help="remove every saved session",
    )
    args = parser.parse_args(argv)

    if args.all_accounts:
        aliases = available_aliases()
        if not aliases:
            _ok("No saved sessions to remove.")
            return
        for a in aliases:
            if delete_session(a):
                _ok(f"Removed session for account {a}")
        return

    try:
        alias = normalize_alias(args.account)
    except ValueError as exc:
        _fail(str(exc))
    if delete_session(alias):
        _ok(f"Removed session for account {alias} ({session_path(alias)})")
    else:
        _ok(f"Nothing to remove (no session for account {alias}).")


if __name__ == "__main__":  # pragma: no cover
    login()
