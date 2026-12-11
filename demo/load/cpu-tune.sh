#!/bin/sh
# Apply or revert the CPU-model thread-binding tuning.
#
#   ./cpu-tune.sh apply     bind NUMA nodes 0-1 (48 threads), raise the CPU limit to 48
#   ./cpu-tune.sh revert    restore the stock object: auto binding, 32-core limit
#
# Why: in `auto` mode vLLM ignores the pod's quota and pins itself to NUMA
# node 0 only -- one thread per physical core there, 23 cores out of 32. See
# ../SCALE-TESTS.md for the measurements. This is a patch to the live LLMIS,
# not to the manifest in migration/ (that one stays as the reference shape).
#
# Expect ~5 minutes of downtime: the model reloads. The rollout cannot surge,
# because a second pod needs an 8-core request and this node has ~1.9 cores
# uncommitted, so the script deletes the old pod once the new one is Pending.

set -eu

MODE=${1:?usage: cpu-tune.sh apply|revert}
NS=ai-models
NAME=qwen25-3b-maas
OC=${OC:-oc}

case "$MODE" in
  apply)  BIND=0-47; LIMIT=48 ;;
  revert) BIND="";   LIMIT=32 ;;
  *) echo "usage: cpu-tune.sh apply|revert" >&2; exit 2 ;;
esac

PATCH=$(mktemp)
trap 'rm -f "$PATCH"' EXIT

# Idempotency: a patch that changes nothing starts no rollout, and the wait
# loops below would then spin for 20 minutes. Compare first.
cur_bind=$("$OC" get llmisvc "$NAME" -n "$NS" -o jsonpath='{.spec.template.containers[0].env[?(@.name=="VLLM_CPU_OMP_THREADS_BIND")].value}' 2>/dev/null || true)
cur_limit=$("$OC" get llmisvc "$NAME" -n "$NS" -o jsonpath='{.spec.template.containers[0].resources.limits.cpu}' 2>/dev/null || true)
if [ "$cur_bind" = "$BIND" ] && [ "$cur_limit" = "$LIMIT" ]; then
  echo "already $MODE: bind='${cur_bind:-<unset>}' cpu limit=$cur_limit"
  exit 0
fi

"$OC" get llmisvc "$NAME" -n "$NS" -o json | BIND="$BIND" LIMIT="$LIMIT" python3 -c '
import json, os, sys

d = json.load(sys.stdin)
cs = d["spec"]["template"]["containers"]
c = cs[0]

bind = os.environ["BIND"]
env = [e for e in c.get("env", []) if e["name"] != "VLLM_CPU_OMP_THREADS_BIND"]
if bind:
    env.append({"name": "VLLM_CPU_OMP_THREADS_BIND", "value": bind})
if env:
    c["env"] = env
else:
    c.pop("env", None)

c.setdefault("resources", {}).setdefault("limits", {})["cpu"] = os.environ["LIMIT"]

json.dump({"spec": {"template": {"containers": cs}}}, sys.stdout)
' > "$PATCH"

BIND="$BIND" LIMIT="$LIMIT" "$OC" patch llmisvc "$NAME" -n "$NS" --type=merge -p "$(cat "$PATCH")"
echo "patched: VLLM_CPU_OMP_THREADS_BIND='${BIND:-<unset>}' cpu limit=${LIMIT}"

# Wait for the new ReplicaSet's pod, then clear the old one so the new pod can
# schedule. Without this the rollout sits in Pending forever.
old=$("$OC" get pods -n "$NS" -o jsonpath='{range .items[*]}{.metadata.name}{"\n"}{end}' \
      | grep -E "^${NAME}-kserve-[a-z0-9]+-[a-z0-9]+$" | head -1 || true)
echo "current pod: ${old:-none}"

i=0
while [ "$i" -lt 30 ]; do
  i=$((i + 1))
  pending=$("$OC" get pods -n "$NS" --no-headers 2>/dev/null \
            | grep -E "^${NAME}-kserve-[a-z0-9]+-[a-z0-9]+ +0/1 +Pending" | awk '{print $1}' | grep -v "^${old}$" | head -1 || true)
  if [ -n "$pending" ] && [ -n "$old" ]; then
    echo "new pod $pending is Pending; deleting $old to free its 8-core request"
    "$OC" delete pod "$old" -n "$NS" --wait=false
    break
  fi
  ready=$("$OC" get pods -n "$NS" --no-headers 2>/dev/null | grep -E "${NAME}-kserve-.* 1/1 +Running" | awk '{print $1}' | grep -v "^${old}$" | head -1 || true)
  [ -n "$ready" ] && { echo "already rolled: $ready"; break; }
  sleep 10
done

echo "waiting for readiness (model reload)..."
i=0
while [ "$i" -lt 60 ]; do
  i=$((i + 1))
  if "$OC" get pods -n "$NS" --no-headers 2>/dev/null | grep -E "${NAME}-kserve-.* 1/1 +Running" >/dev/null; then
    echo "ready"
    exit 0
  fi
  sleep 15
done

echo "timed out waiting for readiness; check: $OC get pods -n $NS" >&2
exit 1
