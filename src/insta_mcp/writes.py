"""Write tools: publish, interact, follow, manage.

Everything in this module changes state on Instagram. Three rules apply to
every function here, without exception:

1. **`dry_run=True` by default.** The tool validates arguments and resolves
   targets, then returns what it *would* do. A caller must pass `dry_run=False`
   to actually act. An agent that has not been told to post cannot post.
2. **Pace + budget.** `limits.write_action()` runs first, so writes are spaced
   and capped per server session. A rate-limit response triggers backoff.
3. **No bulk loops.** Each tool performs exactly one action on one target. There
   is deliberately no "follow all 200 of these" surface.

Rate-limit hints from Instagram are surfaced as text on the response so the
caller stops instead of retrying into an action block.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Dict, List, Optional

from mcp.server.mcpserver.exceptions import ToolError

from . import limits
from .helpers import media_to_dict, resolve_media_id
from .insta_mcp import _client, _render, _tool_error, server


def _guard(label: str) -> Dict[str, Any]:
    """Pace + budget one write. Raises ToolError when the budget is spent."""
    try:
        return limits.write_action(label)
    except limits.RateLimited as exc:
        raise ToolError(str(exc)) from exc


def _act(fn, label: str):
    """Run one write, converting rate limits into a stop signal, not a crash."""
    telemetry = _guard(label)
    try:
        result = fn()
    except Exception as exc:  # noqa: BLE001
        hint = limits.rate_limit_hint(exc)
        if hint:
            raise ToolError("%s\n%s" % (hint, exc)) from exc
        raise _tool_error(exc) from exc
    limits.throttle.relax()
    return result, telemetry


def _target_user(client, username: str) -> str:
    uname = str(username or "").lstrip("@").strip()
    if not uname:
        raise ToolError("pass a username")
    return client.user_id_from_username(uname)


def _require(path: str) -> Path:
    p = Path(path).expanduser()
    if not p.is_file():
        raise ToolError("file not found: %s" % p)
    return p


# ---------------------------------------------------------------------------
# publishing
# ---------------------------------------------------------------------------


@server.tool(
    description=(
        "Publish a post. photo: one image path -> single photo post; several "
        "paths -> carousel. reel/video: one .mp4 path. DRY-RUN BY DEFAULT: pass "
        "dry_run=False only after the user has approved the exact file, caption "
        "and target. Never publish on your own initiative."
    )
)
def publish(
    kind: str,
    paths: List[str],
    caption: str = "",
    dry_run: bool = True,
    location: str = "",
    schedule_in_minutes: int = 0,
    account: str = "",
) -> Dict[str, Any]:
    kind = str(kind or "").strip().lower()
    if kind not in ("photo", "album", "reel", "video", "story"):
        raise ToolError("kind must be one of: photo, album, reel, video, story")
    files = [_require(p) for p in (paths or [])]
    if not files:
        raise ToolError("pass at least one path in paths")
    if kind in ("reel", "video") and len(files) != 1:
        raise ToolError("%s takes exactly one .mp4 path" % kind)
    if kind == "photo" and len(files) > 1:
        raise ToolError("use kind='album' for multiple images")

    plan = {
        "kind": kind,
        "files": [str(f) for f in files],
        "caption": caption,
        "location": location or None,
        "schedule_in_minutes": int(schedule_in_minutes or 0),
        "dry_run": bool(dry_run),
        "note": "Instagram captions are limited to 2,200 chars and 30 hashtags.",
    }
    if len(caption) > 2200:
        raise ToolError("caption is %d chars; Instagram's limit is 2200" % len(caption))

    if dry_run:
        plan["result"] = "validated only - nothing was published"
        return plan

    client = _client(require_login=True, account=account)
    sched = None
    if schedule_in_minutes:
        sched = __import__("datetime").datetime.now().astimezone() + __import__(
            "datetime"
        ).timedelta(minutes=int(schedule_in_minutes))

    if kind == "photo":
        media, tel = _act(lambda: client.photo_upload(files[0], caption, schedule_at=sched), "publish_photo")
    elif kind == "album":
        media, tel = _act(lambda: client.album_upload(files, caption, schedule_at=sched), "publish_album")
    elif kind == "reel":
        media, tel = _act(lambda: client.clip_upload(files[0], caption), "publish_reel")
    elif kind == "video":
        media, tel = _act(lambda: client.video_upload(files[0], caption, schedule_at=sched), "publish_video")
    else:  # story
        media, tel = _act(lambda: client.photo_upload_to_story(files[0], caption), "publish_story")

    out = dict(plan)
    out.update(tel)
    out["published"] = media_to_dict(media)
    out["url"] = "https://www.instagram.com/p/%s/" % getattr(media, "code", "")
    return out


@server.tool(
    description=(
        "Delete one of your own posts/reels. Requires confirm=true and "
        "dry_run=False. This is irreversible; resolve the target first with "
        "media_info so the user can confirm which post it is."
    )
)
def media_delete(url_or_code: str, confirm: bool = False, dry_run: bool = True,
                 account: str = "") -> Dict[str, Any]:
    if not confirm:
        raise ToolError("refusing to delete without confirm=true")
    client = _client(require_login=True, account=account)
    pk = resolve_media_id(client, str(url_or_code).strip())
    info = client.media_info(pk)
    plan = {
        "target": media_to_dict(info),
        "url": "https://www.instagram.com/p/%s/" % getattr(info, "code", ""),
        "dry_run": bool(dry_run),
    }
    if dry_run:
        plan["result"] = "validated only - nothing was deleted"
        return plan
    ok, tel = _act(lambda: client.media_delete(pk), "media_delete")
    plan.update(tel)
    plan["deleted"] = bool(ok)
    return plan


# ---------------------------------------------------------------------------
# interaction
# ---------------------------------------------------------------------------


@server.tool(
    description=(
        "Like, save (bookmark) or comment on a post; like a comment. action = "
        "like|unlike|save|unsave|comment|comment_like|comment_unlike. One target "
        "per call. DRY-RUN BY DEFAULT (dry_run=False to act). Never like, save "
        "or comment on the user's behalf without them asking for that exact action."
    )
)
def interact(
    action: str,
    url_or_code: str = "",
    comment_id: str = "",
    text: str = "",
    dry_run: bool = True,
    account: str = "",
) -> Dict[str, Any]:
    action = str(action or "").strip().lower()
    allowed = {"like", "unlike", "save", "unsave", "comment", "comment_like", "comment_unlike"}
    if action not in allowed:
        raise ToolError("action must be one of: %s" % ", ".join(sorted(allowed)))
    if action in ("like", "unlike", "save", "unsave", "comment") and not url_or_code:
        raise ToolError("pass url_or_code for %s" % action)
    if action.startswith("comment_") and not comment_id:
        raise ToolError("pass comment_id for %s" % action)
    if action == "comment" and not str(text or "").strip():
        raise ToolError("pass text for a comment")

    client = _client(require_login=True, account=account)
    plan: Dict[str, Any] = {"action": action, "dry_run": bool(dry_run)}
    pk = ""
    if url_or_code:
        pk = resolve_media_id(client, str(url_or_code).strip())
        info = client.media_info(pk)
        plan["target"] = {
            "code": getattr(info, "code", ""),
            "url": "https://www.instagram.com/p/%s/" % getattr(info, "code", ""),
            "caption": (getattr(info, "caption_text", "") or "")[:120],
            "author": getattr(getattr(info, "user", None), "username", ""),
        }
    if text:
        plan["text"] = str(text)[:600]

    if dry_run:
        plan["result"] = "validated only - nothing was changed"
        return plan

    if action == "like":
        fn = lambda: client.media_like(pk)  # noqa: E731
    elif action == "unlike":
        fn = lambda: client.media_unlike(pk)  # noqa: E731
    elif action == "save":
        fn = lambda: client.media_save(pk)  # noqa: E731
    elif action == "unsave":
        fn = lambda: client.media_unsave(pk)  # noqa: E731
    elif action == "comment":
        fn = lambda: client.media_comment(pk, str(text))  # noqa: E731
    elif action == "comment_like":
        fn = lambda: client.comment_like(int(comment_id))  # noqa: E731
    else:
        fn = lambda: client.comment_unlike(int(comment_id))  # noqa: E731

    result, tel = _act(fn, "interact_%s" % action)
    plan.update(tel)
    if action == "comment":
        plan["comment"] = {
            "pk": getattr(result, "pk", None),
            "text": getattr(result, "text", ""),
            "created_at": str(getattr(result, "created_at_utc", "")),
        }
    else:
        plan["ok"] = bool(result)
    return plan


# ---------------------------------------------------------------------------
# social graph writes
# ---------------------------------------------------------------------------


@server.tool(
    description=(
        "Follow or unfollow ONE account. DRY-RUN BY DEFAULT (dry_run=False to "
        "act). Do not loop this over a list - bulk follow/unfollow is the fastest "
        "route to an action block, which is why this tool takes a single username."
    )
)
def follow(username: str, action: str = "follow", dry_run: bool = True,
           account: str = "") -> Dict[str, Any]:
    action = str(action or "follow").strip().lower()
    if action not in ("follow", "unfollow", "remove_follower", "block", "unblock"):
        raise ToolError("action must be follow, unfollow, remove_follower, block or unblock")
    client = _client(require_login=True, account=account)
    uid = _target_user(client, username)
    info = client.user_info(uid)
    plan = {
        "action": action,
        "target": {
            "username": info.username,
            "pk": str(info.pk),
            "full_name": info.full_name,
            "is_private": info.is_private,
        },
        "dry_run": bool(dry_run),
    }
    if dry_run:
        plan["result"] = "validated only - nothing was changed"
        return plan

    fn = {
        "follow": lambda: client.user_follow(uid),
        "unfollow": lambda: client.user_unfollow(uid),
        "remove_follower": lambda: client.user_remove_follower(uid),
        "block": lambda: client.user_block(uid),
        "unblock": lambda: client.user_unblock(uid),
    }[action]
    result, tel = _act(fn, "follow_%s" % action)
    plan.update(tel)
    plan["ok"] = bool(result)
    return plan


@server.tool(
    description=(
        "Accept or decline pending follow requests (private accounts). "
        "DRY-RUN BY DEFAULT; pass dry_run=False to act. Lists requesters first "
        "so the user can see whose request would be approved."
    )
)
def follow_requests(action: str = "list", usernames: Optional[List[str]] = None,
                    dry_run: bool = True, account: str = "") -> Dict[str, Any]:
    client = _client(require_login=True, account=account)
    action = str(action or "list").strip().lower()
    if action == "list":
        reqs = client.user_follow_requests(amount=50)
        return {
            "count": len(reqs),
            "requests": [
                {"username": u.username, "pk": str(u.pk), "full_name": u.full_name}
                for u in reqs
            ],
        }
    if action not in ("approve", "decline"):
        raise ToolError("action must be list, approve or decline")
    names = [str(n).lstrip("@") for n in (usernames or [])]
    if not names:
        raise ToolError("pass usernames for approve/decline")
    plan: Dict[str, Any] = {"action": action, "usernames": names, "dry_run": bool(dry_run)}
    if dry_run:
        plan["result"] = "validated only - nothing was changed"
        return plan
    done = []
    for n in names:
        uid = client.user_id_from_username(n)
        _, tel = _act(
            (lambda u=uid: client.user_follow_request_approve(u))
            if action == "approve"
            else (lambda u=uid: client.user_follow_request_decline(u)),
            "follow_requests_%s" % action,
        )
        done.append(dict(username=n, **tel))
    plan["processed"] = done
    return plan


# ---------------------------------------------------------------------------
# DMs: reactions, seen, mute, share
# ---------------------------------------------------------------------------


@server.tool(
    description=(
        "Manage one DM thread: react to a message, mark a thread seen, mute/"
        "unmute, or share a post into it. action = react|seen|mute|unmute|share_post. "
        "DRY-RUN BY DEFAULT. Combine with the read tools (threads/thread_read) to "
        "resolve the thread and message ids first."
    )
)
def thread_action(
    action: str,
    thread: str = "",
    message_id: str = "",
    emoji: str = "\u2764",
    url_or_code: str = "",
    dry_run: bool = True,
    account: str = "",
) -> Dict[str, Any]:
    from .insta_mcp import _resolve_thread

    action = str(action or "").strip().lower()
    allowed = {"react", "seen", "mute", "unmute", "share_post"}
    if action not in allowed:
        raise ToolError("action must be one of: %s" % ", ".join(sorted(allowed)))
    if not thread:
        raise ToolError("pass thread (id, @username, or title)")
    if action == "react" and not message_id:
        raise ToolError("pass message_id to react")
    if action == "share_post" and not url_or_code:
        raise ToolError("pass url_or_code to share a post")

    client = _client(require_login=True, account=account)
    resolved = _resolve_thread(client, thread)
    tid = resolved["thread_id"]
    plan: Dict[str, Any] = {
        "action": action,
        "thread_id": tid,
        "title": resolved.get("title", ""),
        "dry_run": bool(dry_run),
    }
    if action == "react":
        plan["message_id"] = message_id
        plan["emoji"] = emoji
    if action == "share_post":
        pk = resolve_media_id(client, str(url_or_code).strip())
        info = client.media_info(pk)
        plan["shared"] = {
            "code": getattr(info, "code", ""),
            "url": "https://www.instagram.com/p/%s/" % getattr(info, "code", ""),
        }
        plan["_pk"] = pk
    if dry_run:
        plan.pop("_pk", None)
        plan["result"] = "validated only - nothing was changed"
        return plan

    if action == "react":
        fn = lambda: client.direct_send_reaction(int(tid), int(message_id), emoji)  # noqa: E731
    elif action == "seen":
        fn = lambda: client.direct_thread_mark_seen(int(tid)) if hasattr(client, "direct_thread_mark_seen") else client.direct_send_seen(int(tid))  # noqa: E731
    elif action == "mute":
        fn = lambda: client.direct_thread_mute(int(tid))  # noqa: E731
    elif action == "unmute":
        fn = lambda: client.direct_thread_unmute(int(tid))  # noqa: E731
    else:
        pk = plan.pop("_pk", "")
        fn = lambda: client.direct_media_share(pk, thread_ids=[int(tid)])  # noqa: E731

    result, tel = _act(fn, "thread_%s" % action)
    plan.update(tel)
    plan["ok"] = bool(result)
    return plan


@server.tool(
    description=(
        "Send a photo or video into an existing DM thread. DRY-RUN BY DEFAULT: "
        "pass dry_run=False only after the user approved this exact file and "
        "thread. For text, use thread_send instead."
    )
)
def thread_send_media(
    thread: str,
    path: str,
    dry_run: bool = True,
    caption: str = "",
    account: str = "",
) -> Dict[str, Any]:
    from .insta_mcp import _resolve_thread

    client = _client(require_login=True, account=account)
    f = _require(path)
    resolved = _resolve_thread(client, thread)
    tid = resolved["thread_id"]
    plan = {
        "thread_id": tid,
        "title": resolved.get("title", ""),
        "file": str(f),
        "dry_run": bool(dry_run),
    }
    if dry_run:
        plan["result"] = "validated only - nothing was sent"
        return plan
    fn = (
        (lambda: client.direct_send_photo(f, thread_ids=[int(tid)]))
        if f.suffix.lower() in (".jpg", ".jpeg", ".png", ".webp", ".heic")
        else (lambda: client.direct_send_video(f, thread_ids=[int(tid)]))
    )
    msg, tel = _act(fn, "thread_send_media")
    plan.update(tel)
    plan["sent"] = {"id": getattr(msg, "id", None), "type": type(msg).__name__}
    return plan


# ---------------------------------------------------------------------------
# account
# ---------------------------------------------------------------------------


@server.tool(
    description=(
        "Read or change account-level settings. action = overview|activity|"
        "set_privacy|edit_profile. dry_run applies to changes and is TRUE by "
        "default. set_privacy needs private=true/false; edit_profile needs at "
        "least one of full_name/bio/external_url/email/phone to change."
    )
)
def account(
    action: str,
    private: Optional[bool] = None,
    full_name: str = "",
    bio: str = "",
    external_url: str = "",
    email: str = "",
    phone: str = "",
    dry_run: bool = True,
    amount: int = 30,
    account: str = "",
) -> Dict[str, Any]:
    action = str(action or "overview").strip().lower()
    client = _client(require_login=True, account=account)

    if action == "overview":
        info = client.account_info()
        return {
            "username": info.username,
            "pk": str(info.pk),
            "full_name": info.full_name,
            "biography": info.biography,
            "external_url": info.external_url,
            "is_private": info.is_private,
            "is_verified": info.is_verified,
            "follower_count": getattr(info, "follower_count", None),
            "following_count": getattr(info, "following_count", None),
            "media_count": getattr(info, "media_count", None),
            "sessions_on_disk": [a for a in __import__("insta_mcp.accounts", fromlist=["x"]).available_aliases()],
        }

    if action == "activity":
        raw = client.news_inbox_v1()
        # activity is a mixed bag of new_followers/likes/comments dicts
        counts = {k: len(v) if isinstance(v, list) else 0 for k, v in (raw or {}).items()}
        return {"counts": counts, "raw_keys": sorted(counts)}

    if action == "set_privacy":
        if private is None:
            raise ToolError("pass private=true or private=false")
        plan = {"action": "set_privacy", "private": bool(private), "dry_run": bool(dry_run)}
        if dry_run:
            plan["result"] = "validated only - nothing was changed"
            return plan
        ok, tel = _act(
            (lambda: client.account_set_private()) if private else (lambda: client.account_set_public()),
            "set_privacy",
        )
        plan.update(tel)
        plan["ok"] = bool(ok)
        return plan

    if action == "edit_profile":
        fields = {
            k: v
            for k, v in {
                "full_name": full_name,
                "biography": bio,
                "external_url": external_url,
                "email": email,
                "phone_number": phone,
            }.items()
            if v
        }
        if not fields:
            raise ToolError("pass at least one of full_name, bio, external_url, email, phone")
        plan = {"action": "edit_profile", "changes": fields, "dry_run": bool(dry_run)}
        if dry_run:
            plan["result"] = "validated only - nothing was changed"
            return plan
        current = client.account_info()
        merged = {
            "full_name": full_name or current.full_name,
            "biography": bio or current.biography,
            "external_url": external_url or current.external_url,
            "email": email or getattr(current, "email", "") or "",
            "phone_number": phone or getattr(current, "phone_number", "") or "",
        }
        ok, tel = _act(lambda: client.account_edit(**merged), "edit_profile")
        plan.update(tel)
        plan["ok"] = bool(ok)
        return plan

    raise ToolError("action must be overview, activity, set_privacy or edit_profile")


# ---------------------------------------------------------------------------
# discovery / reads that need an authenticated session
# ---------------------------------------------------------------------------


@server.tool(description="Your home feed (authenticated timeline). Read-only.")
def home_feed(amount: int = 12, account: str = "") -> Dict[str, Any]:
    client = _client(require_login=True, account=account)
    # get_timeline_feed() returns the raw feed dict; the media live in "feed_items".
    feed = client.get_timeline_feed()
    medias = [i.get("media_or_ad") for i in (feed or {}).get("feed_items", []) if i.get("media_or_ad")]
    return {"count": len(medias[: int(amount)]), "items": _render(medias[: int(amount)])}


@server.tool(description="The Explore/discover feed. Read-only.")
def explore(amount: int = 12, account: str = "") -> Dict[str, Any]:
    client = _client(require_login=True, account=account)
    rows = client.explore_page()
    medias = []
    for section in (rows or {}).get("items", []) if isinstance(rows, dict) else []:
        if section.get("layout_type") == "media_grid":
            medias.extend(section.get("layout_content", {}).get("medias", []) or [])
    return {"count": len(medias[: int(amount)]), "items": medias[: int(amount)]}


@server.tool(description="Posts you have liked. Read-only.")
def liked_posts(amount: int = 12, account: str = "") -> Dict[str, Any]:
    client = _client(require_login=True, account=account)
    medias = client.liked_medias(amount=int(amount))
    return {"count": len(medias), "items": _render(medias)}


@server.tool(description="Your saved/bookmarked posts. Read-only.")
def saved_posts(amount: int = 12, account: str = "") -> Dict[str, Any]:
    client = _client(require_login=True, account=account)
    medias = client.collection_medias(
        "ALL_MEDIA_AUTO_COLLECTION", amount=int(amount)
    )
    return {"count": len(medias), "items": _render(medias)}


@server.tool(description="Active stories for a user. Read-only; does not mark them seen.")
def stories(username: str, amount: int = 20, account: str = "") -> Dict[str, Any]:
    client = _client(account=account)
    uid = _target_user(client, username)
    rows = client.user_stories(uid)
    out = []
    for s in rows[: int(amount)]:
        out.append(
            {
                "pk": str(s.pk),
                "taken_at": str(getattr(s, "taken_at", "")),
                "media_type": "video" if getattr(s, "video_url", None) else "photo",
                "url": getattr(s, "thumbnail_url", "") or getattr(s, "video_url", ""),
            }
        )
    return {"username": str(username).lstrip("@"), "count": len(out), "stories": out}


@server.tool(description="Story highlights (trays) for a user. Read-only.")
def highlights(username: str, amount: int = 20, account: str = "") -> Dict[str, Any]:
    client = _client(account=account)
    uid = _target_user(client, username)
    rows = client.user_highlights(uid, amount=int(amount))
    return {
        "username": str(username).lstrip("@"),
        "count": len(rows),
        "highlights": [
            {"pk": str(h.pk), "title": getattr(h, "title", ""), "count": getattr(h, "media_count", None)}
            for h in rows
        ],
    }


@server.tool(description="Hashtag info + top/recent posts for a tag. Read-only.")
def hashtag(tag: str, amount: int = 12, mode: str = "top",
            account: str = "") -> Dict[str, Any]:
    client = _client(account=account)
    name = str(tag or "").lstrip("#").strip()
    if not name:
        raise ToolError("pass a hashtag")
    info = client.hashtag_info(name)
    fn = client.hashtag_medias_top if str(mode).lower() != "recent" else client.hashtag_medias_recent
    rows = fn(name, amount=int(amount))
    return {
        "tag": name,
        "media_count": getattr(info, "media_count", None),
        "mode": mode,
        "items": _render(rows),
    }


@server.tool(description="Posts tagged at a location, by name or location pk. Read-only.")
def location_posts(query: str, amount: int = 12, account: str = "") -> Dict[str, Any]:
    client = _client(account=account)
    q = str(query or "").strip()
    if not q:
        raise ToolError("pass a location name or pk")
    if q.isdigit():
        rows = client.location_medias_top(int(q), amount=int(amount))
        return {"location_pk": q, "items": _render(rows)}
    locs = client.location_search_name(q)
    first = locs[0]
    rows = client.location_medias_top(first.pk, amount=int(amount))
    return {
        "location": {"pk": str(first.pk), "name": getattr(first, "name", q)},
        "items": _render(rows),
    }


@server.tool(description="Paginated followers of ANY user by username. Read-only.")
def user_followers(username: str, amount: int = 50, account: str = "") -> Dict[str, Any]:
    client = _client(require_login=True, account=account)
    uid = _target_user(client, username)
    rows = client.user_followers_v1(uid, amount=int(amount))
    return {
        "username": str(username).lstrip("@"),
        "count": len(rows),
        "users": [
            {"username": u.username, "pk": str(u.pk), "full_name": u.full_name}
            for u in rows.values()
        ],
    }


@server.tool(description="Paginated following of ANY user by username. Read-only.")
def user_following(username: str, amount: int = 50, account: str = "") -> Dict[str, Any]:
    client = _client(require_login=True, account=account)
    uid = _target_user(client, username)
    rows = client.user_following_v1(uid, amount=int(amount))
    return {
        "username": str(username).lstrip("@"),
        "count": len(rows),
        "users": [
            {"username": u.username, "pk": str(u.pk), "full_name": u.full_name}
            for u in rows.values()
        ],
    }
