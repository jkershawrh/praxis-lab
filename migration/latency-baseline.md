# Latency baseline: ai-models pool

Measured 2026-12-11 on `rhgaudi3s2`, after the accelerator pool finished
warming and every InferenceService reported `READY=True`. Nothing else was
serving traffic during the run.

The question this answers is the plain one: **what does a token actually cost
in wall-clock time on the models we just stood up?**

## Method

`latency-baseline.py` (in this directory, stdlib only) was piped into a
predictor pod and run there, because every predictor Service is headless:

```
oc exec -i -n ai-models <pod> -c kserve-container -- python3 -u - < latency-baseline.py
```

Per model:

- one fixed prompt, `temperature=0`, `max_tokens=64`
- `stream=true` with `stream_options.include_usage`, so token counts are the
  server's own, not a guess from chunk counts
- 3 runs, medians reported; TTFT is the wall time to the first non-empty
  `delta.content` chunk
- decode tok/s = `completion_tokens / (total - ttft)`. This deliberately
  excludes prefill, so it is a decode number, not an end-to-end number.

The MaaS section at the end uses a different harness for a different question:
it runs from an idle client pod in `ai-models` and calls each URL in turn, so the
client never competes with the server for CPU.

## Results

| Model | Pool | TTFT (ms) | Total for 64 tok (s) | Decode (tok/s) |
|---|---|---|---|---|
| `qwen3-14b` | accelerator | 85 | 0.92 | 77.8 |
| `granite-31-8b-accel` | accelerator | 59 | 0.80 | 90.9 |
| `llama-31-8b-accel` | accelerator | 29 | 0.62 | 109.1 |
| `qwen25-3b-cpu` | CPU | 373 | 14.30 | 4.6 |
| `granite-31-8b-cpu` | CPU | 755 | 26.29 | 2.5 |

Per-run spread, because a single number would overstate the precision:

| Model | TTFT runs (ms) | Decode runs (tok/s) |
|---|---|---|
| `qwen3-14b` | 108, 85, 39 | 77.8, 76.9, 84.1 |
| `granite-31-8b-accel` | 216, 59, 50 | 104.9, 86.0, 90.9 |
| `llama-31-8b-accel` | 164, 29, 27 | 71.9, 109.1, 119.5 |
| `qwen25-3b-cpu` | 487, 372, 373 | 4.6, 4.3, 4.8 |
| `granite-31-8b-cpu` | 1366, 755, 745 | 2.5, 2.7, 2.5 |

## What it shows

**The accelerator/CPU gap is about 36x on decode, holding weights constant.**
`granite-31-8b-accel` and `granite-31-8b-cpu` serve the *same* modelcar
weights, so that pair isolates the hardware: 90.9 vs 2.5 tok/s. TTFT differs by
about 13x over the same pair.

`qwen3-14b` is the largest accelerator model and is *not* the fastest — it is
slower than both 8B accelerator models — which is what you would expect from a
14B model against 8B ones, and is a useful sanity check that the numbers track
something real rather than a broken harness.

The first run of each accelerator model is clearly slower on TTFT (216, 164,
108 ms) than the second and third. That is cold KV cache and cold caches in the
serving path, not a stable property of the model. The CPU models show the same
shape, weaker.

**CPU decode rates here are single-stream numbers with a 32-core CPU limit.**
They are not a verdict on the CPU pool's capacity: CPU boxes serve many
concurrent cheap requests well, and that is exactly the job the map gives
`qwen25-3b-cpu` (the `SIMPLE` branch). What these numbers do mean is that
routing a latency-sensitive or long-generation request to the CPU pool will
hurt, visibly.

## The MaaS hop: what the gateway costs

Two models are MaaS-onboarded, one per pool: `qwen25-3b-maas` (CPU, same weights
as `qwen25-3b-cpu`) and `granite-31-8b-maas` (accelerator, same modelcar and
accelerator image as `granite-31-8b-accel`). Each is measured on three paths:
the plain-KServe reference ISVC, the MaaS workload's pod Service directly, and
`https://<gateway>/ai-models/<model>` with an API key — so the request crosses
Istio, Authorino, Limitador and token accounting.

All numbers below were taken from a **neutral client pod** (`bench-client`, idle
`sleep`), not from inside a model pod. That distinction matters: the earlier
version of this section measured from inside the model pod, where client and
server share a CPU cgroup, and produced a "the gateway costs nothing (−2 ms)"
result that did not reproduce.

Accelerator pair, 64 completion tokens, streaming, 1 warm-up + 5 interleaved
rounds:

| Path | TTFT (ms, median) | Total for 64 tok (s) | Decode (tok/s) |
|---|---|---|---|
| `granite-31-8b-accel` direct KServe ISVC | 42 | 0.71 | 95.5 |
| `granite-31-8b-maas` direct pod | 52 | 0.64 | 106.8 |
| `granite-31-8b-maas` via MaaS gateway | 67 | 0.67 | 110.1 |

Decode throughput is identical within spread on all three paths: **the gateway
does not slow token generation.** TTFT differences of 10–25 ms at this length
are prefill noise, not a cost.

To measure the hop rather than the noise, the harness calls the *same direct URL
twice* per round (`pod_a`, `pod_b`) as a control, and rotates arm order.
`max_tokens=1`, 20 rounds, 18 measured:

| | TTFT median (ms) | p10 | p90 |
|---|---|---|---|
| `pod_a` (direct) | 28 | 22 | 38 |
| `pod_b` (direct, same URL) | 28 | 23 | 64 |
| gateway | 46 | 39 | 56 |

| | median (ms) | min | max |
|---|---|---|---|
| control delta `pod_b − pod_a` | **−0** | −12 | +36 |
| **gateway delta `gw − mean(pod_a,pod_b)`** | **+19** | −45 | +36 |

So the honest number is **+19 ms at the median, against a ±20–35 ms noise
floor** — small enough that no client would notice, and not so small that "zero"
would be truthful.

The same control on the CPU model resolves nothing:

| Arm | TTFT median (ms) |
|---|---|
| `pod_a` | 458 |
| `pod_b` | 430 |
| gateway | 491 |
| control delta | −50 (−143…+310) |
| gateway delta | +55 (−227…+272) |

A 300 ms noise floor against a ~55 ms candidate effect, on a model whose TTFT is
~450 ms because it is CPU-bound, means **this pool cannot measure the hop at
all**. That is a statement about the CPU pool, not a claim about the gateway.

Across later loops, 40/40 granite gateway chats and 20/20 qwen gateway chats
returned 200 (granite p50 55 ms / p95 205 ms at 1 token; qwen p50 347 /
p95 846). The one exception is an intermittent 23-byte 500 that is bounded to
the Kuadrant wasm stage and documented in `maas-enablement-investigation.md`
(Step 16).

## Concurrency: throughput above one request

Everything above is single-stream. The other half of the question is what the
pool does when requests arrive together, and that is answerable without a load
generator: the MaaS onboarding runs `--max-num-seqs=16`, so 16 is the ceiling a
single replica can serve at once.

`concurrency-sweep.py` (in this directory, stdlib only) fires 32 requests at a
fixed concurrency against the MaaS gateway — `granite-31-8b-maas`, 32 generated
tokens each, `temperature=0` — from the same idle in-cluster client, and reports
wall time and per-request latency:

| Concurrency | Wall (s) | Requests | Errors | p50 (ms) | p95 (ms) | Aggregate tok/s |
|---|---|---|---|---|---|---|
| 1 | 12.04 | 32 | 0 | 345 | 677 | 77 |
| 2 | 6.91 | 32 | 0 | 360 | 886 | 134 |
| 4 | 3.22 | 32 | 0 | 397 | 434 | 288 |
| 8 | 2.33 | 32 | 0 | 436 | 1051 | 398 |
| 16 | 1.25 | 32 | 0 | 638 | 676 | **742** |

Three things follow, one of them a caveat:

- **Throughput scales close to linearly up to the batch limit.** 742 tok/s at 16
  concurrent against 77 at 1 is **9.6x**. That is continuous batching doing its
  job, and it is the number a single-stream CPU measurement cannot show.
- **Per-request latency pays for it.** p50 rises 345 → 638 ms (1.8x) as requests
  queue for a slot — the ordinary throughput/latency trade, and small enough
  that a 16-wide deployment still answers in well under a second at the median.
- **No errors at any level.** The Kuadrant stack (auth, API-key validation,
  metering) survived every concurrency the pool can generate, which is real
  evidence against "the gateway only works at one request at a time".

The p95 column is the 31st of 32 samples, so it is near-max and visibly noisy
(1051 ms at conc 8, 676 ms at conc 16); the medians are the stable numbers. This
is also a **short burst**, not a soak: single replica, single model, 32 requests
per level, nothing above 16 concurrent. A second replica would be needed to go
higher, and the node is at 97% CPU-requested, so that is a scheduling question
before it is a benchmark.

What this does *not* say: that the gateway is free. The sweep covers throughput
for one model under one burst; Authorino, Limitador and the token counter are
still unmeasured as *bottlenecks*, and Limitador's own CPU limit is the same kind
of thing that kept the Kuadrant operator crash-looping (see
`maas-enablement-investigation.md`).

## What it does not show

- **No sustained load, and no mixed-model concurrency.** The sweep above is a
  32-request burst per level, one model, one replica. No soak, nothing above 16
  concurrent (`max-num-seqs`), and no traffic split across the two pools, so
  Authorino/Limitador are not ruled out as bottlenecks under real traffic.
- **No long prompts.** One short prompt only; prefill cost at realistic context
  lengths is unmeasured.
- **No quality judgement.** These are timings, not evaluations.
- **No cross-node variance.** Everything ran on whichever nodes the pods
  landed on. Another node or a busier cluster will differ.
- **Not a benchmark of the accelerator hardware.** These are the numbers for
  *our* deployment with *our* limits and flags; they say nothing about the
  ceiling of the hardware itself.

## Implication for the routing map

The cross-pool gap is the whole premise of the demo, and it is real and large.
It also means the demo is honest only if it keeps the mapping cheap-and-good
rather than pretending the two pools are interchangeable: `qwen25-3b-cpu` is a
capacity play (4.6 tok/s, still seconds-not-minutes for short answers), while
the accelerator pool is the default precisely because it is ~20-36x faster on
the same work.
