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
   invisible to a later filter in the same chain.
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
- If upstream later exposes classification results to same-hop conditions, this
  ADR should be revisited and the two stages collapsed.
