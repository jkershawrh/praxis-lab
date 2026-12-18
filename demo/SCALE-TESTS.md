# Scale tests: where this stack bends

Run 2026-12-11 on `rhgaudi3s2`, against the live demo chain. Every number here
was measured; inferences are labelled as such. Later runs are dated in place: the
idle 500s at the gateway and a 16-wide control burst per branch (2026-12-14), the
one-vs-two-replica accelerator comparison (2026-12-16), a seven-level **sustained**
step ramp and a 23-minute **soak** through the full Praxis path (2026-12-17,
sections "Step ramp" and "Soak"). This is a **lab measurement on a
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
- **Warm-up first.** The first requests after an idle period can fail, and a
  failed warm-up warms nothing (see Traps), so each run repeats a throwaway
  request until one returns `200` before measuring anything.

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


## Step ramp, 2026-12-17: sustained, seven levels, both branches

Everything above this section is a **burst**: `probe.sh` fires `CONC` requests at
once and divides by the time the wave takes, so its rate is really
`n / slowest request`. This is the other statistic, and the one the earlier
sections could not supply. Closed-loop, fixed duration, **through the full Praxis
path** so the classifier picks the branch exactly as a user's request does.

`demo/load/fixed-run.sh`, 20 s per level, `max_tokens=32`, client
`agma-spike/loadgen`, client wall clock. **One run per level** — no repeats, so
read this as a shape, not a range. A warm-up call precedes each branch, which is
why no idle-500 appears at level 1.

### `SIMPLE` → `qwen25-3b-maas` → CPU

Tuned deployment: 1 replica, 48-core limit, `VLLM_CPU_OMP_THREADS_BIND=0-47`,
`--max-num-seqs=16`.

| concurrency | requests | rps | mean | p50 | p95 | max |
|---|---|---|---|---|---|---|
| 1 | 23 | 1.15 | 0.86 s | 0.84 s | 0.99 s | 1.14 s |
| 2 | 36 | 1.76 | 1.11 s | 0.99 s | 1.38 s | 3.99 s |
| 4 | 50 | 2.49 | 1.56 s | 1.12 s | 3.88 s | 4.02 s |
| 8 | 81 | 3.94 | 1.96 s | 1.21 s | 4.51 s | 4.63 s |
| 16 | 138 | 6.06 | 2.36 s | 1.65 s | 5.18 s | 5.44 s |
| 32 | 230 | 8.90 | 3.11 s | 2.89 s | 6.71 s | 7.17 s |
| 64 | 260 | 9.56 | 5.54 s | 5.96 s | 7.70 s | 10.99 s |

All `200`. Note the tail at 4–16 concurrent: p95 is 3–4× p50 with a max near
4–5 s, so a minority of requests carry a fixed ~4 s penalty while the rest are
served in ~1.1 s. That bimodality was visible in the 2026-12-14 control run too
and is not explained by anything measured here.

### `else` → `granite-31-8b-maas` → Intel accelerator

2 replicas, `requests.cpu: 1`, `--max-num-seqs=16`.

| concurrency | requests | rps | mean | p50 | p95 | max |
|---|---|---|---|---|---|---|
| 1 | 34 | 1.75 | 0.56 s | 0.53 s | 0.85 s | 1.01 s |
| 2 | 66 | 3.32 | 0.59 s | 0.57 s | 1.03 s | 1.08 s |
| 4 | 127 | 6.24 | 0.63 s | 0.58 s | 1.04 s | 1.11 s |
| 8 | 227 | 11.47 | 0.68 s | 0.61 s | 1.12 s | 1.23 s |
| 16 | 390 | 19.83 | 0.78 s | 0.74 s | 1.19 s | 2.14 s |
| 32 | 640 | 32.03 | 0.97 s | 0.90 s | 1.44 s | 3.14 s |
| 64 | 810 | 39.01 | 1.55 s | 1.47 s | 2.16 s | 3.89 s |

`200` everywhere except **one `500` in 640** at 32 concurrent (0.16%). It was not
investigated; at one sample it is neither evidence for nor against the idle-500
in "Traps". No `429` was returned at any level and limitador's `limited_calls`
stayed at its resting value (19 / 4) throughout, so nothing here was
quota-shaped.

### Where the knee is

Throttle cost of the next doubling, and what latency does to buy it:

| Branch | 8 → 16 | 16 → 32 | 32 → 64 | p50 change, 32 → 64 |
|---|---|---|---|---|
| CPU | +54% | +47% | **+7%** | 2.89 → 5.96 s (**+106%**) |
| Intel accelerator | +73% | +62% | **+22%** | 0.90 → 1.47 s (**+64%**) |

**Both knees land at ~32 concurrent**, for the reason that matters here: the last
doubling of concurrency buys 7% on CPU and 22% on the accelerator while p50 rises
64–106%. Below 16 both branches still convert concurrency into throughput
nearly linearly; between 16 and 32 the exchange rate drops to 1:2; past 32 you
are paying latency for almost nothing.

For the accelerator that is exactly the arithmetic of the deployment: 2 replicas
× `--max-num-seqs=16` = **32 slots**, and 32 concurrent is where the measured
curve bends. *Inference:* the slots are the cause. The value was never varied.
The CPU branch has only one replica × 16 slots, so its bend at 32 is **not** the
same mechanism — plausibly the engine is not saturated at 16 concurrent and a
queue is needed to keep its batch full, which is an inference with no experiment
behind it either.

### What this corrects

1. **The tuned CPU branch does not collapse.** §1 says batch rps falls from 3.94
   @16 to 2.62 @32. That is the **stock** binding, measured as a wave. On the
   tuned binding, sustained throughput rises at every level to 9.56 rps @64 and
   the collapse does not reproduce. So "the CPU knee is 16 enabled by tuning" is
   the wrong reading of the tuning: tuning raised the ceiling to ~9.5–10 rps
   sustained and moved the knee to ~32.
