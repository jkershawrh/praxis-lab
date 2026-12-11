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

PRAXIS=http://praxis-single.agma-spike.svc:8080/v1/chat/completions
SHIM=http://classify-shim.agma-spike.svc.cluster.local:8081/classify

label_of() {
  body=$(printf '{"model":"probe","messages":[{"role":"user","content":"%s"}]}' "$1")
  # The shim emits `{"label": "SIMPLE", ..., "ranked": [...]}`. The pattern is
  # anchored at the start of the line and `.*` is greedy, so an unanchored
  # pattern would instead match the LAST ranked entry.
  curl -s --max-time 15 -X POST "$SHIM" -H 'Content-Type: application/json' -d "$body" \
    | /usr/bin/sed -n 's/^{"label": *"\([^"]*\)".*/\1/p'
}

run() {
  tag="$1"; prompt="$2"
  body=$(printf '{"model":"client-sent-name","messages":[{"role":"user","content":"%s"}],"max_tokens":24}' "$prompt")

  label=$(label_of "$prompt")

  out=$(curl -s --max-time 90 -w '\n__META__%{http_code} %{time_total}' -X POST "$PRAXIS" \
        -H 'Content-Type: application/json' -d "$body")
  meta=$(printf '%s' "$out" | /usr/bin/tail -1 | /usr/bin/sed 's/^__META__//')
  json=$(printf '%s' "$out" | /usr/bin/sed '$d')
  model=$(printf '%s' "$json" | /usr/bin/sed -n 's/.*"model":"\([^"]*\)".*/\1/p')
  content=$(printf '%s' "$json" | /usr/bin/sed -n 's/.*"content":"\([^"]*\)".*/\1/p' | /usr/bin/cut -c1-42)

  printf '%-10s label=%-10s http/%-22s model=%-22s %s\n' \
    "$tag" "${label:-UNAVAILABLE}" "$meta" "${model:-NONE}" "${content:-<no content>}"
}

echo "prompt                                       label      http/time              model                  answer"

# The gateway can return 500 on the first request after ~80 s idle (a stale
# internal connection, see SCALE-TESTS.md). Burn one call so the five readings
# below are about routing, not connection reuse.
curl -s --max-time 60 -o /dev/null -X POST "$PRAXIS" -H 'Content-Type: application/json' \
  -d '{"model":"warmup","messages":[{"role":"user","content":"warm-up"}],"max_tokens":8}' || true

run SIMPLE    "What is the capital of Portugal?"
run MEDIUM    "Write a Python function that reads a CSV file and returns the total of one column."
run COMPLEX   "Design a microservices architecture for an online store with inventory, orders and payments."
run REASONING "Prove by induction that the sum of 1 to n equals n(n+1)/2."
run VAGUE     "Summarise the tradeoffs of batching requests at the gateway."
