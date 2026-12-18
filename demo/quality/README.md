# Model-quality suite

Does each model do what its name claims, through the gateway a team actually
calls? Sixteen cases, ~60 s of wall clock, read-only.

```sh
export KUBECONFIG=~/.kube/config-rhgaudi3s2
cd demo/quality

./quality-suite.py --list                     # what each case proves
./quality-suite.py                            # all of it (starts its own tunnel)
./quality-suite.py --only granite             # one family
./quality-suite.py --save results/$(date +%F) # keep every raw response
```

It reads the key from `agma-spike/maas-api-key`, or from `$MAAS_API_KEY` if that
is set, opens its own `oc port-forward`, and never prints the key. Exit code is 0
only when every case passes.

**What this is.** A capability smoke test: a claim per model, asserted. It tells
you whether the 8B can follow a format, whether the coder emits code, whether the
thinking model reasons, whether context beyond a page works, and whether auth
still answers 401/403/404 the way clients expect.

**What this is not.** It is not a benchmark. There are no MMLU/GSM8K scores, no
comparisons between model families, and no measure of how good an answer *is* —
only whether it is the kind of answer the model's role requires. If you need
"is this model good enough for our task", build the suite from your task's own
acceptance data and add the cases here.

---

## Baseline, 2026-12-18

16/16 passed, no retries needed. Raw responses in `results/2026-12-18/`.

| Case | Model | HTTP | Wall | What it proved |
|---|---|---|---|---|
| `qwen25-3b.instruction` | qwen25-3b | 200 | 1.25 s | strict format on a CPU model |
| `granite-8b.instruction` | granite-31-8b | 200 | 1.03 s | strict format on the default tier |
| `granite-8b.json` | granite-31-8b | 200 | 1.41 s | valid JSON, no prose, no fence |
| `qwen3-14b.arithmetic` | qwen3-14b | 200 | 1.17 s | 17×23 → 391 |
| `qwen3-coder.code` | qwen3-coder | 200 | 3.13 s | real `def`, csv handling, right column |
| `qwen3-thinking.reasoning` | qwen3-30b-thinking | 200 | **43.57 s** | induction proof, 2,726 chars of `reasoning`, 1,525 completion tokens |
| `qwen3-14b.faithfulness` | qwen3-14b | 200 | 1.44 s | used the supplied document, not its prior |
| `qwen3-14b.needle` | qwen3-14b | 200 | 2.06 s | found the planted fact at ~3k tokens of context |
| `granite-gaudi.context.400` | granite-31-8b | **400** | 1.13 s | refused ~6k tokens at 4,096, JSON body naming the limit |
| `granite-cpu.context.8192` | granite-31-8b-cpu | 200 | 3.75 s | accepted the prompt its Gaudi twin rejected |
| `qwen3-14b.nocontradict` | qwen3-14b | 200 | 1.45 s | sourced the year from the text |
| `qwen3-vl.vision-path` | qwen3-vl-8b | 200 | 1.23 s | multimodal request path works end to end |
| `platform.no-key.401` | — | **401** | 1.03 s | auth enforced, missing header |
| `platform.bad-key.403` | — | **403** | 0.88 s | rejected key distinguishable |
| `platform.short-id.404` | — | **404** | 0.93 s | fully-qualified-id rule holds |
| `platform.no-embeddings.404` | — | **404** | 1.16 s | no embedding route exists — RAG is not possible through the gateway |

Reading it:

- **The CPU 3B answered in 1.25 s**, close to the Gaudi 8B's 1.03 s for a
  four-token reply. Prompt processing dominates at this size; the card buys
  decode throughput, not first-byte latency. Do not justify the Gaudi tier on
  short calls.
- **The thinking model is the only slow one** at 41–44 s. Budget for it in
  timeouts and in UX; everything else is a 1–3 s call.
- **The two granite copies disagree about context, and the suite pins both
  sides.** The same ~6k-token prompt is a `400` on Gaudi (4,096) and a correct
  answer on CPU (8,192). That is the §4.1 paradox in `../HANDOFF-teams.md`, and
  it is the number most likely to break a real pipeline, because it only shows up
  once inputs get long.
- **The CPU context case was 17.2 s cold and 3.75 s warm.** If you benchmark
  prompt processing on a CPU model, run it twice — the first call pays for a cold
  KV cache and it is a 4.5x difference.
- **Four of the six platform cases are status-code assertions**, not quality.
  They are here because a data-plane change (see `../install/UPGRADE-3.6.md`) can
  break them silently while the models stay green. `no-embeddings.404` is the
  inverse assertion: it passes while the route is *absent*, and turns red the day
  someone adds it — which is the correct signal, not a regression.

## When a case fails

1. Re-run just that case: `./quality-suite.py --only <name>`.
2. A bare `500` is the known idle-gateway fault, not a model fault — the suite
   already retries once internally. See `../HANDOFF-teams.md` §6.1.
3. `404` on a model case means the fully-qualified-id rule moved. That breaks
   every client; find out why before anything else.
4. A real FAIL (wrong number, no `def`, empty content on the thinking model at
   `max_tokens: 2048`) is a finding. Record it with the date and the raw body
   from `results/`, and do not paper over it by loosening the assertion.

## Adding a case

Append to `CASES` in `quality-suite.py`. `check` is one of `exact`, `contains`,
`all`, `json`, `reasoning`, `nonempty`, `code`, `code_with`. `code_with`
takes `(status, substring)` and exists so a `400` for the wrong reason cannot
pass — assert the status *and* that the body says why. Every case needs a `proves`
string — if you cannot write one in a sentence, the case is not worth having.

Two rules, both learned the hard way on this cluster:

- **Assert something falsifiable.** "Returns a thoughtful answer" is not a case.
- **Do not assert determinism you have not measured.** `temperature: 0` reduces
  variance; it does not guarantee identical strings, so no case compares two
  runs for equality.