2. **Burst rps and sustained rps are not the same statistic**, and the direction
   of the gap depends on the latency distribution. A wave divides by its slowest
   request, so a heavy tail *understates* it: the 2026-12-14 control measured
   3.43 rps @16 on this same tuned deployment, where 20 s of closed loop at 16
   gives 6.06. Neither number is wrong; they answer different questions. The old
   blanket "sustained is 1.5–2× lower" holds where latency is clustered (the
   accelerator: 39.0 sustained @64 vs 49–51 burst @128) and not where the wave
   is tail-dominated (CPU).
3. **End-to-end sustained throughput is no longer unquantified.** §3 could only
   cite raw-endpoint figures; this run is the full chain with the classifier in
   it, and it reaches **39.0 rps** at 64 concurrent against the 40.75 rps
   raw-endpoint measurement at the same level. Praxis plus the classifier cost
   **~4%** of throughput at this level. That is a single run, not a budget for
   the proxy.

### What this does not establish

- **A range.** One run per level, 20 s each. Levels 1–4 rest on 23–127 requests,
  so their tails are thin; nothing here repeats a level on a different hour.
- **Anything at or above 128 concurrent.** The level was not run: the client cap
  and the earlier OOMKill put it out of scope, and the burst rows for 128 remain
  the only data there.
- **That the knee is stable.** Both bends sit at the one concurrency where the
  deployment has exactly 32 slots, which is either confirmation or coincidence
  and this run cannot separate them.
- **A cause for the CPU tail at 4–16 concurrent**, or for why CPU throughput
  rises past its own 16-slot batch.
- **Quota behaviour under this load.** It was removed from the experiment: the
  subscription ceiling was raised to 100M/hour for the window (and made permanent
  afterwards), so at the measured 39 rps the stack spends ~18M an hour and cannot
  reach the ceiling. No `429` was observed, by construction. The throttle itself
  is demonstrated separately on `maas-metered`; see §7.

Record of the run: the per-level `results.tsv` files are in `$TMPDIR/fixed-load/`
and are not committed; the tables above are transcribed from them.

## Soak, 2026-12-17: 23 minutes, and a four-minute stall in front of a healthy model

The step ramp above answers "how much". This answers "for how long", and the
answer is the more interesting one. Five identical cycles of four one-minute
segments (CPU @2; accelerator @2, @8, @16), full Praxis path, `max_tokens=32`,
through the client pod. Full record and per-layer evidence:
`install/overlays/rhgaudi3s2/evidence/2026-12-17-soak.md`.

**Drift, cycle 1 vs cycle 5:** accelerator −2.2% to −6.6% rps with p50 flat; CPU
@2 **−14.1%** rps (1.99 → 1.71) and p50 +13% (0.92 → 1.04 s), near-monotone
across the five cycles. The busy branch holds its rate; the quiet one drifts.
With 102–119 requests per CPU cycle and no control, drift and a noisy shared node
are **not separable here** — one run, no repeat.

**Availability:** in cycle 4 the accelerator branch delivered almost nothing for
four minutes (05:46:20 → 05:50:22): 70 requests, of which `000:6` timed out,
`502:4` and `500:4`, the segments running to the harness's 180 s cap instead of
60 s. The CPU segment minutes earlier was clean, and recovery was immediate: the
next segment ran at 20.59 rps and cycle 5 was entirely normal.

**And the model was answering the whole time.** That is decided from the two
logs side by side, not inferred: Envoy records the upstream source port of every
exchange and vLLM records the same address, and the four connections the gateway
held carried **seven `200 OK` completions** from the model between 05:46:15.991
and 05:46:20.554 — the last a quarter-second before the model went quiet at
05:46:20.810. No `UC`/`UF`/`UT` upstream flag appears anywhere in the collected
access log. So the stall is on the far side of the gateway; 817–835 bytes were
written toward Praxis on each held exchange, and Praxis's own log then shows it
received none of them (`bytes already read: 0`, `peer closed connection without
sending TLS close_notify`). The response was written and the connection was reset
before it was read. See
`install/overlays/rhgaudi3s2/evidence/2026-12-17-praxis-upstream.md`.

What was moving instead was the gateway itself. It runs under an HPA (`min 1`,
`max 10`, 80% CPU) and it churned across exactly this window: a replica at
`10.128.0.71` had been failing its readiness probe since 05:41:06
(`read timeout`) and **never served a single model request in the run**; the
replica at `10.128.0.63`, carrying 56% of the accelerator traffic, last served at
05:46:20.810; both were deleted at 05:50:01 and 05:50:16, and **traffic resumed
6 s later**. The HPA then scaled 1 → 3 at 05:53 and back to 1 by 06:03. Nothing
restarted, the node reported no pressure, `limited_calls` never moved.

**The 242 seconds were not a timeout.** They are how long it took `.63` to be
deleted. Each hold ended on an external event, to within a second: two on the
client's `curl -m 180`, four on `.63`'s deletion (all four failing within 1.3 ms
of each other, 5.8 s after the delete, 0.1 s before recovery). At the time of the
run Praxis set **no upstream read timeout in any of its four configs** and
`retry: false`, so a dead-but-open connection was permanent — `.71`'s earlier
deletion released nothing, and `.133` was healthy and available throughout
without the pinned clients ever using it. A 30–60 s upstream timeout would have
turned a four-minute whole-path stall into fast `504`s.

**Mitigation is in place and verified (2026-12-17).** The same day, after
proving the gap against a black-holed upstream (no timeout: held forever;
`read_timeout_ms: 3000`: `504` in 3 s), both clusters in
`demo/install/base/config/single.yaml` gained `connection_timeout_ms: 5000`,
`read_timeout_ms: 60000`, `total_connection_timeout_ms: 90000` and a single
retry on `connect_failure`/`reset`. Rolled out to `praxis-single` and checked
live: non-streaming `200` on both branches, 12/12 interleaved streaming requests
clean. `status5xx` is deliberately not retried, so the idle-`500` family below is
still recorded rather than hidden. `min: 2` + a PDB remain open on purpose — they
protect capacity, not a client pinned to a dead endpoint. Detail:
`install/overlays/rhgaudi3s2/evidence/2026-12-17-praxis-upstream.md`.

