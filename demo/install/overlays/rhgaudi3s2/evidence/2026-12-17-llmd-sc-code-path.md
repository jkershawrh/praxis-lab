# Is there a CODE path in llm-d-sc? 2026-12-17

Short answer: **mechanically yes, practically no.** `llm-d-sc` ships no code
classifier, but it accepts a path to a taxonomy definition JSON, so a CODE label
can be defined without touching the binary. It loads, it classifies, and it is
not good enough to route on. Everything below was run inside the live
`ai-models/bakeoff-llm-d-sc` pod against its own `/models` embedding model
(`nomic-embed-text-v1.5`, 90 MB) — the same model the shim's gRPC target uses.

## What ships

```
$ llm-d-sc-classify --help
usage: llm-d-sc-classify [--classifier <name|path>] [--model <dir>] [--json] [text...]
built-in classifiers: complexity, cost, sensitivity
default: complexity
```

Three built-ins, and **none is about domain**. The deployment is pinned with
`LLM_D_SC_CLASSIFIER=complexity`. There is no CODE label embedded anywhere in
the binary: `grep -ac CODE /usr/local/bin/llm-d-sc-classify` → `0`, while
`SIMPLE`, `MEDIUM`, `COMPLEX`, `REASONING` each appear twice (they are the
complexity taxonomy). The `cost` classifier's labels are
MINIMAL/LOW/MODERATE/HIGH and `sensitivity`'s are
PUBLIC/INTERNAL/CONFIDENTIAL/REGULATED/NEVER_EGRESS.

## The path form is real, and the schema is discoverable from its errors

`--classifier <name|path>` resolves a name, or a filesystem path:

```
llm-d-sc-classify: unknown classifier '/tmp/nope': expected one of complexity,
cost, sensitivity or a path to a definition JSON
```

Iterating on the error strings converges on this schema, which loads:

```json
{
  "classifier_id": "code",
  "signal": "domain",
  "labels": ["CODE", "PROSE"],
  "anchors": {
    "CODE": ["write a python function", "debug this stack trace", "..."],
    "PROSE": ["summarize this document", "..."]
  },
  "taxonomy_revision": "code-anchors-v1",
  "model_repo": "nomic-ai/nomic-embed-text-v1.5",
  "model_revision": "c9745ed1d9f207416be6d2e6f8de32d1f16199bf"
}
```

```
classifier code (2 labels, 10 anchors, taxonomy code-anchors-v1)  loaded in 446 ms
```

The `missing field` errors come in this order — `classifier_id`, `signal`,
`taxonomy_revision`, `model_repo`, `model_revision` — and `anchors` is a map of
label to a **list** of phrases, not a list of objects. That is undocumented
here, so this file is the record of it.

## Why it is not usable: the margins

The dichotomous version is 7 of 8 correct, which sounds fine until you look at
confusion: the corpus is only two labels, so chance is 50% and the margins are
thinner than the complexity classifier's by two orders of magnitude.

| prompt | top label | score | margin over 2nd |
|---|---|---|---|
| write a python function to retry an http call | CODE | 0.989 | +0.033 |
| debug this stack trace | CODE | 0.989 | +0.030 |
| fix the failing unit test in the auth module | CODE | 0.519 | +0.019 |
| **summarize this document in three bullets** | **CODE** | 0.989 | +0.011 |
| draft an email to the vendor | PROSE | 0.985 | +0.005 |
| design a fault-tolerant queue in Go | PROSE | -0.654 | +0.021 |
| explain the difference between a mutex and a semaphore | PROSE | 0.786 | +0.155 |
| what is 2+2 | PROSE | 0.241 | +0.255 |

Median margin **0.030**. For comparison, the shipped `complexity` classifier on
the same eight prompts has margins of **0.99–1.14** (its worst is the
`explain the difference between a mutex and a semaphore` case at 0.127, which is
already the known brittleness in `2026-12-17-routing-matrix.md`).

Doubling the anchor count makes it *worse*, not better — 12 anchors per label,
6 of 8 correct, with `draft an email to the vendor` decided by **0.001**:

| prompt | top label | margin |
|---|---|---|
| write a python function to retry an http call | CODE | +0.006 |
| fix the failing unit test in the auth module | CODE | +0.406 |
| **summarize this document in three bullets** | **CODE** | +0.004 |
| **draft an email to the vendor** | **CODE** | **+0.001** |
| design a fault-tolerant queue in Go | PROSE | +0.595 |
| what is 2+2 | PROSE | +0.862 |

The failure mode is understood and is not a tuning problem: cosine similarity
between one short prompt and a bank of anchors is dominated by how *generic* the
prompt is, not by its domain. "summarize this document in three bullets"
resembles *every* anchor roughly equally, so whichever label happens to hold the
longest anchors wins. Complexity is anchored on something the prompt actually
carries (instruction verbs, multi-step structure); domain largely is not.

## Two structural objections beyond the numbers

1. **The shim emits exactly one label.** `PRAXIS_SEMANTIC_SELECTOR_MAP` is a flat
   label→model map, and `classify-shim` returns a single `label`. A CODE tier is
   therefore *mutually exclusive* with SIMPLE/MEDIUM/COMPLEX/REASONING, not
   orthogonal to it: routing on CODE would mean giving up the complexity
   dimension for every coding prompt, which is the dimension that currently
   distinguishes the 3B from the 14B. Getting both would need a second shim, a
   second header, and praxis routing on a pair — a redesign, not a taxonomy file.
2. **Switching classifiers is a redeploy.** `LLM_D_SC_CLASSIFIER` is a pod env
   var on a workload the shim talks to over gRPC; there is no per-request
   classifier parameter, so a CODE classifier would need the whole scoring
   service restarted onto it, plus the definition JSON mounted.

## What would make a CODE tier worth doing

Anchor on *artefacts and verbs that only code requests carry* — fenced blocks,
stack traces, `def`/`func`/`SELECT`, "this regex", "the build fails" — and
validate with a corpus of at least a few hundred prompts per label, not eight.
Alternatively skip the classifier: a client that knows it is sending code can
name `qwen3-coder-30b-a3b-maas` at the gateway directly, which is already
measured to work (`2026-12-17-routing-matrix.md`, finding 5), and praxis's
`auto_route` is what prevents doing that through the praxis path.

Until then the honest answer to "is there a CODE path" is: **the coder model is
deployed and reachable, but nothing in the classifier will route to it, and the
custom-taxonomy escape hatch exists without being trustworthy.**
