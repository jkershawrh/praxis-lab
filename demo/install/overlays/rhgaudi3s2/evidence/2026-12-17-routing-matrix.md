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

> **Re-examined later the same day, and this check does not prove it.**
> `oc scale --replicas=0` returns before the pod stops serving, so a terminating
> shim answered the probe; with `LLM_D_SC_CACHE=exact` it can even answer from
> memory. Two re-runs produced the *thinking model* (cache hit) and the *3B* (a
> real `SIMPLE` label) — neither a fallback. `base/scripts/routing-matrix.py` now
> waits for zero pods and uses an unseen prompt. See
> `2026-12-17-selector-fidelity.md`; the result of the corrected probe is
> recorded there, not here.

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

> **Resolved later the same day.** REASONING now maps to
> `qwen3-30b-thinking-maas` on both tenants, and the card earns its keep. The
> consequence is that the granite pair's second replica is now the open card
> question rather than this one — see `2026-12-17-reasoning-tier-30b.md` and
> `../../STAGING.md`.

### 4. The 3B/14B boundary is brittle, and a misroute costs quality *and* time

Found while checking `qs-factory`, not by a test case: the prompt

```
explain the difference between a mutex and a semaphore
```

was labelled **SIMPLE** and answered from the CPU 3B. The same question in six
ordinary phrasings a real user would type:

| phrasing | label | score | margin |
|---|---|---|---|
| explain the difference between a mutex and a semaphore | **SIMPLE** | 0.720 | 0.127 |
| explain the difference … **with an example** | MEDIUM | 0.986 | 1.050 |
| what is the difference between a mutex and a semaphore | **SIMPLE** | 0.998 | 1.071 |
| mutex vs semaphore, which should I use for protecting a shared counter | MEDIUM | 0.930 | 0.934 |
| compare mutex and semaphore | **SIMPLE** | 0.939 | 0.740 |
| when would you use a semaphore instead of a mutex | **SIMPLE** | 0.990 | 0.983 |

**Four of six land on the 3B**, and they do it with high confidence — 0.94 to
0.999. This is therefore **not** fixable with a confidence floor: the classifier
is not unsure, it is confident and wrong. Appending "with an example" moves the
same question to the 14B at 0.986, which is the tell that this is a phrasing
artefact rather than a complexity judgement.

Both tenants' shims return identical scores (same image digest, same gRPC
target), so this is one classifier, not a stale deployment.

What it costs, measured by asking the identical prompt of both models through
the gateway directly (which also confirms the pin-a-model workaround works):

| model | wall | chars | shape |
|---|---|---|---|
| `qwen25-3b-maas` | **29.6 s** | 1495 | correct prose, sectioned with bold headers |
| `qwen3-14b-maas` | **5.9 s** | 1656 | same content as comparison tables |

So the "cheap" lane is **five times slower** for any answer that runs to a
paragraph, at 12.4 tok/s against 59-62. Cheap in cores, expensive in the only
currency the caller experiences. And it has a hard ceiling: praxis sets
`read_timeout_ms: 60000`, and 60 s of CPU-lane generation is about 740 tokens
(~3000 characters), so a long answer on a misrouted prompt can reach the
gateway's read timeout. That is a misroute turning into a client-visible error.

The honest statement for a group is: **SIMPLE is a cost lane, not a fast lane.**
It is ~1 s for "what is 2+2" and ~30 s for a comparison question. Anything that
must be quick and correct belongs on the 14B, and the classifier will not
reliably put it there.

### 5. Pinning a model works — at the gateway, not at praxis

Finding 2 said a client cannot choose a model through praxis. The workaround is
measured and is the supported path for "I want *that* model":

```
POST https://<gateway>/v1/chat/completions
  Host: maas-default-gateway-data-science-gateway-class.openshift-ingress.svc.cluster.local
  Authorization: Bearer $(oc whoami -t)
  X-MaaS-Subscription: maas-unlimited
  {"model": "publishers/ai-models/models/qwen3-14b-maas", ...}
```

