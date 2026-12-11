# Demo: one request through Praxis, llm-d-sc and MaaS

This directory is a **demo artifact**, not part of the proof record. It does not
change `migration/` and it does not ship in the quickstart
(`ai-gateway-for-model-access`), which keeps its verified single-upstream
boundary. The proof of each individual layer lives in `migration/` and
`spike/semantic-routing/`; this is how they are shown together.

## Why three components

Each layer answers a different question, and no layer answers another's:

| Question | Owner | Mechanism |
|---|---|---|
| Where does an application send a request? | **Praxis** | one Service, `POST /v1/chat/completions` |
| Which model should answer *this prompt*? | **llm-d-sc** | classifier returns ranked labels; the gateway maps label → model |
| May this caller use it, and how much? | **MaaS** | API key → subscription → per-model token quota and metering |
| What actually generates the tokens? | **pool** | vLLM on an Intel accelerator or on CPU |

That separation is the point. The classifier holds no routing authority (it
returns ranked labels with scores and no route field); MaaS holds no scheduling
authority (it admits or rejects, it does not choose); Praxis holds no model
knowledge beyond a label→id map.

## Three-way selection, from a real label set

The classifier is not a two-label device with a fiction bolted on. The resident
model is the `complexity` taxonomy — **4 labels, 48 anchors, revision
`scr-default-anchors-v1`** —
and those labels are fixed in the taxonomy file, not chosen by this demo:

| Label | What it means | Anchor shape (abridged) | Answering model | Pool |
|---|---|---|---|---|
| `SIMPLE` | single fact, one sentence, no working | "What is the capital of France?" | `qwen25-3b-maas` | **CPU** |
| `MEDIUM` | one deliverable with a stated shape | "Write a Python function that reads a CSV and sums a column." | `granite-31-8b-maas` | Intel accelerator |
| `COMPLEX` | system design, several moving parts | "Design a microservices architecture for an e-commerce platform." | `qwen3-14b-maas` | Intel accelerator |
| `REASONING` | proof, complexity analysis, formal argument | "Prove by induction that 1+…+n = n(n+1)/2." | `qwen3-14b-maas` | Intel accelerator |
| *(no signal)* | classifier down, timed out, or abstained | — | `qwen3-14b-maas` | Intel accelerator |

`REASONING` maps to the largest model **explicitly**, not via `else`. It is a
real label and the hardest prompts should reach the biggest model on purpose
rather than by accident of fallback. `else` therefore only catches genuinely
unusable signal, and it degrades toward the model that can serve anything —
the same rule the spike uses for a missing header.

Three labels, two endpoints, two pools. **Praxis chooses the pool, not the
model:** it compares the winning label against the CPU id and sends everything
else to the accelerator cluster. Which accelerator model answers is carried by
the model id in the request body and resolved by MaaS to an
`LLMInferenceService`. That is the division of labour, not a simplification.

## The chain

```
client
  │  POST /v1/chat/completions   model: approved-model
  ▼
Praxis  ── classify-shim ──gRPC──▶ llm-d-sc  (ranked labels + scores, no route)
  │                                   │ SIMPLE | MEDIUM | COMPLEX | REASONING
  │  ◀────────────────────────────────┘
  │  body model := publishers/ai-models/models/<name>
  │  X-Gateway-Model-Name := same
  │  Authorization: Bearer <MaaS key>        (injected; the client never holds it)
  ▼
MaaS gateway (Kuadrant)  ── API key → subscription → token quota → metering
  │
  ├── publishers/ai-models/models/qwen25-3b-maas     → CPU
  ├── publishers/ai-models/models/granite-31-8b-maas → Intel accelerator (8B)
  └── publishers/ai-models/models/qwen3-14b-maas     → Intel accelerator (14B)
```

Two properties make this work without inventing anything new:

- The selector's label→model map is an **environment variable**
  (`PRAXIS_SEMANTIC_SELECTOR_MAP`), so re-pointing it at MaaS-published ids is
  configuration, not a code change.
- The MaaS **root** path routes when the body `model` is the fully-qualified
  `publishers/<ns>/models/<name>` id (measured, `migration/maas-enablement-investigation.md`
  Step 13), and the selector writes exactly that id into the body. MaaS then
  rewrites the body back to the short name for the backend, which is why the
  same request works on both sides.

## Status: what is verified, and what this demo adds

Verified today, each with its own record:

| Claim | Where it is proven |
|---|---|
| Praxis routes on the selector's answer (`SIMPLE` → small, else → large) | `spike/semantic-routing/README.md`, 7/7 |
| The classifier's label set is `SIMPLE/MEDIUM/COMPLEX/REASONING` | `llm-d-semantic-classifier/classifiers/complexity.json`, revision `scr-default-anchors-v1`, the same `c5f55ef…` revision annotated on the deployed pod |
| MaaS authenticates, meters, and 429s per model | `migration/maas-enablement-investigation.md` (Steps 14–15) |
| MaaS root path works with a fully-qualified body model | `migration/maas-enablement-investigation.md` (Step 13) |
| Both existing MaaS models answer, one per pool | `migration/README.md` |
| 36x decode gap between pools on identical weights | `migration/latency-baseline.md` |

**Added by this demo, and therefore not yet proven:**

| Item | State |
|---|---|
| A single request crossing Praxis → llm-d-sc → MaaS → model | not yet run |
| A third MaaS model (`qwen3-14b-maas`) scheduling and answering | not yet applied |
| Which label a given prompt actually receives, in this deployment | not yet observed; anchors predict it, they do not guarantee it |
| End-to-end latency of the chain | not measured; no number is claimed |

Nothing in the stored records measures that chain, so nothing here states its
latency or its reliability. It is recorded as a demo *and* as an open
verification item until the run below is executed and its output captured.

## Running it

Prerequisites:

1. Cluster access to `rhgaudi3s2` (the demo objects live in `agma-spike` and
   `ai-models`).
2. A MaaS API key for a subscription that lists all three models
   (`maas-access.yaml`), stored as a Secret in `agma-spike` under key `api-key`.
3. The MaaS gateway Service name, currently
   `maas-default-gateway-data-science-gateway-class` in `openshift-ingress`.
4. One free Intel accelerator. Last known: 8 allocatable, 6 in use; the third
   model takes it to 7. Re-check `oc describe node` — a 14B that cannot
   schedule is a demo that never starts.

Files:

| File | Role |
|---|---|
| `praxis/maas.yaml` | gateway config; carries the four "NOT YET RUN" items |
| `maas-model-qwen3-14b.yaml` | third model: `LLMInferenceService` + `MaaSModelRef` |
| `maas-access.yaml` | demo superset of `migration/maas-access-and-quota.yaml`, adding one `modelRef` per list so the third model is reachable instead of 403 |

The selector map that goes with `praxis/maas.yaml`:

```
PRAXIS_SEMANTIC_SELECTOR_MAP=SIMPLE=publishers/ai-models/models/qwen25-3b-maas,MEDIUM=publishers/ai-models/models/granite-31-8b-maas,COMPLEX=publishers/ai-models/models/qwen3-14b-maas,REASONING=publishers/ai-models/models/qwen3-14b-maas,else=publishers/ai-models/models/qwen3-14b-maas
PRAXIS_SEMANTIC_SELECTOR_DEFAULT_MODEL=publishers/ai-models/models/qwen3-14b-maas
```

One prompt per branch, paraphrased from the anchors rather than copied, so the
result is classification and not the exact-match cache answering:

| Prompt | Expected label | Expected model |
|---|---|---|
| "What is the capital of Portugal?" | `SIMPLE` | `qwen25-3b-maas` |
| "Write a Python function that reads a CSV file and returns the total of one column." | `MEDIUM` | `granite-31-8b-maas` |
| "Design a microservices architecture for an online store with inventory, orders and payments." | `COMPLEX` | `qwen3-14b-maas` |
| "Prove by induction that the sum of 1 to n equals n(n+1)/2." | `REASONING` | `qwen3-14b-maas` |

Deploy steps are deliberately not written yet: they depend on the four items
marked "NOT YET RUN" in `praxis/maas.yaml`, and documenting a deployment before
it has been executed once is how a demo starts claiming things it never did.

## What this demo does not claim

- **Not a production topology.** Single replica per component, POC Postgres,
  no HA, no backup.
- **No measured latency or throughput for the full chain.** The per-layer
  numbers exist; the sum does not.
- **No claim that the classifier is always right.** It ranks prompts against
  anchors; a prompt can sit between two labels. The demo shows the mechanism,
  and reports the labels it actually observes rather than the ones it expected.
- **No multi-tenant isolation.** Access is `system:authenticated`; there is one
  tenant.
- **No non-chat path.** `model_selection` is conditioned on
  `POST /v1/chat/completions`. Any other path bypasses selection and would hit
  the MaaS root with the client's model name, which does not route.