What it does **not** establish: **why a replica that had served normally until
05:46:20.810 stopped answering while its TCP stayed up.** That is the surviving
question, and it is not reachable from what survives — the gateway pods are gone
and their logs with them. Five of the 16 `500`s and all 4 `502`s fall outside the
one replica log that was collected, so those 9 have no hop attached. Nor a
frequency (one occurrence in one run), nor that it is accelerator-specific rather
than load-correlated: the CPU branch carried ~5% of the traffic and was never
exercised *during* the gap. It also does not join up with the idle-`500` family
recorded in "Traps" — whether they share a cause is unknown.

**What has changed since (2026-12-17).** The unanswerable part was never the
absence of a hypothesis, it was that the evidence died with the pod. Two changes
address that, and one closes the capacity failure that *did* remove the ingress:

- The gateway access log and Authorino's authorization log are now archived off
  the pod (`install/overlays/rhgaudi3s2/podlog-archiver.yaml`, tested against a
  replica deletion), so the next quiet replica will have its log.
- The gateway runs **two** replicas with a PDB (`maxUnavailable: 1`) and a
  `preStop` drain. Measured: 60 s of continuous load across a replica deletion ->
  60/60 `200`, where the same action at 05:50:16 produced 4 x `502`. Caveat: this
  is a single-node cluster, so a full node drain now stops at the second replica
  instead of silently removing the ingress.
- Per-request Authorino counters are **not** obtainable on this build; the CR
  flag sets `--deep-metrics-enabled` but no `auth_server_*` series are exported,
  and `spec.metrics.port` breaks the operator. The archived log pair replaces it.
  Details in `install/overlays/rhgaudi3s2/evidence/2026-12-17-praxis-upstream.md`.

**An earlier note in this file drew the opposite conclusion** — that the requests
never reached the model, argued from vLLM's `Running: N reqs` engine stats going
silent. That was wrong: the engine prints those only while busy, so an engine
that answered in under a second and went idle looks identical to one that
received nothing.

**Error rate over the run:** 10,305 `200` of 10,331 requests (99.75%); 16 `500`
(0.15%, all accelerator, 4 inside the gap); outside the gap, 0.12%.

**Cost:** limitador's counters moved +1,469,351 on `granite` and +31,230 on
`qwen` — **~1.50M tokens**, which reproduces the ~151 and ~56 per-request figures
from the step ramp on an independent run. That is **1.5% of one hour** at the
100M ceiling. Under the old 1M ceiling the soak would have 429'd in cycle 2, and
this gap would not have been visible.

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

### Replicas of the CPU model: why more of them would not have helped

This was the obvious answer for the CPU branch and it was checked before tuning.
(For the accelerator branch the same question has a different answer: there was a
free card and a second replica does help — see section 2.)

- **It does not schedule.** The node had **1,854m of uncommitted CPU request**
  (285,646m of 287,500m at the time); a CPU replica requests 8 cores, so it goes
  `Pending`. Memory is not the constraint (44% requested). Raising a *limit* is
  free; raising a *request* is not. As of 2026-12-16 the uncommitted figure is
  ~3,300m with the accelerator pair running at 1 CPU each.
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
  level, so the honest figure for this harness is **~38–58 rps**. As the note
  below explains, that is a *burst* rate, not a sustained one — the sustained
  figure is 27–31 rps on one replica and ~41 on two (section 2).
- **CPU: 12.6–14.2 rps at 64, and 7.8–23.3 at 128.** The 3× spread at 128 is
  not repeatable behaviour, it is the shared node: the same pod, same config,
  minutes apart. Quote the 64-concurrent band as the stable one, and the 128
  number only with its range.

**These are burst rates, and that was not obvious until 2026-12-16.**
`probe.sh` defaults `REQUESTS` to `CONCURRENCY`, so `probe.sh praxis 128 128 32`
fires **one wave of 128** and divides 128 by the time the wave takes — the table's
49–51 is literally 128 / ~2.6 s, and 58.3 is 128 / 2.2 s. That answers "how fast
does one burst of 128 drain", which is not "how many requests per second this
holds". Sustained at 128 concurrent, the same model on one replica delivered
**30.5 rps** (2026-12-16, fixed 20-second run), a factor of ~1.7 lower: after the
first wave the engine is 16 sequences at a time and everything else queues. Both
numbers are correct; they measure different things. **Any sustained figure in this
document comes from the fixed-duration harness**, not from `probe.sh`'s wave.

**128 is where the measurement stopped, not where the stack stopped.** Two
256-concurrent runs returned 27 and 5 rows, and the load generator
(`deploy/maas-api`, 0.5 CPU / **256 MiB**) was `OOMKilled` with exit 137 and 6
restarts. The client died; the models did not. So:

- No 256-concurrent figure exists for either branch. Anything past 128 needs a
  fatter client pod (raise that deployment's limit, or run the harness from a
  dedicated pod).
- The closest thing to a stack limit at 128: neither engine was pinned to a wall.
  The CPU pod was using ~24 of its 48 cores, and the accelerator's *sustained*
  rate was already flat at 27–31 rps from 16 concurrent onward, so the wall there
  looks like the per-replica batch width (inferred) rather than the hardware — but
  this table's rising numbers are the burst effect described above, not evidence
  of spare capacity.

### The sustained ceiling was the quota; since 2026-12-17 it is the engines

Until 2026-12-17 the 1M token/hour `maas-unlimited` allowance was the real
long-run limit for both branches. At ~132 tokens per request (100 prompt + 32
completion) that was **~7,500 requests/hour ≈ 2.1 rps sustained for an hour**, for
the pool as a whole; at the measured accelerator sustained rate (~41 rps on two
replicas) the hour's tokens were gone in **about 3 minutes**. That is why the
runs above show no 429s — they are shorter than that — and why a long test would
not have behaved like these numbers.

