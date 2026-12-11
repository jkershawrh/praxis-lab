#!/bin/sh
# Load probe for the Praxis -> llm-d-sc -> MaaS -> vLLM chain.
#
#   probe.sh TARGET CONCURRENCY [REQUESTS] [MAX_TOKENS]
#
#   TARGET   praxis  full chain (no key needed; Praxis injects it)
#            direct  MaaS gateway, bypassing Praxis (needs MAAS_API_KEY)
#            shim    classifier only, no model (no key needed)
#   PROMPT   cpu | accel (default accel) -- picks the branch
#
# Emits CSV to stdout: target,conc,http_code,time_total,model,attempts
#
# Built from what actually broke during the 2026-12-11 runs, so it bakes in:
#   * a unique prompt per request        (llm-d-sc caches exact matches)
#   * a warm-up call                     (first request after idle can 500)
#   * one retry on 500                   (stale gateway connection, not load)
#   * the response model per request     (a 200 does not prove the branch)
#
# Run it inside the cluster; see load/README.md.

set -u

TARGET=${1:?usage: probe.sh praxis|direct|shim CONC [REQUESTS] [MAX_TOKENS]}
CONC=${2:?usage: probe.sh praxis|direct|shim CONC [REQUESTS] [MAX_TOKENS]}
REQ=${3:-$CONC}
MAXTOK=${4:-32}
PROMPT=${PROMPT:-accel}

PRAXIS_URL=${PRAXIS_URL:-http://praxis-single.agma-spike.svc:8080/v1/chat/completions}
SHIM_URL=${SHIM_URL:-http://classify-shim.agma-spike.svc.cluster.local:8081/classify}
GATEWAY_URL=${GATEWAY_URL:-https://maas-default-gateway-data-science-gateway-class.openshift-ingress.svc:443/v1/chat/completions}
MODEL_ID=${MODEL_ID:-granite-31-8b-maas}

case "$PROMPT" in
  cpu)   BASE="What is the capital of Portugal?" ;;
  accel) BASE="Design a microservices architecture for an online store with inventory, orders and payments." ;;
  *)     echo "PROMPT must be cpu or accel" >&2; exit 2 ;;
esac

if [ "$TARGET" = direct ] && [ -z "${MAAS_API_KEY:-}" ]; then
  echo "TARGET=direct needs MAAS_API_KEY in the environment" >&2
  exit 2
fi

call() {
  _i=$1
  _text="$BASE [probe $_i $$ $(date +%s%N)]"
  case "$TARGET" in
    shim)
      curl -s --max-time 300 -w '\n__META__%{http_code} %{time_total}' -X POST "$SHIM_URL" \
        -H 'Content-Type: application/json' \
        -d "{\"model\":\"probe\",\"messages\":[{\"role\":\"user\",\"content\":\"$_text\"}]}" ;;
    praxis)
      curl -s --max-time 300 -w '\n__META__%{http_code} %{time_total}' -X POST "$PRAXIS_URL" \
        -H 'Content-Type: application/json' \
        -d "{\"model\":\"spike-client\",\"messages\":[{\"role\":\"user\",\"content\":\"$_text\"}],\"max_tokens\":$MAXTOK}" ;;
    direct)
      curl -sk --max-time 300 -w '\n__META__%{http_code} %{time_total}' -X POST "$GATEWAY_URL" \
        -H 'Content-Type: application/json' \
        -H "Authorization: Bearer $MAAS_API_KEY" \
        -d "{\"model\":\"publishers/ai-models/models/$MODEL_ID\",\"messages\":[{\"role\":\"user\",\"content\":\"$_text\"}],\"max_tokens\":$MAXTOK}" ;;
    *)
      echo "unknown TARGET $TARGET" >&2; exit 2 ;;
  esac
}

# one request, one retry on 500
one() {
  _i=$1
  _attempt=1
  _out=$(call "$_i")
  _meta=${_out##*__META__}
  _code=${_meta%% *}
  if [ "$_code" = "500" ]; then
    _attempt=2
    _out=$(call "$_i")
    _meta=${_out##*__META__}
    _code=${_meta%% *}
  fi
  _t=${_meta##* }
  _model=$(printf '%s' "$_out" | grep -o '"model": *"[^"]*"' | head -1 | sed 's/.*"model": *"//;s/"$//')
  echo "$TARGET,$CONC,$_code,$_t,${_model:-none},$_attempt"
}

# warm-up: measured first-call 500s after idle; discard the result
if [ "$TARGET" != shim ]; then
  call 0 >/dev/null 2>&1 || true
  sleep 1
fi

echo "target,conc,code,time_total,model,attempts"
_done=0
while [ "$_done" -lt "$REQ" ]; do
  _batch=$CONC
  _left=$((REQ - _done))
  [ "$_batch" -gt "$_left" ] && _batch=$_left
  _i=0
  while [ "$_i" -lt "$_batch" ]; do
    _i=$((_i + 1))
    one "$((_done + _i))" &
  done
  wait
  _done=$((_done + _batch))
done
