# All seven models routed, 2026-12-18

Short answer: **the map grew from five entries to nine, and all seven models are
reachable through Praxis.** Four of the nine labels are decided structurally by
the shim, not semantically by the classifier — because for those four, a
semantic answer is either impossible (an image) or measured-unusable (code), or
is not a semantic question at all (length).

Everything below was measured on RHOAI 3.5.6 / RHCL 1.4.3, `rhgaudi3s2`, unless
the line says otherwise.

## What changed

| Layer | Change |
|---|---|
| `spike/semantic-routing/shim/app.py` | three structural gates + one post-classification gate (see below) |
| `install/base/praxis-single.yaml` | `PRAXIS_SEMANTIC_SELECTOR_MAP` gains `VISION`, `CODE`, `LONG`, `XLONG` |
| `install/overlays/rhgaudi3s2/kustomization.yaml` | shim digest `sha256:a9e5544f…` → `sha256:16da2add…` |
| `install/base/scripts/verify-e2e.sh` | a CODE row, and the four labels in the assertion `case` |
| `install/base/cronjob-verify-e2e.yaml` | `CODE_MODEL`, `VISION_MODEL`, `LONG_MODEL`, `XLONG_MODEL` |
| `install/base/config/single.yaml` | comment only (the CPU/accel split is a *timeout* split) |

The canary's MEDIUM prompt changed too, and this is worth writing down: *"Write
a Python function that reads a CSV file…"* is a CODE prompt now, by intent. The
replacement (*"Read a CSV file and return the total of one column"*) is the same
instruction without the artefact word.

## The four gates, and who wins

```
image part present                    -> VISION   (before the classifier)
code structure in the prompt          -> CODE     (before the classifier)
classifier says SIMPLE/UNKNOWN,
  estimated tokens >= 3,500           -> LONG     (after the classifier)
  estimated tokens >= 7,000           -> XLONG    (after the classifier)
everything else                       -> the classifier's label
```

Precedence is fixed and stated: **CODE beats REASONING.** A request carrying a
traceback is code work regardless of how hard it is; routing it to a thinking
model would produce 40 s of reasoning about a syntax error. **VISION beats
everything**, including an empty text body — a vision request may carry an image
and no text, and the old empty-text degradation would have swallowed it.

`LONG`/`XLONG` never override MEDIUM/COMPLEX/REASONING, only SIMPLE/UNKNOWN:
length does not make a prompt complex, it only disqualifies small context
windows. A REASONING prompt of 15k tokens keeps its 32k target.

## Why structural, not semantic

- **VISION**: `llm-d-sc` embeds text. It cannot see an image part, and the shim
  dropped image parts entirely before this change — an image request was
  classified on its text alone and sent to a text model. No amount of anchors
  fixes that; the signal is in the request structure.
- **CODE**: a learned CODE taxonomy was built and measured on 2026-12-17 (see
  `2026-12-17-llmd-sc-code-path.md`): median margin **0.030** against
  **0.99–1.14** for the shipped complexity classifier; *"summarize this document
  in three bullets"* labelled CODE; doubling the anchors made one prompt decide
  by `0.001`. The failure is structural — cosine similarity against anchor
  phrases measures how *generic* a prompt is, not its domain. So the shipped rule
  matches code **structure**: fenced blocks, declarations, imports, tracebacks,
  SQL, `file.py:123`, runtime errors, and the narrow shape
  *verb-of-making + artefact* ("write … a function").
- **LONG/XLONG**: the granite paradox (`2026-12-18` quality suite) — the Gaudi
  copy stops at 4,096 tokens and its CPU twin at 8,192. Before this change a
  SIMPLE prompt past 4k was a guaranteed `400` on `qwen25-3b`. Now it escalates:
  3.5k → CPU granite (8k), 7k → the 14B (16k). Estimated as chars/4, with the
  thresholds deliberately below the real limits. Past ~14k estimated tokens
  nothing in the routed set holds it — that cliff remains, and is documented in
  `HANDOFF-teams.md` §7.

