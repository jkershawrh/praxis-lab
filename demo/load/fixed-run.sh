#!/bin/bash
# One fixed-duration run against a model, driven from a workstation.
#
#   KUBECONFIG=... fixed-run.sh LABEL CONCURRENCY DURATION MAX_TOKENS [URL] [MODEL] [PROMPT]
#
#   LABEL        name for the run; results land in $TMPDIR/fixed-load/res-LABEL.tsv.
#                An existing file is never overwritten: a second run with the same
#                LABEL lands in res-LABEL.2.tsv and so on, and the path is printed.
#   CONCURRENCY  closed-loop workers (each one request at a time)
#   DURATION     seconds of load
#   MAX_TOKENS   completion cap per request
#   URL          default: the granite workload service, TLS, in-cluster
#   MODEL        default: granite-31-8b-maas
#   PROMPT       default: the SIMPLE question. When URL is Praxis, this is what
#                picks the branch -- the classifier reads it, not the client.
#
# Env: KUBECONFIG (required), OC (default `oc`), NS (default agma-spike),
#      POD (default loadgen), TMPDIR.
#
# The client pod must have curl and bash; loadgen-pod.yaml in this directory is
# a sized, restricted-PSA-compliant one (apply, run, delete). The pod is used
# because the numbers are client wall clock: measuring from the workstation adds
# a Route, a proxy and a laptop's network to every sample.
#
# Example (the 2026-12-16 comparison, one replica vs two):
#   fixed-run.sh one-c128 128 20 32
#   fixed-run.sh two-c128 128 20 32
set -u
: "${KUBECONFIG:?set KUBECONFIG}"
OC=${OC:-oc}
NS=${NS:-agma-spike}
POD=${POD:-loadgen}
LABEL=${1:?}; CONC=${2:?}; DUR=${3:?}; MT=${4:?}
URL=${5:-https://granite-31-8b-maas-kserve-workload-svc.ai-models.svc:8000}
MODEL=${6:-granite-31-8b-maas}
PROMPT=${7:-}
T=${TMPDIR:-/tmp}/fixed-load
DIR=/tmp/load-$LABEL

mkdir -p "$T"
# Never clobber a previous result. LABEL is caller-supplied and nothing stops a
# driver from reusing one -- a soak that ran the CPU and accelerator segments in
# the same cycle under a single label did exactly that, and the second segment
# replaced the first segment's per-request samples. The aggregate still printed to
# the console, so the loss was invisible until someone wanted the distribution.
# Versioning the filename makes the mistake harmless; the meta sidecar below makes
# the file self-identifying, so a bare label cannot be mistaken for a branch.
OUT="$T/res-$LABEL.tsv"
n=1
while [ -e "$OUT" ]; do
  n=$((n + 1)); OUT="$T/res-$LABEL.$n.tsv"
done
# Copy the probe into the pod once, then run it there so both timestamps come
# from the same clock as the requests (an `oc exec` round trip is ~0.2 s, which
# is 1% of a 20 s run but noise on a short one).
$OC -n "$NS" exec -i "$POD" -- /bin/bash -c 'cat > /tmp/fixed-load.sh' \
  < "$(dirname "$0")/fixed-load.sh"

# The prompt travels as a file rather than as an argument: it is prose typed by
# a person, and interpolating it into a command string breaks the moment it
# contains the quoting character. (An apostrophe in a demo prompt did exactly
# that.) Everything else here is a number, a URL or a model name.
printf '%s' "$PROMPT" > "$T/prompt-$LABEL.txt"
$OC -n "$NS" exec -i "$POD" -- /bin/bash -c 'cat > /tmp/fixed-prompt' \
  < "$T/prompt-$LABEL.txt"

$OC -n "$NS" exec "$POD" -- /bin/bash -c \
  "rm -rf $DIR; date +%s.%N > /tmp/t0 &&
   /bin/bash /tmp/fixed-load.sh '$URL' '$MODEL' $CONC $DUR $MT $DIR \"\$(/bin/cat /tmp/fixed-prompt)\" &&
   date +%s.%N > /tmp/t1"

START=$($OC -n "$NS" exec "$POD" -- /bin/cat /tmp/t0 | tr -d '\r')
ENDT=$($OC -n "$NS" exec "$POD" -- /bin/cat /tmp/t1 | tr -d '\r')
ELAPSED=$(python3 -c "print($ENDT - $START)")
$OC -n "$NS" exec "$POD" -- /bin/cat "$DIR/results.tsv" > "$OUT"

# The sidecar answers "what was this a measurement of?" from the file alone.
# Without it a label like s1-c2 records a concurrency but not a branch, which is
# how two different segments came to look like one run.
REQ=$(wc -l < "$OUT" | tr -d ' ')
printf 'label=%s\nmodel=%s\nurl=%s\nconcurrency=%s\nduration=%s\nmax_tokens=%s\nprompt=%s\nelapsed=%s\nrequests=%s\nstarted=%s\n' \
  "$LABEL" "$MODEL" "$URL" "$CONC" "$DUR" "$MT" "${PROMPT:-<default SIMPLE question>}" \
  "$ELAPSED" "$REQ" "$START" > "${OUT%.tsv}.meta"

printf 'results: %s\n' "$OUT"

python3 - "$OUT" "$ELAPSED" "$CONC" "$LABEL" <<'PY'
import statistics, sys
path, elapsed, conc, label = sys.argv[1], float(sys.argv[2]), sys.argv[3], sys.argv[4]
rows, codes = [], {}
for line in open(path):
    p = line.rstrip("\n").split("\t")
    if len(p) != 4:
        continue
    try:
        rows.append(float(p[2]))
    except ValueError:
        rows.append(float("nan"))
    codes[p[1]] = codes.get(p[1], 0) + 1
lat = sorted(t for t in rows if t == t)
def pct(p):
    k = max(0, min(len(lat) - 1, int(round(p / 100.0 * (len(lat) - 1)))))
    return lat[k]
print("%s conc=%s elapsed=%.2fs requests=%d rps=%.2f"
      % (label, conc, elapsed, len(rows), len(rows) / elapsed if elapsed else 0))
print("  codes=" + " ".join("%s:%d" % (k, v) for k, v in sorted(codes.items())))
if lat:
    print("  latency mean=%.3fs p50=%.3fs p95=%.3fs max=%.3fs"
          % (statistics.mean(lat), pct(50), pct(95), lat[-1]))
PY
