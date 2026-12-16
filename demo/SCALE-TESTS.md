# Scale tests: where this stack bends

Run 2026-12-11 on `rhgaudi3s2`, against the live demo chain. Every number here
was measured; inferences are labelled as such. Two things were re-measured on
2026-12-14 and are dated in place: the idle 500s at the gateway ("Traps") and a
16-wide control burst per branch ("Control run"). The rest is the 2026-12-11 run. This is a **lab measurement on a
shared node**, not a benchmark, and not a capacity plan.

Read `README.md` for what the chain is. This file answers three questions:
where the bottleneck is, what each fix costs, and which knobs actually move.

---

## Method

- **Black box.** vLLM `/metrics` is not scrapeable (KServe NetworkPolicy —
  empty reply on the pod IP), so nothing below comes from an internal model
  counter. It is all client-side wall clock plus `oc adm top`. (The gateway's
  own `/metrics` became reachable later — `admin.metrics_address`, see
  `install/README.md` — but it was not available during these runs and none of
  these numbers depend on it.)
- **Client:** `curl` from a pod in `redhat-ai-gateway-infra`, in parallel, one
  process per request. That pod is capped at **0.5 CPU / 256 MiB** and
  `ulimit -n 1024` — a real limit on the load generator, noted where relevant.
- **Unique prompt per request.** llm-d-sc runs `LLM_D_SC_CACHE=exact`; reusing a
  prompt measures the cache, not the stack.
- **Model verified per request.** The response body `model` was recorded for
  every call, so a misroute cannot hide inside an aggregate.
- **Warm-up first.** The first request after an idle period can fail (see
  Traps), so each run begins with one throwaway request.

Tables show **batch throughput** = requests ÷ wall clock of the whole batch.
That is not per-request `1/latency`; the two differ under concurrency.

## The matrix

Same script, same session, `max_tokens=32`, prompts that route deterministically
(32/32 correct model at concurrency), all HTTP 200.

**`SIMPLE` → `qwen25-3b-maas` → CPU**

| Concurrency | mean | p50 | p95 | max | batch rps |
|---|---|---|---|---|---|
| 1 | 2.19 s | 2.19 | 2.19 | 2.19 | 0.46 |
| 8 | 3.00 s | 3.03 | 3.03 | 3.03 | 2.64 |
| 16 | 3.91 s | 3.87 | 4.06 | 4.06 | **3.94** |
| 32 | 6.08 s | 5.93 | 7.75 | 12.20 | 2.62 |

**`else` → `granite-31-8b-maas` → Intel accelerator**

| Concurrency | mean | p50 | p95 | max | batch rps |
|---|---|---|---|---|---|
| 1 | 0.39 s | 0.39 | 0.39 | 0.39 | 2.58 |
| 8 | 1.18 s | 1.17 | 1.18 | 1.23 | 6.49 |
| 32 | 0.86 s | 0.89 | 1.10 | 1.30 | 24.62 |
| 64 | 1.49 s | 1.45 | 1.83 | 1.90 | 33.69 |
| 128 | 1.51 s | 1.40 | 2.40 | 3.40 | **37.65** |

Earlier runs the same day, same method, were faster and slower in both
directions: accelerator **32.6 rps @64** and **58.3 rps @128**; CPU
**0.61–0.84 rps @8–32**. That spread is real — the node is shared — and is
why every claim below is a range or a shape, not a single figure.

The highest level measured on both branches is 128 concurrent; those runs, and
the 256 attempt that killed the load generator, are in **Peak** (after the CPU
tuning section).

### Control run, 2026-12-14

The matrix above predates the gateway's health listener and the monitoring
overlay, so one 16-wide control burst per branch was re-run on the current
deployment. Same `probe.sh`, same client namespace, same `max_tokens=32`,
`16` requests at concurrency `16` (one batch), warm-up included as the script
does it.

| Branch | n | codes | model in every response | mean | p50 | p95 | max | batch rps |
|---|---|---|---|---|---|---|---|---|
| `SIMPLE` → `qwen25-3b-maas` | 16 | 200 ×16 | yes | 3.91 s | 4.67 | 4.67 | 4.67 | 3.43 |
| `else` → `granite-31-8b-maas` | 16 | 200 ×16 | yes | 0.98 s | 0.94 | 1.46 | 1.46 | 10.95 |

What this shows, and what it does not:

