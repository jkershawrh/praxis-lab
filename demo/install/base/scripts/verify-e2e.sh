#!/bin/sh
# Exercise the demo chain end to end, one prompt per classifier label.
#
# Run it from a pod that can reach both Services, e.g.
#
#   oc exec -i -n redhat-ai-gateway-infra deploy/maas-api -- sh -s < demo/verify-e2e.sh
#
# For each prompt it asks the shim what the label is (so the label is observed,
# not assumed), then sends the same prompt through Praxis and reports which
# model actually answered and how long the whole chain took.
#
# The client sends a nonsense model name on purpose: if a correct model comes
# back, the selector overwrote it.
#
# `ASSERT=1` turns the report into a check: exit non-zero unless every prompt
# got HTTP 200 AND the model the selector is supposed to pick. That is the mode
# the CronJob uses (`install/base/cronjob-verify-e2e.yaml`); interactive runs
# default to reporting only, because a human is reading the table.
#
#   CPU_MODEL     model the SIMPLE branch must resolve to
#   MEDIUM_MODEL  model the MEDIUM branch must resolve to, when the map pins one.
#                 Defaults to ACCEL_MODEL, so a map without a MEDIUM key behaves
#                 exactly as before.
#   COMPLEX_MODEL model the COMPLEX branch must resolve to, when the map pins
#                 one. Same default rule as MEDIUM_MODEL.
#   REASONING_MODEL
#                 model the REASONING branch must resolve to, when the map pins
#                 one. Same default rule. rhgaudi3s2 pins this to the thinking
#                 30B, which does not emit `content` at the 256-token budget
#                 used here -- see the note above `run`.
#   ACCEL_MODEL   model every other branch must resolve to
#
# VISION, CODE, LONG and XLONG are structural labels: the shim decides them
# without asking the classifier. They are asserted here like any other label,
# because the failure mode is the same -- the map and the shim disagreeing.
# Only CODE gets its own row: a VISION row needs a real image and the VL model,
# and the LONG/XLONG rows would upload ~15 KB of prompt on every scheduled run,
# so both are covered by ../quality/quality-suite.py instead.
#
# All are set in the CronJob's env and must match PRAXIS_SEMANTIC_SELECTOR_MAP
# on the deployment. If someone changes the selector map, this check fails —
# which is the intended signal, not a false alarm.

PRAXIS=http://praxis-single.agma-spike.svc:8080/v1/chat/completions
SHIM=http://classify-shim.agma-spike.svc.cluster.local:8081/classify

ASSERT=${ASSERT:-0}
CPU_MODEL=${CPU_MODEL:-qwen25-3b-maas}
ACCEL_MODEL=${ACCEL_MODEL:-granite-31-8b-maas}
MEDIUM_MODEL=${MEDIUM_MODEL:-$ACCEL_MODEL}
COMPLEX_MODEL=${COMPLEX_MODEL:-$ACCEL_MODEL}
REASONING_MODEL=${REASONING_MODEL:-$ACCEL_MODEL}
CODE_MODEL=${CODE_MODEL:-$ACCEL_MODEL}
VISION_MODEL=${VISION_MODEL:-$ACCEL_MODEL}
LONG_MODEL=${LONG_MODEL:-$ACCEL_MODEL}
XLONG_MODEL=${XLONG_MODEL:-$ACCEL_MODEL}
failures=0

label_of() {
  body=$(printf '{"model":"probe","messages":[{"role":"user","content":"%s"}]}' "$1")
  # The shim emits `{"label": "SIMPLE", ..., "ranked": [...]}`. The pattern is
  # anchored at the start of the line and `.*` is greedy, so an unanchored
  # pattern would instead match the LAST ranked entry.
  curl -s --max-time 15 -X POST "$SHIM" -H 'Content-Type: application/json' -d "$body" \
    | /usr/bin/sed -n 's/^{"label": *"\([^"]*\)".*/\1/p'
}

