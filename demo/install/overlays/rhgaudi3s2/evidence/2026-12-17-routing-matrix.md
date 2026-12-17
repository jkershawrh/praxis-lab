# The routing matrix: what each label actually gets, 2026-12-17

Point-in-time evidence. The synthesis lives in `../../STAGING.md`.

## Why this exists beside the canary

`base/scripts/verify-e2e.sh` runs in-cluster every 15 minutes and asserts two
things per label: HTTP 200, and the model the selector map names. That is the
right contract for a CronJob — narrow, stable, and it fails only on drift.

It cannot answer the questions a research group asks. A `200` from the right
model can still be a wrong answer; nothing in the canary measures latency, token
cost, behaviour under concurrency, or what happens when the classifier itself is
down. This run covers those, using `base/scripts/routing-matrix.py`, which is
**not** embedded in the cluster: it runs from a laptop against two
port-forwards and may take minutes without risking the canary's signal.

Each case asserts three things, in ascending strength:

1. the shim's label for the prompt is the label the case was written for
   (otherwise the case is testing the classifier, not the router)
2. the `model` in the reply is the one the map names for that label
3. the **content** passes a per-case grader — the part the canary deliberately
   does not do, and the part that catches "200, right model, wrong answer"

## The map under test

```
SIMPLE=publishers/ai-models/models/qwen25-3b-maas
MEDIUM=publishers/ai-models/models/qwen3-14b-maas
COMPLEX=publishers/ai-models/models/qwen3-14b-maas
else=publishers/ai-models/models/granite-31-8b-maas
```

Applied 2026-12-17 via `overlays/rhgaudi3s2`, generation 17 of
`agma-spike/praxis-single`. COMPLEX moved off the 8B in this change; before it,
the two hardest tiers were served by the *smallest* accelerator model on the
node while MEDIUM would have had the fastest. `else` was written when the 8B was
the only accelerator model, and adding two more models inverted it silently.

## Sequential matrix — 10 of 10 graded cases pass

| case | label | model | http | s | tok/s | verdict |
|---|---|---|---|---|---|---|
| `simple-math` | SIMPLE | `qwen25-3b-maas` | 200 | 1.62 | 5.5 | PASS |
| `simple-fact` | SIMPLE | `qwen25-3b-maas` | 200 | 1.40 | 5.7 | PASS |
| `simple-greet` | SIMPLE | `qwen25-3b-maas` | 200 | 2.41 | 6.6 | PASS |
| `medium-explain` | MEDIUM | `qwen3-14b-maas` | 200 | 4.65 | 55.1 | PASS |
| `medium-compare` | MEDIUM | `qwen3-14b-maas` | 200 | 4.61 | 55.5 | PASS |
| `medium-summarize` | MEDIUM | `qwen3-14b-maas` | 200 | 1.70 | 22.3 | PASS |
| `complex-design` | COMPLEX | `qwen3-14b-maas` | 200 | 7.73 | 66.2 | PASS |
| `complex-short` | COMPLEX | `qwen3-14b-maas` | 200 | 1.54 | 41.6 | PASS |
| `reasoning-proof` | REASONING | `granite-31-8b-maas` | 200 | 8.17 | 57.4 | PASS |
| `reasoning-arith` | REASONING | `granite-31-8b-maas` | 200 | 2.63 | 65.0 | PASS |

What the graders actually checked, and what came back:

- `simple-math` — the digit `4`. Answer: `2 + 2 equals 4.`
- `simple-fact` — "paris". Answer: `The capital of France is Paris.`
- `medium-explain` — both "mutex" and "semaphore" named. Both present.
- `medium-compare` — at least 300 chars. 300+ chars of real storage-class advice.
- `medium-summarize` — at least 100 chars, must not hang. It correctly asked for
  the missing source text instead of inventing a release note.
- `complex-design` — "queue" **and** a fenced code block. Both present.
- `complex-short` — the same prompt at `max_tokens=64`: truncates cleanly, `200`,
  no error. A budget smaller than the answer is a short answer, not a failure.
- `reasoning-arith` — the number `-8`. It computed 17×23=391, 19×21=399 and
  answered `-8`, correctly, on the 8B.
- `reasoning-proof` — at least 400 chars. 374 tokens of a correct
  proof-by-contradiction outline.

### Two grader bugs this run found, in the harness rather than the router