Both models above were reached this way, by name. So the choice is architectural,
not a limitation: praxis picks for you, the gateway obeys you.

## Limits of this run

- One sample per case. Latency is indicative, not a percentile.
- The 16-way burst is one burst at one concurrency; the soak in
  `2026-12-17-soak.md` remains the authority on sustained load.
- Graders check shape and key facts, not answer quality. A model can pass and
  still be mediocre.
- `qs-factory` was **not** on this map when the matrix ran (it renders the same
  base but had not been re-applied); see the note in `STAGING.md`.

---

## Update, later the same day: the five-entry map, REASONING on the 30B

The table above is the four-entry map. After REASONING moved to
`qwen3-30b-thinking-maas` (both tenants), the same harness was re-run with that
row added and two REASONING answers graded for content, not just for a 200:

| case | label | model | http | s | tok/s | verdict |
|---|---|---|---|---|---|---|
| `simple-math` | SIMPLE | `qwen25-3b-maas` | 200 | 1.7 | 5.4 | PASS |
| `simple-fact` | SIMPLE | `qwen25-3b-maas` | 200 | 1.4 | 5.7 | PASS |
| `simple-greet` | SIMPLE | `qwen25-3b-maas` | 200 | 2.3 | 6.8 | PASS |
| `medium-explain` | MEDIUM | `qwen3-14b-maas` | 200 | 4.9 | 52.5 | PASS |
| `medium-compare` | MEDIUM | `qwen3-14b-maas` | 200 | 5.3 | 48.1 | PASS |
| `medium-summarize` | MEDIUM | `qwen3-14b-maas` | 200 | 1.3 | 27.0 | PASS |
| `complex-design` | COMPLEX | `qwen3-14b-maas` | 200 | 9.8 | 52.2 | PASS |
| `complex-short` | COMPLEX | `qwen3-14b-maas` | 200 | 2.1 | 30.8 | PASS |
| `reasoning-proof` | REASONING | `qwen3-30b-thinking-maas` | 200 | 46.3 | 27.5 | PASS — real answer at 2048 tokens |
| `reasoning-arith` | REASONING | `qwen3-30b-thinking-maas` | 200 | 42.6 | 31.5 | PASS — arithmetic correct |
| `reasoning-tiny-budget` | REASONING | `qwen3-30b-thinking-maas` | 200 | 3.2 | 19.7 | PASS — 64 tokens: reasoning present, `content` null, no `500` |

**11 of 11.** Same shape as before for the four short tiers — one sample each,
`--max-num-seqs=32` on the 14B still making the MEDIUM rows cheap — with the
three REASONING rows costing 3–46 s.

```
== concurrency ==
  16 parallel  label=MEDIUM    200s=16/16  wall= 3.9s  models={'qwen3-14b-maas': 16}
   8 parallel  label=SIMPLE    200s= 8/8   wall= 1.9s  models={'qwen25-3b-maas': 8}

== cold window: idle 95s, then one request ==
  first request after idle: http=200 in 1.83s

== classifier down ==
  shim at 0 replicas: http=200 model=granite-31-8b-maas in 2.29s  PASS
```

The fallback line is the one worth reading twice: the earlier version of this
probe was invalid (it measured a terminating pod, and reused a prompt the shim's
exact-match cache could answer). It now waits for zero pods and uses an unseen
prompt, and it passes — see `2026-12-17-selector-fidelity.md`.

`qs-factory` **was** on this map for this run (both tenants applied and rolled
out the same day), and its three short tiers were spot-checked separately:
SIMPLE 2.2 s, MEDIUM 1.2 s, COMPLEX 1.3 s, each on the expected model.

What the REASONING rows do **not** say: that the tier is usable at any token
budget. At 64 tokens the answer field is empty and only reasoning comes back.
The grading, the null-content contract and the timeout arithmetic are in
`2026-12-17-reasoning-tier-30b.md`; this file only records that the route holds.
