#!/usr/bin/env bash
# Protocol smoke test: start the installed `insta-mcp` console script and speak
# MCP over stdio. Fails loudly on zero output (a silently-crashed server).
#
# Portable on purpose: macOS ships no `timeout(1)`, and `head -c` is unavailable
# there, so the watchdog and output truncation are done inline in bash.
set -uo pipefail

EXPECTED_MIN="${2:-31}"
BIN="${1:-$(command -v insta-mcp || echo .venv/bin/insta-mcp)}"
OUT="$(mktemp)"
ERR="$(mktemp)"
trap 'rm -f "$OUT" "$ERR"' EXIT

echo "probing: $BIN"

# Watchdog: kill the server if it outlives its budget (no GNU timeout needed).
"$BIN" >"$OUT" 2>"$ERR" &
SRV=$!
(
  sleep 60
  kill -TERM "$SRV" 2>/dev/null
) &
WATCH=$!

# Keep stdin open (stdio servers exit on EOF) with sleeps, then send frames.
{
  sleep 1
  printf '%s\n' \
    '{"jsonrpc":"2.0","id":1,"method":"initialize","params":{"protocolVersion":"2025-06-18","capabilities":{},"clientInfo":{"name":"probe","version":"0"}}}'
  printf '%s\n' '{"jsonrpc":"2.0","method":"notifications/initialized"}'
  sleep 2
  printf '%s\n' '{"jsonrpc":"2.0","id":2,"method":"tools/list"}'
  sleep 8
} | "$BIN" >"$OUT" 2>"$ERR"
rc=$?
kill "$WATCH" 2>/dev/null
wait "$SRV" 2>/dev/null

tools=$(python3 - "$OUT" <<'PY'
import json, sys
n = 0
for line in open(sys.argv[1]):
    line = line.strip()
    if not line:
        continue
    try:
        msg = json.loads(line)
    except ValueError:
        continue
    if msg.get("id") == 2 and "result" in msg:
        n += len(msg["result"].get("tools", []))
print(n)
PY
)
echo "--- tools listed: $tools (exit $rc) ---"
echo "--- first bytes ---"
python3 -c "import sys;sys.stdout.write(open(sys.argv[1],encoding='utf-8',errors='replace').read()[:300])" "$OUT"; echo
echo "--- stderr ---"
python3 -c "import sys;sys.stdout.write(open(sys.argv[1],encoding='utf-8',errors='replace').read()[:400])" "$ERR"

if [ ! -s "$OUT" ]; then
  echo "FAIL: no stdout - server crashed before initialize"
  exit 1
fi
if [ "$tools" -lt "$EXPECTED_MIN" ]; then
  echo "FAIL: expected >= $EXPECTED_MIN tools, got $tools"
  exit 1
fi
echo "PASS"
