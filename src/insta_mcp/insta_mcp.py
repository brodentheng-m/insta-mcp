#!/usr/bin/env python3
"""insta_mcp - MCP server for Instagram (instagrapi).

Wraps the shared helpers so an agent gets a STABLE tool surface instead of
re-implementing instagrapi quirks from scratch every session.

Design rules baked in here (each one exists because it cost a rewrite before):

  * One thread tool resolves by id OR username OR title. A GC has no
    participant path, and `dm <title>` 429s -- so title resolution reads the
    thread list once and matches on title OR participant username. No
    web_profile_info lookups, no 429 storms.
  * Thread reads are newest-N by default. `all=true` walks the whole thread and
    WRITES A CACHE FILE (resumable, page-by-page) instead of holding a 25-min
    RPC open; the caller gets a summary + cache_path.
  * Ordering is always sorted by timestamp -- instagrapi's amount=0 list can
    come back as a newest-first head plus an older block.
  * Senders are resolved to usernames, never bare pks. `is_sent_by_viewer`
    decides self-attribution (never an int/str pk compare).
  * Non-text items get an explicit type tag (`[photo]`, `[reel]`,
    `[action_log]`) instead of an empty line, and a `link` item's body is read
    from link.text (its top-level text is empty).
  * Readings never send seen receipts: read-only GET with
    visual_message_return_type="unseen"; instagrapi never auto-marks seen.

Run:  python insta_mcp.py   (stdio)
"""

from __future__ import annotations

import datetime
import json
import os
import re
import sys
import tempfile
import time
import urllib.request
from pathlib import Path
from typing import Any, Dict, List, Optional

from mcp.server.mcpserver import MCPServer  # noqa: E402
from mcp.server.mcpserver.exceptions import ToolError  # noqa: E402

from . import helpers  # noqa: E402

STORE_DIR = Path(os.environ.get("INSTA_MCP_STORE", str(Path.home() / "insta-mcp" / "store")))
DL_DIR = Path(os.environ.get("INSTA_MCP_DL", str(Path.home() / "insta-mcp" / "dl")))
CACHE_DIR = Path(os.environ.get("INSTA_MCP_CACHE", tempfile.gettempdir()))

DEFAULT_READ = 60
RAW_PAGE_LIMIT = 20


def _tool_error(exc: BaseException) -> ToolError:
    """Turn any exception into a client-visible ToolError.

    The SDK reports unrelated exceptions as UnexpectedToolError ("Error
    executing tool X") and DROPS the message -- a caller can then see only a
    generic failure and no cause. A deliberate ToolError keeps the text.
    """
    text = str(exc)
    return ToolError("%s: %s" % (type(exc).__name__, text) if text else type(exc).__name__)

server = MCPServer(
    name="insta",
    instructions=(
        "Instagram (instagrapi) tools. Reads never send seen receipts. "
        "Thread reads: pass thread_id/user/title; default is the newest N "
        "messages. Use all=true only for whole-history asks -- it writes a "
        "cache file and later questions should grep that file, not re-walk. "
        "Sending is the user's decision: never send without explicit approval "
        "of the exact text."
    ),
)


# --------------------------------------------------------------------------
# client / helpers
# --------------------------------------------------------------------------


def _client(require_login: bool = False, account: str = ""):
    """Session client. Raises ToolError (not sys.exit) so MCP returns the real
    cause as a tool error instead of a generic 'Error executing tool X'.

    `account` picks a saved alias; empty means INSTA_MCP_ACCOUNT or 'default'.
    """
    try:
        from instagrapi import Client
    except ImportError as exc:
        raise ToolError(
            "instagrapi is not installed. Run: pipx install insta-mcp "
            "(or pip install insta-mcp)"
        ) from exc

    from . import accounts

    alias = account or os.environ.get("INSTA_MCP_ACCOUNT", "") or accounts.DEFAULT_ALIAS
    try:
        path = accounts.session_path(alias)
    except ValueError as exc:
        raise ToolError(str(exc)) from exc

    client = Client()
    if not path.exists():
        saved = accounts.available_aliases()
        raise ToolError(
            "No saved Instagram session for account %r at %s.\n"
            "Saved accounts: %s\n"
            "Log in once by running `insta-mcp-login%s` in a terminal and "
            "pasting the browser sessionid cookie."
            % (
                alias,
                path,
                ", ".join(saved) or "none",
                "" if alias == accounts.DEFAULT_ALIAS else " --account " + alias,
            )
        )
    client.load_settings(path)
    if require_login:
        try:
            client.account_info()
        except Exception as exc:  # noqa: BLE001
            raise ToolError(
                "Session is expired or invalid (%s: %s). Log in again with "
                "`insta-mcp-login`." % (type(exc).__name__, exc)
            ) from exc
    return client