The ceiling is now **100M tokens/hour**, raised on request and left in place. The
same arithmetic turns it into a ceiling that cannot be reached: 100M/hour is
**~210 rps of demo-sized traffic**, and the stack tops out at **39 rps** measured
end to end ("Step ramp"). Full-tilt for a full hour spends **~18M tokens**, about
a fifth of the allowance, so exhausting 100M would take **~5 hours of continuous
maximum load**. Read that as the intended consequence: from here a `429` on this
subscription is a defect, not a budget. The *shape* of the throttle is still real
and still demonstrated — `maas-metered` (120 tokens/minute) remains the way to see
it, see §7.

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
concurrent. **The fall itself did not survive that change.** It was measured as a
wave on the stock binding; 20 s of closed-loop load at each level on the tuned
binding (2026-12-17, "Step ramp") rises at every level to 9.56 rps @64 with no
collapse, and puts the knee at ~32 rather than 16. Read the 3.94 → 2.62 fall
above as a property of the stock binding and of a wave dominated by its slowest
request, not of the CPU branch as deployed today.

### 2. One accelerator replica holds 27–31 rps; two hold ~41

Measured 2026-12-16 with the fixed-duration harness (20 s per run,
`max_tokens=32`, raw TLS endpoint of the workload service, client wall clock).
One replica, `requests.cpu: 4`, the 4-day-old pod:

| concurrency | rps | mean | p95 |
|---|---|---|---|
| 16 | 27.35 | 0.57 s | 1.19 s |
| 64 | 26.08 / 28.88 / 29.42 | 2.01–2.22 s | 2.71–2.99 s |
| 128 | 30.51 | 3.53 s | 4.42 s |

3082 requests, all `200`. Throughput stays inside 26–31 rps across an 8× rise in
concurrency while mean latency rises 6.2× — the replica is **saturated from 16
concurrent onward**, and everything past that is queueing. That is a different
statement from the old "still climbing at 128": see the burst-rate note under
"Peak".

Two replicas, `requests.cpu: 1`, fresh pods:

| concurrency | rps | mean | p95 |
|---|---|---|---|
| 16 | 25.10 | 0.62 s | 1.20 s |
| 64 | 40.75 | 1.44 s | 2.93 s |
| 128 | 41.43 / 41.49 | 2.64 s | 4.51–5.09 s |

**~1.4× for 2× the capacity** — 1.36× at 128 concurrent against the 30.51 rps
single-replica run, and 1.39–1.56× at 64 against the three 26–29 rps singles —
repeatable to 0.06 rps between the two 128 runs. The gain is additive and
uncontended: each pod's solo ceiling (22.4–23.3 and 19.2–19.8 rps at 32
concurrent) sums to the paired figure, the service split work 1714/1698, and the
node stayed at 26–32% CPU throughout. Both are on distinct cards — the node
advertises 8, and an extended resource is allocated exclusively, so two pods each
holding one cannot share a device.

*Inference, not measurement:* the flat shape at one replica is consistent with
`--max-num-seqs=16` being the per-replica ceiling — at 128 concurrent, Little's
law puts ~108 requests in flight against a 16-slot batch. The value was never
varied, so the causal link is not established.

Two things this measurement does **not** explain: the fresh pods top out at
22–24 rps where the 4-day-old pod did 29.5, and their mean time-to-first-token
differs **0.61 s vs 2.24 s** for equal request counts. Per-device variance is the
leading candidate; no experiment isolates device, warm-up, or driver state. It is
why the pair reaches 41 rps and not 44.

Raw record: `install/overlays/rhgaudi3s2/evidence/2026-12-16-accelerator-scaling.md`.

### 3. Praxis is not the bottleneck at any measured load

It delivered 37.7 rps end to end at 128 concurrent (58.3 in an earlier run; both
are single-wave burst figures — see "Peak") and its CPU sat at ~10 millicores. It
is I/O-bound; the default `threads: 2` (the startup log prints `threads=2`; the
config does not set it) is adequate here. Raising it is not the first thing to
try. The ~41 rps sustained figure above is raw-endpoint. The full Praxis path
**was** then measured under sustained load at two replicas on 2026-12-17 ("Step
ramp"): **39.0 rps @64 concurrent**, against 40.75 raw-endpoint at the same level,
so the proxy plus classifier cost ~4% of throughput. One run each. Those numbers
belong to the two-replica `granite-31-8b-maas`, which no longer exists — the
proxy/classifier overhead measurement still holds, the model underneath it
changed.

### 4. The shim and llm-d-sc are not the bottleneck

Shim alone at 64 concurrent: **0.15 s mean, 0.40 s p95, ~130–200 rps** — 3–5× the
accelerator's sustained rate and 10–14× the tuned CPU pool (30–60× the untuned
one, which is where the old "~50×" came from). Its 0.5-CPU limit is ample. llm-d-sc is likewise not exercised (see the
batch-sensitivity caveat below, which is a correctness issue, not throughput).

**Scope that figure before quoting it.** 0.15 s mean is the shim's *own* overhead,
which is what you measure when repeated prompts let the classifier answer from
`LLM_D_SC_CACHE=exact`. With a UUID in every prompt so nothing can be cached, one
classification costs **0.56–0.94 s** and cold-cache capacity is:

| concurrent | wall | throughput | p95 |
|---|---|---|---|
| 16 | 0.41 s | 39.0/s | — |
| 32 | 0.72 s | 44.4/s | 0.70 s |
| 64 | 1.62 s | 39.5/s | 1.61 s |
| 128 | 2.03 s | 63.2/s | 1.97 s |

Measured 2026-12-17 on `agma-spike/classify-shim` poked directly, bypassing
Praxis; full method and caveats in
`install/overlays/rhgaudi3s2/evidence/2026-12-17-hot-tier-scaling.md` §4a. The
conclusion — **neither the shim nor llm-d-sc is the bottleneck** — survives, with
39–63 classifications/s instead of 130–200. A 128-wide burst needs ~2 s of
classifier time, which sat exactly on the old **2 s** selector timeout and is why
the timeout is now **4 s**; with that and the shim's 512-deep accept backlog, the
128-wide burst was re-run clean (512/512 labelled, 0 fall-through, four runs,
two harnesses) — see
`install/overlays/rhgaudi3s2/evidence/2026-12-18-burst-128-rerun.md`. Replicating
`llm-d-sc` would still buy nothing at these rates.

### 5. The gateway is not throughput-limited — it is the reliability limit

