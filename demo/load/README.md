# Load harness

The scripts and the rules that keep a load test honest. Read
`../SCALE-TESTS.md` for what the numbers mean.

There are two harnesses, and they measure different things: `probe.sh` fires one
**burst** and reports how fast it drains; `fixed-run.sh` holds a **sustained**
rate for a fixed number of seconds. A burst divides by its slowest request, so on
a clustered latency distribution the sustained figure is 1.5–2× lower — and on a
tail-dominated one it can come out *higher*. Both directions are measured; see
"Sustained load" below and `../SCALE-TESTS.md` "Step ramp".

## Files

| File | What it is |
|---|---|
| `probe.sh` | one burst; runs inside any pod with `curl` |
| `fixed-load.sh` | the in-pod sustained workload (`fixed-run.sh` copies it in) |
| `fixed-run.sh` | host-side driver: copy, run, read back, aggregate |
| `loadgen-pod.yaml` | the sized client pod for sustained runs |
| `cpu-tune.sh` | apply/revert the CPU model's thread binding and limit |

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

## Sustained load: `fixed-run.sh`

`probe.sh` fires `REQUESTS` (default = `CONCURRENCY`) and divides by the time the
wave takes. That is a **burst** rate. For a **sustained** rate, use the pair:

```sh
export KUBECONFIG=$HOME/.kube/config-rhgaudi3s2
./load/fixed-run.sh two-c128 128 20 32
# two-c128 conc=128 elapsed=24.24s requests=1004 rps=41.43
#   codes=200:1004
#   latency mean=2.645s p50=2.257s p95=5.094s max=5.880s
```

It copies `fixed-load.sh` into a client pod (`NS`/`POD`, default
`agma-spike/loadgen`), runs closed-loop load for `DURATION` seconds, reads
`results.tsv` back and aggregates it. Timestamps are taken inside the pod, so
`oc exec` latency is not in the throughput. Every request gets a unique prompt.

The last argument selects the **branch**, and it does so the way a real request
does: the prompt is the classifier's input, so a hard prompt is what puts load on
the accelerator. Omitting it sends the SIMPLE question, i.e. the CPU branch.

```sh
# accelerator branch through the full chain (Praxis injects the key)
./load/fixed-run.sh accel-c16 16 20 32 \
  http://praxis-single.agma-spike.svc:8080 spike-client \
  "Design a microservices architecture for an online store with inventory, orders and payments."
```

`fixed-load.sh` takes the same argument seventh; it defaults to the SIMPLE
question so older invocations keep working. The prompt travels to the pod as a
file rather than as a shell argument, so punctuation is safe — an apostrophe used
to break the quoting. It does end up inside a JSON string, so a double quote in
it is still not safe.

**`LABEL` is not a key, and reusing one no longer costs you a result.** The
per-request samples land in `$TMPDIR/fixed-load/res-LABEL.tsv`; if that file
already exists the run writes `res-LABEL.2.tsv` instead and prints the path it
used, so a driver that reuses a label — a soak running the CPU and accelerator
segments under one name per cycle, say — cannot overwrite the earlier segment.
Each result also gets a `.meta` sidecar (`label`, `model`, `url`, `concurrency`,
`duration`, `max_tokens`, `prompt`, `elapsed`, `requests`, `started`), because a
label like `s1-c2` records a concurrency and not a branch: two different branches
produced same-named files once, and the console log was the only thing that told
them apart.

The client pod is not part of the install bundle — it exists only for a run:

```sh
$OC apply -f demo/load/loadgen-pod.yaml      # bash + curl, 12-CPU/2Gi limit
./load/fixed-run.sh two-c128 128 20 32
$OC delete -f demo/load/loadgen-pod.yaml
```

The size matters: the `maas-api` pod the other recipes use is 0.5 CPU / 256 MiB
and OOMKills at 256 concurrent (see the rules below), so sustained runs get their
own client. The image is pinned by digest because that repository publishes no
`latest` tag. Any pod with `bash` and `curl` that can reach the model will do.

The two harnesses disagree by design, not by error: one wave of 128 at p50 1.1 s
looks like ~50 rps, while 20 s of sustained load at 128 concurrent is 30.5 rps on
the same replica, because after the first wave the engine's 16 slots are the
limit and the rest queue. Quote which one you mean.

## Tuning the CPU model

`probe.sh` only measures. The CPU model's thread binding is changed with:

```sh
$OC=/Users/jkershaw/bin/oc ./load/cpu-tune.sh apply    # 48 threads over NUMA nodes 0-1, CPU limit 48
$OC=/Users/jkershaw/bin/oc ./load/cpu-tune.sh revert   # back to stock: auto binding, limit 32
```

It is idempotent and refuses to start a rollout it does not need. Two warnings:
the model reloads (**~5 minutes** of downtime), and the rollout cannot surge —
a second pod needs an 8-core *request* and the node has ~3.3 uncommitted — so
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
4. **Know which subscription the key names.** `maas-unlimited` is 100M
   tokens/hour since 2026-12-17 (it was 1M before, i.e. ~2.5–3 minutes at ~41
   rps). One `max_tokens=32` accelerator request bills ~132 tokens, so at the
   measured ~39 rps full tilt the stack spends ~18M/hour — about a fifth of the
   ceiling, and exhausting it would take ~5 hours. A 429 under `maas-unlimited` is
   therefore a defect now; a 429 under `maas-metered` (120 tokens/minute) is the
   demo working. This harness would rather see a real throughput wall than a
   quota one, so check the subscription first.
5. **Watch the client, not just the stack.** `probe.sh`'s usual client —
   `deploy/maas-api` — is 0.5 CPU / 256 MiB with `ulimit -n 1024`, and its `/tmp`
   is read-only (`curl -o /tmp/...` yields `000`). At 256 concurrent it
   `OOMKilled` with exit 137 and returned 27 and 5 rows. Do not push much past
   128 from it; `fixed-run.sh` uses the sized `loadgen` pod instead.
6. **Report ranges.** The node is shared, **98% committed on CPU requests**
   (284,200m of 287,500m) while using ~30% of its cores, so a neighbour's burst
   is free to move your numbers. Identical runs varied 1.5–5×. One run is one
   sample, and state which harness produced it — `probe.sh` quotes a burst rate,
   `fixed-run.sh` a sustained one.
7. **vLLM metrics *are* reachable.** An earlier version of this rule said
   `/metrics` was blocked; it is not. `ai-models` has no NetworkPolicy, so from
   any `agma-spike` pod: `curl -sk https://<podIP>:8000/metrics` (the port
   serves TLS; plaintext gives `curl: (52) Empty reply from server`). Queue
   depth, TTFT and per-pod success counts come from there. What is missing is
   *history* — there is no ServiceMonitor, so scrape during the run. Praxis
   admin paths still 404.
