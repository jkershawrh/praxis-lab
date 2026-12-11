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

A separate run added a third path for the same weights: `qwen25-3b-maas`
(the `LLMInferenceService` MaaS can onboard) called directly at its pod
Service, and called through `maas-default-gateway` with an API key, so the
request passes Istio, Authorino, Limitador and token accounting. `qwen25-3b-cpu`
is the same 3B weights behind the plain KServe path and is the reference.

Interleaved, one warm-up round discarded, 5 measured rounds each:

| Path | TTFT (ms, median) | Total for 64 tok (s) | Decode (tok/s) |
|---|---|---|---|
| `qwen25-3b-cpu` direct KServe ISVC | 1027 | 14.30 | 4.8 |
| `qwen25-3b-maas` direct pod | 1060 | 15.73 | 4.6 |
| `qwen25-3b-maas` via MaaS gateway | 556 | 15.53 | 4.3 |

TTFT on this CPU pool is noisy enough that the ordering above means nothing —
the direct path "won" the median here and lost it in the next table. Decode
throughput is the stable part: 4.3–4.8 tok/s on all three paths.

To measure the hop instead of the noise, a dedicated A/B ran 10 paired probes
(8 completion tokens each, so a probe is almost pure TTFT), alternating which
path went first:

| | median (ms) | min | max |
|---|---|---|---|
| direct pod | 524 | 358 | 644 |
| MaaS gateway | 395 | 348 | 1031 |
| **paired delta (gateway − direct)** | **−2** | −282 | +522 |

The paired delta is the only number that matters: **the gateway adds no TTFT
that is distinguishable from run-to-run noise on this pool.** A ±500 ms spread
against a ~400–1000 ms TTFT is not a measurement of a 1 ms effect; it is a
measurement of a shared, contended CPU node.

What this does *not* say: the gateway is cheap under load. All of this is
single-request. Authorino, Limitador and the token counter are untested under
concurrency, and Limitador's own CPU limit is the same kind of thing that kept
the Kuadrant operator crash-looping (see `maas-enablement-investigation.md`).



- **No concurrency.** One request at a time. Nothing here predicts throughput
  under load, batching behaviour, or where the accelerator pool saturates.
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
