#!/bin/bash
# llama-server loads the MCP servers itself (--mcp-servers-config). It keeps an MCP server
# running after its first tool call, so the store and vault folders must not be replaced
# under it: every task gets fresh folders and a fresh llama-server.
#
# Usage: native.sh LLAMA_SERVER MODEL.gguf WORKDIR locus|ompa|both LABEL OUT.jsonl
# Needs: uvx, curl, a Python with the mcp package (PYTHON, default python3).
set -u
LS=$1; MODEL=$2; W=$3; SERVERS=$4; LABEL=$5; OUT=$6
HERE="$(cd "$(dirname "$0")" && pwd)"; PY=${PYTHON:-python3}
mkdir -p "$W"
[ -d "$W/_fixture-locus-store" ] || uvx locus-rag --store "$W/_fixture-locus-store" index "$HERE/notes" >/dev/null 2>&1
LOCUS='"locus": {"command": "uvx", "args": ["locus-rag", "mcp", "--store", ".locus"], "cwd": "'$W'/locus"}'
OMPA='"ompa": {"command": "uvx", "args": ["--from", "ompa", "ompa-mcp"], "env": {"OMPA_VAULT_PATH": "'$W'/ompa"}, "cwd": "'$W'/ompa"}'
case $SERVERS in
  locus) CFG="{\"mcpServers\": {$LOCUS}}"; TASKS="L1-status L2-index L3-retrieve L4-retrieve L5-explain L6-inspect L7-related L8-forget";;
  ompa)  CFG="{\"mcpServers\": {$OMPA}}";  TASKS="O1-session O2-status O3-write O4-search O5-retrieve O6-kg-add O7-kg-query O8-forget";;
  both)  CFG="{\"mcpServers\": {$LOCUS, $OMPA}}"; TASKS="L1-status L2-index L3-retrieve L4-retrieve L5-explain L6-inspect L7-related L8-forget O1-session O2-status O3-write O4-search O5-retrieve O6-kg-add O7-kg-query O8-forget";;
esac
echo "$CFG" > "$W/mcp.json"
for t in $TASKS; do
  [ -n "${SRV_PID:-}" ] && kill "$SRV_PID" 2>/dev/null && wait "$SRV_PID" 2>/dev/null
  rm -rf "$W/locus" "$W/ompa"; mkdir -p "$W/locus" "$W/ompa"
  cp -r "$W/_fixture-locus-store" "$W/locus/.locus"
  "$LS" -m "$MODEL" --jinja -c 8192 -t 4 --parallel 1 --host 127.0.0.1 --port 8090 --no-webui --mcp-servers-config "$W/mcp.json" >"$W/server.log" 2>&1 &
  SRV_PID=$!
  for i in $(seq 1 180); do curl -s -m 2 http://127.0.0.1:8090/health | grep -q ok && break; sleep 1; done
  "$PY" "$HERE/run.py" --model-label "$LABEL" --servers "$SERVERS" --seeds 1 --only "$t" --out "$OUT" --native --pinned --keep-dirs --workdir "$W"
done
kill "$SRV_PID" 2>/dev/null