- **The chain still routes as configured.** Every response carried the model the
  selector map names for that prompt, at concurrency, with no retries: the
  `attempts` column is `1` for all 32 requests, so no 500 occurred (the warm-up
  call is what suppresses the idle-500, which is why this run cannot say
  anything about it).
- **The CPU mean happens to match 2026-12-11 (3.91 s), the shape does not.**
  That day the 16-wide batch was one tight cluster around 3.87 s; today it was
  bimodal — four requests at ~1.65 s, twelve at ~4.67 s. Same mean, different
  distribution, which is the over-committed-node variance described below rather
  than a stable number. Do not read the match as reproducibility.
- **Concurrency 16 is where this run stops.** Nothing here re-measures 32 or
  above, so the wider rows of the matrix and every peak figure are still the
  2026-12-11 numbers.


## The CPU branch: the wall was thread pinning, then the quota

The baseline above ran the stock `VLLM_CPU_OMP_THREADS_BIND=auto`. In that mode
vLLM does not use the pod's CPU allocation — it picks **NUMA node 0 and one
thread per physical core there**, and pins to it. The engine log states it:

```
OpenMP thread binding info:
  VLLM_CPU_OMP_THREADS_BIND='auto', auto_setup=True
  local_world_size=1, reserve_cpu_num=1
  core ids=[144..166]
  reserved_cpus=[167]
NUMA binding: MEMBIND ... nodes (0)
```

That is **23 cores on one of six NUMA nodes**, out of a 32-core quota. Two
consequences:

- The "not the quota" conclusion in §1 holds only in this mode. The quota never
  binds because the binding never asks for more than 23 cores.
- The node choice is `allowed_numa_nodes[local_rank]` — index 0 — so every pod
  computes the same list. A second replica would pin to the same 23 cores.

### Two changes, measured one at a time

| # | Change | Effect |
|---|---|---|
| 1 | `VLLM_CPU_OMP_THREADS_BIND=0-47` (nodes 0 + 1, one thread per physical core) | 23 → 48 usable cores |
| 2 | CPU **limit** 32 → 48 (request unchanged at 8) | the 32-core quota became the cap: **90 of 159** periods throttled during one 32-concurrent burst |

`demo/load/cpu-tune.sh apply|revert` makes exactly these changes, and documents
the rollout trap (a surge pod cannot schedule: it needs an 8-core request this
node does not have, so the old pod has to go first). The same two changes are
also declared in `demo/install/overlays/rhgaudi3s2/`, which is the form a
rebuild uses — `oc diff -k demo/install/overlays/rhgaudi3s2` returning empty is
the check that the cluster and the repo agree.

### Result

`max_tokens=32`, three runs per level, medians; ranges are min–max across runs.

| Concurrency | stock (23 cores, 32 quota) | tuned (48 cores, 48 quota) | ratio |
|---|---|---|---|
| 1 | 2.19 s (single run) | **0.90 s** (0.83–1.00) | 2.4× faster |
| 8 | 0.95 rps | 4.07 rps (2.10–5.41) | — |
| 16 | 3.27 rps | **8.49 rps** (7.37–8.98) | 2.6× |
| 32 | 3.49 rps | **8.36 rps** (5.83–8.60) | 2.4× |
| 64 | not measured | 13.77 rps (12.61–14.16) | — |

All 360 measured requests came back on `qwen25-3b-maas`, zero non-200s. The
`SIMPLE` branch held under every level, including 64 concurrent.

After change 2 the pod was **not** throttled (16 of 137 periods, 0.22 s total)
and peaked around **24 of its 48 cores** by `oc adm top` — so the quota is no
longer the limit. *Inference:* with 16 sequence slots and ~24 cores busy, what
is left is batch width. `--max-num-seqs` is the next lever; it was not changed.

Two honest caveats:

- **64 concurrent beat 32** (13.8 vs 8.4 rps), which a saturating engine should
  not do. It is probably node noise — a neighbour's burst on the shared node —
  but it was not explained. Read the 32 and 64 rows as shapes, not a curve.
- **Memory stayed bound to NUMA node 0** (`MEMBIND ... nodes (0)`) while half
  the threads now run on node 1's cores: remote memory on every step. This
  build exposes no env knob for it. It is a plausible reason the gain is 2.4×
  rather than ~4×, not a measured cause.

### Replicas: why more of them would not have helped

This was the obvious answer and it was checked before tuning:

- **It does not schedule.** The node has **1,854m of uncommitted CPU request**
  (285,646m of 287,500m); a replica requests 8 cores, so it goes `Pending`.
  Memory is not the constraint (44% requested). Raising a *limit* is free;
  raising a *request* is not.
