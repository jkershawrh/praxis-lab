# The hot tier's second card: measured, not assumed

**Date:** 2026-12-17 (evening) · **Host:** `rhgaudi3s2` · **Model:**
`ai-models/qwen3-14b-maas` · **Question:** the fallback's second replica was
dropped (`granite-31-8b-maas` 2 → 1) and its card spent on a second replica of
the 14B. Does that card buy throughput, and how much?

**Short answer:** at the concurrency this node actually serves it buys **~10%**.
It buys a factor of two only above 32 concurrent requests, because 32 is one
engine's batch limit. The card is not wasted, but it is not the doubling the
change was *justified* by in advance — the pre-change reasoning said "more for
the node" without a number, and this is the number.

## 1. What changed

| | before | after |
|---|---|---|
| `granite-31-8b-maas` | 2 replicas, 2 cards | **1 replica, 1 card** |
| `qwen3-14b-maas` | 1 replica, 1 card | **2 replicas, 2 cards** |
| cards held | 5 of 8 | **5 of 8** |
| CPU requests | — | **+1 core** (granite returns 1, the 14B's second pod takes 2) |
| memory requests | — | **net zero** (32Gi out, 32Gi in) |

Applied declaratively through `oc apply -k demo/install/overlays/rhgaudi3s2`
(`granite-scale.yaml`, `models-qwen3-14b.yaml`); before applying, `oc diff -k`
showed exactly two lines, both `replicas`, and after both trees were back to
**0 changed lines**. Both replicas mount the same NFS-backed
`ReadWriteOnce` claim (`qwen3-14b-model`, 45Gi), which is legal on this
single-node cluster.

The second pod took **~6.5 minutes** to be Ready — 45Gi of weights over NFS,
the same as the first pod's original start. During that window one replica
served the whole tier, which is the honest cost of the change: not an outage,
but reduced capacity for ~7 minutes.

## 2. How it was measured

Client → Praxis (`svc/praxis-single`, port-forward 18080) → MaaS gateway → model,
so the number includes the router and the classifier, not a raw endpoint. No
pod-level port-forward: it fails on these pods (`http=000`).

Protocol, identical in both arms:

- **3 warm-up requests** (64 tokens), discarded. Without these the first tokens
  after an idle window pay graph-capture and prefix-cache costs.
- **Single stream:** one request, `max_tokens=1000`, to compare against the
  59–62 tok/s single-stream figure already in
  `2026-12-17-14b-and-thinking-30b.md`.
- **Aggregate:** 4 waves of **32 concurrent** requests, `max_tokens=128` each,
  fresh prompt per request (the shim's `LLM_D_SC_CACHE=exact` would otherwise
  answer repeats from memory). Throughput is the client's own count,
  `completion_tokens ÷ wall clock`.
- One retry on HTTP 500, because the idle-500 is a known ~1-in-6 artifact of
  the first request after a gap.

Each arm was reached by patching `llmisvc/qwen3-14b-maas` and waiting for the
Deployment to report its wanted ready count, so neither arm ran against a
partially-started deployment.

## 3. The result — one card versus two, cache-cold

This is the measured answer. One script, two settled deployments, a UUID in every
prompt so the classifier's `exact` cache could not answer any request in either
arm, per-request latency percentiles so one straggler cannot masquerade as a
throughput collapse.

| in flight | 1 replica | 2 replicas | gain |
|---|---|---|---|
| **32** | 909.5 tok/s · 4.50 s | **1155.0 tok/s** · 3.55 s | 1.27× |
| **64** | 1041.1 tok/s · 7.87 s | **1232.1 tok/s** · 6.65 s | 1.18× |
| **128** | 1112.8 tok/s · 14.72 s | **2047.0 tok/s** · 8.00 s | **1.84×** |

Per-request latency, which is what a group actually feels:

| in flight | 1 replica p50 / p95 | 2 replicas p50 / p95 |
|---|---|---|
| 32 | 4.30 s / 4.48 s | **3.38 s / 3.53 s** |
| 64 | 4.57 s / 7.85 s | **4.07 s / 4.25 s** |
| 128 | 10.76 s / 14.64 s | **5.59 s / 7.93 s** |

**The card's value is at 128, and it is 1.84×, not 1.10×.** It also halves p50
latency there (10.76 → 5.59 s), because 128 requests fit four batches on one
engine and two on the other.

Single-card throughput plateaus at **~1.1k tok/s**: 910 → 1041 → 1113 tok/s for
32 → 64 → 128 concurrent, i.e. **+14% then +7% for 3.3× the latency**. Two cards
plateau near **2.05k**, which is ~1.85 × that — close to linear, which is what you
expect once both engines are above their batch cap.

**One honest defect in this table.** The 128-concurrent arm on two replicas
misrouted **25 of its 128 requests** (arithmetic in §3b) to the single-replica 8B.
Throughput counts tokens regardless of which model produced them, so the number
is still end-to-end-honest, but it is not a clean two-card measurement — if
anything it is pessimistic, since a quarter of the traffic was served by the
slower model.

**Numbers from earlier in the session, now superseded.** Four 32-parallel waves
taken before this A/B gave 680 / 772 / 979 / 1086 tok/s on two replicas, and a
first ladder reported 2049 tok/s at 128. The 680–1086 readings were produced by
three ad-hoc snippets, one immediately after a pod became Ready, none with the
same warm-up; they are replaced above. The 2049, by contrast, is **confirmed**:
the clean re-run measured 2047.0 tok/s in 8.00 s, which is the same number to
three digits — so the cache defect in §3a did not manufacture that gap, and the
suspicion that it did was wrong.

## 3a. The harness defect that produced the first version of this table

The first version of this A/B was **not a valid A/B**, and the reason generalises
to anyone benchmarking this stack. The *classifier* caches results by exact prompt
(`LLM_D_SC_CACHE=exact` on `bakeoff-llm-d-sc` — not on the shim, which has no
cache and logs a line for every request it serves), and the wave generator built
prompts as `"Explain concept %d wave %d..."`. Phase 2 ran the *same strings* as
phase 1, so every request in the two-replica arm was answered from that cache
while every request in the one-replica arm paid a real 0.6–0.9 s inference.

The traffic still traversed Praxis → shim → `llm-d-sc` in both arms; what the
cache removes is the inference. With a warm cache a 128-request burst costs ~0
classifier time; cold it costs ~2 s (measured directly in §4a — and note that an
earlier draft of this section said "~43 s of queueing at ~3 classifications/s",
which was wrong: that 3/s came from averaging shim log lines over a whole minute
that was mostly idle, not from the burst itself).

Two consequences:

- The two-replica arm got roughly a free second of classification per wave and
  still only measured +10.5% at 32. Treated as an upper bound, that is consistent
  with "a second card adds little at 32 concurrent" — but it is not the
  measurement that proves it. The clean re-run in §3 says 1.27× at 32, so the
  contaminated measurement undersold the card even at the level where it matters
  least.
- The first ladder run had the same defect one level deeper: prompts were
  generated per concurrency level as `i in range(n)`, so the 32-prompt set was a
  *prefix* of the 64-prompt set, and both were a prefix of the 128-prompt set.
  It reported 2049 tok/s at 128 concurrent on two replicas against a 182 s
  collapse on one. **The 2049 was right and the 182 s was the artifact** — the
  clean re-run reproduces 2047 tok/s, and its one-replica arm finished the same
  128 requests in 14.72 s rather than 182 s. The 182 s was one request hanging to
  the 180 s read timeout while `total_tokens ÷ max_wall` turned that single
  straggler into an apparent 89 tok/s collapse.

This is the third instance of the same class of error in this workstream (a probe
that measured a terminating pod, a prompt the shim could answer from cache, and
now a concurrency ladder that reuses prompts across arms). The general rule the
mistakes share: **any measurement whose setup is reused across arms silently
measures the warming, not the change.**

Every number in §4 and later comes from a re-run with a UUID in each prompt, so
no request could hit the cache, and reports per-request p50/p95 latency so a
single straggler cannot be mistaken for a throughput collapse.

## 3b. How many requests silently took the slow path

A selector failure is invisible in the response: Praxis logs a warning and sends
the request to the map's `else` target, the single-replica 8B. The check is
arithmetic, not guesswork — the shim logs one line per request it receives, so a
shortfall in its log is exactly the number of requests that never got a label.

For the two-replica arm's heavy minute (nothing else of mine was running):

```
requests in the 64 + 128 waves      192
shim classifications logged          167
shortfall                             25
praxis "selector call failed" lines    25   (all at 04:08:10-11)
```

**25 = 25.** Every selector failure is a request the shim never saw, and they all
land in a two-second window at burst start. So the misroute rate at 128
concurrent is **~20%**, not a rounding error, and it is concentrated at the
instant the burst opens rather than spread through it.

It is also **not stable**: the one-replica arm's 128 wave, in a window where my
own direct classifier test overlapped it, produced only **2** failures at
04:00:05. Two runs at the same concurrency, 1.6% and 20%. That variance is the
reason this defect is worth fixing rather than tolerating: a group cannot tell
from a slow answer whether it got the 14B or the 8B, and the rate depends on
timing they do not control.

## 4. Why 32 concurrent cannot show the card's value

The engine is capped at 32 sequences, and 32 concurrent requests therefore fit
in **one** batch on **one** card. The second engine sees ~16 of them and adds
efficiency, not capacity.

Live engine arguments on both pods:

```
--max-model-len=16384
--max-num-seqs=32
```

Startup line, same pod:

```
GPU KV cache size: 536,960 tokens
Maximum concurrency for 16,384 tokens per request: 32.77x
```

So 32 is the *KV* capacity for **full-length** requests — and the cap was set to
match it, which is why it is 32 and not 64:

```
536,960 / 16,384 = 32.77
```

That is the reason a card cannot simply be traded for a bigger batch on one
card: at 16k context the pool holds 32.7 sequences, full stop.

**But at short sequences the pool is almost empty.** From the one-replica arm,
with 32 requests of 128 tokens in flight:

```
Avg prompt throughput: 114.2 tokens/s, Avg generation throughput: 407.6 tokens/s,
  Running: 32 reqs, Waiting: 0 reqs, GPU KV cache usage: 1.5%
```

1.5% of the pool, and `Waiting: 0` — the batch was full at exactly 32 and
nothing queued. At the request sizes a real group sends, the binding limit at
32 concurrent is the **setting**, not the hardware:

- **Setting** `--max-num-seqs` above 32 is feasible for short requests (64
  sequences would need ~3% of the pool), but it changes the worst case: a
  group that sends 64 *full-length* requests would then have 31 of them queued
  on the CPU-side scheduler instead of fast-failed and retried at the gateway.
  It is a real option, not a free one.

## 4a. The classifier was never the bottleneck

A 128-wide burst produced 46 `semantic selector call failed` warnings in one
minute during the first ladder run, which invited the conclusion that the
classifier had saturated and traffic was falling through to `else`. Measured
directly, it had not and did not.

Method: call the shim's own `/classify` endpoint (port-forward to
`svc/classify-shim:8081`, bypassing Praxis) with a UUID in every prompt, so
`LLM_D_SC_CACHE=exact` could not answer any of them. Same request shape the
router sends — a chat body whose last user message is the text to classify.