# run <tag> <prompt> [max_tokens]
#
# The budget is per prompt because one tier is not OpenAI-shaped. A thinking
# model spends its first tokens on reasoning and only then writes `content`, so
# at the 24-token budget the other tiers use, `content` comes back as JSON
# `null` -- correct for the model, and indistinguishable from a broken stack in
# a log line. REASONING therefore gets 256 tokens: still cheap, enough to see
# it thinking, and the *answer* is deliberately not waited for here. This is a
# routing canary; the graded answer check is scripts/routing-matrix.py, which
# gives that tier 2048 tokens and grades the content.
run() {
  tag="$1"; prompt="$2"; budget="${3:-24}"
  body=$(printf '{"model":"client-sent-name","messages":[{"role":"user","content":"%s"}],"max_tokens":%s}' "$prompt" "$budget")

  label=$(label_of "$prompt")

  out=$(curl -s --max-time 90 -w '\n__META__%{http_code} %{time_total}' -X POST "$PRAXIS" \
        -H 'Content-Type: application/json' -d "$body")
  meta=$(printf '%s' "$out" | /usr/bin/tail -1 | /usr/bin/sed 's/^__META__//')
  json=$(printf '%s' "$out" | /usr/bin/sed '$d')
  model=$(printf '%s' "$json" | /usr/bin/sed -n 's/.*"model":"\([^"]*\)".*/\1/p')
  content=$(printf '%s' "$json" | /usr/bin/sed -n 's/.*"content":"\([^"]*\)".*/\1/p' | /usr/bin/cut -c1-42)
  # A reasoning model returns content=null and puts its work in `reasoning`.
  # Report that as what it is, not as `<no content>`: the difference between
  # "the model is thinking" and "the stack returned an empty body" is the whole
  # reason this column exists.
  if [ -z "$content" ]; then
    reasoning=$(printf '%s' "$json" | /usr/bin/sed -n 's/.*"reasoning":"\([^"]*\)".*/\1/p' | /usr/bin/cut -c1-42)
    [ -n "$reasoning" ] && content="<reasoning only> $reasoning"
  fi

  printf '%-10s label=%-10s http/%-22s model=%-22s %s\n' \
    "$tag" "${label:-UNAVAILABLE}" "$meta" "${model:-NONE}" "${content:-<no content>}"

  [ "$ASSERT" = "1" ] || return 0

  # SIMPLE is the only branch pinned to the CPU pool. MEDIUM and COMPLEX differ
  # only when the selector map pins them explicitly (as rhgaudi3s2 does, both to
  # the 14B). Everything else — REASONING and the no-signal fallback — goes to
  # the model ACCEL_MODEL names.
  code=${meta%% *}
  case "$label" in
    SIMPLE)    expected=$CPU_MODEL ;;
    MEDIUM)    expected=$MEDIUM_MODEL ;;
    COMPLEX)   expected=$COMPLEX_MODEL ;;
    REASONING) expected=$REASONING_MODEL ;;
    CODE)      expected=$CODE_MODEL ;;
    VISION)    expected=$VISION_MODEL ;;
    LONG)      expected=$LONG_MODEL ;;
    XLONG)     expected=$XLONG_MODEL ;;
    *)         expected=$ACCEL_MODEL ;;
  esac

  if [ "$code" != "200" ]; then
    printf 'FAIL %-10s http %s, wanted 200\n' "$tag" "${code:-none}"
    failures=$((failures + 1))
  elif [ "$model" != "$expected" ]; then
    printf 'FAIL %-10s model %s, wanted %s (label %s)\n' "$tag" "$model" "$expected" "$label"
    failures=$((failures + 1))
  fi
}

# The gateway can return a 23-byte 500 on requests that arrive after a gap. It
# is a local reply from Kuadrant's WASM shim whose gRPC call to the auth service
# exceeded its 200 ms budget — the same shape as a deliberate Authorino outage,
# and not the model (see SCALE-TESTS.md, trap 1).
#
# One warm-up call is NOT enough. The cold window is wall-clock, about 1.5 s, so
# every request inside it fails, and a *failed* call warms nothing: on
# 2026-12-17T16:00Z a single discarded warm-up let the next two checks fail
# (208/204/211 ms, one on each model) before the fourth succeeded. A scheduled
# run is always idle, so loop until something actually answers, then measure.
# Six attempts spread over ~5 s clears the window with margin, and stays inside
# the CronJob's activeDeadlineSeconds (6*10 + 5 s, plus 5*90 s for the checks).
warm=0
code=none
while [ "$warm" -lt 6 ]; do
  warm=$((warm + 1))
  code=$(curl -s --max-time 10 -o /dev/null -w '%{http_code}' -X POST "$PRAXIS" \
    -H 'Content-Type: application/json' \
    -d '{"model":"warmup","messages":[{"role":"user","content":"warm-up"}],"max_tokens":8}')
  [ "$code" = "200" ] && break
  sleep 1
done
if [ "$code" = "200" ]; then
  printf 'warm-up: %s attempt(s), last %s\n' "$warm" "$code"
else
  # Six spaced attempts and still no 200 is not a cold start. Say so, loudly,
  # rather than letting five confusing check failures speak for the stack.
  printf 'FAIL warm-up: never reached 200 in %s attempts (last %s) -- the stack is down, not cold\n' "$warm" "$code"
  [ "$ASSERT" = "1" ] && exit 1
fi

echo "prompt                                       label      http/time              model                  answer"

run SIMPLE    "What is the capital of Portugal?"
# Not "Write a Python function that..." -- that is code now, and would be
# labelled CODE. Same instruction, without the artefact word.
run MEDIUM    "Read a CSV file and return the total of one column."
run COMPLEX   "Design a microservices architecture for an online store with inventory, orders and payments."
# 256, not 24: see the note on `run`. The prompt is short enough that the
# thinking model reaches a real answer inside its own budget, but this script
# does not require that -- only the label and the model are asserted.
run REASONING "Prove by induction that the sum of 1 to n equals n(n+1)/2." 256
run CODE      "Refactor this SELECT id FROM users WHERE active = 1 query."
run VAGUE     "Summarise the tradeoffs of batching requests at the gateway."

if [ "$ASSERT" = "1" ]; then
  if [ "$failures" -gt 0 ]; then
    echo "FAILED: $failures of 6 checks"
    exit 1
  fi
  echo "OK: 6 of 6 routed as configured"
fi