- **It would not add cores even if it scheduled.** Under `auto` binding every
  replica selects NUMA index 0 and pins to the same 23 cores. The kubelet cannot
  differentiate them either: `cpuManagerPolicy` is unset (`none`), so no
  exclusive core sets are handed out.

Replicas need a *per-replica* bind, which one Deployment template cannot
express — two LLMIS objects on different NUMA nodes, or a static CPU manager.
Not done, and not needed: the single replica now uses ~24 of the node's 288
cores.

## Peak: how far the harness got, and where it stopped

Both branches, tuned CPU vs. accelerator, `max_tokens=32`, two runs at each
level, through Praxis:

| Branch | Concurrency | p50 | p95 | max | rps |
|---|---|---|---|---|---|
| CPU (48 cores) | 64 | 2.97–3.17 s | 4.43–4.98 s | 4.5–5.1 s | **12.6–14.2** |
| CPU (48 cores) | 128 | 2.40 s | 3.40 s | 5.5 s | **23.3** |
| CPU (48 cores) | 128 | 9.14 s | 15.49 s | 16.4 s | **7.8** |
| Intel accelerator | 128 | 1.00–1.20 s | 1.84–2.10 s | 2.5–2.6 s | **49.2–51.2** |

Read that as **two bands, not two numbers**.

- **Accelerator: ~50 rps at 128 concurrent**, and latency barely moves
  (p50 1.0–1.2 s). Earlier runs the same day gave 37.7 and 58.3 at the same
  level, so the honest figure is **~38–58 rps**; ~50 is the centre.
- **CPU: 12.6–14.2 rps at 64, and 7.8–23.3 at 128.** The 3× spread at 128 is
  not repeatable behaviour, it is the shared node: the same pod, same config,
  minutes apart. Quote the 64-concurrent band as the stable one, and the 128
  number only with its range.

**128 is where the measurement stopped, not where the stack stopped.** Two
256-concurrent runs returned 27 and 5 rows, and the load generator
(`deploy/maas-api`, 0.5 CPU / **256 MiB**) was `OOMKilled` with exit 137 and 6
restarts. The client died; the models did not. So:

- No 256-concurrent figure exists for either branch. Anything past 128 needs a
  fatter client pod (raise that deployment's limit, or run the harness from a
  dedicated pod).
- The closest thing to a stack limit seen at 128: the accelerator was still
  climbing, and the CPU pod was using ~24 of its 48 cores. Neither engine was
  pinned to a wall.

### The sustained ceiling is the quota, not the engines

The 1M token/hour `maas-unlimited` allowance is the real long-run limit for both
branches. At ~132 tokens per request (100 prompt + 32 completion) that is
**~7,500 requests/hour ≈ 2.1 rps sustained for an hour**, for the pool as a
whole. At the measured accelerator peak (~50 rps) the hour's tokens are gone in
**about 2.5 minutes** — which is why the peak runs show no 429s (they are
shorter than that) and why a long test would not behave like these numbers. See
§7: a quota throttle looks exactly like a throughput wall.

## Where the bottleneck is

### 1. The CPU model is the wall — its own threading, then the quota

On the stock binding the `SIMPLE` branch tops out around **3–4 rps** and its p50
triples between 16 and 32 concurrent. Three independent observations say the
limit was vLLM decode on CPU **as its own default binding pinned it**, not
Kubernetes:

- **Bypassing Praxis changes nothing.** Direct-to-gateway CPU requests took
  12–14 s at 8 concurrent, the same as through Praxis. The proxy is not the
  cause.
- **The pod is not throttled.** Its cgroup shows `nr_throttled` unchanged
  across a sustained burst, while `oc adm top` shows it going from ~11 to
  **~21 cores**.
- **The quota cannot bind.** It requested 8 CPU and limited 32, but the `auto`
  binding only ever asked for 23 cores. Unpin it and the quota *does* become
  the cap — that is change 2 in the tuning section above.

So `--enforce-eager` CPU decode is slow per bound core, and adding concurrency
past the 16-slot ceiling buys queueing rather than throughput: batch rps *falls*
from 3.94 @16 to 2.62 @32 while max latency doubles. Widening the binding
raises the whole curve ~2.4× (tuning section) and lets it reach 12–14 rps at 64
concurrent, but does not change that shape.

### 2. The accelerator is still climbing at 128 — the next ceiling is the 16-slot batch

