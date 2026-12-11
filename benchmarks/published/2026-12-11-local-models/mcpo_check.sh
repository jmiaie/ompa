#!/bin/bash
# mcpo (the stdio bridge Open WebUI documents) in front of both servers, no model involved.
# Usage: mcpo_check.sh WORKDIR   (WORKDIR is created; needs uvx and curl; uses ports 8000 and 8001)
set -u
HERE="$(cd "$(dirname "$0")" && pwd)"; W="$1"
rm -rf "$W"; mkdir -p "$W/elsewhere" "$W/project" "$W/vault"
uvx locus-rag --store "$W/project/.locus" index "$HERE/notes" >/dev/null 2>&1
post() { echo "POST $1 $2"; curl -s -m 30 -X POST "http://127.0.0.1:$1" -H 'Content-Type: application/json' -d "$2" | cut -c1-260; echo; }
up() { for i in $(seq 1 60); do curl -s -m 2 "http://127.0.0.1:$1/openapi.json" >/dev/null && return; sleep 1; done; }
stop() { pkill -f "mcpo --port" 2>/dev/null; sleep 1; }
paths() { curl -s "http://127.0.0.1:$1/openapi.json" | python3 -I -c "import sys,json; print(sorted(json.load(sys.stdin)['paths']))"; }

echo "== mcpo version"; uvx mcpo --help 2>/dev/null | head -0; uvx --from mcpo python -c "import importlib.metadata as m; print(m.version('mcpo'))" 2>/dev/null

echo; echo "== A. started from another folder, documented server commands"
(cd "$W/elsewhere" && uvx mcpo --port 8000 -- uvx locus-rag mcp --store "$W/project/.locus" >/dev/null 2>&1 &)
(cd "$W/elsewhere" && OMPA_VAULT_PATH="$W/vault" uvx mcpo --port 8001 -- uvx --from ompa ompa-mcp >/dev/null 2>&1 &)
up 8000; up 8001
echo "locus endpoints:"; paths 8000; echo "ompa endpoints:"; paths 8001
post 8000/locus_status '{}'
post 8000/locus_retrieve '{"query":"how often are API keys rotated","limit":1}'
echo "folders now in the mcpo working directory: $(ls -A "$W/elsewhere")"
post 8001/ao_status '{}'
post 8001/ao_write '{"content":"mcpo write test"}'
post 8001/ao_search '{"query":"mcpo"}'
post 8001/ao_kg_query '{"entity":"Kenji"}'
stop

echo; echo "== B. started from the folder that holds .locus (Locus) and from inside the vault (OMPA)"
(cd "$W/project" && uvx mcpo --port 8000 -- uvx locus-rag mcp --store .locus >/dev/null 2>&1 &)
(cd "$W/vault" && OMPA_VAULT_PATH="$W/vault" uvx mcpo --port 8001 -- uvx --from ompa ompa-mcp >/dev/null 2>&1 &)
up 8000; up 8001
post 8000/locus_status '{}'
post 8000/locus_retrieve '{"query":"how often are API keys rotated","limit":1}'
post 8001/ao_write '{"content":"mcpo write test"}'
post 8001/ao_search '{"query":"mcpo"}'
post 8001/ao_status '{}'
stop
