#!/usr/bin/env bash
# End-to-end smoke test: health -> ingest a tiny doc -> wait for indexing ->
# ask a question -> verify a grounded answer comes back.
#
# Usage:  bash deploy/cloud/smoke_test.sh            (hits http://localhost:8000)
#         BASE_URL=https://rag.example.com bash deploy/cloud/smoke_test.sh
#
# Reads IDP_API_KEY from the environment or deploy/cloud/.env.gpu if present.
set -euo pipefail

BASE_URL="${BASE_URL:-http://localhost:8000}"
ENV_FILE="$(dirname "$0")/.env.gpu"
if [[ -z "${IDP_API_KEY:-}" && -f "$ENV_FILE" ]]; then
  IDP_API_KEY="$(grep -E '^IDP_API_KEY=' "$ENV_FILE" | cut -d= -f2- || true)"
fi

AUTH=()
[[ -n "${IDP_API_KEY:-}" ]] && AUTH=(-H "Authorization: Bearer ${IDP_API_KEY}")

say() { printf '\n\033[1;36m== %s\033[0m\n' "$*"; }
die() { printf '\n\033[1;31mFAIL: %s\033[0m\n' "$*" >&2; exit 1; }

# --- 1. Health -------------------------------------------------------------
say "1/5 Health check ($BASE_URL/healthz)"
curl -fsS "${AUTH[@]}" "$BASE_URL/healthz" || die "API not healthy"
echo

# --- 2. Ingest a known document -------------------------------------------
say "2/5 Ingesting a test document"
TMP="$(mktemp --suffix=.txt)"
cat > "$TMP" <<'EOF'
ACME Corp Internal Memo.
The Q3 2025 marketing budget is 482000 dollars.
The project lead for the Helios initiative is Dana Whitfield.
EOF

RESP="$(curl -fsS "${AUTH[@]}" -F "files=@${TMP}" -F "async_process=true" \
        "$BASE_URL/pipeline/ingest_index")" || die "ingest request failed"
echo "$RESP"
DOC_ID="$(printf '%s' "$RESP" | python3 -c 'import sys,json
d=json.load(sys.stdin)
res=d.get("results") or []
print((res[0].get("doc_id") if res else d.get("doc_ids",[""])[0]) or "")')"
[[ -n "$DOC_ID" ]] || die "no doc_id returned from ingest"
echo "doc_id=$DOC_ID"

# --- 3. Wait for the pipeline to finish embedding -------------------------
say "3/5 Waiting for indexing to complete (normalize->extract->chunk->embed)"
for i in $(seq 1 120); do
  ST="$(curl -fsS "${AUTH[@]}" "$BASE_URL/ui/status/$DOC_ID" || true)"
  EMB="$(printf '%s' "$ST" | python3 -c 'import sys,json
try: print(json.load(sys.stdin).get("embedded"))
except Exception: print("")' 2>/dev/null || true)"
  if [[ "$EMB" == "True" || "$EMB" == "true" ]]; then echo "indexed."; break; fi
  printf '.'; sleep 2
  [[ "$i" == "120" ]] && die "timed out waiting for indexing"
done

# --- 4. Ask a question grounded in the document ---------------------------
say "4/5 Asking a question"
ANS="$(curl -fsS "${AUTH[@]}" -H 'Content-Type: application/json' \
       -d '{"q":"What is the Q3 2025 marketing budget?","k":5}' \
       "$BASE_URL/answer")" || die "answer request failed"
printf '%s\n' "$ANS" | python3 -m json.tool || printf '%s\n' "$ANS"

# --- 5. Verify the answer is grounded -------------------------------------
say "5/5 Verifying the answer contains the expected figure"
printf '%s' "$ANS" | python3 -c 'import sys,json
d=json.load(sys.stdin)
ans=(d.get("answer") or "").replace(",","")
assert "482000" in ans, "expected 482000 in answer, got: %r" % d.get("answer")
print("OK — grounded answer with citations:", len(d.get("citations") or []))' \
  || die "answer did not contain the expected figure (482000)"

rm -f "$TMP"
printf '\n\033[1;32mSMOKE TEST PASSED\033[0m\n'