Throughput rises 24.6 → 33.7 → 37.7 rps across 32/64/128 in one run and hit
49–51 (58 in another) at 128, while latency stays flat at ~1–1.5 s mean.
Nothing upstream is working hard (gateway proxy ~27 millicores, Praxis ~10
millicores). The **~38–58 rps band at 128** is the widest honest statement; see
"Peak" above for why 128 is where measurement stopped.

*Inference, not measurement:* at 128 concurrent with 1.5 s mean, average
in-flight is ~73 requests against `--max-num-seqs=16`. The request time is
therefore mostly **queue**, and the engine is running 16 sequences at a time.
That makes `--max-num-seqs` the lever for more accelerator throughput — worth
testing, not asserted.

### 3. Praxis is not the bottleneck at any measured load

It delivered 37.7 rps end to end at 128 concurrent (58.3 in an earlier run) and
its CPU sat at ~10 millicores. It is I/O-bound; the default `threads: 2`
(the startup log prints `threads=2`; the config does not set it) is adequate
here. Raising it is not the first thing to try.

### 4. The shim and llm-d-sc are not the bottleneck

Shim alone at 64 concurrent: **0.15 s mean, 0.40 s p95, ~130–200 rps** — an
order of magnitude above the accelerator and ~50× above the CPU pool. Its
0.5-CPU limit is ample. llm-d-sc is likewise not exercised (see the
batch-sensitivity caveat below, which is a correctness issue, not throughput).

### 5. The gateway is not throughput-limited — it is the reliability limit

At 128 concurrent the `istio-proxy` used ~27 millicores of a 2-CPU limit. But
it is where requests fail: see **Idle 500s** under Traps. Any load test longer
than a few minutes must retry once or it will count Envoy's stale connections
as model errors.

### 6. The node is over-committed on paper, under-used in practice

CPU **requests are 99% of allocatable** (285.6 of 287.5 cores) and limits 184%.
Actual use is low — the CPU model burst to 21 cores without throttling. The
practical consequence is *variance*: a neighbour's burst moves this stack's
numbers by 1.5–5×, which is exactly what the two CPU runs show (0.6 vs 3.9
rps). Treat any single run as one sample from that distribution.

### 7. The quota is a throttle that looks like a bottleneck

`maas-unlimited` is **1,000,000 tokens/hour**. One accelerator request at
`max_tokens=32` billed **132 tokens** (100 prompt + 32 completion). At the
measured 38–50 rps that is ~5,000–6,600 tokens/s ≈ **18–24M tokens/hour**, so the
key is exhausted in roughly **2.5–3 minutes** of full-tilt load. A longer run
will start returning 429s and look like a stack limit. It is not. Read the other
way: 1M tokens/hour is **~7,500 requests/hour ≈ 2.1 rps sustained**, which is
the only rate this stack can hold for an hour.

## Tradeoffs

| Choice | You gain | You pay |
|---|---|---|
| `SIMPLE` → CPU | Frees the accelerator for hard prompts; no accelerator request at all | The "simple" path is the **slow** path: 0.9 s tuned (2.19 s stock) vs 0.39 s single, and ~3× less throughput at 32 concurrent (8.4 vs 24.6 rps). The label describes the prompt, not the latency. |
| Four labels → two models | One cheap tier, one capable tier; `MEDIUM`/`COMPLEX`/`REASONING` share capacity | No differentiation inside the accelerator tier; a 14B rung exists only as an unapplied annex |
| `--max-num-seqs=16` | Bounded memory; predictable batch | Caps concurrency per engine; CPU throughput *drops* past it and accelerator throughput flattens near it |
| Classifier on CPU, cheap | No accelerator for routing; ~0.15 s per call | Near a decision boundary the label is batch-sensitive (34/26 pool split, below) |
| Single replica of everything | Simple, cheap, easy to reason about | No HA; a rollout is a cold start (~2.6 s first request); no headroom for a second model |
| Exact-match classifier cache | Repeated prompts are free and perfectly stable | A load test with repeated prompts measures the cache; numerically identical prompts can hide routing bugs |

## Levers

Exact names as deployed. Two rows were changed and measured (marked **changed**);
the rest are things worth trying, not a record of improvements.

