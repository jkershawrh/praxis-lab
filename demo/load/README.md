# Load harness

One script, `probe.sh`, plus the rules that keep a load test honest. Read
`../SCALE-TESTS.md` for what the numbers mean.

## Run it

`probe.sh` must run **inside the cluster** (it talks to Services, not Routes).

```sh
export KUBECONFIG=$HOME/.kube/config-rhgaudi3s2
OC=/Users/jkershaw/bin/oc

# full chain, SIMPLE branch, 16 concurrent, 32 output tokens
$OC exec -i -n redhat-ai-gateway-infra deploy/maas-api -- \
  env PROMPT=cpu sh -s < load/probe.sh -- praxis 16 16 32
```

`oc exec -i -- sh -s` reads the script from stdin; the `--` before the arguments
is required so they reach the script, not `oc`.

Bypass Praxis (needs the key; it is never printed or written):

```sh
KEY=$($OC get secret maas-api-key -n agma-spike -o jsonpath='{.data.MAAS_API_KEY}' | base64 -d)
$OC exec -i -n redhat-ai-gateway-infra deploy/maas-api -- \
  env MAAS_API_KEY="$KEY" PROMPT=accel sh -s < load/probe.sh -- direct 64 64 32
```

Classifier only:

```sh
$OC exec -i -n redhat-ai-gateway-infra deploy/maas-api -- sh -s < load/probe.sh -- shim 64 64
```

## Tuning the CPU model

`probe.sh` only measures. The CPU model's thread binding is changed with:

```sh
$OC=/Users/jkershaw/bin/oc ./load/cpu-tune.sh apply    # 48 threads over NUMA nodes 0-1, CPU limit 48
$OC=/Users/jkershaw/bin/oc ./load/cpu-tune.sh revert   # back to stock: auto binding, limit 32
```

It is idempotent and refuses to start a rollout it does not need. Two warnings:
the model reloads (**~5 minutes** of downtime), and the rollout cannot surge —
a second pod needs an 8-core *request* and the node has ~1.9 uncommitted — so
the script deletes the old pod once the new one is `Pending`. Do not run it
mid-demo.

The same change is now declared, not just scripted:
`../install/overlays/rhgaudi3s2/qwen-bind.yaml` and `qwen-limit.yaml` carry it,
and `oc diff -k ../install/overlays/rhgaudi3s2` is how you check the cluster
still matches. `cpu-tune.sh` remains the tool for mid-experiment apply/revert;
the overlay is what a rebuild uses.

## Summarise

The output is CSV, one row per request. Wall clock of the whole batch gives
batch throughput:

```sh
probe.out | awk -F, 'NR>1 && $3!=200 {print "non-200:", $0}'
# batch rps = rows / max(time_total)
```

## Rules (each one came from a failed run)

1. **Unique prompt per request.** llm-d-sc runs `LLM_D_SC_CACHE=exact`; a
   repeated prompt measures the cache. The script appends a suffix.
2. **Warm up.** The first request after ~80 s idle can return
   `500 Internal Server Error.` at the gateway (measured 9/16 in one burst, 5/20
   at 105 s gaps later, then 0/20 and 0/64 while trying to reproduce it —
   including a 16-wide burst after 28 minutes idle, so the trigger is still
   unknown). It is Kuadrant's WASM shim failing its gRPC call inside the gateway,
   not the model. The script sends one throwaway request and retries a 500 once.
3. **Trust the model, not the 200.** Borderline prompts can split pools under
   batching: "Design a cache." went `MEDIUM` 20/20 sequentially but split 34/26
   between the two models in one 32-concurrent burst. Record the response
   `model`.
4. **Stay under the quota.** `maas-unlimited` is 1M tokens/hour; one
   `max_tokens=32` accelerator request bills ~132 tokens, so ~38 rps exhausts
   it in ~3 minutes. Long runs hit 429 and look like a stack limit.
5. **The client is small.** The `maas-api` pod is 0.5 CPU / 256 MiB with
   `ulimit -n 1024`, and `/tmp` is read-only (`curl -o /tmp/...` yields `000`).
   Do not push much past 256 concurrent from one pod, and never write temp
   files inside it.
6. **Report ranges.** The node is shared and 99% committed on paper; identical
   runs varied 1.5–5×. One run is one sample.
7. **No internal metrics.** vLLM `/metrics` is blocked by NetworkPolicy and
   Praxis admin paths 404. Every number is client-side.
