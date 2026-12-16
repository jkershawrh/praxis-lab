#!/bin/bash
# Fixed-duration load probe. Client-side wall clock only.
#
#   fixed-load.sh BASE_URL MODEL CONCURRENCY DURATION MAX_TOKENS OUTDIR
#
# Runs DURATION seconds of closed-loop load at CONCURRENCY workers and appends
# one line per completed request to $OUTDIR/results.tsv:
#
#   worker <tab> http_code <tab> time_total <tab> size_download
#
# Appends are single small writes (well under PIPE_BUF), so they do not
# interleave between workers. Runs INSIDE the cluster; see fixed-run.sh for the
# driver that copies this in and aggregates the result.
#
# Why fixed duration: probe.sh fires one wave of REQUESTS and divides by the
# wave's time, which is a burst rate. This measures what the stack holds for a
# sustained interval, which is 1.5-2x lower on this hardware.
set -u
BASE=${1:?}; MODEL=${2:?}; CONC=${3:?}; DUR=${4:?}; MT=${5:?}; OUT=${6:?}
mkdir -p "$OUT"
F="$OUT/results.tsv"
: > "$F"
END=$(( $(date +%s) + DUR ))

worker() {
  w=$1; i=0
  while [ "$(date +%s)" -lt "$END" ]; do
    i=$((i + 1))
    # Unique prompt per request: llm-d-sc runs LLM_D_SC_CACHE=exact, so a
    # repeated prompt measures the cache instead of the model.
    body=$(printf '{"model":"%s","messages":[{"role":"user","content":"probe %s %s %s: what is the capital of Portugal?"}],"max_tokens":%s}' \
      "$MODEL" "$w" "$i" "$RANDOM" "$MT")
    curl -sk -m 180 -o /dev/null \
      -w "$w\t%{http_code}\t%{time_total}\t%{size_download}\n" \
      -X POST "$BASE/v1/chat/completions" \
      -H 'Content-Type: application/json' -d "$body" >> "$F"
  done
}

for w in $(seq 1 "$CONC"); do worker "$w" & done
wait
wc -l < "$F"