| Lever | Current | What it changes | Cost / risk |
|---|---|---|---|
| `PRAXIS_SEMANTIC_SELECTOR_MAP` | `SIMPLE=…qwen…,else=…granite…` | Which pool a label goes to; a config change, not a rebuild | A wrong map silently sends everything to one pool |
| `PRAXIS_SEMANTIC_SELECTOR_DEFAULT_MODEL` | granite | Where an unavailable classifier lands (degrades *up*) | Costs accelerator capacity when the shim is down |
| `PRAXIS_SEMANTIC_SELECTOR_TIMEOUT` | 2 s | How long Praxis waits for a label | Lower = more fallbacks under classifier load |
| `runtime.threads` (Praxis) | 2 (default) | Proxy worker threads | Not the current limit; measure after fixing the CPU pool |
| Praxis CPU request/limit | 100m / 2 | Burst room for TLS + proxy | Scheduler pressure on a 99%-committed node |
| Shim replicas / CPU limit | 1 / 500m | Classification throughput | Already ~50× headroom vs the CPU pool |
| `LLM_D_SC_CACHE` | `exact` | Removes repeat-classification cost | Makes repeated-prompt tests meaningless |
| `RAYON_NUM_THREADS` (llm-d-sc) | 4 | Classifier CPU parallelism | Contends with the rest of the node |
| `--max-num-seqs` (both LLMIS) | 16 | Engine batch width — now the named next lever for the CPU pool, and still the first for accelerator throughput | More KV memory, worse tail latency; **not yet tested** |
| `VLLM_CPU_OMP_THREADS_BIND` (CPU model) | `0-47` (**changed**, was `auto`) | Which cores/NUMA nodes the OpenMP threads pin to; `auto` picks node 0 only — 23 cores. This was the whole CPU wall | 2.4–2.6× measured; memory bind stays on node 0, so half the threads read remote memory |
| CPU model limit | `48` (**changed**, was `32`) | Headroom for the widened binding | Only binds once the binding exceeds 32 cores; limits are over-committed 184% already |
| `--max-model-len` | 4096 | Context ceiling | Memory per sequence |
| `--gpu-memory-utilization` | 0.60 (CPU model) | KV cache size | OOM / preemption if raised blindly |
| `--enforce-eager` (CPU model) | on | Removes graph capture | Turning it off is the only obvious CPU decode lever; untested on this image |
| Subscription `tokenRateLimits` | 1M / 1h | Removes the 3-minute quota wall | Weakens the 429 demo beat — use the metered subscription for that |
| Accelerator replicas | 8 allocatable, **7 held** | More `granite` replicas | Nothing can be added without freeing one; verify before planning |
| CPU model replicas | 1 | More `qwen` capacity | Needs 8 uncommitted cores (**1.85 available** → `Pending`) *and* a per-replica bind; `auto` pins every replica to the same 23 cores. See the tuning section |

The highest-value "lever" is not a knob: **make vLLM metrics scrapeable**.
Queue depth and TTFT are the two signals that would turn every inference above
into a measurement, and neither is reachable today.

## Traps that will corrupt a load test