| concurrent | ok | wall | throughput | p50 | p95 | max | calls over 2 s |
|---|---|---|---|---|---|---|---|
| 1 | 1/1 | 0.86 s | 1.2/s | — | — | 0.86 s | 0 |
| 4 | 4/4 | 0.79 s | 5.1/s | — | — | 0.79 s | 0 |
| 8 | 8/8 | 0.39 s | 20.6/s | — | — | 0.39 s | 0 |
| 16 | 16/16 | 0.41 s | 39.0/s | — | — | 0.41 s | 0 |
| 32 | 32/32 | 0.72 s | 44.4/s | 0.65 s | 0.70 s | 0.72 s | 0 |
| 64 | 64/64 | 1.62 s | 39.5/s | 1.09 s | 1.61 s | 1.61 s | 0 |
| **128** | **128/128** | **2.03 s** | **63.2/s** | 1.64 s | 1.97 s | 2.01 s | **2** |

Three things follow, and the first two correct claims made earlier in this
session:

1. **The "~3 classifications/s" figure was an artifact.** It came from dividing
   shim log lines by a whole minute that was mostly idle. The real single-replica
   capacity is **39–63/s**, and it *improves* with concurrency (0.86 s for one
   call, 0.39 s per call at 8) because `llm-d-sc` batches and Rayon
   (`RAYON_NUM_THREADS=4`) parallelises.
