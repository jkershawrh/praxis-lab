# Selector fidelity and the degraded path, 2026-12-17

Two questions that the routing matrix touched and did not answer:

1. When the classifier is **absent**, does `PRAXIS_SEMANTIC_SELECTOR_DEFAULT_MODEL`
   actually catch traffic? (The claim in `STAGING.md` that `else` is "the
   degraded path only" rests on it.)
2. How often does a **working** classifier still fail to reach praxis in time, and
   what does the client see when it does?

Both turned out to be mostly harness problems. The measurements are kept because
the harness problems are the kind that quietly manufacture good news.

## The fallback probe was measuring a dying pod, not an absent one

The harness tested the degraded path by `oc scale deploy/classify-shim --replicas=0`,
then asking praxis for a label-shaped prompt. Two consecutive runs gave two
different wrong answers:

| run | prompt | `max_tokens` | answered by | wall | expected |
|---|---|---|---|---|---|
| 1 | `prove that the square root of 2 is irrational` | 64 | `qwen3-30b-thinking-maas` | 2.7 s | `granite-31-8b-maas` |
| 2 | `what are the trade-offs of eventual consistency in a distributed database` | 64 | `qwen25-3b-maas` | 7.2 s | `granite-31-8b-maas` |

Neither is a fallback. `oc scale --replicas=0` records a desired count and
returns; the pod keeps serving through its termination grace period. So:

- **Run 1** reused a prompt the matrix had already classified, and the dying pod
  still held it: `LLM_D_SC_CACHE=exact` (see `SCALE-TESTS.md`, trap 3) answered
  from memory in microseconds, praxis got `REASONING`, and no fallback happened.
- **Run 2** used a fresh prompt, so the dying pod ran a real classification —
  `SIMPLE` — and praxis routed to the 3B. Also no fallback.

In other words the probe graded the race between `scale` and pod termination, and
in both runs it lost. The harness now (a) waits until `oc get pods -l
app=classify-shim` is empty before probing, and (b) uses a prompt that appears
nowhere else in the matrix, so the exact-match cache cannot answer either.

**Consequence for the documentation:** every earlier "verified by scaling the
shim to 0" statement was measured the same way. The most recent, in
`STAGING.md`, records the 8B answering in 1.25 s — a plausible fallback, and also
plausibly a second of pod shutdown. The claim is likely true; it was not proven
by that method.

**Re-run with both defects fixed, it passes, and now it means something:**

```
== classifier down: does the default model catch it ==
  shim at 0 replicas: http=200 model=granite-31-8b-maas in 2.29s (wanted granite-31-8b-maas)  PASS
  shim restored to 1 replica
```

The probe waited until `oc get pods -l app=classify-shim` was empty, then asked a
prompt no case had used. So the degraded path is real: with **no** classifier,
praxis uses `PRAXIS_SEMANTIC_SELECTOR_DEFAULT_MODEL` and answers in 2.3 s from
`granite-31-8b-maas`. A classifier outage costs a group the fast lane, not the
service. The earlier 1.25 s number is superseded by this 2.29 s one.

## The classifier is fast, and occasionally slow enough to matter

The shim's own latency, 30 sequential calls, five rotating SIMPLE prompts:

```
n=30  min=0.510  p50=0.630  p90=0.786  max=1.008
over the 2 s selector timeout: 0 of 30
```

`PRAXIS_SEMANTIC_SELECTOR_TIMEOUT` is `2s`. Warm, the shim has ~1 s of headroom.
But one SIMPLE row did miss in a graded run:

```
simple-greet  SIMPLE  granite-31-8b-maas  200  1.0s  FAIL: model granite-31-8b-maas not qwen25-3b-maas
```

`granite-31-8b-maas` is `PRAXIS_SEMANTIC_SELECTOR_DEFAULT_MODEL`, so that row is
praxis deciding the classifier had failed and taking the default — the same
behaviour the fallback test is supposed to exercise. Across two consecutive
11-case runs this happened **once**, in 6 graded SIMPLE rows; a dedicated probe
of **30 distinct SIMPLE prompts returned 30/30 from `qwen25-3b-maas`**.

So the rate is low (order 1–3% by these samples, not a measured rate) and the
failure is **not a wrong answer**: the 8B answers correctly, on a card, at ~0.3 s
for short prompts. It costs the cost lane, not the quality lane. Three things
follow:

- **A cold shim is the likely trigger**, not steady-state latency: the embedding
  model has to be loaded, and the pods here share a node that was ~98% requested
  during these runs. Raising the selector timeout from 2 s to 5 s is the cheap
  mitigation if a group sees this often; it was not changed, because 2 s is a
  deliberate bound and one observation is not a distribution.
- **`else` therefore sees a trickle of real traffic**, not zero. `STAGING.md`
  says `else` carries "the degraded path only", which is right in kind and
  slightly too absolute in volume.
- **A canary cannot distinguish this from a misroute.** `verify-e2e.sh` reports
  `FAILED: 1 of 5 checks` either way. The honest discriminator is the response's
  `model` field: `granite-31-8b-maas` on a SIMPLE prompt means the classifier
  timed out, not that the map is wrong.
