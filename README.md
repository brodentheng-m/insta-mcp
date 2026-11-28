# insta-mcp

[![PyPI](https://img.shields.io/pypi/v/insta-mcp.svg)](https://pypi.org/project/insta-mcp/)
[![Python](https://img.shields.io/pypi/pyversions/insta-mcp.svg)](https://pypi.org/project/insta-mcp/)
[![License: MIT](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE)
[![smoke](https://github.com/brodentheng-m/insta-mcp/actions/workflows/ci.yml/badge.svg)](https://github.com/brodentheng-m/insta-mcp/actions/workflows/ci.yml)

An **MCP server for Instagram** — 31 tools covering group chats, DMs, publishing,
profiles, posts, followers, stories, hashtags and account management, built on
[`instagrapi`](https://github.com/subzeroid/instagrapi).

It is a server, not a script: it runs as a child of your MCP client and the model
calls tools on it. There is no CLI to learn.

> Automating Instagram may violate
> [Instagram's Terms of Service](https://help.instagram.com/581066165581870).
> Rate limits, challenges and account suspension are real. Use your own account,
> at your own risk.

---

## For humans: install in three commands

Requires **Python 3.11+** and an Instagram account you own.

```bash
pipx install insta-mcp      # or: uv tool install insta-mcp   (or: pip install --user insta-mcp)
insta-mcp-login             # paste your browser sessionid cookie at the hidden prompt
```

Then add the server to your MCP client and restart it.

### 1. Install

From PyPI (once published — this is the one to prefer):

```bash
pipx install insta-mcp
```

Straight from this GitHub repo, with no clone and no PyPI (works right now):

```bash
uvx --from git+https://github.com/brodentheng-m/insta-mcp.git insta-mcp
uv tool install --from git+https://github.com/brodentheng-m/insta-mcp.git insta-mcp
pipx install --force git+https://github.com/brodentheng-m/insta-mcp.git
```

Or clone and run from source:

```bash
git clone https://github.com/brodentheng-m/insta-mcp.git
cd insta-mcp
python -m venv .venv && source .venv/bin/activate
pip install .
```

All routes put three commands on your `PATH`: `insta-mcp` (the server),
`insta-mcp-login` and `insta-mcp-logout`. If you install from git, point your
MCP client at the git spec instead of the bare command (see step 3).

### 2. Log in once

```bash
insta-mcp-login
```

It asks for your Instagram **`sessionid`** cookie, input hidden:

1. Log into <https://www.instagram.com> in a browser.
2. DevTools → **Application** → **Cookies** → `instagram.com` → copy
   **`sessionid`**.
3. Paste it at the prompt.

The cookie is checked against Instagram *before* anything is written, so a bad
paste never destroys a session that already works. It is saved to
`~/.config/insta-cli/session.json` with mode `0600` and reused from then on.

```bash
insta-mcp-login --whoami                  # confirm which account is saved
insta-mcp-login --file ~/ig_sid           # read the cookie from a file instead
insta-mcp-login --password                # username + password + 2FA instead
insta-mcp-login --list                    # aliases with a saved session
insta-mcp-logout                          # delete the saved session
```

**Don't want to open DevTools?** `insta-mcp-login --password` logs in with your
username and password and prompts for a 2FA code when Instagram asks. Instagram
may still raise a challenge that needs approving inside the app; the cookie
method skips challenges entirely, so it stays the reliable route.

**Multiple accounts.** Add `--account NAME` to keep separate sessions:

```bash
insta-mcp-login --account alt             # -> session-alt.json
insta-mcp-logout --account alt
insta-mcp-logout --all
```

The server uses `default` unless you set `INSTA_MCP_ACCOUNT=alt`, and every tool
also takes an `account` argument to target one call at another account.

A `sessionid` is a full-account credential that expires after weeks or months.
When it does, the tools answer "Session is expired or invalid" — run
`insta-mcp-login` again.

### 3. Add it to your MCP client

**Hermes Agent** — `~/.hermes/config.yaml`:

```yaml
mcp_servers:
  insta:
    command: insta-mcp
    connect_timeout: 30.0
    enabled: true
```

**Claude Code**:

```bash
claude mcp add insta -- insta-mcp
```

**Claude Desktop / Cursor** — `mcpServers` block in
`claude_desktop_config.json` (macOS: `~/Library/Application Support/Claude/`,
Windows: `%APPDATA%\Claude\`) or `~/.cursor/mcp.json`:

```json
{
  "mcpServers": {
    "insta": { "command": "insta-mcp" }
  }
}
```

Fully quit and reopen the app (quit from the tray, not just close the window),
then ask the model to call `whoami`. If your client can't find the command, use
the absolute path from `command -v insta-mcp`.

**Installed from git instead of PyPI?** Skip the install step entirely and let
your client do it — `uvx` fetches the repo on each start:

```json
{
  "mcpServers": {
    "insta": {
      "command": "uvx",
      "args": ["--from", "git+https://github.com/brodentheng-m/insta-mcp.git", "insta-mcp"]
    }
  }
}
```

`insta-mcp-login` still has to run once on its own
(`uvx --from git+https://github.com/brodentheng-m/insta-mcp.git insta-mcp-login`),
and it writes to the same session file the server reads.

**Using an agent to set this up?** Point it at [`AGENTS.md`](AGENTS.md) — same
steps written for an agent, plus the safety rules it must follow.

### Docker / Podman

The image is stdio-only (no port). Log in on the host first, then mount the
session read-only:

```bash
podman build -t insta-mcp .          # or: docker build -t insta-mcp .
podman run --rm -i --userns=keep-id \
  -e INSTA_CLI_CONFIG=/cfg \
  -v ~/.config/insta-cli:/cfg:ro insta-mcp
```

**Rootless podman: `--userns=keep-id` is required.** Your session file is `0600`
and owned by your uid, and rootless podman maps that to *container root*, so
without it the server (running as uid 10001) cannot read the session and every
tool reports "no saved session". `--userns=keep-id` maps the container user onto
your host uid, so the `0600` file is readable without loosening it. Mount at
`/cfg` and point `INSTA_CLI_CONFIG` there — mounting under `/root` fails because
`/root` is `0700`.

Rootful Docker instead? Pass your uid: `docker run --rm -i --user "$(id -u):$(id -g)" -e INSTA_CLI_CONFIG=/cfg -v ~/.config/insta-cli:/cfg:ro insta-mcp`.

```json
{
  "mcpServers": {
    "insta": {
      "command": "podman",
      "args": ["run", "--rm", "-i", "--userns=keep-id",
               "-e", "INSTA_CLI_CONFIG=/cfg",
               "-v", "/home/you/.config/insta-cli:/cfg:ro",
               "insta-mcp"]
    }
  }
}
```

Verified on the built image: `initialize` + `tools/list` return 31 tools, the
process runs non-root, and a `whoami` call through the container returned the
live account from the read-only session mount.

### Discoverable listings

`smithery.yaml` is included so the server can be installed from
[Smithery](https://smithery.ai) once listed. `SECURITY.md` states exactly what
the process can and cannot touch.

---

## Tools

**Reads** (safe; these never mark messages as seen)

| Tool | What it does |
| --- | --- |
| `whoami` | Confirm the saved session and show the logged-in account |
| `account` | `action=overview\|activity` — your profile stats, counts, recent activity |
| `profile` | Bio, counts, privacy, verification for any username |
| `user_posts` | Recent posts/reels with counts |
| `media_info` | Full detail for one post/reel/album (url, shortcode, or pk) |
| `media_download` | Download one item, or a user's recent media |
| `threads` / `thread_read` / `thread_media` | DM + group-chat listing, reading, media |
| `home_feed` / `explore` | Your timeline, and the Explore page |
| `liked_posts` / `saved_posts` | What you've liked / bookmarked |
| `followers` / `following` | Follow graphs for a username |
| `user_followers` / `user_following` | Paginated follow graph for any user |
| `not_following_back` | One-way follows (compares by pk) |
| `stories` / `highlights` | Active stories and highlight trays |
| `hashtag` / `location_posts` | Top/recent posts by tag or place |
| `search` | Hashtags or usernames |

**Writes** (every one is `dry_run=True` by default — see [Safety](#safety))

| Tool | What it does |
| --- | --- |
| `publish` | Photo / carousel / reel / video / story, with caption, location, optional `schedule_in_minutes` |
| `media_delete` | Delete one of your posts (needs `confirm=True`) |
| `interact` | like / unlike / save / unsave / comment / like a comment — one target per call |
| `follow` | follow / unfollow / remove_follower / block / unblock — **one** account per call |
| `follow_requests` | List, approve or decline pending follow requests |
| `thread_send` | Send a text DM (approval required) |
| `thread_send_media` | Send a photo/video into a thread |
| `thread_action` | React to a message, mark seen, mute/unmute, or share a post into a thread |
| `account` | `action=set_privacy\|edit_profile` |

Behavior worth knowing:

- **Reads never mark messages as seen** (`visual_message_return_type="unseen"`).
- **`thread_read(all=true)` walks a whole thread** and writes a resumable cache
  file, returning its path — grep it rather than re-walking. ~2 s per page, so a
  17.9k-message thread is ~29 min; bound it with `max_pages` and resume.
- **Threads resolve by id, username, or title** in one listing call, which avoids
  the 429 storms per-user lookups cause. Group chats have no participant path,
  so titles are matched against one thread-list read.
- **Senders are resolved to usernames**, never bare pks.

---

## Configuration

| Env var | Default | Purpose |
| --- | --- | --- |
| `INSTA_CLI_CONFIG` | `~/.config/insta-cli` | Where the session file lives |
| `INSTA_MCP_STORE` | `~/insta-mcp/store` | Cached thread/profile JSON |
| `INSTA_MCP_DL` | `~/insta-mcp/dl` | Default download root |
| `INSTA_MCP_CACHE` | system temp dir | Resumable thread-walk caches |
| `INSTA_MCP_ACCOUNT` | `default` | Which saved account alias the tools use |
| `INSTA_MCP_WRITE_BUDGET` | `120` | Max write actions per server session (0 = unlimited) |
| `INSTA_MCP_WRITE_BUDGET_WINDOW` | `3600` | Rolling window in seconds for that budget |
| `INSTA_MCP_MIN_WRITE_GAP` | `6` | Minimum seconds between write actions |
| `INSTA_MCP_MAX_WRITE_GAP` | `18` | Jitter ceiling for the gap |

---

## Troubleshooting

**`No saved Instagram session at ...`** — run `insta-mcp-login`. If it still
fails, your MCP client may run as a different user than the one who logged in.

**`Session is expired or invalid`** — Instagram invalidated the cookie. Run
`insta-mcp-login` with a fresh `sessionid`.

**429 / "Please wait a few minutes"** — rate limited. Back off 10–30 minutes;
retrying in a loop escalates to an action block.

**Client says the server failed with no detail** — start it by hand and read
stderr:

```bash
printf '%s\n' \
  '{"jsonrpc":"2.0","id":1,"method":"initialize","params":{"protocolVersion":"2025-06-18","capabilities":{},"clientInfo":{"name":"probe","version":"0"}}}' \
  '{"jsonrpc":"2.0","method":"notifications/initialized"}' | insta-mcp
```

**`ImportError: instagrapi`** — the client is running a different interpreter
than the one `insta-mcp` installed into. Reinstall with
`pipx install --force insta-mcp` and use an absolute path in your client config.

---

## Safety

Three things are true of every write tool, and they are the reason this server
does not behave like the bulk-automation ones:

1. **`dry_run=True` is the default.** Call `publish`, `interact`, `follow`, etc.
   and you get back exactly what it *would* do — validated file paths, resolved
   target, planned caption. Nothing is sent until a caller passes
   `dry_run=False`. An agent that hasn't been told to post cannot post.
2. **One target, one action.** `follow` takes a single username; `interact` takes
   a single post. There is no list-shaped surface to loop over, because bulk
   follow/like is the fastest route to an action block on your account.
3. **Paced and budgeted.** Writes are spaced 6–18 s apart with jitter, and a
   single server session may perform at most 120 of them
   (`INSTA_MCP_WRITE_BUDGET`). A rate-limit response from Instagram doubles the
   gap up to 10 minutes and tells the caller to stop rather than retry.

Reads never mark anything as seen, `media_delete` also requires `confirm=True`,
and a `sessionid` still lives in a `0600` file you can delete with
`insta-mcp-logout`.

- Sending is your decision. `thread_send` should never run without approval of
  the exact text.
- The server exposes only what `instagrapi` already does; it adds no scraping
  beyond its normal endpoints. It deliberately has **no** follow/unfollow/comment
  tools.
- No credentials are in this repo. The session lives in
  `~/.config/insta-cli/session.json` (mode `0600`) and is git-ignored, as is all
  runtime output (`store/`, `dl/`, `scans/`, `queue/`).

---

## Development

```bash
git clone https://github.com/brodentheng-m/insta-mcp.git
cd insta-mcp
python -m venv .venv && source .venv/bin/activate
pip install -e '.[dev]'

pytest                        # import/tool-surface tests, no network
./scripts/smoke_stdio.sh      # speaks real MCP over stdio, expects 13 tools
ruff check .
```

Layout:

```
src/insta_mcp/
  insta_mcp.py   # the server: 13 tools, thread/GC resolution, caches
  helpers.py     # instagrapi <-> dict translation, downloads
  accounts.py    # per-alias session files (multi-account)
  limits.py      # write pacing + per-session write budget
  writes.py      # publish/interact/follow/account tools (all dry-run by default)
  session.py     # insta-mcp-login / insta-mcp-logout (human session setup)
  server.py      # `insta-mcp` console script entry point
```

## License

MIT — see [LICENSE](LICENSE).