At 128 concurrent the `istio-proxy` used ~27 millicores of a 2-CPU limit. But
it is where requests fail: see **Idle 500s** under Traps. Any load test longer
than a few minutes must retry once or it will count Envoy's stale connections
as model errors.

### 6. The node is over-committed on paper, under-used in practice

CPU **requests are 98% of allocatable** (284,200m of 287,500m as of 2026-12-16,
with both accelerator replicas running at `requests.cpu: 1`) and limits 201%.
Actual use is low — the node sat at 26–32% (75–95 of 287 cores) during a
128-concurrent accelerator burst, and the CPU model burst to 21 cores without
throttling. The practical consequence is *variance*: a neighbour's burst moves
this stack's numbers by 1.5–5×, which is exactly what the two CPU runs show (0.6
vs 3.9 rps). Treat any single run as one sample from that distribution. It also
means **any new pod has to be placed in the last ~3 cores of request space**, which
is why the second accelerator replica declares 1 CPU rather than 4.

### 7. The quota is a throttle that looks like a bottleneck

The arithmetic of a token quota, kept because it is the reason the numbers moved
and because `maas-metered` still demonstrates it:

**One accelerator request at `max_tokens=32` bills 132 tokens** (100 prompt + 32
completion). At the measured 38–50 rps burst rate that is ~5,000–6,600 tokens/s ≈
**18–24M tokens/hour**. Under the old **1,000,000 tokens/hour** allowance the key
was exhausted in roughly **2.5–3 minutes** of full-tilt load, and a longer run
returned 429s that look exactly like a stack limit. Read the other way, 1M/hour
was **~7,500 requests/hour ≈ 2.1 rps sustained** — the only rate that fit in an
hour, and below what the stack can do.

That ceiling is **100,000,000 tokens/hour** as of 2026-12-17, so at the measured
39 rps the stack now spends ~18M in an hour and cannot reach the limit at all.
The lesson survives the number: **if a long run starts returning 429s, suspect the
subscription before the stack**, and check which subscription the key names
(`maas-metered` is 120 tokens/minute and is reachable on purpose).

Limitador's own counters corroborate the per-request cost from the server side,
which the client-side arithmetic cannot. Across the 2026-12-17 step ramp,
`authorized_hits` moved by a **near-constant amount per request: ≈56 for the small
CPU prompt and ≈151 for the larger accelerator prompt** — the same order as the
132-token bill, and proportional to prompt length rather than to measured
completion length. *Inference, not a documented unit:* that counter is counting
tokens. On that reading the whole two-branch ramp cost **≈392k tokens, ~0.4% of
the current allowance** — which is what made a 20-minute soak affordable the same
day.

## Tradeoffs

| Choice | You gain | You pay |
|---|---|---|
| `SIMPLE` → CPU | Frees the accelerator for hard prompts; no accelerator request at all | The "simple" path is the **slow** path: 0.9 s tuned (2.19 s stock) vs 0.39 s single, and ~3× less throughput at 32 concurrent (8.4 vs 24.6 rps). The label describes the prompt, not the latency. |
| Four labels → two models (as benchmarked) | One cheap tier, one capable tier; `MEDIUM`/`COMPLEX`/`REASONING` share capacity | No differentiation inside the accelerator tier. **Superseded on `rhgaudi3s2`:** a five-entry map now runs distinct models per tier — the numbers in this file were measured on the two-model shape and are not a measurement of the five-tier one |
| `--max-num-seqs=16` | Bounded memory; predictable batch | Caps concurrency *per replica*; CPU throughput *drops* past it and the accelerator plateaus at 27–31 rps per replica, flat from 16 to 128 concurrent |
| Classifier on CPU, cheap | No accelerator for routing; ~0.15 s per call | Near a decision boundary the label is batch-sensitive (34/26 pool split, below) |
| Two accelerator replicas, one of everything else | Uses the spare card: 27–31 → ~41 rps sustained (~1.4×), additive and uncontended | Both replicas share one node and one failure domain, no PDB; a template change deadlocks the rollout when no card is free; the pod's CPU request drops 4 → 1 to fit, which is below its measured 1–3 cores of use. **Point in time:** this was the `granite-31-8b-maas` pair, which is now one replica; its second card went to `qwen3-14b-maas`, the tier that takes traffic (`install/overlays/rhgaudi3s2/evidence/2026-12-17-hot-tier-scaling.md`) |
| Exact-match classifier cache | Repeated prompts are free and perfectly stable | A load test with repeated prompts measures the cache; numerically identical prompts can hide routing bugs |

## Levers

Exact names as deployed. Two rows were changed and measured (marked **changed**);
the rest are things worth trying, not a record of improvements.

