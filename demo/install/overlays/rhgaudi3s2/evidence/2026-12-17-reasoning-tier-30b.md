# REASONING on the thinking 30B: what it costs, 2026-12-17

Point-in-time evidence for the decision "REASONING → `qwen3-30b-thinking-maas`".
The routing map itself lives in `base/praxis-single.yaml`; the tier table and the
group-facing summary live in `../../STAGING.md`.

Everything here was measured on the live node through the praxis path
(`port-forward`, the real selector map) or directly at the MaaS gateway.

## What changed

```
REASONING=publishers/ai-models/models/qwen3-30b-thinking-maas
```

added to `PRAXIS_SEMANTIC_SELECTOR_MAP`, in `base/` so both tenants get it. Two
supporting changes were required for the decision to be usable rather than
nominal, and both are in `base/` for the same reason:

1. `base/config/single.yaml`: `maas-accel` `read_timeout_ms` **60 s → 180 s**
   (`total_connection_timeout_ms` 90 s → 240 s). At 60 s this tier would have
   been a guaranteed timeout — see the latency table.
2. `base/scripts/verify-e2e.sh` + the CronJob: a per-prompt token budget, and a
   `REASONING_MODEL` assertion. REASONING gets 256 tokens, not the 24 the other
   rows use.

## The contract that surprises clients: `content` is null until reasoning ends

`--reasoning-parser=qwen3` splits the chain of thought out of `content` and into
`message.reasoning`. When the budget runs out before reasoning finishes, the
reply is **reasoning only** and `content` is JSON `null` — not `""`.

Same prompt (`prove that the square root of 2 is irrational`), same model,
through praxis:

| `max_tokens` | http | wall | `content` | `reasoning` | finish |
|---|---|---|---|---|---|
| 24 | 200 | 2.2 s | **null** | 97 chars | `length` |
| 256 | 200 | 8.2 s | **null** | 1088 chars | `length` |
| 1024 | 200 | 30.4 s | **null** | 3654 chars | `length` |
| 2048 | 200 | 50.7 s | 1651 tokens of real answer | — | `stop` |
| 3000 | 200 | 68.3 s | 2288 tokens | — | `stop` |

So the answer appears somewhere between 1024 and 2048 tokens for a proof, and at
~887 for arithmetic. This is correct behaviour for a reasoning model and it is
**not** OpenAI-shaped: a client that sends `max_tokens: 128`, gets `200`, and
then reads `choices[0].message.content` gets `null`. praxis relays the body
verbatim, so nothing in the path can paper over it.

Consequence for the canary: at its 24-token budget, a REASONING row would print
`<no content>` forever. The script now reports `<reasoning only> …` instead,
because "the model is thinking" and "the stack returned an empty body" must not
look the same in a log. The canary asserts label + model only; grading the
*answer* is `base/scripts/routing-matrix.py`'s job, which gives that tier 2048.

## Latency: minutes, not seconds

| prompt | tokens out | wall | where measured |
|---|---|---|---|
| `solve this step by step: 17 * 23 minus 19 * 21` | 887 | 32.4 s | gateway, direct |
| same | 1160–1577 | 44–52 s | praxis |
| same | 2048 (hit the cap) | 68.1 s | praxis |
| `prove that the square root of 2 is irrational` | 1651 | 50.7 s | gateway, direct |
| same | 2288 | 68.3 s | gateway, direct |
| same (matrix case) | ~1600 | 53.0 s | praxis |

Throughput is ~30 tok/s sustained. **The 60 s read timeout would have cut most of
these**, which is why it moved to 180 s in the same change. A group that keeps a
60 s client timeout will still see `504`-shaped failures on this tier; that is a
client-side number now, not a praxis one.

## The 500s are the idle-500, not this model

Two of the first nine long requests returned `500`. Both are the documented
family from `2026-12-17-idle-500-trigger.md`, and the evidence is the gateway's
own access log for those requests:

```
"POST /v1/chat/completions HTTP/1.1" 500 -  - "-" 177 23 210 - ... outbound|8000||qwen3-30b-thinking-maas-kserve-workload-svc...
"POST /v1/chat/completions HTTP/1.1" 500 -  - "-" 176 23 237 - ... outbound|8000||qwen3-30b-thinking-maas-kserve-workload-svc...
```

`23` is the 23-byte `Internal Server Error.` body, flags `-` (no `UF`/`UC`/`UT`),
durations 210 ms and 237 ms — the shim's 200 ms auth budget, exactly as recorded.
It looks tier-specific only because REASONING requests are the slow ones and so
the ones most likely to arrive on a cold auth path after an idle gap.

A clean probe of six consecutive arithmetic requests: **1 of 6** failed this way
(client saw `500` after 1.0 s with body `Internal Server Error.\n`), the other
five returned real answers in 44–68 s. That rate is consistent with the 15/20
sample in the idle-500 evidence, so it is a property of the auth path under
idle, not of the thinking model.

`base/scripts/routing-matrix.py` now retries **once** on a `500` and records
`(after one idle-500 retry)` in the row, because a harness that fails on a known
intermittent trains people to ignore it. praxis itself deliberately does not
retry `status5xx` (see the comment in `config/single.yaml`): the idle-500 is
still under investigation and hiding it in the router would be the wrong fix.

## Capacity: four concurrent reasoning requests, then queueing

The model runs `--max-num-seqs=4`. A fifth concurrent reasoning request waits
rather than being refused. With requests that occupy a slot for 30–70 s, that is
the tier's real concurrency limit — not the card, not the gateway. Groups doing
batch reasoning should expect to queue, and should not point 16 parallel workers
at this tier.

## What a group should be told, in three lines

- **REASONING answers better and takes a minute.** Cap your client timeout above
  180 s, or use a different tier.
- **Give it room.** Below ~1024 `max_tokens` you get `reasoning` and a `null`
  `content`; around 2048 a proof finishes.
- **It queues at four.** Beyond four concurrent reasoning requests, expect
  waiting, not errors.