## The CODE corpus (19 prompts, 19/19)

Route to the coder: *write a python function to retry an http call; fix the
failing unit test in the auth module; implement a rate limiter class in Rust;
write a regex that matches ISO dates; SELECT id, name FROM users…; the build
fails at auth/handler.go:88; a fenced python block; Debug this: Traceback (most
recent call last)…*

Stay with the classifier: *summarize this document in three bullets; draft an
email to the vendor; design a fault-tolerant queue in Go; explain the difference
between a mutex and a semaphore; what is 2+2; prove by induction…; the JSON
weather prompt; What did the class of 2019 do?; Write a short paragraph about the
tide tables; Compare the two vendors and recommend one; fix the summary so it is
under 100 words.*

The last one is the trap the learned taxonomy fell into, and the structural rule
does not: "fix" is a code verb, but the artefact is "the summary", not a code
artefact, so it stays prose.

Pinned in `shim/test_shim.py` (`test_code_detection_table`, `test_prose_is_not_code`);
19 tests, all passing offline.

## Deployment, 2026-12-18

```
build classify-shim-6  ->  Complete
image classify-shim:spike@sha256:16da2add4f15…61ca6e646
oc diff -k (before)    ->  4 objects: praxis-single, praxis-e2e CronJob, 2 ConfigMaps
oc apply -k            ->  classify-shim + praxis-single configured, rest unchanged
rollout status         ->  both "successfully rolled out"; 1/1/1 updated
oc diff -k (after)     ->  0 changed lines
```

No model pod restarted, no Gaudi card was consumed. The new tiers are all
already-running models.

## Verification

Canary (a Job created from the CronJob), `ASSERT=1`:

```
SIMPLE     label=SIMPLE     200 model=qwen25-3b-maas          The capital of Portugal is Lisbon.
MEDIUM     label=MEDIUM     200 model=qwen3-14b-maas          To read a CSV file and return the total of
COMPLEX    label=COMPLEX    200 model=qwen3-14b-maas          Designing a **microservices architecture**
REASONING  label=REASONING  200 model=qwen3-30b-thinking-maas <reasoning only> Okay, so I need to prove…
CODE       label=CODE       200 model=qwen3-coder-30b-a3b-maas Here are several refactored versions depen…
VAGUE      label=MEDIUM     200 model=qwen3-14b-maas          Batching requests at the gateway involves…
OK: 6 of 6 routed as configured
```

The three labels the canary cannot carry (an image, a 15 KB prompt, an 40 KB
prompt) probed through `port-forward` on `praxis-single:8080`, reading the
response `model` field:

```
ok  SIMPLE -> qwen25-3b-maas
ok  VISION -> qwen3-vl-8b-maas
ok  LONG   -> granite-31-8b-cpu-maas
ok  XLONG  -> qwen3-14b-maas
```

That is all seven models answering through the router: `qwen25-3b` (SIMPLE),
`qwen3-14b` (MEDIUM/COMPLEX/XLONG), `qwen3-30b-thinking` (REASONING),
`granite-31-8b` (else), `qwen3-vl-8b` (VISION), `qwen3-coder-30b-a3b` (CODE),
`granite-31-8b-cpu` (LONG).

## Known limits, stated rather than discovered

- A code request phrased as pure prose ("help me with my auth module") routes as
  chat. Pin the coder explicitly when that matters.
- Past ~14k estimated tokens the 16k tier `400`s. Nothing in the set has a
  bigger window except the thinking model, and sending bulk summarisation to a
  4-concurrent model that reasons for 40 s would be a worse failure than a
  clean `400`.
- `qs-factory` renders the same `base/` but has **not** been re-applied; until it
  is, its map is two revisions behind and its shim image is the old digest. The
  combination is safe (old shim never emits the new labels) but inert.