1. **Idle 500s at the gateway, emitted by Kuadrant's WASM shim.** After ~80 s
   idle, **9 of 16** first-burst requests returned a bare
   `500 Internal Server Error.`, then the next two bursts were clean. A single
   request after idle also 500'd once, and 200'd another time (in 4.5 s — the cold
   path). It is intermittent, not deterministic.

   Rates, all one request at a time with no concurrency: **1 in 13** at ~100–110 s
   gaps (2026-12-14, `ubi-minimal` client), **0 in 14** at 20 s gaps (2026-12-14,
   same client), **5 in 20** at 105 s gaps (2026-12-16 run 1, the `idle-probe` pod),
   **0 in 20** at the same 105 s gap (2026-12-16 run 2, same probe, CronJob left
   running). Same conditions, opposite results 35 minutes apart: that spread is the
   finding, not a number to average.

   Then **0 in 64** when it was deliberately attacked: four bursts of 16 concurrent
   requests, one fired after 28 minutes of quiet and the rest 105 s apart (trap 1
   below has the run). Every failure observed on 2026-12-16 sits inside one 18-minute
   window, `13:33:25`–`13:51:03`; the 85 minutes of probing since are clean.

   **Where it comes from (measured 2026-12-16).** The 500 is produced *inside the
   MaaS gateway's Envoy*, by Kuadrant's WASM shim, before the model is ever asked:

   ```
   wasm log kuadrant-wasm-shim kuadrant_wasm_shim: gRPC status code is not OK  thread=16
   [..] "POST /v1/chat/completions HTTP/1.1" 500 -  -  ... 177 23 206 ... outbound|8000||qwen25-3b-maas-kserve-workload-svc...
   ```

   Four facts pin it there, and they agree:

   - **1:1 correlation.** Five wasm errors, five 500s, no wasm error without a 500
     and no 500 without one. All five hit the `qwen` pool; the four `granite` 200s
     in the same window are the CronJob's own prompts.
   - **The response is a local reply, not a proxied one.** `response_code_details`
     is empty (a proxied success says `via_upstream`), and the body is exactly
     **23 bytes** — `Internal Server Error.` is 22 plus a newline. No Rust source in
     Praxis emits that string.
   - **It is a deadline, not a refused connection.** Measured *inside Envoy*, the
     five failures took **204, 205, 206, 213 and 232 ms**; the 49 successes in the
     same capture took 251–1433 ms (median 922). The client's own wall clock read
     0.26–0.55 s because it also pays TLS and Praxis's handling — always use the
     Envoy number for this comparison. A refused or reset gRPC connection returns
     in single-digit milliseconds; ~205 ms is a budget running out.
   - **The model never answered.** Envoy never produced an upstream response:
     23 bytes sent, no `via_upstream`, and the destination logged is the model
     pool the request was headed for, not one that replied.

   **Which hop — corrected 2026-12-16.** An earlier version of this note named
   `kuadrant-operator-wasm.openshift-operators.svc:8082`. That was wrong, and the
   `kuadrant-maas-default-gateway` EnvoyFilter refutes it: `:8082` appears only in
   the wasm filter's `vm_config.code.remote.http_uri`, the URL Envoy fetches
   `plugin.wasm` from **once, when the VM starts** (`timeout: 10s`,
   `failure_policy: FAIL_RELOAD`). It is not a request-path service, and the pod
   being up 4d20h with 0 restarts says nothing about a per-request failure.

   The shim's own configuration declares exactly four services, and none is
   `:8082`:

   | service | endpoint | timeout | `failureMode` |
   |---|---|---|---|
   | `auth-service` | cluster `kuadrant-auth-service` → Authorino `:50051` | **200 ms** | `deny` |
   | `ratelimit-check-service` | cluster `kuadrant-ratelimit-service` → Limitador `:8081` | 100 ms | `allow` |
   | `ratelimit-report-service` | cluster `kuadrant-ratelimit-service` → Limitador `:8081` | 100 ms | `allow` |
   | `ratelimit-service` | cluster `kuadrant-ratelimit-service` | 100 ms | `allow` |

   Two rate-limit hops cannot produce this 500 at all: they are `allow`, so a
   failure there lets the request through by design — the same shape as the
   `ext_proc` refutation below — and their budget is 100 ms, not 205. That leaves
   the **`auth-service` call to Authorino**.

   **Confirmed by counter, not just by timing.** Limitador increments
   `authorized_calls{limitador_namespace="ai-models/<route>"}` once per request that
   reaches the rate-limit check, so the counter is a ledger of "did this request get
   past auth". It can be checked two ways:

   - *Live (run 2).* Over `14:22:09`–`14:43:57` the counter moved **+15** on the
     qwen route and **+4** on granite, and the gateway's access log for the same
     window holds exactly **15 qwen and 4 granite POSTs** (probe plus the `14:30`
     CronJob). One increment per request, no slack: the instrument is exact.
   - *Retroactively (run 1, from Thanos).* The series is scraped every 15 s by
     `openshift-monitoring/k8s`, so the historical values are still queryable. The
     20 probe requests produced **15 increments — one for each of the 15 `200`s and
     none for the five `500`s.** Between `13:32:15` and `13:37:15` the counter sat at
     `2327`→`2328` while three requests went by: two 500s and one 200.

   So the five failures never reached the rate-limit check. They died on the
   `auth-service` hop, before it. Timing and the counter agree independently, which
   makes the hop measured rather than inferred.

   What remains unexplained is narrow and is *not* the hop: `failureMode: deny`
   should turn an auth failure into a denial (403), and this is a 500 with a
   23-byte body.

   **Correction (2026-12-16, after reading the admin port): `thread=16` does not
   identify a worker.** All five errors end in `thread=16`, and an earlier version
   of this note read that as "the only worker that logged wasm". The gateway Envoy
   reports `server.concurrency: 2` — two worker threads — so 16 is not a worker
   index at all; it is the wasm runtime's own thread id, constant across calls.
   Worse for the old reading: the shim logs *only* on error, so there is no baseline
   of thread ids for successful requests to compare against. The repeated value is
   therefore not evidence that one worker was involved, and the per-worker
   hypothesis loses its only supporting observation.

   **It is not a stale client connection.** The gateway access log carries the
   client's source port, and **every POST in the 75-minute capture — 54 of them,
   49 × `200` and 5 × `500`, across both probe runs and both CronJob bursts — rode
   a single TCP connection** (`10.128.0.94:46344` → `10.128.0.133:443`). A 200
   arrives on that same 4-tuple seconds after a 500. So the failure is not the
   socket Praxis holds open; whether it is per-worker state inside Envoy is now an
   open question rather than an assumption.

   **Refuted by configuration: the `ext_proc` hop.** The old explanation was a
   stale gRPC connection to `payload-pre-processing`. The `payload-processing`
   EnvoyFilter sets **`failure_mode_allow: true`** with `message_timeout: 300s`, so
   a failure there makes Envoy *allow the request through* — it cannot produce a
   500. (The visible cost of that hop failing is unbilled tokens.) This is a
   stronger refutation than the on-record one ("Praxis logged 0 lines", which only
   showed Praxis was silent, and Praxis is merely the client).

   **What is still unknown: the trigger, and why a 500.** Idleness alone is not
   deterministic — with the CronJob suspended, eight consecutive 105 s-gap requests
   after `13:52:48` all returned 200, the 20-request run 2 that followed
   (`14:10`–`14:43`, CronJob re-enabled) returned **0 failures**, and the 64-request
   burst run returned **0**. The auth side is
   not observable *as configured*: the Authorino CR has `spec.metrics: {}`, which
   exposes controller-runtime families only — no per-request counter, no gRPC
   listener rate. So whether it saw the call, and *how* it failed, cannot be read
   today. Authorino does support a `spec.metrics.deep` mode that adds per-request
   auth-server counters; it is **not enabled and not tested here**, so it is a
   possible next step, not evidence. And `deny` should have yielded a 403; the 500
   with a 23-byte body is not the response its own config describes.

   Practical rules, unchanged: **always warm up and retry a 500 once**, and never
   read a bare 23-byte 500 as the model failing under load.

   Raw material, verbatim, including what it does *not* establish:
   `install/overlays/rhgaudi3s2/evidence/2026-12-16-idle-500.md`.

   **The shim has its own counters, and they are readable.** The gateway's admin
   port (15000, inside the `istio-proxy` container — no `curl` there, use bash
   `/dev/tcp`) exposes the wasm plugin's statistics:

   ```
   wasm.kuadrant-wasm-shim.vm_reload: 0          wasmcustom.kuadrant.allowed: 5151
   wasm.kuadrant-wasm-shim.vm_reload_failure: 0   wasmcustom.kuadrant.denied: 142
   wasm.kuadrant-wasm-shim.vm_reload_backoff: 0   wasmcustom.kuadrant.errors: 114
   wasm.envoy.wasm.runtime.v8.active: 4           wasmcustom.kuadrant.hits: 5090
   wasm.envoy.wasm.runtime.v8.created: 18         wasmcustom.kuadrant.misses: 61
   ```

   Two useful consequences. `vm_reload: 0` with `vm_reload_failure: 0` over a
   4d20h-old pod is the strongest statement yet that the module download from
   `:8082` never failed or restarted — the `:8082` theory is now refuted by a
   counter as well as by configuration. And `wasmcustom.kuadrant.errors` is a
   cumulative count of the shim's own failures, so the *lifetime* error rate is
   readable without a log tail: 114 against 5151 allowed ≈ 2.2% of requests since
   the pod started. It does not say which hop failed (there is no per-service
   breakdown), so it complements the Limitador ledger rather than replacing it.
   Note also that these counters are **not** in `cluster.*`: the three
   EnvoyFilter-injected clusters emit no stats at all in this configuration.

   **The burst discriminator, run — 0 failures in 64.** Four bursts of 16 concurrent
   POSTs, no warm-up and no retry, CPU prompt so the result never depends on a free
   accelerator card. Burst 1 came after 28 minutes with no request-path traffic;
   bursts 2–4 were 105 s apart, run 1's gap. Praxis speaks HTTP/1.1 upstream, so 16
   in flight need 16 connections, and with `server.concurrency: 2` those span both
   workers. Result: **64 × `200`, zero `500`**, `wasmcustom.kuadrant.errors`
   unchanged at 114, `allowed` and `hits` up by exactly 16 per burst.

   The connection structure is the informative part. All 64 requests rode the **same
   16 client source ports** — every connection survived each 105 s gap — and
   `10.128.0.94:46344`, the one 4-tuple that carried all 54 POSTs of runs 1 and 2,
   appears once per burst and returned 200 each time, including the burst after 28
   minutes idle. So stale-pooled-connection reuse at 16× run 1's gap, and both
   workers at once, both came up clean.

   That retires concurrency and worker selection as *sufficient* triggers: a
   per-worker fault would have failed roughly half a burst, and the whole-burst
   failure that would have implicated Authorino did not occur either. The trigger
   remains unknown. What the failure timestamps do show is that all five sit inside
   one 18-minute window (`13:33:25`–`13:51:03`), which reads like a transient
   condition rather than a property of a request — an inference, not a measurement.
   Total for the day: **118 POSTs through this gateway, 5 × `500`.**

