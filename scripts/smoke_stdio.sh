#!/usr/bin/env bash
# Protocol smoke test: start the installed `insta-mcp` console script and speak
# MCP over stdio. Fails loudly on zero output (a silently-crashed server).
set -uo pipefail

BIN="${1:-$(command -v insta-mcp || echo .venv/bin/insta-mcp)}"
OUT="$(mktemp)"
ERR="$(mktemp)"
trap 'rm -f "$OUT" "$ERR"' EXIT

echo "probing: $BIN"

# Keep stdin open (stdio servers exit on EOF) with a sleep, then send frames.
{
  sleep 1
  printf '%s\n' \
    '{"jsonrpc":"2.0","id":1,"method":"initialize","params":{"protocolVersion":"2025-06-18","capabilities":{},"clientInfo":{"name":"probe","version":"0"}}}'
  printf '%s\n' '{"jsonrpc":"2.0","method":"notifications/initialized"}'
  sleep 1
  printf '%s\n' '{"jsonrpc":"2.0","id":2,"method":"tools/list"}'
  sleep 10
} | timeout 60 "$BIN" >"$OUT" 2>"$ERR"
rc=$?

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
head -c 300 "$OUT"; echo
echo "--- stderr ---"
head -c 400 "$ERR"

if [ ! -s "$OUT" ]; then
  echo "FAIL: no stdout - server crashed before initialize"
  exit 1
fi
if [ "$tools" -lt 13 ]; then
  echo "FAIL: expected >= 13 tools, got $tools"
  exit 1
fi
echo "PASS"
