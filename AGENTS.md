# AGENTS.md — install insta-mcp and start using it

You are an agent. This file is for you. It is written so you can go from nothing
to a working Instagram MCP server without guessing, and so you know exactly what
you may and may not do once it is running.

Read the whole file before running commands. Steps 0–2 are safe and reversible.
Step 3 needs the human.

---

## 0. What you are installing

`insta-mcp` is a **stdio MCP server** exposing 13 Instagram tools (threads, group
chats, DMs, profiles, posts, followers, media, search) on top of `instagrapi`.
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

| Tool | Call it when |
| --- | --- |
| `whoami` | first call, or to debug the session |
| `threads` | the human names a chat rather than an id — start here |
| `thread_read` | read one DM / GC (`thread` = id, @username, or title) |
| `thread_send` | send a DM — **see the rules below** |
| `thread_media` | photos/videos in a chat |
| `profile` / `user_posts` | a public profile and its recent posts |
| `media_info` / `media_download` | one post, or a user's recent media |
| `followers` / `following` / `not_following_back` | follow graph |
| `search` | by hashtag or username |

Rules that matter:

1. **Never send a message without explicit approval of the exact text.** Draft
   it, show it, wait for a yes. `thread_send` is not an autonomous action.
2. **Reads do not mark messages seen.** Keep it that way; do not look for a
   "mark as read" path.
3. **`thread_read(all=true)` is expensive.** It walks the entire thread (~2 s per
   page) and writes a resumable cache file, returning its path. For a long
   history, pass `max_pages` and resume, or grep the cache file — do not re-walk
   the thread for every follow-up question.
4. **Back off on 429.** Wait 10–30 minutes. Retrying in a loop escalates to an
   action block on the human's account.
5. **Do not bulk-follow/unfollow/comment.** This server exposes no such tools on
   purpose. If the human wants them, say the server doesn't do it rather than
   scripting instagrapi around it.
6. **Downloads write to disk** under `~/insta-mcp/dl` unless `outdir` is passed.

## 6. Configuration (env vars)

| Var | Default | Purpose |
| --- | --- | --- |
| `INSTA_CLI_CONFIG` | `~/.config/insta-cli` | session file directory |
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