2. **Quota, not capacity.** 1M tokens/hour ≈ 2.5–3 minutes at 38–50 rps. A 429 in a
   long run is the subscription, not the stack.
3. **The classifier cache.** `LLM_D_SC_CACHE=exact` makes repeated prompts
   free. Vary the suffix every request.
4. **Borderline labels flip under batching.** "Design a cache." variants
   classified `MEDIUM` **20/20 sequentially**, but in one 32-concurrent burst
   split **34 to `qwen` / 26 to `granite`** — and each response still said 200.
   The five demo prompts were stable **32/32** in the same test, so the demo is
   safe; a load test with arbitrary text is not. Always record the response
   `model`, never assume the branch.
5. **The load generator is capped.** The `maas-api` pod is 0.5 CPU / 256 MiB,
   `ulimit -n 1024`, and **`/tmp` is read-only** — `curl -o /tmp/...` fails and
   reports `000`, which reads like a network error. Stream to `/dev/null` or
   hold the body in a variable. At **256 concurrent it OOMKills** (exit 137, 6
   restarts) and returns a handful of rows; a truncating CSV means the client
   died, not the stack. Check `restartCount` before believing a short run.
6. **Run-to-run variance of 1.5–5×** on a shared, 99%-requested node. Report
   ranges and shapes, and re-run the control.