| Lever | Current | What it changes | Cost / risk |
|---|---|---|---|
| `PRAXIS_SEMANTIC_SELECTOR_MAP` | `SIMPLE=…qwen…,else=…granite…` | Which pool a label goes to; a config change, not a rebuild | A wrong map silently sends everything to one pool |
| `PRAXIS_SEMANTIC_SELECTOR_DEFAULT_MODEL` | granite | Where an unavailable classifier lands (degrades *up*) | Costs accelerator capacity when the shim is down |
| `PRAXIS_SEMANTIC_SELECTOR_TIMEOUT` | **4 s** (was 2 s until 2026-12-18) | How long Praxis waits for a label | Lower = more fallbacks under classifier load; 2 s left zero headroom against p95 1.97 s at 128 concurrent |
| Shim accept backlog (`SHIM_BACKLOG`, `request_queue_size`) | **512** (was 5) | Kernel queue depth before a burst's connections are dropped | Too large just delays the drop; 5 was the observed cause of 25 burst requests the shim never saw |
| `runtime.threads` (Praxis) | 2 (default) | Proxy worker threads | Not the current limit; measure after fixing the CPU pool |
| Praxis CPU request/limit | 100m / 2 | Burst room for TLS + proxy | Scheduler pressure on a 98%-committed node |
| Shim replicas / CPU limit | 1 / 500m | Classification throughput | ~10–14× headroom vs the *tuned* CPU pool; ~30–60× vs the untuned one |
| `LLM_D_SC_CACHE` | `exact` | Removes repeat-classification cost | Makes repeated-prompt tests meaningless |
| `RAYON_NUM_THREADS` (llm-d-sc) | 4 | Classifier CPU parallelism | Contends with the rest of the node |
| `--max-num-seqs` (both LLMIS) | 16 | Engine batch width — the named next lever for the CPU pool, and the per-replica ceiling for the accelerator | More KV memory, worse tail latency; **not yet tested** — the accelerator measures 27–31 rps *at* 16, which bounds what the value could add |
| `VLLM_CPU_OMP_THREADS_BIND` (CPU model) | `0-47` (**changed**, was `auto`) | Which cores/NUMA nodes the OpenMP threads pin to; `auto` picks node 0 only — 23 cores. This was the whole CPU wall | 2.4–2.6× measured; memory bind stays on node 0, so half the threads read remote memory |
| CPU model limit | `48` (**changed**, was `32`) | Headroom for the widened binding | Only binds once the binding exceeds 32 cores; limits are over-committed 184% already |
| `--max-model-len` | 4096 | Context ceiling | Memory per sequence |
| `--gpu-memory-utilization` | 0.60 (CPU model) | KV cache size | OOM / preemption if raised blindly |
| `--enforce-eager` (CPU model) | on | Removes graph capture | Turning it off is the only obvious CPU decode lever; untested on this image |
| Subscription `tokenRateLimits` | **100M / 1h** (**changed**, was 1M / 1h) | Removes the quota entirely from the measurement — ~210 rps worth of demo traffic, against a 39 rps stack | Weakens the 429 demo beat — use the metered subscription for that |
| Accelerator replicas | **2** (**changed**, was 1); 8 allocatable, **0 free** | More `granite` throughput: ~1.4×, ~41 rps vs 27–31 sustained, additive and uncontended | Nothing can be added without freeing a card; the second replica only fits once `requests.cpu` drops to 1; a rolling update deadlocks (trap 10) |
| Model `requests.cpu` (accelerator) | **1** (**changed**, was 4); limit still 16 | Room for a second replica on a 98%-requested node — ~3.3 cores of headroom instead of ~0.3 | The request no longer covers measured use (1–3 cores per pod), so under real CPU pressure this pod is throttled first |
| CPU model replicas | 1 | More `qwen` capacity | Needs 8 uncommitted cores (**~3.3 available** → `Pending`) *and* a per-replica bind; `auto` pins every replica to the same 23 cores. See the tuning section |

