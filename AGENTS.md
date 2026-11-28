# AGENTS.md — install insta-mcp and start using it

You are an agent. This file is for you. It is written so you can go from nothing
to a working Instagram MCP server without guessing, and so you know exactly what
you may and may not do once it is running.

Read the whole file before running commands. Steps 0–2 are safe and reversible.
Step 3 needs the human.

---

## 0. What you are installing

`insta-mcp` is a **stdio MCP server** exposing 31 Instagram tools: reads (threads,
group chats, DMs, profiles, posts, followers, stories, hashtags) and writes
(publish, comment, like, follow, account settings) on top of `instagrapi`.
It is a Python package published on PyPI. You do not need the source.

Requirements: **Python 3.11+**, a network, and a human with an Instagram account.

## 1. Check the prerequisites

```bash
python3 --version          # must be >= 3.11
command -v pipx || echo "no pipx"      # preferred installer
command -v uv   || echo "no uv"        # also fine
```

If both `pipx` and `uv` are missing, install one of them (e.g.
`python3 -m pip install --user pipx && python3 -m pipx ensurepath`) or fall back
to `pip install --user insta-mcp`.

## 2. Install

Pick **one**. PyPI first; the git route works even if the package is not yet
published (or if you need a version newer than the latest release).

```bash
pipx install insta-mcp            # preferred: isolated, adds 3 commands to PATH
uv tool install insta-mcp         # equivalent
pip install --user insta-mcp      # fallback, if pipx/uv are unavailable
```

If `pipx install insta-mcp` fails with "no matching distribution" (package not
on PyPI yet, or your index differs), install straight from the repo:

```bash
uv tool install --from git+https://github.com/brodentheng-m/insta-mcp.git insta-mcp
pipx install --force git+https://github.com/brodentheng-m/insta-mcp.git
```

Or run it without installing anything, letting `uvx` build an ephemeral env:

```bash
uvx --from git+https://github.com/brodentheng-m/insta-mcp.git insta-mcp
```

Verify the entry points resolve (no network, no session needed):

```bash
insta-mcp-login --help
insta-mcp-logout --help
```

On macOS/Linux you can also confirm the protocol works end to end:

```bash
printf '%s\n' \
  '{"jsonrpc":"2.0","id":1,"method":"initialize","params":{"protocolVersion":"2025-06-18","capabilities":{},"clientInfo":{"name":"probe","version":"0"}}}' \
  '{"jsonrpc":"2.0","method":"notifications/initialized"}'
# (keep stdin open: the server exits on EOF)
```

A healthy server replies with a JSON `initialize` result. If nothing comes back,
run the same command and read stderr — the traceback is there.

## 3. STOP — hand step 3 to the human

**Do not run this step yourself.** A sessionid cookie is a long-lived credential
equal to the account. You must not ask the human to paste it into your
conversation, and you must not type it on their behalf.

Ask the human to run, in their own terminal:

```bash
insta-mcp-login
```

and to paste the cookie at the hidden prompt. (They can also pass `--file
<path>` if they saved it to a file themselves.) When they report it succeeded,
confirm with:

```bash
insta-mcp-login --whoami
```

which prints the username and session path without sending anything. If the
session expires later, the tools return "Session is expired or invalid" — that
means you ask the human to run `insta-mcp-login` again. You never handle the
cookie.

Session file location: `~/.config/insta-cli/session.json` (mode `0600`).
Override the directory with `INSTA_CLI_CONFIG` if the human asks for it.

## 4. Register the server with your client

Transport is **stdio**. The command is `insta-mcp`. Use an absolute path if your
client does not inherit the shell `PATH` (get it with `command -v insta-mcp`).

### Hermes Agent — `~/.hermes/config.yaml`

```yaml
mcp_servers:
  insta:
    command: insta-mcp
    connect_timeout: 30.0
    enabled: true
```

Then restart the gateway (`hermes gateway restart`) and confirm the 13 tools
appear.

### Claude Code

```bash
claude mcp add insta -- insta-mcp
claude mcp list           # expect: insta — connected
```

### Claude Desktop / Cursor — `mcpServers` block

```json
{
  "mcpServers": {
    "insta": { "command": "insta-mcp" }
  }
}
```