def _fmt_ts(ts_us: Any) -> str:
    try:
        v = int(ts_us)
    except (TypeError, ValueError):
        return ""
    if v <= 0:
        return ""
    if v > 10**14:  # microseconds
        v //= 1_000_000
    return datetime.datetime.fromtimestamp(v).strftime("%Y-%m-%d %H:%M:%S")


def _slug(s: str, limit: int = 60) -> str:
    s = re.sub(r"[^A-Za-z0-9_.-]+", "-", str(s or "")).strip("-")
    return (s or "thread")[:limit]


def _item_text(item: Dict[str, Any]) -> str:
    """Body text for a raw item -- `link` items keep it under link.text."""
    t = item.get("text") or ""
    if not t:
        link = item.get("link")
        if isinstance(link, dict):
            t = link.get("text") or ""
        elif isinstance(link, list) and link and isinstance(link[0], dict):
            t = link[0].get("text") or ""
    return t


def _normalize_item(item: Dict[str, Any], users: Dict[str, str], me_id: str) -> Dict[str, Any]:
    uid = str(item.get("user_id") or "")
    is_me = bool(me_id) and uid == me_id
    itype = item.get("item_type") or "text"
    text = _item_text(item)
    if not text and itype != "text":
        text = ""
    return {
        "item_id": str(item.get("item_id") or ""),
        "ts_us": int(item.get("timestamp") or 0),
        "ts": _fmt_ts(item.get("timestamp")),
        "uid": uid,
        "sender": "me" if is_me else users.get(uid, uid),
        "me": is_me,
        "type": itype,
        "text": text,
    }


