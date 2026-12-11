# ADR 0008: Semantic routing is a two-stage pattern, and stays lab-only

## Status

Accepted

Scope: `spike/semantic-routing/`. This ADR records a design finding. It does not
change the Track 1–3 material or the published quickstart.

## Context

The customer story is content-based routing: let a request's own text decide
whether it goes to a small CPU model or the Intel accelerator backend. llm-d-sc
already exists in the demo namespace as a semantic classifier over gRPC.

The intuitive design is one Praxis pipeline: call the classifier, read its
answer in a condition, select the model. That design does not validate, for
three independent reasons found in source and confirmed with `--validate`:

1. Condition evaluation passes the original request as the header source
   (`should_execute_bound_selected`), so a header injected by `http_callout` is
   invisible to a later filter in the same chain. The underlying cause is
   ordering, not impossibility: see [Forward path](#forward-path-the-same-hop-seam-already-exists).
2. Moving the model rewrite into a branch chain to work around (1) is refused:
   "body hooks never execute for branch filters".
3. Two cluster-selecting filters before one `load_balancer` are refused, so
   conditional cluster selection cannot be expressed as two model selectors.

A request header does cross a hop boundary, but not for free. `http_callout`'s
own `inject_headers` does not survive a config-level strip of the same name:
pending header mutations are applied as generic removes, then callout sets, then
the `headers` filter's ordered remove/set/add log
(`apply_pending_header_mutations`). A strip is in the last group, so it erases
an injected value. The stamp must instead come from a branch chain on the
callout result, whose `headers` mutation is appended after the strip. That
ordering, not preference, is why the branch exists.

## Decision

Semantic routing is implemented as two Praxis stages joined by an HTTP hop:

- **ingress** — runs `http_callout` against a gRPC→HTTP translator
  (`classify-shim`) that fronts llm-d-sc, then stamps the classifier's top label
  as `X-Complexity` on the outbound request from a branch `on_result` chain
  (not from `inject_headers`, which the ordering above makes unusable alongside
  a strip). Requires a custom Praxis build because `http_callout` is behind the
  off-by-default `http-callout-filter` cargo feature.
- **policy** — the published Praxis 0.14.0 image, pinned by digest. Routes on
  `X-Complexity` and rewrites the client-facing model name per backend. Stock
  filters only.

The classifier is treated as an evidence source, never as a router: llm-d-sc
returns ranked labels with no route field. Routing authority stays in gateway
configuration.

The translator degrades to HTTP 200 with no routing header when the classifier
is unavailable, because `http_callout` rejects non-2xx responses outright and
its `on_failure` policy covers transport errors only. A missing header means
"no evidence", and the policy stage applies its default route.

Client-supplied `X-Complexity` is removed at ingress before the callout, so the
routing signal can only come from the classifier.

## Consequences

- The policy half is provable on the published image; only classification needs
  a fork. This bounds the adoption cost and is the main reason to keep the
  two-stage shape rather than ask upstream for a single-hop primitive.
- Semantic routing cannot ship in the published quickstart while
  `http_callout` is unpublished. The quickstart keeps its verified
  single-upstream boundary.
- The pattern adds a network hop and a second process per request; both are
  deployment costs, not application changes — the client contract stays a
  single model name on a single endpoint.
- Reading a private classifier cross-namespace requires an explicit
  NetworkPolicy grant from the namespace that owns it. The grant is additive and
  narrow, but it is an organizational dependency: content-based routing cannot
  be delivered by the gateway team alone.
- Fail-open is a property of the classifier path, not of the model path: the
  gateway remains available when the classifier does not. The degraded path
  also stays unforgeable, because no branch fires and nothing re-stamps the
  routing header.
- This two-stage shape is a **bridge**, not a recommendation. See
  [Forward path](#forward-path-the-same-hop-seam-already-exists).

## Forward path: the same-hop seam already exists

The explanation above is about *when* a classifier's answer exists, not about
whether one hop can route on it. Two different mutation channels apply at two
different times:

```
crates/protocol/src/http/pingora/handler/request_filter/pipeline.rs
:181  apply_pre_read_mutations(session, &mut request, &pre_read.mutations)
      // body-phase (pre-read) mutations land on the request immediately
:610  apply_pending_header_mutations(...)
      // ordinary pending mutations land only when the request is forwarded
```

`http_callout` produces its result at the branch point, after body read, so its
mutations travel on the pending channel at `:610` — after every `on_request`
filter has already run. A filter that classifies *during body pre-read* and uses
the pre-read channel has no such limit: downstream routing in the same chain
sees its stamp.

Upstream is building exactly that. `model_selection` has two modes, and
`auto_route` is the semantic one:

- `respect_client` (default) — require a valid body `model`, stamp it, never
  classify.
- `auto_route` — disregard client preference, invoke a platform selector, and
  write the chosen public model into **both the body and the routing header**.

The seam is the `SemanticModelSelector` trait
(`filters/src/inference/model_selection.rs`). Its contract is stronger than this
spike in three ways:

| Concern | This spike | `auto_route` selector |
|---------|-----------|------------------------|
| client bias | strip `x-complexity`, re-stamp from the callout branch | selector input has **no `model` member**; client intent cannot bias selection |
| who owns the stamp | ingress config, order-sensitive | the filter owns the final body model and routing stamp |
| degradation | 200 with no header, because `http_callout` rejects non-2xx | selector returns a `Rejection`; 429/503 keep their status, body, and headers |

That last row matters: "degrade to 200 with no routing header" is an artifact of
`http_callout`, not a design ideal. The platform contract expresses degradation
as a policy decision instead.

State of the seam in the public tree today: the filter, both modes, the trait,
and its tests are present, but no production selector implementation ships —
`install_pipeline_extensions` installs none, so `auto_route` returns
`503 semantic_unavailable` in that build. An OpenShift AI deployment is expected
to wire llm-d-sc as the selector. When a published image carries that wiring,
this ADR and the whole two-stage spike should be retired in favour of a single
`model_selection` filter.

Two constraints carried forward from the current filter docs, because they
shape any adapter built on it: selection initially covers only
`POST /v1/chat/completions`, and bypassed requests retain client-supplied
routing-header values, so any chain that routes on the selection header must be
guarded with method/path `conditions`.

## Update: the forward path was exercised

The seam was implemented and measured, so this is no longer a projection.
`patch/semantic-http-selector.patch` adds a `SemanticModelSelector` over the
existing sub-request client, behind a `semantic-http-selector` cargo feature
(unset build unchanged). Built from upstream `main` at the commit pinned by
`PRAXIS_REF` (`9c9ffd6d3bcec95599d89df8f847a7bb7c2cf2eb`) as
`sha256:5450db6a5aa8de2e2192faf8ab9147cdfac237d9fcf13611d8a0bf502a0fe1c9`,
deployed by digest as `praxis/single.yaml`
(`model_selection` `auto_route` → `router` → `load_balancer`, no rewrite
filter).

Measured, `make verify-single` 7/7 and `make verify-single-degraded` 2/2:

- short factual prompt → `qwen25-3b-cpu`; proof prompt → `gaudi-qwen3-14b`;
- a forged `X-Gateway-Model-Name` and a forged body `model` are both ignored;
- a request that supplies no `model` is still selected and served;
- with the classifier at zero, requests are served on the default model and a
  forged header still cannot divert them;
- `GET` and `PUT /v1/chat/completions` with a forged header yield no completion.

The mechanism is the phase boundary above, confirmed by the run: the selector's
stamp is applied at `pipeline.rs:181` before the main request phase, so `router`
in the same chain reads it. The two-stage split was never a design limit — only
`http_callout`'s pending-channel timing.

Two properties were added to the seam because a prototype that calls a private
endpoint should not do so silently: the classifier address policy is
env-controlled and **defaults to refusing private addresses**
(`PRAXIS_SEMANTIC_SELECTOR_ALLOW_PRIVATE`), and each decision increments
`praxis_semantic_selector_decisions_total{outcome}` as `mapped`, `fallback`,
`unmapped`, or `unavailable`, so a routing shift is visible instead of silent.

**The residual gap, measured.** `model_selection` only classifies POST bodies and
a route cannot be scoped by method (`RouteRaw` has no `methods`;
`deny_unknown_fields` rejects one), so a non-POST request keeps the client's
routing header and the router honours it: Praxis forwards the request to the
backend the client named (`via: 1.1 praxis`) and that backend answers
`405 Method Not Allowed` (`Server: uvicorn`). The client-controlled outcome is
*which backend receives an unservable request*, not any inference or data. That
is narrower than "bypasses selection and gets a completion", and still a gap.

**Decision unchanged.** The one-hop path is a lab result, not a shipping one: no
published image carries `semantic-http-selector`, so it still requires a custom
build, and non-POST requests remain client-steerable (to a `405`) until routes
can be method-scoped or the selector covers every method. Retain the two-stage
spike as the reproducible record; retire both it and this patch when a published
image carries the selector.