Claude Desktop: `~/Library/Application Support/Claude/claude_desktop_config.json`
(macOS), `%APPDATA%\Claude\claude_desktop_config.json` (Windows),
`~/.config/Claude/claude_desktop_config.json` (Linux). Cursor: `~/.cursor/mcp.json`.
Fully quit and reopen the app after editing.

### Anything else

Command `insta-mcp`, args `[]`, transport `stdio`.

## 5. Use it correctly

Call `whoami` first. If it returns an account, you are wired up.

### Reads — safe, call freely

| Tool | Call it when |
| --- | --- |
| `whoami` | first call, or to debug the session |
| `threads` | the human names a chat rather than an id — start here |
| `thread_read` | read one DM / GC (`thread` = id, @username, or title) |
| `thread_media` | photos/videos in a chat |
| `profile` / `user_posts` / `media_info` / `media_download` | a public profile, its posts, one post, or its media |
| `followers` / `following` / `user_followers` / `user_following` / `not_following_back` | follow graph |
| `stories` / `highlights` | story content |
| `hashtag` / `location_posts` / `search` | discovery |
| `home_feed` / `explore` / `liked_posts` / `saved_posts` | the account's own feed state |
| `account` with `action=overview\|activity` | account stats and recent activity |

### Writes — these change the human's account

`publish`, `media_delete`, `interact`, `follow`, `follow_requests`,
`thread_send`, `thread_send_media`, `thread_action`, `account` with
`action=set_privacy\|edit_profile`.

**Every one of them defaults to `dry_run=True`.** That is not a limitation to work
around — it is the contract:

1. Call the tool **without** `dry_run=False` first. It returns the resolved
   target, the files, the caption, and what it would do. Show that to the human.
2. Only after they approve that exact action, call it again with
   `dry_run=False`.
3. Never pass `dry_run=False` on your own initiative, never on a first call, and
   never to "save a round trip".

Other rules:

- **One target per call.** `follow` takes one username, `interact` one post. If
  the human asks for 20 follows, tell them the server does not do bulk actions
  and let them decide one at a time. Do not loop the tool to fake a bulk op.
- **`media_delete` needs `confirm=True` and `dry_run=False`.** Resolve the post
  with `media_info` and read its caption back to the human before deleting.
- **Never send a message without approval of the exact text.**
- **The write budget is real.** Writes are spaced 6–18 s and capped per session
  (`INSTA_MCP_WRITE_BUDGET`, default 120). If a call returns "write budget
  exhausted" or a rate-limit hint, **stop** — do not retry, do not raise the
  budget yourself.
- **Reads do not mark messages seen.** Do not look for a way to change that.
- **`thread_read(all=true)` is expensive** (~2 s per page). Use `max_pages` and
  the returned cache file for long threads instead of re-walking.
- **Multiple accounts:** pass `account="alias"` to any tool, or set
  `INSTA_MCP_ACCOUNT`. Do not assume the default account is the one the human
  means when several are saved — ask.

## 6. Configuration (env vars)

| Var | Default | Purpose |
| --- | --- | --- |
| `INSTA_CLI_CONFIG` | `~/.config/insta-cli` | session file directory |
| `INSTA_MCP_ACCOUNT` | `default` | which saved account alias tools use |
| `INSTA_MCP_WRITE_BUDGET` | `120` | max writes per server session |
| `INSTA_MCP_STORE` | `~/insta-mcp/store` | cached thread/profile JSON |
| `INSTA_MCP_DL` | `~/insta-mcp/dl` | download root |
| `INSTA_MCP_CACHE` | system temp | resumable thread-walk caches |

## 7. Recovering from failures

| Symptom | Cause | What to do |
| --- | --- | --- |
| `No saved Instagram session at ...` | not logged in | human runs `insta-mcp-login` (step 3) |
| `Session is expired or invalid` | IG invalidated the cookie | human runs `insta-mcp-login` again |
| `429` / "Please wait a few minutes" | rate limited | back off 10–30 min, do not loop |
| client shows server "failed", no detail | usually a `PATH`/entry-point issue | run `command -v insta-mcp`, then start it by hand and read stderr |
| `ImportError: instagrapi` | wrong interpreter | reinstall with `pipx install --force insta-mcp` |

Uninstall when done: `insta-mcp-logout` (delete the session), then
`pipx uninstall insta-mcp`.

---

One caution to pass on to the human, once: automating Instagram can violate
Instagram's Terms of Service, and rate limits, challenges and account suspension
are real. Use your own account, at your own risk.
