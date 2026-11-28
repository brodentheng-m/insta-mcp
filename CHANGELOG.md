# Changelog

## 0.2.0

The read-only server becomes a full Instagram toolkit. 13 → 31 tools.

### Added — publishing and writes

- `publish` — photo, carousel, reel, video, story; caption, location, optional
  `schedule_in_minutes`.
- `media_delete` — delete your own post (`confirm=True` required).
- `interact` — like/unlike, save/unsave, comment, like/unlike a comment.
- `follow` — follow/unfollow/remove_follower/block/unblock, **one** account per call.
- `follow_requests` — list, approve, decline pending requests.
- `thread_send_media` — send a photo or video into a thread.
- `thread_action` — react to a message, mark seen, mute/unmute, share a post into
  a thread.
- `account` — overview, activity, `set_privacy`, `edit_profile`.

**Every write tool defaults to `dry_run=True`**: it validates arguments and
resolves the target, then returns the plan. Nothing happens until a caller passes
`dry_run=False`.

### Added — reads

`home_feed`, `explore`, `liked_posts`, `saved_posts`, `stories`, `highlights`,
`hashtag`, `location_posts`, `user_followers`, `user_following`.

### Added — account and safety infrastructure

- **Multi-account**: `insta-mcp-login --account NAME`, `--list`,
  `insta-mcp-logout --account NAME|--all`, per-call `account=` on every tool, and
  `INSTA_MCP_ACCOUNT`. Sessions live in `session-<alias>.json`; the default alias
  keeps using `session.json`, so 0.1.0 installs need no migration.
- **Username/password login with 2FA**: `insta-mcp-login --password`. Challenges
  that need in-app approval still require the cookie route; the command says so
  instead of failing obscurely.
- **Write pacing and budget** (`limits.py`): writes are spaced 6–18 s with jitter,
  capped per server session (`INSTA_MCP_WRITE_BUDGET`, default 120), and Instagram
  rate-limit responses trigger capped exponential backoff plus a stop hint rather
  than a retry loop.

### Added — distribution

- `Dockerfile` (stdio, non-root, read-only session mount).
- `smithery.yaml` for Smithery-style discovery.
- `SECURITY.md` stating what the process can and cannot touch.

### Changed

- `_thread_read` / `_thread_media` accept an `account` argument so thread reads
  follow the same alias routing as every other tool.

### Not included, on purpose

Bulk follow/unfollow, anonymous (logged-out) scraping, and proxy pools. Each is a
direct path to an action block or an undefined ToS posture, and none of them is
needed for the tool's actual job.

## 0.1.0

Initial release: 13 read tools over stdio (threads and group chats, DMs, profiles,
posts, followers, media, search), session-cookie login, `AGENTS.md`.
