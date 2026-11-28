"""Shared instagrapi helpers used by the MCP server.

This is deliberately NOT a CLI. It holds the small amount of translation between
instagrapi's types and plain dicts (what the tools return) plus session lookup
and media downloading. No argparse, no printing, no sys.exit: every failure is
raised so the server can surface it as a structured tool error.
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import TYPE_CHECKING, Any, Dict, List

if TYPE_CHECKING:  # pragma: no cover
    from instagrapi import Client
    from instagrapi.types import Media, User, UserShort

CONFIG_DIR = Path(
    os.environ.get(
        "INSTA_CLI_CONFIG",
        os.environ.get("XDG_CONFIG_HOME", os.path.expanduser("~/.config"))
        + "/insta-cli",
    )
)
SESSION_PATH = CONFIG_DIR / "session.json"


def session_path() -> Path:
    """Where the instagrapi settings (session) JSON lives."""
    return SESSION_PATH


def human_media_type(media_type: int) -> str:
    return {1: "photo", 2: "video", 3: "clip", 8: "album"}.get(media_type, str(media_type))


def media_to_dict(media: "Media") -> Dict[str, Any]:
    return {
        "pk": media.pk,
        "code": media.code,
        "media_type": human_media_type(media.media_type),
        "product_type": media.product_type,
        "caption": media.caption_text,
        "like_count": media.like_count,
        "comment_count": media.comment_count,
        "taken_at": media.taken_at.isoformat() if media.taken_at else None,
    }


def user_to_dict(user: "User") -> Dict[str, Any]:
    return {
        "username": user.username,
        "pk": user.pk,
        "full_name": user.full_name,
        "biography": user.biography,
        "external_url": user.external_url,
        "follower_count": user.follower_count,
        "following_count": user.following_count,
        "media_count": user.media_count,
        "is_private": user.is_private,
        "is_verified": user.is_verified,
    }


def user_short_to_dict(u: "UserShort") -> Dict[str, Any]:
    return {
        "username": u.username,
        "pk": u.pk,
        "full_name": u.full_name,
        "is_private": u.is_private,
        "is_verified": u.is_verified,
    }


def resolve_media_id(client: "Client", media_arg: str) -> str:
    """Turn a media ID, shortcode or URL into an instagrapi media pk."""
    if "://" in media_arg or media_arg.startswith("http"):
        return client.media_pk_from_url(media_arg)
    if media_arg.isdigit():
        return media_arg
    return client.media_pk_from_code(media_arg)


def download_media(client: "Client", media: "Media", folder: Path) -> List[str]:
    """Download a single media by its type; return saved file paths."""
    if media.media_type == 1:  # photo
        return [str(client.photo_download(media.pk, folder))]
    if media.media_type == 2:  # feed video or IGTV
        if media.product_type == "igtv":
            return [str(client.igtv_download(media.pk, folder))]
        return [str(client.video_download(media.pk, folder))]
    if media.media_type == 3:  # reel / clip
        return [str(client.clip_download(media.pk, folder))]
    if media.media_type == 8:  # album / carousel
        return [str(p) for p in client.album_download(media.pk, folder)]
    raise ValueError(f"Unsupported media type: {media.media_type}")