def _render(items: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Add a display form: non-text items tagged so they never read as blanks."""
    out = []
    for m in items:
        row = dict(m)
        if not m["text"] and m["type"] != "text":
            row["display"] = "[%s]" % m["type"]
        else:
            row["display"] = m["text"]
        out.append(row)
    return out


def _resolve_thread(client, thread: str, limit: int = 100) -> Dict[str, Any]:
    """Resolve a thread reference to {thread_id, title}.

    Accepts: a numeric thread id, a username, or a thread title. Titles and
    usernames are matched against ONE listing call -- never user_id_from_username
    / direct_thread_by_participants, which trip 429s and return empty dicts.
    """
    ref = str(thread or "").strip()
    if not ref:
        raise ValueError("thread is required (thread_id, username, or title)")
    if ref.isdigit() and len(ref) > 8:
        return {"thread_id": ref, "title": None, "matched_on": "thread_id"}

    needle = ref.lstrip("@").strip().lower()
    threads = client.direct_threads(amount=limit, thread_message_limit=1)
    if not threads:
        # one retry: a transient 429/401 on the FIRST page raises out of the
        # call and leaves zero threads with no error line.
        time.sleep(1.5)
        threads = client.direct_threads(amount=limit, thread_message_limit=1)

    listing = []
    for t in threads:
        title = (getattr(t, "thread_title", "") or "").strip()
        unames = [(u.username or "").lower() for u in (getattr(t, "users", None) or [])]
        listing.append({"thread_id": str(t.id), "title": title, "users": unames})

    for t in listing:  # exact title
        if t["title"].lower() == needle:
            return {"thread_id": t["thread_id"], "title": t["title"], "matched_on": "title"}
    for t in listing:  # exact username
        if needle in t["users"]:
            return {"thread_id": t["thread_id"], "title": t["title"], "matched_on": "username"}
    for t in listing:  # substring on title, then username
        if needle and needle in t["title"].lower():
            return {"thread_id": t["thread_id"], "title": t["title"], "matched_on": "title~"}
    for t in listing:
        if any(needle and needle in u for u in t["users"]):
            return {"thread_id": t["thread_id"], "title": t["title"], "matched_on": "username~"}

    raise LookupError(
        "No thread matched %r among the %d most recent threads. Titles seen: %s"
        % (ref, len(listing), [t["title"] for t in listing][:40])
    )


def _names(user_objs: Optional[List[Any]] = None) -> Dict[str, str]:
    """pk -> username from instagrapi User objects. ONE canonical builder so
    every tool reports the same names as the sender attribution."""
    out: Dict[str, str] = {}
    for u in user_objs or []:
        pk = str(getattr(u, "pk", "") or "")
        if pk:
            out[pk] = u.username or getattr(u, "full_name", "") or pk
    return out


def _thread_users(client, tid: str, raw_users: Optional[List[Dict[str, Any]]] = None,
                  msgs: Optional[List[Any]] = None) -> Dict[str, str]:
    """pk -> username map. users[] can come back empty, so resolve senders."""
    names: Dict[str, str] = {}
    for u in raw_users or []:
        pk = str(u.get("pk") or "")
        if pk:
            names[pk] = (u.get("username") or u.get("full_name") or pk)
    if msgs:
        missing = {str(m.user_id) for m in msgs if m.user_id} - set(names)
        for pk in list(missing)[:25]:
            try:
                u = client.user_info(int(pk))
                names[pk] = u.username or pk
            except Exception:  # noqa: BLE001
                names[pk] = pk
    return names


def _walk_raw(client, tid: str, out_path: Path, progress=None,
              checkpoint_pages: int = 10, max_pages: int = 0) -> Dict[str, Any]:
    """Full-thread walk over the raw endpoint. Resumable via item_id dedupe.

    Speed note: a page is ~2s of network (measured 0.51 pages/s), so a
    17.9k-message thread is ~897 pages / ~29 MINUTES. Two things that made
    this worse than it had to be:
      * the cache was rewritten after EVERY page -- at 17.9k items that is a
        4 MB json.dump plus 17.9k-item re-render, ~1800 times. Now every
        `checkpoint_pages` pages (and always on the final page).
      * progress was silent when no callback was passed, so a long walk looked
        hung. It now always writes a heartbeat to stderr.
    max_pages>0 bounds a single call so an MCP tool can return a partial and
    resume later instead of holding the transport open for half an hour.
    """
    me_id = str(getattr(client, "user_id", "") or "")
    seen: Dict[str, Dict[str, Any]] = {}
    users: Dict[str, str] = {}
    resume_cursor = None
    if out_path.exists():
        try:
            prev = json.loads(out_path.read_text())
            users = prev.get("users") or {}
            for m in prev.get("messages") or []:
                if m.get("item_id"):
                    seen[m["item_id"]] = m
            # Resume from where the last partial stopped. Without this the walk
            # restarts at the newest page, re-fetches the same pages, adds no
            # new items, and a bounded (max_pages) call can NEVER advance.
            # Only resume an INCOMPLETE cache -- a finished one is complete.
            if not prev.get("exhausted") and prev.get("cursor"):
                resume_cursor = prev["cursor"]
        except Exception:  # noqa: BLE001
            pass

    params = {
        "visual_message_return_type": "unseen",
        "direction": "older",
        "seq_id": "0",
        "limit": str(RAW_PAGE_LIMIT),
    }
    cursor = prev_cursor = resume_cursor
    page = 0
    data: Dict[str, Any] = {}
    exhausted = False
    warning = ""
    while True:
        if cursor:
            params["cursor"] = cursor
        try:
            raw = client.private_request("direct_v2/threads/%s/" % tid, params=params)
        except Exception as exc:  # noqa: BLE001 -- keep the partial, stop cleanly
            warning = "stopped after %d pages: %s: %s" % (page, type(exc).__name__, exc)
            break
        th = raw.get("thread") or {}
        for item in th.get("items") or []:
            iid = str(item.get("item_id") or "")
            if not iid or iid in seen:
                continue
            seen[iid] = _normalize_item(item, users, me_id)
        for u in th.get("users") or []:
            pk = str(u.get("pk") or "")
            if pk:
                users[pk] = u.get("username") or u.get("full_name") or pk
        page += 1
        cursor = th.get("oldest_cursor")
        at_end = not cursor or cursor == prev_cursor
        hit_cap = bool(max_pages) and page >= max_pages

        # Checkpoint, not per-page: re-rendering + dumping 17.9k items on every
        # one of ~897 pages was pure waste.
        if at_end or hit_cap or page % max(1, checkpoint_pages) == 0:
            for m in seen.values():
                if not m["me"]:
                    m["sender"] = users.get(m["uid"], m["uid"])
                    m["display"] = m["text"] if (m["text"] or m["type"] == "text") else "[%s]" % m["type"]
            msgs = sorted(seen.values(), key=lambda m: m["ts_us"])
            data = {
                "thread_id": str(tid),
                "title": th.get("thread_title") or "",
                "users": users,
                "count": len(msgs),
                "first": msgs[0]["ts"] if msgs else None,
                "last": msgs[-1]["ts"] if msgs else None,
                "cursor": cursor,          # resume point for a partial walk
                "exhausted": at_end,
                "messages": msgs,
            }
            out_path.parent.mkdir(parents=True, exist_ok=True)
            out_path.write_text(json.dumps(data, ensure_ascii=False))
            line = "[page %d] %d items | oldest so far %s" % (page, len(msgs), data["first"])
            if progress:
                progress(line)
            else:
                print(line, file=sys.stderr, flush=True)

        if at_end:
            exhausted = True
            break
        if hit_cap:
            break
        prev_cursor = cursor

    if not data:
        data = {"thread_id": str(tid), "users": users, "count": len(seen),
                "first": None, "last": None, "messages": [], "title": ""}
    data["exhausted"] = exhausted
    data["pages"] = page
    if warning:
        data["warning"] = warning
    return data


# --------------------------------------------------------------------------
# tools
# --------------------------------------------------------------------------


@server.tool(description="Confirm the saved Instagram session works. Returns the logged-in account.")
def whoami(account: str = "") -> Dict[str, Any]:
    client = _client(require_login=True, account=account)
    info = client.account_info()
    # instagrapi's Account type carries identity fields only -- no counts.
    return {
        "username": info.username,
        "pk": str(info.pk),
        "full_name": info.full_name,
        "is_private": info.is_private,
        "is_verified": info.is_verified,
        "session_file": str(helpers.session_path()),
    }


@server.tool(description="Show an Instagram profile: bio, counts, privacy, verification.")
def profile(username: str, account: str = "") -> Dict[str, Any]:
    client = _client(account=account)
    u = client.user_info_by_username(str(username).lstrip("@"))
    return helpers.user_to_dict(u)


@server.tool(description="List a user's recent posts/reels: pk, shortcode, url, type, caption, counts.")
def user_posts(username: str, amount: int = 12, account: str = "") -> Dict[str, Any]:
    client = _client(account=account)
    uname = str(username).lstrip("@")
    uid = client.user_id_from_username(uname)
    medias = client.user_medias(uid, amount=int(amount))
    rows = []
    for m in medias:
        d = helpers.media_to_dict(m)
        d["url"] = "https://www.instagram.com/p/%s/" % m.code
        d["thumbnail"] = str(m.thumbnail_url) if getattr(m, "thumbnail_url", None) else None
        rows.append(d)
    return {"username": uname, "count": len(rows), "posts": rows}


@server.tool(
    description=(
        "Full detail for ONE post/reel/album from a url, shortcode, or pk: caption, "
        "engagement, and every album slide URL. Use this for carousel reads -- "
        "each slide is resources[i]."
    )
)
def media_info(url_or_code: str, account: str = "") -> Dict[str, Any]:
    client = _client(account=account)
    ref = str(url_or_code).strip()
    try:
        pk = helpers.resolve_media_id(client, ref)
    except Exception:  # noqa: BLE001 -- module import paths move between versions
        m = re.search(r"(?:reel|reels|p|tv)/([A-Za-z0-9_-]+)", ref)
        if not m:
            raise ValueError("Could not resolve a media id from %r" % ref)
        pk = client.media_pk_from_code(m.group(1))
    m = client.media_info(pk)
    out = helpers.media_to_dict(m)
    out["username"] = getattr(getattr(m, "user", None), "username", None)
    out["url"] = "https://www.instagram.com/p/%s/" % m.code
    slides = []
    for i, r in enumerate(getattr(m, "resources", None) or [], 1):
        # HttpUrl objects are NOT strings -- str() before use
        cand = None
        diversi = getattr(r, "image_versions2", None)
        if diversi and getattr(diversi, "candidates", None):
            cands = diversi.candidates
            cand = str(max(cands, key=lambda c: getattr(c, "width", 0) or 0).url)
        if not cand:
            tn = getattr(r, "thumbnail_url", None)
            cand = str(tn) if tn else None
        slides.append({"slide": i, "type": helpers.human_media_type(getattr(r, "media_type", 1)), "url": cand})
    if slides:
        out["resources"] = slides
    meta = getattr(m, "clips_metadata", None)
    if meta and getattr(meta, "original_sound_info", None):
        osi = meta.original_sound_info
        out["music"] = {
            "title": getattr(osi, "original_audio_title", None),
            "artist": getattr(getattr(osi, "ig_artist", None), "username", None),
        }
        parts = []
        for p in (getattr(osi, "audio_parts", None) or []) + (
            getattr(osi, "audio_parts_by_filter", None) or []
        ):
            parts.append("%s - %s" % (getattr(p, "display_artist", ""), getattr(p, "display_title", "")))
        if parts:
            out["music"]["track"] = "; ".join(p for p in parts if p.strip(" -"))
    return out


@server.tool(
    description=(
        "Download a post/reel/album (by url, shortcode or pk) OR a user's recent "
        "media (by username) into a folder. Returns the saved file paths."
    )
)
def media_download(url_or_code: str = "", username: str = "", amount: int = 12,
                   outdir: str = "", account: str = "") -> Dict[str, Any]:
    client = _client(account=account)
    folder = Path(os.path.expanduser(outdir)) if outdir else DL_DIR / _slug(username or url_or_code)
    folder.mkdir(parents=True, exist_ok=True)
    saved: List[str] = []
    if username:
        uid = client.user_id_from_username(str(username).lstrip("@"))
        for m in client.user_medias(uid, amount=int(amount)):
            saved.extend(helpers.download_media(client, m, folder))
    elif url_or_code:
        pk = helpers.resolve_media_id(client, str(url_or_code).strip())
        saved.extend(helpers.download_media(client, client.media_info(pk), folder))
    else:
        raise ValueError("pass url_or_code or username")
    return {"folder": str(folder), "count": len(saved), "files": saved}


@server.tool(
    description=(
        "List recent DM/group threads, newest first, with thread_id, title and "
        "participants. Start here when the user names a chat rather than an id."
    )
)
def threads(amount: int = 40, account: str = "") -> Dict[str, Any]:
    client = _client(require_login=True, account=account)
    try:
        me = client.account_info().username or ""
    except Exception:  # noqa: BLE001
        me = ""
    rows = []
    for t in client.direct_threads(amount=int(amount), thread_message_limit=1):
        others = [u.username for u in (getattr(t, "users", None) or []) if u.username != me]
        title = (getattr(t, "thread_title", "") or "").strip()
        rows.append(
            {
                "thread_id": str(t.id),
                "title": title or ", ".join(others) or "thread %s" % t.id,
                "participants": others,
                "is_group": len(others) > 1,
            }
        )
    return {"count": len(rows), "threads": rows}


@server.tool(
    description=(
        "Read a DM or group thread. `thread` accepts a thread_id, a @username, or "
        "a thread title (case-insensitive). Default returns the newest `amount` "
        "messages, chronological, senders resolved to usernames. Set all=true for "
        "the WHOLE history: it walks every page, writes a resumable JSON cache and "
        "returns a summary + cache_path (follow-up questions grep that file "
        "instead of re-walking). A page is ~2s of network, so budget ~29 min for "
        "a 17.9k-message thread; pass max_pages to bound one call and resume "
        "later (the cache resumes by item_id). Read-only: sends no seen receipts."
    )
)
def thread_read(thread: str, amount: int = DEFAULT_READ, all: bool = False,
                sender: str = "", regex: str = "", max_pages: int = 0, account: str = "") -> Dict[str, Any]:
    try:
        return _thread_read(thread, amount, all, sender, regex, max_pages, account)
    except Exception as exc:  # noqa: BLE001
        raise _tool_error(exc) from exc


def _thread_read(thread: str, amount: int, all: bool, sender: str, regex: str,
                 max_pages: int = 0, account: str = "") -> Dict[str, Any]:
    client = _client(require_login=True, account=account)
    resolved = _resolve_thread(client, thread)
    tid = resolved["thread_id"]

    if all:
        cache = CACHE_DIR / ("ig_%s.json" % tid)
        data = _walk_raw(client, tid, cache, max_pages=int(max_pages or 0))
        store = STORE_DIR / ("%s.json" % _slug((data.get("title") or tid)))
        try:
            store.parent.mkdir(parents=True, exist_ok=True)
            store.write_text(json.dumps(data, ensure_ascii=False))
        except Exception:  # noqa: BLE001
            store = None
        msgs = data["messages"]
        counts: Dict[str, int] = {}
        months: Dict[str, int] = {}
        for m in msgs:
            counts[m["sender"]] = counts.get(m["sender"], 0) + 1
            if m["ts"]:
                months[m["ts"][:7]] = months.get(m["ts"][:7], 0) + 1
        return {
            "thread_id": tid,
            "title": data.get("title") or resolved.get("title"),
            "count": data["count"],
            "first": data["first"],
            "last": data["last"],
            "complete": bool(data.get("exhausted")),
            "pages_walked": data.get("pages"),
            "warning": data.get("warning"),
            "per_sender": dict(sorted(counts.items(), key=lambda kv: -kv[1])),
            "per_month": dict(sorted(months.items())),
            "cache_path": str(cache),
            "store_path": str(store) if store else None,
            "newest": _render(msgs[-min(int(amount), 60):]),
            "hint": (
                "Whole thread cached. Answer follow-ups by grepping cache_path; "
                "do not call thread_read(all=true) again in this session."
                if data.get("exhausted") else
                "Walk stopped early (max_pages) -- cache holds a PARTIAL and resumes "
                "by item_id. Call again with all=true to continue, or use "
                "all=false for the newest messages now."
            ),
        }

    t = client.direct_thread(tid, amount=int(amount))
    names = _names(getattr(t, "users", None))
    names.update(_thread_users(client, tid, None, t.messages))
    items = []
    for m in t.messages:
        items.append(
            {
                "item_id": getattr(m, "id", ""),
                "ts_us": int(getattr(m.timestamp, "timestamp", lambda: 0)() * 1_000_000)
                if getattr(m, "timestamp", None) else 0,
                "ts": m.timestamp.strftime("%Y-%m-%d %H:%M:%S") if getattr(m, "timestamp", None) else "",
                "uid": str(m.user_id),
                "sender": "me" if getattr(m, "is_sent_by_viewer", False) else names.get(str(m.user_id), str(m.user_id)),
                "me": bool(getattr(m, "is_sent_by_viewer", False)),
                "type": getattr(m, "item_type", "text"),
                "text": m.text or "",
            }
        )
    items.sort(key=lambda r: r["ts_us"])  # mixed order is a real instagrapi behavior
    if sender:
        s = sender.lstrip("@").lower()
        items = [m for m in items if s in (str(m["sender"]).lower())]
    if regex:
        items = [m for m in items if re.search(regex, m["text"] or "", re.I)]
    return {
        "thread_id": tid,
        "title": getattr(t, "thread_title", None) or resolved.get("title"),
        "matched_on": resolved.get("matched_on"),
        "count": len(items),
        "users": names,
        "messages": _render(items),
    }


@server.tool(
    description=(
        "Send a text message. Pass thread_id for a GROUP thread, or user for a "
        "1:1 DM. NEVER call this without the user's explicit approval of the "
        "exact text. Returns the sent item id; verify by re-reading the thread."
    )
)
def thread_send(text: str, thread_id: str = "", user: str = "", account: str = "") -> Dict[str, Any]:
    body = (text or "").strip()
    if not body:
        raise ValueError("text is empty")
    if len(body) > 950:
        raise ValueError(
            "Message is %d chars; Instagram truncates near 1000. Split into numbered parts." % len(body)
        )
    client = _client(require_login=True, account=account)
    if thread_id:
        sent = client.direct_send(body, thread_ids=[int(thread_id)])
        target = {"thread_id": str(thread_id)}
    elif user:
        uid = client.user_id_from_username(str(user).lstrip("@"))
        sent = client.direct_send(body, user_ids=[uid])
        target = {"user": str(user).lstrip("@")}
    else:
        raise ValueError("pass thread_id (group) or user (1:1)")
    return {
        "sent": True,
        "target": target,
        "item_id": str(getattr(sent, "id", "")),
        "chars": len(body),
        "hint": "Verify with thread_read and match item_id, not just text.",
    }


@server.tool(
    description=(
        "Enumerate (and optionally fetch) photos/videos in a DM or group thread. "
        "Reports `N sent / M retrievable / rest already opened` -- a consumed "
        "view-once (raven_media) is NOT an absent one. Handles both the "
        "visual_media.media path shared by raven_media and media items."
    )
)
def thread_media(thread: str, sender: str = "", pages: int = 1, fetch: bool = False, account: str = "") -> Dict[str, Any]:
    try:
        return _thread_media(thread, sender, pages, fetch, account)
    except Exception as exc:  # noqa: BLE001
        raise _tool_error(exc) from exc


def _thread_media(thread: str, sender: str, pages: int, fetch: bool,
                  account: str = "") -> Dict[str, Any]:
    client = _client(require_login=True, account=account)
    resolved = _resolve_thread(client, thread)
    tid = resolved["thread_id"]
    me_id = str(getattr(client, "user_id", "") or "")

    users: Dict[str, str] = {}
    items: Dict[str, Dict[str, Any]] = {}
    params = {"visual_message_return_type": "unseen", "direction": "older", "seq_id": "0", "limit": "50"}
    cursor = prev_cursor = None
    for _ in range(max(1, int(pages))):
        if cursor:
            params["cursor"] = cursor
        raw = client.private_request("direct_v2/threads/%s/" % tid, params=params)
        th = raw.get("thread") or {}
        for u in th.get("users") or []:
            pk = str(u.get("pk") or "")
            if pk:
                users[pk] = u.get("username") or u.get("full_name") or pk
        for it in th.get("items") or []:
            itype = it.get("item_type") or ""
            if itype not in ("media", "raven_media", "animated_media", "xma_media_share", "xma_clip", "generic_xma"):
                continue
            iid = str(it.get("item_id") or "")
            if iid:
                items[iid] = it
        cursor = th.get("oldest_cursor")
        if not cursor or cursor == prev_cursor:
            break
        prev_cursor = cursor

    want = sender.lstrip("@").lower() if sender else ""
    rows = []
    for it in sorted(items.values(), key=lambda x: int(x.get("timestamp") or 0)):
        uid = str(it.get("user_id") or "")
        who = "me" if uid == me_id else users.get(uid, uid)
        if want and want not in str(who).lower():
            continue
        cand = None
        # ONE path for both raven_media and media: top-level visual_media.media
        vmedia = (it.get("visual_media") or {}).get("media") or {}
        cands = ((vmedia.get("image_versions2") or {}).get("candidates") or []) if isinstance(vmedia, dict) else []
        vids = (vmedia.get("video_versions") or []) if isinstance(vmedia, dict) else []
        if cands:
            cand = max(cands, key=lambda c: (c.get("width") or 0) * (c.get("height") or 0))
        elif vids:
            cand = max(vids, key=lambda c: c.get("width") or 0)
        if not cand:
            blob = it.get("generic_xma") or it.get("xma_media_share") or {}
            blob = blob if isinstance(blob, dict) else (blob[0] if blob else {})
            if isinstance(blob, dict):
                cands = (blob.get("image_versions2") or {}).get("candidates") or []
                if not cands and blob.get("preview_url_info"):
                    cands = [blob["preview_url_info"]]
                if cands:
                    cand = max(cands, key=lambda c: c.get("width") or 0)
        url = cand.get("url") if cand else None
        rows.append(
            {
                "item_id": str(it.get("item_id") or ""),
                "ts": _fmt_ts(it.get("timestamp")),
                "sender": who,
                "type": it.get("item_type"),
                "retrievable": bool(url),
                "url": str(url) if url else None,
            }
        )

    sent = len(rows)
    got = [r for r in rows if r["retrievable"]]
    saved: List[str] = []
    if fetch and got:
        folder = DL_DIR / _slug((resolved.get("title") or tid))
        folder.mkdir(parents=True, exist_ok=True)
        for r in got:
            stamp = re.sub(r"[- :]", "", r["ts"]) or "ts"
            ext = ".mp4" if (r["url"] or "").find(".mp4") > 0 else ".jpg"
            dest = folder / ("%s_%s_%s%s" % (stamp, r["type"], r["item_id"][-8:], ext))
            if dest.exists():
                saved.append(str(dest))
                continue
            try:
                req = urllib.request.Request(r["url"], headers={"User-Agent": "Mozilla/5.0"})
                with urllib.request.urlopen(req, timeout=45) as resp:
                    dest.write_bytes(resp.read())
                saved.append(str(dest))
            except Exception as exc:  # noqa: BLE001
                r["error"] = "%s: %s" % (type(exc).__name__, exc)
    return {
        "thread_id": tid,
        "title": resolved.get("title"),
        "sent": sent,
        "retrievable": len(got),
        "already_opened": sent - len(got),
        "items": rows,
        "saved": saved,
        "folder": str(DL_DIR / _slug((resolved.get("title") or tid))) if fetch else None,
    }


@server.tool(description="List a user's followers (usernames + pks). Slow for large accounts.")
def followers(username: str, amount: int = 0, account: str = "") -> Dict[str, Any]:
    client = _client(account=account)
    uname = str(username).lstrip("@")
    uid = client.user_id_from_username(uname)
    users = client.user_followers(uid, amount=int(amount)).values()
    rows = [{"username": u.username, "pk": str(u.pk), "full_name": u.full_name} for u in users]
    return {"username": uname, "count": len(rows), "users": rows}


@server.tool(description="List the accounts a user follows (usernames + pks).")
def following(username: str, amount: int = 0, account: str = "") -> Dict[str, Any]:
    client = _client(account=account)
    uname = str(username).lstrip("@")
    uid = client.user_id_from_username(uname)
    users = client.user_following(uid, amount=int(amount)).values()
    rows = [{"username": u.username, "pk": str(u.pk), "full_name": u.full_name} for u in users]
    return {"username": uname, "count": len(rows), "users": rows}


@server.tool(
    description=(
        "Accounts following someone who do NOT follow them back. Compares by pk, "
        "never username (usernames change). Read-only -- unfollowing is a "
        "separate, user-confirmed CLI action."
    )
)
def not_following_back(username: str, account: str = "") -> Dict[str, Any]:
    client = _client(account=account)
    uname = str(username).lstrip("@")
    uid = client.user_id_from_username(uname)
    followers_map = client.user_followers(uid, amount=0)
    following_map = client.user_following(uid, amount=0)
    back = set(followers_map.keys())
    one_way = [u for pk, u in following_map.items() if pk not in back]
    return {
        "username": uname,
        "followers": len(followers_map),
        "following": len(following_map),
        "not_following_back": len(one_way),
        "accounts": [{"username": u.username, "pk": str(u.pk)} for u in one_way],
    }


@server.tool(
    description=(
        "Search the Instagram catalog by hashtag (hashtag='#foo') or by username "
        "prefix (query='foo')."
    )
)
def search(query: str = "", hashtag: str = "", amount: int = 12, account: str = "") -> Dict[str, Any]:
    client = _client(account=account)
    if hashtag:
        tag = str(hashtag).lstrip("#")
        rows = client.hashtag_medias_top(tag, amount=int(amount))
        return {
            "hashtag": tag,
            "count": len(rows),
            "medias": [
                dict(helpers.media_to_dict(m), url="https://www.instagram.com/p/%s/" % m.code)
                for m in rows
            ],
        }
    if query:
        found = client.search_users(str(query), count=int(amount))
        return {"query": query, "count": len(found), "users": [helpers.user_short_to_dict(u) for u in found]}
    raise ValueError("pass query or hashtag")


def main() -> None:
    # instagrapi logs every request at INFO; keep stdio clean for MCP framing.
    import logging

    for name in ("instagrapi", "private_request", "public_request"):
        logging.getLogger(name).setLevel(logging.CRITICAL)
    # Import for its side effect: registering the write/publish/discovery tools
    # on the same `server` object. Must happen before the server starts.
    from . import writes  # noqa: F401

    server.run("stdio")


if __name__ == "__main__":
    main()
