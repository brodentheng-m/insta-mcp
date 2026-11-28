# Security

`insta-mcp` runs on your machine, with your Instagram session, as a child of
your MCP client. This file states exactly what it can touch and what it does
with it.

## What the process can access

- **Your Instagram session file** at `~/.config/insta-cli/session.json`
  (and `session-<alias>.json` per account), mode `0600`. It contains an
  instagrapi settings blob: `sessionid`, `ds_user_id`, cookies, and a device
  fingerprint.
- **Files you pass to write tools** — `publish`, `thread_send_media`. Those are
  read and uploaded to Instagram. No other path on disk is touched.
- **Download/state directories** — `~/insta-mcp/dl`, `~/insta-mcp/store`, and the
  OS temp dir for resumable thread caches.
- **The network**, only to talk to Instagram's own endpoints through
  `instagrapi`.

Nothing is sent anywhere else. There is no analytics, no telemetry, no phone
home, and no third-party service. The server makes no request that
`instagrapi` would not make.

## What it does NOT do

- No system-wide credentials, keychain access, or browser cookie database reads.
- No reading of files you did not name in a tool call.
- No shelling out.
- No bulk follow/unfollow surface. Bulk actions are the main account-safety risk
  and the fastest route to an Instagram action block; the server exposes
  single-target tools only.
- No logging of message contents or credentials to disk beyond the caches above.

## The write-safety model

Every state-changing tool defaults to `dry_run=True`. It validates and resolves
the target, returns the plan, and performs nothing until the caller passes
`dry_run=False`. Writes are spaced 6–18 s apart and capped per server session
(`INSTA_MCP_WRITE_BUDGET`, default 120). Instagram rate-limit responses trigger
exponential backoff rather than retries.

This means a prompt-injected or confused agent cannot publish, comment, or
follow without an explicit `dry_run=False` in a tool call — and cannot do it at
volume even then.

## Your session is a full-account credential

A `sessionid` cookie is equivalent to being logged in. Anyone who reads that
file can act as you. Therefore:

- The file is `0600` and created outside the repository.
- `insta-mcp-logout` deletes it. `--all` deletes every saved account.
- Logging out of the browser session that produced it revokes it server-side.
- Prefer a dedicated account, not your personal one, if you can.

Do not paste a `sessionid` into a chat with an AI agent, a GitHub issue, or a
log. `insta-mcp-login` reads it from a hidden prompt or a file for exactly this
reason.

## Reporting a vulnerability

Open a private security advisory on
<https://github.com/brodentheng-m/insta-mcp/security/advisories/new> rather than
a public issue. Please include a minimal reproduction and the version
(`insta-mcp-login --whoami` prints nothing about versions; use
`pip show insta-mcp`).

## Scope note

This project is not affiliated with Instagram or Meta. Automating Instagram may
violate Instagram's Terms of Service; account restrictions are a real
consequence and are outside the scope of a security report.