2. **Replicating `llm-d-sc` would buy nothing at these rates.** One replica has
   3–6× the throughput Praxis can currently push at it. It is cheap to scale —
   the model ships as an 88 MB modelcar image copied into an `emptyDir` in ~3 s —
   so it is a valid answer *later*, not now.
3. **128 concurrent connects to the shim succeeded, 128/128.** So the 5-deep
   accept backlog (`LISTEN 0 5`) is objectively wrong for this traffic but is
   *not sufficient* to explain the 46 refusals: 128 simultaneous connections got
   through here without a single failure. The failure is therefore more likely on
   the Praxis side of the hop (`SubRequestClient`, a custom pool implementation
   that is not in this checkout) than in the shim.

**What is left as the plausible cause of the 46 refusals, in order:** Praxis's own
outbound connection pool under a 128-request burst; then the 2 s selector
timeout, which p95 (1.97 s) and max (2.01 s) at 128 concurrent sit exactly
against — anything slightly slower than this measurement loses its label and is
served by `else`; then the accept backlog. The timeout is also the cheapest to
change, and raising it to 3–4 s is already documented in `STAGING.md` as a
mitigation.

Note the label in this test: every request classified `REASONING`, because the
prompts began "Prove statement …". That is the correct answer for those prompts
and shows the map working; the cost of a classification does not depend on the
label returned, so the capacity numbers stand for any prompt.

