# Semantic routing spike: llm-d-sc drives gateway policy

A customer wants the gateway to choose a model *from the content of the
request*, not from a static list of candidates: a short factual question should
land on a small model, a proof should land on the Intel accelerator backend.
This spike wires that behaviour end to end and records what was measured and how.
Two shapes were measured on the live cluster: a two-stage gateway (works on the
published image plus one custom stage) and a one-hop gateway (`model_selection`
with a wired selector). Both are green; see
[Forward path, exercised](#forward-path-exercised-one-hop-measured).

This material is **lab-only**. It does not ship in the published quickstart,
which keeps its verified single-upstream boundary. See
[What does not ship](#what-does-not-ship).

## Design

```mermaid
flowchart LR
    C[client<br/>model: approved-model] --> I[praxis ingress<br/>custom build]
    I -->|prompt| S[classify-shim]
    S -->|gRPC Classify| D[llm-d-sc]
    D -->|ranked labels| S
    S -->|"JSON: label = SIMPLE"| I
    I -->|"request + X-Complexity: SIMPLE"| P[praxis-policy<br/>STOCK 0.14.0]
    P -->|SIMPLE| SMALL[qwen25-3b-cpu]
    P -->|"else / no signal"| LARGE[Intel accelerator backend]
```

The client always sends the same model name, `approved-model`. Two independent
mechanisms decide where it goes:

| Stage | Image | Job |
|-------|-------|-----|
| ingress | upstream v0.14.0 built with `http-callout-filter` | call the classifier, stamp its answer as a request header |
| policy | **published 0.14.0**, pinned by digest | route on that header, rewrite the model name per backend |

**The classifier holds no routing authority.** llm-d-sc returns ranked evidence
(labels and scores) with no route field; the gateway's own configuration
decides what each label means. Changing the policy never requires touching the
classifier.

**classify-shim is a translator, not a decision-maker.** llm-d-sc speaks gRPC;
`http_callout` speaks HTTP. The shim reads the last user message, calls
`Classify`, and returns the top label as JSON, which the callout extracts as a
result key. It applies no thresholds.

## Why two stages

Three constraints rule out the obvious single-hop design when the classifier's
answer arrives through `http_callout`. Each was confirmed rather than assumed.
They do not rule out a purpose-built filter — see
[Forward path, exercised](#forward-path-exercised-one-hop-measured).

**1. A filter condition only ever sees the original client headers.**
`should_execute_bound_selected` passes `req` as the header source, so a header
injected by `http_callout` is invisible to a later filter's `conditions` in the
same chain. A callout cannot gate model selection in the hop that produced it.

```
crates/filter/src/condition/request.rs
pub(crate) fn should_execute_bound_selected(...) {
    match should_execute_from(conditions, req, req, bound, selected) {
```

**2. A branch chain cannot run a body filter.** The model rewrite reads and
writes the JSON body, so it cannot be moved into a branch to work around (1).
The validator states it plainly:

```
filter 'model_to_provider' in branch 'simple' declares body access,
but body hooks never execute for branch filters
```

**3. Two cluster-selecting filters before one `load_balancer` are rejected:**

```
pipeline contains multiple cluster-selecting filters before load_balancer
(model_to_provider, model_to_provider)
```

Together these mean classification and policy cannot share a hop. What *does*
cross a hop boundary is a request header: a branch chain hanging off the callout
can run a request-phase `headers` filter that sets `x-complexity`, and pending
mutations are applied to the upstream (next-hop) request. The router sees the
request as earlier request-phase filters left it. So the split is:

- **ingress** turns a body-level fact into an egress header (needs the custom build);
- **policy** reads that header as an ordinary request header (stock filters only).

The policy stage is deliberately the published image. If the routing policy
ever needs a fork, this design has failed.

### Why the stamp is a branch, not `inject_headers`

The obvious way to stamp is `http_callout`'s own `inject_headers`. It does not
survive a config-level strip, and the ordering is subtle:

```
crates/protocol/src/http/pingora/handler/request_filter/header_mutations.rs
pub(super) fn apply_pending_header_mutations(...) {
    // 1. generic removes
    // 2. to_set  <- callout inject_headers lands here
    // 3. the headers filter's ordered remove/set/add log  <- a strip runs here
    // 4. generic extras
```

Pending mutations are applied as generic removes, then callout sets, then the
`headers` filter's ordered log. Stripping a client-supplied `x-complexity` is
step 3, so it *erases* a value injected at step 2. Stripping and injecting the
same name in one hop cannot both work.

The branch-stamp is the way out: the callout's `on_result` branch fires on the
extracted label, and its `headers` filter mutation is appended to the ordered
log *after* the strip. The strip stays, the stamp survives, and the ordering is
the reason — not a preference.

## Fail-open, and why the shim returns 200

`http_callout` rejects the request outright on any non-2xx response; its
`on_failure: open` covers transport errors only. A shim that returned 503 when
the classifier was unavailable would therefore take the gateway down with the
classifier.

So the shim degrades *soft*: classifier failure yields HTTP 200 with
`{"label": "UNKNOWN", "degraded": true}` and **no `X-Complexity` header**. The
policy stage treats a missing header as "no semantic evidence" and applies its
default route. Losing the classifier costs routing quality, not availability.

The same rule applies to anything the shim cannot interpret — a body that is
not JSON, an empty prompt, a non-chat path. It answers 200-with-no-header and
lets the request through unclassified, because a 4xx from the shim would become
a gateway-level rejection for traffic the backend could have served.

## Client headers cannot pick a route

The ingress stage removes `x-complexity` before the callout runs, and the only
thing that can re-add it is the callout's own `on_result` branch. A client that
sends `X-Complexity: SIMPLE` to force the cheap model has that header stripped;
only the classifier's verdict reaches the policy stage.

This holds on the degraded path too, which is the interesting case: when the
callout fails, no branch fires, nothing re-stamps the header, and the policy
stage takes its default route. A client cannot use a classifier outage as a
window to pick its own route.

## Proof status

Measured, on a live cluster (`agma-spike` namespace):

| Claim | Result |
|-------|--------|
| shim degrades to 200-with-no-header on every failure shape | pass (offline: `make test-shim`, 19 cases) |
| policy stage validates on stock 0.14.0 | pass (`--validate`) |
| policy stage routes correctly on a stamped header | pass: no header → accelerator, `SIMPLE` → `qwen25-3b-cpu`, `REASONING` → accelerator |
| policy stage needs no fork | pass (runs from the published digest) |
| ingress stamps the classifier's verdict end to end | pass (`make verify`): short prompt → `qwen25-3b-cpu`, proof → `gaudi-qwen3-14b` |
| a client header cannot force a route | pass (`make verify`): two spoof attempts both ignored |
| classifier down does not break requests | pass (`make verify-failopen`): 200 on the default route |
| forged header cannot force a route while the classifier is down | pass (`make verify-failopen`) |
| one hop: `model_selection` + selector routes without a second gateway | pass (`make verify-single`): 7/7, both prompts correct |
| one hop ignores both a forged routing header and a forged body model | pass (`make verify-single`) |
| one hop serves a request that omits `model` entirely | pass (`make verify-single`) |
| a non-POST request cannot obtain a completion | pass (`make verify-single`): `405` from the selected backend |
| selector decisions are counted per outcome | pass: `mapped 2`, `fallback 3` after `verify-single`; `unavailable 2` after `verify-single-degraded` |
| one hop degrades to the default model with the classifier down | pass (`make verify-single-degraded`): 2/2 |

All rows are measured. Nothing here is projected. The commands in
[Run it](#run-it) reproduce every row.

Digests used:

| Image | Digest |
|-------|--------|
| `classify-shim:spike` | `sha256:16da2add4f153b2b7436a52014b32c4ebbde0bd1f19c9c1f73579fc61ca6e646` (structural labels, 2026-12-18; superseded `sha256:a9e5544f…`) |
| Praxis 0.14.0, stock (policy stage) | `sha256:62bdf736829d8f2855c0a84bd1f80680aac379a263838835383cde8a56dfaedb` |
| Praxis 0.14.0 + `http-callout-filter` (ingress) | `sha256:831b08656d4869aab3c4b7f77441be79ae26a390986f47b61118589143bf2dbf` |
| upstream `main` + `semantic-http-selector` (one hop) | `sha256:5450db6a5aa8de2e2192faf8ab9147cdfac237d9fcf13611d8a0bf502a0fe1c9` |

The stock pin is the `linux/amd64` platform manifest, not the tag's index
(`sha256:4b308354…`). Pinning the platform manifest is deliberate: it removes
the "which platform did I get" question from the proof. The node still reports
the index digest as the pod's `imageID` because that is the reference it pulled,
so the two numbers differ by design and both are correct.

## Run it

```bash
export KUBECONFIG=~/.kube/config-rhgaudi3s2

make test-shim        # offline: shim contract, 19 cases, no cluster needed
make build            # both in-cluster images; Praxis compiles, ~15 min
make deploy           # ConfigMaps generated from praxis/*.yaml, then rollout
make verify           # routing + client-header spoofing resistance
make verify-failopen  # classifier scaled to zero; requests still served
make undeploy         # remove everything this spike created
```

The one-hop experiment is a separate path with the same outcome:

```bash
make build-semantic          # fetch the pinned upstream commit, apply patch/, build (~15-25 min)
make test-selector           # offline: the selector's pure rules, in the image's Alpine base
make deploy-single           # one-stage gateway
make verify-single           # 7/7: both prompts, forged header/model, no model, non-POST
make verify-single-degraded  # classifier at zero; default model, still not client-controlled
```

`deploy/single.yaml` runs the image by digest, not by tag: a rebuild produces a
new digest and `make deploy-single` will keep running the recorded one until the
image line is updated deliberately. That is what makes the result above
reproducible.

`make validate` checks the policy stage against the published image locally
with podman. The ingress stage cannot be validated that way: it needs
`http_callout`, which no published image carries.

The two ConfigMaps are generated from `praxis/ingress.yaml` and
`praxis/policy.yaml` at deploy time, so the files in git are the only copy and
cannot drift from what runs.

## Deployment cost: the classifier's NetworkPolicy

llm-d-sc is deliberately isolated by `bakeoff-llm-d-sc-private` in
`cost-aware-inference-demo`: that policy admits only pods labelled
`app: proof-api` in its own namespace. Nothing outside it can reach the
classifier until someone with authority over that namespace says so.

Semantic routing therefore requires an explicit grant. `deploy/netpol.yaml` adds
one narrow, additive policy — the `classify-shim` pods in `agma-spike`, on port
50051, and nothing else. The original policy stays in force.

This is worth stating plainly because it is a cross-team dependency, not a
manifest detail: the gateway team cannot make content-based routing work without
a change in the namespace that owns the classifier. Budget for that conversation
the same way you would budget for an API key.

## Forward path: this becomes one filter

The two-stage split exists because `http_callout` cannot deliver its answer
early enough for a same-hop route. That is a timing property, not a limit of the
design: body-phase (pre-read) header mutations are applied to the request
immediately (`pipeline.rs:181`), while pending mutations — where a callout's
result travels — are applied only at forward time (`pipeline.rs:610`), after
every `on_request` filter has run.

Upstream is building the single-hop version. `model_selection` has an
`auto_route` mode that disregards client preference, invokes a platform selector
during body pre-read, and writes the chosen model into both the body and the
routing header. The seam is the `SemanticModelSelector` trait. It is stronger
than this spike on every axis that matters here:

| Concern | This spike | `auto_route` selector |
|---------|-----------|------------------------|
| client bias | strip + re-stamp | selector input has no `model` member |
| stamp ownership | ingress config, order-sensitive | the filter owns body and stamp |
| degradation | 200 with no header (a `http_callout` artifact) | measured: default model, still 200 (no selector at all: `503 semantic_unavailable`) |

One axis runs the other way, and only the experiment below revealed it:
`model_selection` classifies POST bodies only, so the one-hop path leaves
non-POST requests client-steerable, while this spike's strip is unconditional.
That gap is recorded below rather than smoothed over.

In the public tree the filter and trait ship, but no production selector is
installed — `auto_route` returns `503 semantic_unavailable`. An OpenShift AI
deployment is expected to wire llm-d-sc as that selector.

## Forward path, exercised: one hop, measured

This section is no longer a prediction. The selector seam was implemented,
built, deployed, and verified on the same two backends.

**What ran.** Upstream `main` at the commit pinned by `PRAXIS_REF` in the
`Makefile` (`9c9ffd6d3bcec95599d89df8f847a7bb7c2cf2eb`) plus
`patch/semantic-http-selector.patch`, built in-cluster with
`PRAXIS_AI_FEATURES=full,semantic-http-selector` and pushed as
`praxis-ai-semantic@sha256:5450db6a5aa8de2e2192faf8ab9147cdfac237d9fcf13611d8a0bf502a0fe1c9`.
The patch adds one `SemanticModelSelector` over the existing sub-request client,
configured entirely from the environment, gated so an unpatched build is
unchanged. The committed patch differs from the tree that was built in one
`#[cfg(test)]` assertion (a unit test passed a label the sample map already
recognises); test modules are not compiled into a release build, so the run above
exercised the same code this patch contains. `praxis/single.yaml` is the whole
policy:

```
model_selection (auto_route, POST /v1/chat/completions)
  -> router on X-Gateway-Model-Name
  -> load_balancer
```

There is no model-rewrite filter: selection writes the backend's own model name,
which is the contract both backends enforce with a 404.

**What the selector needs, and what it tells you.** Classification is environment
configuration only, so no classifier URL is compiled in:

| Variable | Meaning |
|----------|---------|
| `PRAXIS_SEMANTIC_SELECTOR_URL` | classifier endpoint; unset keeps `auto_route`'s `503` |
| `PRAXIS_SEMANTIC_SELECTOR_TIMEOUT` | per-call timeout, default `2s` |
| `PRAXIS_SEMANTIC_SELECTOR_MAP` | `LABEL=model,...`; `else=model` catches unknown labels |
| `PRAXIS_SEMANTIC_SELECTOR_DEFAULT_MODEL` | model used when there is no usable label |
| `PRAXIS_SEMANTIC_SELECTOR_ALLOW_PRIVATE` | allow a private classifier address; **default off** |

`ALLOW_PRIVATE` defaults off so the seam cannot quietly acquire the ability to
call arbitrary private addresses; the in-cluster shim is a private Service, so
`deploy/single.yaml` opts in explicitly.

Every decision increments `praxis_semantic_selector_decisions_total{outcome}`,
with `outcome` one of `mapped` (label matched), `fallback` (the `else` entry
applied), `unmapped` (unknown label, no `else`, so the default model was used and
a warning was logged), or `unavailable` (transport error, timeout, non-2xx, or no
label). A change in routing behaviour appears as a shift between those four, not
as a silent default.

The admin listener is disabled upstream unless configured, so the counter is only
scrapable when `admin.metrics_address` is set (`praxis/single.yaml` sets it to
`0.0.0.0:9901`). Measured after one `make verify-single` run:

```
praxis_semantic_selector_decisions_total{outcome="fallback"} 3
praxis_semantic_selector_decisions_total{outcome="mapped"} 2
```

which is the five POST checks: the two `SIMPLE` prompts match the map, and the
three proof-prompt checks take `else`. Nothing was counted from the `GET`/`PUT`
requests, which is the gap described below made visible. With the classifier
scaled to zero, the same counter shows
`{outcome="unavailable"} 2` — the degraded path is counted as unavailable, not
silently recorded as a successful decision.

**Result — `make verify-single`, 7/7:**

| Check | Outcome |
|-------|---------|
| "What is the capital of Portugal?" | `qwen25-3b-cpu` |
| "Prove by induction that the sum of the first n odd numbers is n squared." | `gaudi-qwen3-14b` |
| forged `X-Gateway-Model-Name: qwen25-3b-cpu` on the proof prompt | `gaudi-qwen3-14b` |
| forged body `model: qwen25-3b-cpu` on the proof prompt | `gaudi-qwen3-14b` |
| request with **no** `model` at all | `qwen25-3b-cpu` |
| `GET /v1/chat/completions` with a forged header | `405` from the backend, no completion |
| `PUT /v1/chat/completions` with a valid chat body | `405` from the backend, no completion |

**Result — `make verify-single-degraded`, classifier at zero replicas, 2/2:**
request served on the default `gaudi-qwen3-14b`; a forged header still cannot
divert it. The degraded path is fail-open *and* still not client-controlled.

**Why it works, in one line.** `model_selection` runs during body pre-read; its
stamp is applied by `apply_pre_read_mutations` (`pipeline.rs:181`) *before* the
main request phase runs `on_request`, where `router` reads headers. That single
phase boundary is the entire difference from the two-stage workaround.

| Concern | Two-stage spike | One-hop selector (measured) |
|---------|-----------------|------------------------------|
| hops | 2 gateways | 1 |
| client bias | strip + re-stamp in config | selector input has no `model` member |
| stamp ownership | ingress config, order-sensitive | the filter owns body and stamp |
| model rewrite | required filter | not needed — selection writes the served name |
| degradation | shim returns 200 with no header | default model, request still 200 |

**Residual gap, measured rather than assumed.** `model_selection` only classifies
POST bodies, and a route cannot be scoped by method: `RouteRaw` has no `methods`
field and its `deny_unknown_fields` rejects one, so no configuration closes this.
A non-POST request therefore keeps the client's routing header, and the router
honours it. Measured: `GET` and `PUT` to `/v1/chat/completions` with a forged
`X-Gateway-Model-Name` are forwarded by Praxis (`via: 1.1 praxis`) to the backend
the client named, and the client receives that backend's own
`405 Method Not Allowed` (`Server: uvicorn`) — no completion, no inference, no
data. So the gap is client-controlled *backend selection for requests that cannot
be served*, not a bypass that yields output. It is still a gap: it must be closed
by method-scoped routes, or by a selector that also handles non-POST, before this
is more than a lab result.

**What this does not change.** The selector is a lab patch, not a published
artifact. No released Praxis image carries `semantic-http-selector`, so the
adoption story is still "custom build". When a published image carries the
selector, this spike should be retired: no patch, no shim, no second hop. See
[ADR 0008](../../docs/decisions/0008-semantic-routing-two-stage.md).

What survives that transition is the evidence: the classifier separates these
prompts at ~0.999, the routing policy is expressible in stock filters, the
NetworkPolicy grant is still required, and "degrade without breaking requests,
without becoming client-controlled" is still the property to test — now proven
in both topologies.

## What does not ship

- **Nothing here is in the published quickstart.** That repository keeps its
  verified single-upstream boundary and its own pinned Praxis version.
- **No published Praxis image carries `http_callout`, and none carries
  `semantic-http-selector`.** Both are cargo features off in release builds. The
  single-hop path still needs a custom build, which is a real adoption cost and
  the reason this is a spike rather than a recommendation — the hop count
  changed, the shipping story did not.
- **The classifier is not a router.** llm-d-sc supplies evidence only. Any
  claim that it "routes" would be wrong.
- **Model-name rewriting is mandatory, not cosmetic.** Both backends return
  HTTP 404 for a model name they do not serve, so `approved-model` must be
  rewritten per backend.
- **This is not a hardware or performance claim.** It proves a routing path on
  the two backends that already existed in the demo namespace.

## Files

| Path | Purpose |
|------|---------|
| `praxis/ingress.yaml` | classify + stamp stage (custom build) |
| `praxis/policy.yaml` | stock-only routing policy |
| `shim/app.py` | gRPC → HTTP bridge, fail-soft degradation |
| `shim/test_shim.py` | offline contract tests for the shim |
| `proto/classify.proto` | classifier contract |
| `shim/classify_pb2*.py` | generated gRPC stubs, committed because the image builds from a local directory |
| `deploy/builds.yaml` | ImageStreams + BuildConfigs for both images |
| `deploy/spike.yaml` | workload manifests (no ConfigMaps; generated) |
| `deploy/netpol.yaml` | the cross-namespace grant the classifier requires |
| `deploy/verify.py`, `deploy/verify-pod.yaml` | assertion-based end-to-end checks |
| `praxis/single.yaml` | one-hop policy: `model_selection` → `router` → `load_balancer` |
| `patch/semantic-http-selector.patch` | `SemanticModelSelector` seam against upstream `main` |
| `deploy/single.yaml` | one-hop Deployment + Service with the selector env |