The highest-value "lever" turned out not to be a knob: **vLLM metrics are
readable, and were wrongly reported as blocked.** Queue depth and TTFT are what
turn the inferences above into measurements, and both come from the model's own
`/metrics` (see trap 7).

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

   **Burst shape, corrected 2026-12-17.** "First request after idle" is too narrow.
   A scheduled check at `16:00Z` took three consecutive failures inside 1.3 s —
   `208 ms` (qwen), `204 ms` (qwen), `211 ms` (granite) — then succeeded on the
   fourth. So the cold window is **wall clock, roughly 1.5 s**, and it swallows
   *every* request that lands inside it, on either model, not only the first. A
   failed call warms nothing, which is why the second and third failed too. The
   practical rule is therefore not "retry once" but "retry until the first 200",
   or wait ~2 s after an idle gap before measuring.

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

   What remains unexplained is narrow and is *not* the hop. `failureMode: deny`
   does not turn an auth failure into a 403 — **it returns a local 500 with this
   exact 23-byte body**, confirmed 2026-12-16 by inducing an auth outage (dropping
   packets to Authorino so the 200 ms budget expires): 6 of 6 requests came back as
   `500` + 23 bytes + empty `response_code_details` + no upstream, 203–216 ms, i.e.
   the same fingerprint as the failures above. A real denial is a `401` with a
   **0-byte** body in 8 ms, so the two shapes are distinct. See
   `install/overlays/rhgaudi3s2/evidence/2026-12-16-authorino-deny.md`. The 500 was
   never evidence against the auth hop, and nothing below needs to explain it.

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
   stronger refutation than the on-record one ("Praxis logged 0 lines", which
   proves nothing at all — Praxis writes no line for a request it answers
   successfully either, so its silence carries no information).

   **The failing call is now observed, 2026-12-17, and it is the shim's 200 ms
   budget expiring.** The location was already established by elimination in the
   Dec 16 record; what that record said it could not do was observe the RPC
   itself, because Authorino exposed no per-request metric. A full 20-attempt probe
   with the gateway and Authorino logs archived off the pod failed 5 of 20, so the
   call could be read instead of inferred. One request id ties three records
   together: the gateway's local reply (`500`, 23 bytes, 206 ms, `UPSTREAM_HOST:
   -` -- no upstream ever contacted), Authorino's `"authorized":false,
   "response":"UNAVAILABLE", "object":{"code":14}` for the same id, and the shim's
   `gRPC status code is not OK`.

   **The ordering is the finding.** The shim's error lands **3.7 ms before**
   Authorino writes its response. So `code 14` is Authorino recording a call the
   shim had already abandoned at the budget -- *not* an independent report that the
   auth service was unreachable. Both pods are on one node, so the clocks agree.

   Measured across the whole archived window (172 paired authorizations, one
   Authorino pod, 07:00–14:00Z):

   | | authorization latency |
   |---|---|
   | 161 `OK` | 4.8 min, **7.9 median**, 58.9 p90, 178.5 p99, **192.1 max** |
   | 11 `UNAVAILABLE` | **192.8–208.2 ms** |

   The ranges do not overlap and the slowest success sits 0.7 ms under the fastest
   failure: a ceiling, not a random error. So the auth call eats its whole budget
   on the calls that do not finish in time, the shim fails closed, and no model is
   contacted. It is not a model warm-up and not the missing upstream timeout.

   **Why the earlier rates disagreed: the path is fast warm and slow cold.** In the
   probe's window all 26 authorizations rode a single client connection. A
   six-request burst measured 31.8, 8.2, 14.0, 8.5, 6.6, 7.2 ms; first calls after
   105 s of quiet measured 33.9–159.0 ms; the five failures were that same post-idle
   population pushed past 200 ms. Idleness is therefore a penalty of tens to ~160 ms
   against a 200 ms budget, not a coin flip — and the rate follows the cadence:
   **11 in 172 (6.4%)** over seven hours, **5 in 20** on the 105 s probe, ~0.15% of
   a soak. A previous version of this note read "1 in 70" from a partial window;
   that figure is retired.

   **The hop is resolved, and it is Praxis's outbound call.** The probe pod's IP
   appears in *zero* gateway lines; each probe attempt appears exactly once, as the
   Praxis→model request (`X-Forwarded-For` `10.128.0.229`, upstream cluster
   `qwen25-3b`). The authority reads `praxis-single…:8080` on the successes too,
   because Praxis forwards the incoming `Host` header -- so the authority was never
   evidence about the hop.

   **The scheduled check has been absorbing the failure.** `praxis-e2e` (`*/30`)
   opens with a warm-up call precisely because of this fault; in the archive, six of
   the eleven `UNAVAILABLE` events fall on `:00`/`:30` boundaries, each the first
   authorization of its burst and each followed by `OK`s seconds later. The check
   passes because the failure is spent on the throwaway call.

   **What goes cold is now measured (2026-12-18): Authorino's pooled
   connection to `maas-api`, not Authorino's auth logic.** That candidate — the
   AuthConfigs' downstream call to
   `https://maas-api.redhat-ai-gateway-infra.svc.cluster.local:8443/internal/v1/api-keys/validate`
   — was right. Watched as established sockets in `/proc/net/tcp`, the connection
   survives 26–34 s of idle (3 reps at 1 s resolution, two >34 s and one closing
   between 25 s and 26 s) and then must be re-dialled; outcome by protocol is 2
   failures in 23 re-dial events (~8.7%) against 0 in 16 reuses. `maas-api` logs
   nothing for the failing call, so the cost is the connect + TLS before the
   request is written, and warm the same two calls take 0–3 ms — which is why
   this is the ~100+ ms the candidate predicted. A measurement caveat that cost
   one wrong conclusion: Authorino issues the two calls in parallel, so it holds
   two connections and a single local port is not a stable identity; a port
   change is *not* proof of a re-dial. Count sockets and outcomes, not ports.
   Nothing else in the paragraph above changed: the response object still does
   not name the evaluator, and no `timeout` is exposed in the AuthPolicy,
   AuthConfigs, EnvoyFilters or `maas-api` env, so the 200 ms is still not
   tunable through any object found.

   **Mitigation, running since 2026-12-18: `base/deploy-keepalive.yaml`.** One
   request every 10 s through `praxis-single` (so it traverses the whole cold
   path without holding a credential), `max_tokens: 1`, with a prompt chosen to
   classify SIMPLE so it lands on the CPU 3B and no Gaudi card is occupied. A
   CronJob cannot do this — one minute exceeds the entire measured lifetime, so
   every run would re-dial cold, the very operation that fails. Verified with 50
   user samples at 30 s idle: 50/50 `200`, 0 with the 23-byte body (p ≈ 0.011
   against the 8.7% pre-fix rate), and 0 non-`200` in 150 keepalive ticks. This is
   a mitigation, not an upstream fix: a request landing between a connection
   dying and the next tick still takes the cold path.
   `install/overlays/rhgaudi3s2/evidence/2026-12-18-idle-500-root-cause.md`.

   Full evidence:
   `install/overlays/rhgaudi3s2/evidence/2026-12-17-idle-500-trigger.md`.

   **No per-request Authorino counter exists on this build — tested, not assumed.**
   `spec.metrics.deep: true` applies and sets `--deep-metrics-enabled`, and
   `:8080/metrics` still exports only `controller_runtime_*`, `go_*`, `process_*`:
   zero `auth_server_*` series, before and after driving a request through.
   `spec.metrics.port` breaks the operator outright (`Duplicate value: "http"` on
   `authorino-controller-metrics`, CR `Ready=False`). The flag's help text says
   deep metrics are exported "when requested in the AuthConfig", and `v1beta2` and
   `v1beta3` AuthConfigs have no `metrics` field — so it cannot be requested. The
   archived log pair is the substitute and it was sufficient.

   **Why a 500 rather than a 403 is answered**
   (2026-12-16, later the same day): `deny` *is* a local 500 — an induced auth
   outage returned 6 of 6 as `500` + the same 23 bytes + no upstream, 203–216 ms,
   while a genuine denial is a `401` with a 0-byte body in 8 ms. Evidence:
   `install/overlays/rhgaudi3s2/evidence/2026-12-16-authorino-deny.md`.

   Practical rules, unchanged: **always warm up and retry a 500 once**, and never
   read a bare 23-byte 500 as the model failing under load. One addition since
   the keepalive exists: any burst count taken from the shim log must subtract
   `classified chars=25 …` lines, which are keepalive ticks, not test traffic.

   Raw material, verbatim, including what it does *not* establish:
   `install/overlays/rhgaudi3s2/evidence/2026-12-16-idle-500.md` (the original
   record, whose "Praxis logged no request" inference is retired there and in the
   newer file) and
   `install/overlays/rhgaudi3s2/evidence/2026-12-17-idle-500-trigger.md` (the
   correlation above, with the retired inference spelled out).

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

2. **Quota, not capacity.** The ceiling is 100M tokens/hour as of 2026-12-17, so
   the stack (~18M/hour at 39 rps) cannot reach it; a 429 in a long run is now
   the subscription named by the key, not the stack. Before that date it was 1M,
   i.e. ~2.5–3 minutes at 38–50 rps. Check which subscription the key names.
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
6. **Run-to-run variance of 1.5–5×** on a shared, 98%-requested node. Report
   ranges and shapes, and re-run the control.