Both first showed as `FAIL simple-math: 4 ABSENT` while the model answered
`2 + 2 equals 4.` — i.e. a false failure, which is worse than no test.

1. A trailing full stop disqualified the number; `(?![\d.])` rejected `4.`.
2. `\b-8\b` never matches. In `= -8` the word boundary falls between the minus
   and the digit, so a negative answer could never pass.

Both are fixed in the harness with digit lookarounds, and the fix is verified in
both directions (accepts `4.` and `= -8`, rejects `44`, `4.5`, `-80`). Recorded
because a harness that fails correct output trains people to ignore it.

## Concurrency — the routing holds, and `--max-num-seqs=32` is what makes it

| load | label | 200s | wall | models seen |
|---|---|---|---|---|
| 16 parallel | MEDIUM | 16/16 | 2.89 s | `qwen3-14b-maas` ×16 |
| 8 parallel | SIMPLE | 8/8 | 1.64 s | `qwen25-3b-maas` ×8 |

16 concurrent MEDIUM requests all completed in 2.9 s wall. This is the direct
payoff of raising the 14B from 16 to 32 sequences: the card already reserved
81.95 GiB of KV (536,960 tokens) but 16×16384 could only address half of it.
Under the old cap this run would have queued the 16th request. No request was
misrouted and none returned a non-200.

## Cold window — no `500` this time

After 95 s of idle, the first request returned `200` in 1.84 s. The
`2026-12-17-idle-500-trigger.md` mechanism (the shim's 200 ms auth budget
expiring, Authorino recording an abandoned call as `code 14`) did not fire at
this idle length. That does not retire the guidance: the canary still retries
once, because a cold-window failure is intermittent by construction and 95 s is
one sample, not a threshold.

## Classifier down — the default model catches it, verified by doing it

`classify-shim` was scaled to 0 in `agma-spike` for the duration of one request
and restored immediately (the tenant's own deployment; no other tenant or model
was touched):

```
shim at 0 replicas: http=200 model=granite-31-8b-maas in 1.25 s  PASS
```

So the degraded path is real and named: with no label available, praxis uses
`PRAXIS_SEMANTIC_SELECTOR_DEFAULT_MODEL`, and it answered in 1.25 s. A group can
be told that a classifier outage costs them the fast lane, not the service.

## Three findings that change what the group should be told

### 1. Gibberish is not a fallback — it is SIMPLE

| input | label | score |
|---|---|---|
| `asdfghjkl qwerty` | **SIMPLE** | 0.987 |
| `hmm` | **SIMPLE** | 0.613 |

The shim always emits one of its four labels with high confidence; there is no
"no signal" outcome in normal operation. Consequences:

- `else` in practice carries **REASONING only**. The "catch-all for vague
  traffic" it was written for does not arrive.
- The genuine fallback is the default model, and its only trigger is the
  classifier being unreachable or slow (proven above), not a vague prompt.

### 2. A client cannot pin a model through praxis

Asking for the thinking model by name on a SIMPLE prompt:

```
{"model":"publishers/ai-models/models/qwen3-30b-thinking-maas", …}
  -> http=200 model=qwen25-3b-maas
```

The `model_selection` filter runs in `mode: auto_route` and overwrites the body
`model`. This is deliberate — the canary relies on it — and it is the right
default for a router whose job is to pick for the caller. But it means **the
thinking model and the coder are only reachable by calling the MaaS gateway
directly** (Host header + `X-MaaS-Subscription`, as in `ACCESS.md`), never
through the praxis path.

### 3. The thinking model holds a card the router never uses

`qwen3-30b-thinking-maas` is `Ready`, occupies a Gaudi card, and receives no
praxis traffic at all: REASONING goes to `else`, which is the 8B. So the
node currently spends two cards on a granite pair whose only router traffic is
REASONING, while a third card sits behind an unreachable model.

That is the open decision, and it is now stated with measurements rather than
by inference. It is not taken in this document.

## Limits of this run

- One sample per case. Latency is indicative, not a percentile.
- The 16-way burst is one burst at one concurrency; the soak in
  `2026-12-17-soak.md` remains the authority on sustained load.
- Graders check shape and key facts, not answer quality. A model can pass and
  still be mediocre.
- `qs-factory` was **not** on this map when the matrix ran (it renders the same
  base but had not been re-applied); see the note in `STAGING.md`.
