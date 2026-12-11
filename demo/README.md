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
| Which model should answer *this prompt*? | **llm-d-sc** | classifier returns a label; the gateway maps label → model |
| May this caller use it, and how much? | **MaaS** | API key → subscription → per-model token quota and metering |
| What actually generates the tokens? | **pool** | vLLM on an Intel accelerator or on CPU |

That separation is the point. The classifier holds no routing authority (it
returns labels, not routes); MaaS holds no scheduling authority (it admits or
rejects, it does not choose); Praxis holds no model knowledge beyond a
label→id map.

## The chain

```
client
  │  POST /v1/chat/completions   model: approved-model
  ▼
Praxis  ── classify-shim ──gRPC──▶ llm-d-sc
  │                                   │ label: SIMPLE | else
  │  ◀────────────────────────────────┘
  │  body model := publishers/ai-models/models/<name>
  │  X-Gateway-Model-Name := same
  │  Authorization: Bearer <MaaS key>        (injected; the client never holds it)
  ▼
MaaS gateway (Kuadrant)  ── API key → subscription → token quota → metering
  │
  ├── publishers/ai-models/models/qwen25-3b-maas     → CPU pool
  └── publishers/ai-models/models/granite-31-8b-maas → Intel accelerator pool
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
| MaaS authenticates, meters, and 429s per model | `migration/maas-enablement-investigation.md` (Steps 14–15) |
| MaaS root path works with a fully-qualified body model | `migration/maas-enablement-investigation.md` (Step 13) |
| Both MaaS models answer, one per pool | `migration/README.md` |
| 36x decode gap between pools on identical weights | `migration/latency-baseline.md` |

**Added by this demo, and therefore not yet proven:** a single request that
crosses Praxis → llm-d-sc → MaaS → model. Nothing in the stored records measures
that chain, so nothing here claims its latency or its reliability. It is
recorded as a demo *and* as an open verification item until the run below is
executed and its output captured.

## Running it

Prerequisites:

1. Cluster access to `rhgaudi3s2` (the demo objects live in `agma-spike` and
   `ai-models`).
2. A MaaS API key for a subscription that lists both models
   (`migration/maas-access-and-quota.yaml`), stored as a Secret in `agma-spike`
   under key `api-key`.
3. The MaaS gateway Service name, currently
   `maas-default-gateway-data-science-gateway-class` in `openshift-ingress`.

The configuration is `praxis/maas.yaml`. Deploy steps are deliberately not
written yet: they depend on the three items marked "NOT YET RUN" in that file,
and documenting a deployment before it has been executed once is how a demo
starts claiming things it never did.

## What this demo does not claim

- **Not a production topology.** Single replica per component, POC Postgres,
  no HA, no backup.
- **No measured latency or throughput for the full chain.** The per-layer
  numbers exist; the sum does not.
- **No multi-tenant isolation.** Access is `system:authenticated`; there is one
  tenant.
- **No non-chat path.** `model_selection` is conditioned on
  `POST /v1/chat/completions`. Any other path bypasses selection and would hit
  the MaaS root with the client's model name, which does not route.
</content>