7. **vLLM metrics *are* reachable — an earlier version of this trap was wrong.**
   It said `/metrics` was blocked and the model side was black box "by
   necessity". It is not: `ai-models` has no NetworkPolicy, so from any
   `agma-spike` pod the endpoint answers on the same TLS port as the API —
   `curl -sk https://<podIP>:8000/metrics` (plaintext gives
   `curl: (52) Empty reply from server`). That is where
   `vllm:time_to_first_token_seconds{_sum,_count}`,
   `vllm:num_requests_running/waiting`, `vllm:request_success_total` and the
   token counters in section 2 came from. A 15 s scrape is enough to read them.
   What is still missing is *history* — there is no ServiceMonitor, so a
   post-hoc question needs a scrape during the run or a side channel. The
   gateway's own `/metrics` (see `install/README.md`) covers selector decisions
   and latency, not the model's queue.

8. **The model CR owns the Deployment; scaling it directly is reverted.** `oc
   scale deploy/granite-31-8b-maas-kserve` goes back to its previous replica
   count within ~2 minutes, and the event stream says who did it:
   `llminferenceservice/granite-31-8b-maas  Updated v1.Deployment
   ai-models/granite-31-8b-maas-kserve`. The supported knobs are the CR's
   `spec.replicas` and `spec.template.containers[*]`; nothing else survives.

9. **A merge patch on `spec.template.containers` erases the container.** `oc
   patch --type=merge`, or a kustomize `patches:` entry without a merge key,
   *replaces the whole list*. Patching only the CPU request therefore dropped
   `image`, `args`, and the `habana.ai/gaudi` request; the pod scheduled with no
   accelerator and crash-looped with
   `RuntimeError: Failed to infer device type`. Use JSON6902 (a bare list of ops)
   so one field changes.

10. **Rolling out a template change deadlocks.** The Deployment is
    `RollingUpdate` with `maxSurge: 25%`, so 2 replicas surge to **3** pods before
    any is removed — three cards transiently against one free, and both old and
    new pods sit `Pending`. The CRD has no `strategy` field, so this cannot be
    tuned through the supported surface. Measured cost of clearing it by deleting
    the pods: **~6.5 minutes with no granite path** (16:06:03 → 16:12:43 on
    2026-12-16), which happened to be harmless only because the CronJob was
    suspended. Before any template change, decide whether you are willing to take
    that outage.

11. **Stale ReplicaSets keep holding cards and CPU.** A leftover ReplicaSet from a
    bad template keeps its pods' requests alive, and newly created pods are then
    refused with `0/1 nodes are available: 1 Insufficient cpu` — even though a
    card looks free. Garbage collection does not clean up while the pods are
    `Pending`; delete the stale ReplicaSets explicitly.

12. **A fresh replica is not usable for ~5 minutes, and it restarts once.** `main`
    exits 1 with `huggingface_hub.errors.HFValidationError: ... '/mnt/models'`
    because the modelcar sidecar has not finished writing when vLLM starts; the
    restart recovers it. Pre-existing, unrelated to load, but it means "scale up
    and immediately test" measures a crash loop. Related trap: `oc logs
    deploy/<name>` picks a pod non-deterministically during a rollout and can
    read the *terminating* pod's old log — resolve the pod name first.

13. **Per-device performance varies by up to 3.7×.** Two replicas on two devices,
    equal request counts (1714/1698), mean time-to-first-token **0.61 s vs
    2.24 s**, and their solo throughput ceilings differed 22.4–23.3 vs 19.2–19.8
    rps. Fresh pods also topped out lower than a 4-day-old one (22–24 vs 29.5).
    Never compare two runs without noting which pod and device served them, and
    do not read a 20% swing as a config effect without checking that first.

## What this does not claim

- No p95 at production load, no throughput guarantee, no capacity plan.
- One node, **two replicas of the accelerator model** and one of everything else,
  one tenant, 32 output tokens per request.
- The accelerator's **sustained** ceiling is 27–31 rps at one replica and ~41 rps
  at two, both flat at 128 concurrent. **128 is the highest level measured** —
  nothing above it is claimed, and whether ~41 is the pair's ceiling or just the
  next plateau is untested. The older 38–58 rps band was single-wave burst rate,
  not sustained throughput (see "Peak").
- **Why the fresh pods are slower per replica** (22–24 vs 29.5 rps) and why their
  TTFTs differ 3.7× is unknown. Per-device variance is a candidate, not a
  measurement; nothing here isolates device, warm-up, or driver state.
- **Two replicas are not redundancy.** Both live on one node, in one failure
  domain, with no PDB. The gain is throughput only.
- **The full Praxis path was not re-measured at ~41 rps.** The sustained figures
  come from the raw model endpoint; the last end-to-end Praxis numbers are the
  single-wave bursts in "Peak".
- `--max-num-seqs` and `--enforce-eager` are suggested levers; they were **not**
  changed or measured. The CPU gain above came from binding and quota only.
- The tuned CPU curve is still three runs on a shared node, and it is not
  monotonic (64 beat 32). That inversion is unexplained, not a feature.
- Memory remains bound to NUMA node 0 while threads span nodes 0–1. The remote-
  memory cost was not removed, only lived with.
- The idle-500 **emitter and mechanism are identified** (Kuadrant's WASM shim in
  the gateway Envoy, its `auth-service` RPC to Authorino expiring the 200 ms
  budget): the archived pair shows successful authorizations topping out at
  192.1 ms while every failure lands 192.8–208.2 ms, with the shim's error logged
  3.7 ms before Authorino's `code 14`. The five failures produced **no** increment
  in Limitador's per-route `authorized_calls` while all successes did. The 500
  **is** what `failureMode: deny` returns — confirmed 2026-12-16 by inducing the
  outage (6 of 6 requests, same 23-byte body, no upstream) — so it is fail-closed
  working, not a misconfiguration. What is **not** known is what goes cold inside
  the auth path; the cost is measurable though: single-digit milliseconds warm,
  tens to ~160 ms after ~80–105 s of quiet, occasionally past the budget. The rate
  follows the cadence — 11 in 172 (6.4%) over a seven-hour archive, 5 in 20 on a
  105 s probe, ~0.15% of a soak — and the scheduled `praxis-e2e` check has been
  spending the failure on its own warm-up every 30 minutes. Ruled out: the model,
  the client's TCP connection, the `ext_proc` hop, and worker selection.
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