**A defect in my own method here, stated so the numbers are not over-read.** These
capacity tests were run while the ladder's one-replica arm was also sending
traffic through Praxis, so for part of the window the shim was serving two
producers at once. Two effects follow. The 63/s figure is a **floor**, not a
ceiling, because the shim was under extra load when it produced it. And the 42
refusals seen at 03:58:34 belong to that collision, not to a single 128-burst —
which is why §3b uses the 04:08 window, where only the ladder was running, for
its attribution. The mistake is the one this file keeps recording: run one
producer at a time.

## 5. Single-stream is unaffected, and that is the point

Both arms produced a **1000-token** completion with `finish_reason: length` — not
truncated early, so the comparison is like for like. Per-stream speed is
bandwidth-bound and stays at the **59–62 tok/s** already recorded for this model:
a second card cannot make one request faster, because one request uses one card.

Two regimes, both real, which is why the two published figures look
irreconcilable:

| regime | limit | measured |
|---|---|---|
| one request, ~1000 tokens | HBM bandwidth (28 GB of FP16 weights per token step) | **59–62 tok/s** |
| 32 concurrent, 128 tokens each | decode compute | **~1030 tok/s** aggregate |

The engine's own counter looks lower than the client's because vLLM logs on a
**10-second** interval and a wave finishes in ~4 s, so a burst is smeared across
two samples:

```
03:37:50  407.6 tok/s  Running: 32 reqs    <- partial window, wave mid-flight
03:38:00  863.2 tok/s  Running: 0 reqs     <- next window, wave already drained
```

The client's `tokens ÷ wall` is the honest figure for a 4 s burst; the engine
counter corroborates the order of magnitude. Anyone reading only the engine log
would under-report aggregate throughput by 2–3×.

## 6. Status and what the card buys

`granite-31-8b-maas` at **1 replica**, `qwen3-14b-maas` at **2 replicas**, **5 of
8 cards held (3 free)**, both kustomization trees at 0 changed lines, and every
accelerator accounted for: granite ×1, 14B ×2, thinking 30B ×1, coder ×1, all
scheduled on `rhgaudi3s2`. (A count that says 7 of 8 is counting
`kv-ladder-router`'s *requested* replicas; its two pods have been `Pending` for
eight days holding nothing.)

**The card is worth keeping.** At 32 concurrent it buys 1.27×, at 64 1.18×, and
at 128 **1.84×** with p50 halved. That is the regime a research group's batch work
lands in, and it is the regime the tier was sized for.

**It is worth keeping in spite of a defect, not because of a clean result.** ~20%
of a 128-wide burst silently routes to the 8B (§3b), and the rate varies between
1.6% and 20% across runs. That is a routing bug, not a capacity bug: the
classifier has 3–6× headroom (§4a), and replicating it would not change the
outcome. The candidate fixes, cheapest first:

1. **Raise `PRAXIS_SEMANTIC_SELECTOR_TIMEOUT` from 2 s to 4 s.** p95 at 128
   concurrent is 1.97 s, so the current timeout cuts off the tail of exactly the
   burst where labels matter most. Config-only, no rebuild.
2. **Raise the shim's accept backlog** (`ThreadingHTTPServer` inherits
   `request_queue_size = 5`; see `LISTEN 0 5`). One line in
   `spike/semantic-routing/shim/app.py` plus `oc start-build classify-shim`, and
   both overlays re-pin the digest. Worth doing regardless of whether it is the
   cause, because a five-deep queue in front of every request is indefensible.
3. **Only then** consider a second shim replica or a second `llm-d-sc`. Neither
   is justified by the measurement: capacity is not the constraint.

Until one of those lands, the honest instruction for the group is **cap batch
concurrency at ~64**. Below that, routing was clean in every run; above it, a
fifth of the traffic may take the 30× slower path without saying so.