7. **No internal model metrics.** vLLM `/metrics` is blocked, so the model side
   is black box by necessity. The gateway now exposes `/metrics` on
   `admin.metrics_address` (see `install/README.md`), which counts selector
   decisions and request latency but says nothing about the model's queue.

## What this does not claim

- No p95 at production load, no throughput guarantee, no capacity plan.
- One node, one replica per component, one tenant, 32 output tokens per request.
- The accelerator ceiling at 128 concurrent was not found; it was still rising.
  **128 is the highest level measured.** 256 was attempted and produced nothing
  usable: the 256 MiB load-generator pod was OOMKilled. No 256-concurrent figure
  exists for either branch, and nothing above 128 is claimed.
- `--max-num-seqs` and `--enforce-eager` are suggested levers; they were **not**
  changed or measured. The CPU gain above came from binding and quota only.
- The tuned CPU curve is still three runs on a shared node, and it is not
  monotonic (64 beat 32). That inversion is unexplained, not a feature.
- Memory remains bound to NUMA node 0 while threads span nodes 0–1. The remote-
  memory cost was not removed, only lived with.
- The idle-500 **emitter and hop are identified** (Kuadrant's WASM shim on one
  Envoy worker, failing the `auth-service` RPC to Authorino): ~205 ms against a
  200 ms budget, and the five failures produced **no** increment in Limitador's
  per-route `authorized_calls` while all 15 successes did. The **trigger is not
  known**, and the 500 itself does not match the configured `deny` behaviour. It
  reproduces (1 in 13 and 5 in 20 at ~105 s idle, 0 in 14 at 20 s, 0 in 20 on the
  repeat, 0 in 64 in 16-wide bursts) and it is not the model, not the client's TCP
  connection, not the `ext_proc` hop, and not worker selection. It is also not
  deterministic: eight consecutive idle-gap requests in the same run were clean.
- Numbers measured from a pod, not through the demo console's Route. Re-measure
  through whatever path the demo actually uses — especially the 0.9 s single
  request, which is the figure the video would show.

## Reproduce

```sh
# inside the cluster, from a pod that has curl
PROMPT=cpu   ./probe.sh praxis 16 16 32     # SIMPLE branch, 16 concurrent
PROMPT=accel ./probe.sh praxis 128 128 32   # else branch
MAAS_API_KEY=... ./probe.sh direct 256 256 32  # bypass Praxis
```

See `load/README.md` for the exact `oc exec` invocation and the rules the
harness enforces.
