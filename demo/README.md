# Demo: one request through Praxis, llm-d-sc and MaaS

This directory is a **demo artifact**, not part of the proof record. It does not
change `migration/` and it does not ship in the quickstart
(`ai-gateway-for-model-access`), which keeps its verified single-upstream
boundary. The proof of each individual layer lives in `migration/` and
`spike/semantic-routing/`; this is how they are shown together.

Status: **executed on `rhgaudi3s2` on 2026-12-11.** The numbers in "Measured
run" are observations from that run, not estimates.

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

## Two branches, from a four-label taxonomy

The classifier is not a two-label device with a fiction bolted on. The resident
model is the `complexity` taxonomy — **4 labels, 48 anchors, revision
`scr-default-anchors-v1`** — and all four labels are observed live in this
deployment (see "Measured run"). The labels belong to the classifier; **how many
branches to wire is this demo's choice.**

The demo wires **two branches and two models**, because that is enough to show
the architecture and it costs no new model and no accelerator:

| Classifier label | Observed | Branch | Answering model | Pool |
|---|---|---|---|---|
| `SIMPLE` | 0.99950 | **CPU** | `qwen25-3b-maas` | CPU (no accelerator request) |
| `MEDIUM` | 0.99958 | accelerator | `granite-31-8b-maas` | Intel accelerator (1 card) |
| `COMPLEX` | 0.99984 | accelerator | `granite-31-8b-maas` | Intel accelerator |
| `REASONING` | 0.99945 | accelerator | `granite-31-8b-maas` | Intel accelerator |
| *(no signal)* | — | accelerator | `granite-31-8b-maas` | Intel accelerator |

`SIMPLE` is named explicitly; `else` absorbs everything else, including a
missing, timed-out or degraded label. That makes the degraded path and the hard
path the same path — which is the honest default: when you do not know how hard
a prompt is, send it where it can be answered.

This is a **two-branch** demo, not a claim that three labels are equivalent. The
classifier still returns four labels; the map simply collapses three of them
onto one model. Widening out is mostly an env change — but not entirely: the
`REASONING` tier also needs a longer upstream timeout and a client that reads
`message.reasoning`, because a thinking model with a small budget returns
`content: null`. That is what "The nine-entry map, as applied" records, and it is
why the widening was graded rather than assumed.

## The chain

```
client
  │  POST /v1/chat/completions   model: <anything>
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
  └── publishers/ai-models/models/granite-31-8b-maas → Intel accelerator
```

Three properties make this work without inventing anything new:

- The selector's label→model map is an **environment variable**
  (`PRAXIS_SEMANTIC_SELECTOR_MAP`), so re-pointing it at MaaS-published ids is
  configuration, not a code change.
- The MaaS **root** path routes when the body `model` is the fully-qualified
  `publishers/<ns>/models/<name>` id (measured, `migration/maas-enablement-investigation.md`
  Step 13), and the selector writes exactly that id into the body.
- Praxis trusts the gateway's TLS certificate through a **config field**,
  `runtime.upstream_ca_file`, not an environment variable. The gateway's cert is
  signed by the OpenShift service CA, which is not in the image's public trust
  store; without this the hop fails verification.

**One honest caveat about the router.** The router still splits on the stamp
(`SIMPLE` → `maas-cpu`, everything else → `maas-accel`), but in this deployment
both clusters point at the *same* gateway Service. So the pool split is carried
by the **model id in the body**, which MaaS resolves to the
`LLMInferenceService` that owns the pool — the endpoint choice is currently
cosmetic. That is a real division of labour, but if you want the router split to
be load-bearing, give each cluster a distinct endpoint.

## Measured run

Run from a pod in `redhat-ai-gateway-infra`, against
`http://praxis-single.agma-spike.svc:8080/v1/chat/completions`, with the client
sending a nonsense model name (`"client-sent-name"`) so that any correct model
in the answer proves the selector overwrote it. Reproduce with
`verify-e2e.sh`.

| Prompt (paraphrased from anchors) | Label | Model that answered | `x-gateway-model-name` | HTTP |
|---|---|---|---|---|
| "What is the capital of Portugal?" | `SIMPLE` | `qwen25-3b-maas` | `…/qwen25-3b-maas` | 200 |
| "Write a Python function that reads a CSV file and returns the total of one column." | `MEDIUM` | `granite-31-8b-maas` | `…/granite-31-8b-maas` | 200 |
| "Design a microservices architecture for an online store with inventory, orders and payments." | `COMPLEX` | `granite-31-8b-maas` | `…/granite-31-8b-maas` | 200 |
| "Prove by induction that the sum of 1 to n equals n(n+1)/2." | `REASONING` | `granite-31-8b-maas` | `…/granite-31-8b-maas` | 200 |
| "Summarise the tradeoffs of batching requests at the gateway." | `MEDIUM` | `granite-31-8b-maas` | `…/granite-31-8b-maas` | 200 |

Labels were read from the shim directly (`POST /classify`) and are the same
values the gateway acts on: five prompts, five correct branches, no
client-supplied model surviving to a backend.

End-to-end wall clock, `curl` total from a pod to the Praxis Service, 12–24
output tokens, several samples per branch:

| Branch | Observed | Model / pool |
|---|---|---|
| `SIMPLE` | **1.93 – 2.75 s** (5 samples) | 3B on CPU |
| `else` (MEDIUM … REASONING) | **0.17 – 0.31 s** (9 samples) | 8B on Intel accelerator |

The CPU branch being roughly an order of magnitude slower is consistent with
`migration/latency-baseline.md` and is the *point* of routing: the cheap pool is
cheap in hardware, not in latency. These totals include Praxis, the classifier
call, the MaaS gateway (auth, quota, metering) and decode; they are not a
benchmark, they are a handful of samples.

### Control: what happens with no classifier

Scale the shim to zero and send the `SIMPLE` prompt again:

| Classifier state | Result |
|---|---|
| shim pods deleted (steady state) | **200**, `granite-31-8b-maas`, 3/3 samples |
| shim restored | **200**, `qwen25-3b-maas` |

So the `else` branch really is the degraded path, and the system degrades *up*
rather than failing or silently mis-routing. One caveat: a request issued while
the shim pod was still terminating (a few seconds after `scale --replicas=0`)
returned **500** once. Steady-state absence is a clean fallback; the transition
window is not. That is recorded here rather than smoothed over.

### Under load

Concurrency was measured separately; see `SCALE-TESTS.md`. The stock CPU pool
was the wall (~2.2 s single, ~3–4 rps at best). Praxis and the classifier were
not the limiting hop at any measured load.

Peaks after tuning, at `max_tokens=32` through Praxis. **These are single-wave
burst rates** — `probe.sh` fires one wave of `CONCURRENCY` requests and divides
by how long the wave takes:

| Branch | Concurrency | rps | p50 |
|---|---|---|---|
| Intel accelerator | 128 | **~50** (38–58 across runs) | 1.0–1.2 s |
| CPU (tuned) | 64 | **12.6–14.2** | ~3.0 s |
| CPU (tuned) | 128 | 7.8–23.3 (unstable) | 2.4–9.1 s |

**Sustained load is lower, and that is what to quote for capacity.** Measured
2026-12-16 with a fixed-duration harness: **27–31 rps on one accelerator replica**
(flat from 16 to 128 concurrent — it is saturated, the rest is queueing) and
**~41 rps on two replicas**, ~1.4× for 2× the capacity, additive and uncontended
because the node had a spare card. The pair is throughput, not HA: both pods are
on one node with no PDB.

**128 concurrent is where measurement stopped, not where the stack stopped:**
at 256 the 256 MiB load-generator pod was OOMKilled and returned a handful of
rows. There is no 256 figure for either branch. The long-run ceiling used to be
the subscription — 1M tokens/hour ≈ **2.1 rps sustained**, which ~41 rps burned
in about 3 minutes. Since 2026-12-17 it is **100M tokens/hour**, i.e. ~210 rps of
demo traffic, so the engines bind before the quota does; see `SCALE-TESTS.md`.

The CPU wall turned out to be vLLM's own thread pinning, not the hardware: with
`VLLM_CPU_OMP_THREADS_BIND=auto` it uses one NUMA node (23 cores) no matter what
the pod is given. Binding it across two NUMA nodes and lifting the matching CPU
limit took a single request from **2.19 s to ~0.9 s** and 16-concurrent batch
throughput from **3.3 to ~8.5 rps** (measured, three runs each, medians). The
live cluster runs that tuning; `load/cpu-tune.sh apply|revert` is the change.

Three things worth knowing before quoting those numbers: the `SIMPLE` label
describes the prompt, not the latency — it is still the *slow* branch; the CPU
curve is not monotonic (64 concurrent outran 32, unexplained, probably node
noise); and after ~80 s idle the gateway can return `500` on a fraction of the
first burst (measured 9/16 once, 5/20 later, then 0/20 and 0/64 on
deliberate attempts to reproduce, including one 16-wide burst after 28 minutes
idle), which comes from Kuadrant's WASM shim inside the gateway Envoy failing its
gRPC call — not the model, and not load. It has not reproduced since `13:51Z` on
2026-12-16. Details in `SCALE-TESTS.md`, trap 1.

## Running it

Prerequisites:

1. Cluster access to `rhgaudi3s2`; the demo objects live in `agma-spike` and
   `ai-models`.
2. A MaaS API key bound to a subscription that lists **both** models
   (`maas-access.yaml` documents the policy side; the live objects are in
   `migration/maas-access-and-quota.yaml`). Keys are minted through the gateway,
   not `maas-api` directly, because Authorino injects the `X-MaaS-Username`
   header the minting endpoint requires:

   ```sh
   POST https://maas-default-gateway-data-science-gateway-class.openshift-ingress.svc:443/maas-api/v1/api-keys
     Authorization: Bearer <openshift token>
     {"name":"demo-praxis","subscription":"maas-unlimited"}
   ```

   Port **443**, not 8443; `name` is required, and the key is returned once.
3. The gateway host name, currently
   `maas-default-gateway-data-science-gateway-class.openshift-ingress.svc`.

Files:

| File | Role |
|---|---|
| `install/` | the deployable form of everything below — `oc apply -k demo/install/overlays/rhgaudi3s2`; staging readiness and open gaps in `install/STAGING.md`; see `install/README.md` |
| `HANDOFF-teams.md` | **give this to any team that wants to call the models** — endpoint, key minting, the fully-qualified-id rule, error-code table, quotas, and what the cluster is not. Everything in it was executed on 2026-12-18 |
| `quality/` | the model-quality suite: thirteen asserted claims about what each model can do, plus the 2026-12-18 baseline. `./quality-suite.py` |
| `diagrams.md` | the same chain as Mermaid: workflow/event diagrams for the whole path and each component, plus system architecture per namespace and for the node; every non-obvious edge is tagged measured, configured or inferred |
| `install/base/config/single.yaml` | gateway config: selection, routing, credential injection, `runtime.upstream_ca_file` (mounted into the pod as `single.yaml`) |
| `verify-e2e.sh` | the run above: five prompts, prints label/model/latency. `ASSERT=1` makes it exit non-zero on a misroute; `install/base/cronjob-verify-e2e.yaml` runs it that way every 30 min |
| `maas-access.yaml` | demo superset of the lab policy, adding one `modelRef` per list (not applied to the two-model shape) |
| `install/overlays/rhgaudi3s2/models-*.yaml` | the five applied model definitions (14B, thinking 30B, coder, CPU 8B, vision 8B) — see "The nine-entry map, as applied" |

The selector map that goes with that config (baked into
`install/base/praxis-single.yaml`, not the file). Two-model shape first, which is
what this README describes; the host overlay on `rhgaudi3s2` adds the middle
tiers below it:

```
PRAXIS_SEMANTIC_SELECTOR_MAP=SIMPLE=publishers/ai-models/models/qwen25-3b-maas,else=publishers/ai-models/models/granite-31-8b-maas
PRAXIS_SEMANTIC_SELECTOR_DEFAULT_MODEL=publishers/ai-models/models/granite-31-8b-maas
```

What `base/` actually carries since 2026-12-18, because both tenants render it
and the nine-entry map is the one that has been graded end to end. The four
right-most labels are decided structurally by the shim, not by the classifier:

```
PRAXIS_SEMANTIC_SELECTOR_MAP=SIMPLE=…/qwen25-3b-maas,MEDIUM=…/qwen3-14b-maas,COMPLEX=…/qwen3-14b-maas,REASONING=…/qwen3-30b-thinking-maas,CODE=…/qwen3-coder-30b-a3b-maas,VISION=…/qwen3-vl-8b-maas,LONG=…/granite-31-8b-cpu-maas,XLONG=…/qwen3-14b-maas,else=…/granite-31-8b-maas
```

`else` still carries only the degraded path — the shim never returns a vague label,
even for gibberish — plus a small trickle of prompts whose classification missed
praxis's selector budget. A client cannot pin a model, because
`model_selection` runs in `auto_route` and overwrites the body `model`. Measured
in `install/overlays/rhgaudi3s2/evidence/2026-12-17-routing-matrix.md`,
`.../2026-12-17-selector-fidelity.md`, and `.../2026-12-18-seven-model-routing.md`.

Deployment is the install bundle:

```sh
oc create secret generic maas-api-key -n agma-spike \
  --from-literal=MAAS_API_KEY="$KEY"

oc apply -k demo/install/overlays/rhgaudi3s2
```

That replaced a sequence of `oc set volume` / `oc set env` commands against a
Deployment that already existed — an ordering that could not be reproduced from
git. `oc diff -k demo/install/overlays/rhgaudi3s2` must now return empty; if it
does not, the cluster and this repo have diverged, which is the bug the bundle
exists to catch. Two things to know before applying: the model pods take 2–5
minutes to load, and a model-template change **could not surge** on this node
while it was committed to 98% of its CPU requests (an 8-core request against
~3.3 free), so the old pod had to terminate first. That is no longer the case
after the 2026-12-17 cleanup — roughly 50 cores are free, so the surge pod
schedules and rollouts roll. The card count is the constraint to check instead:
a third replica of a model needs a free card. See `install/README.md`.

Config can be checked before rollout, from inside the running pod, because the
binary takes the path via `-c` and validate is `-t` (there is no bare path
argument):

```sh
oc exec -i -n agma-spike deploy/praxis-single -- \
  sh -c 'cat > /tmp/x.yaml && MAAS_API_KEY=dummy praxis -c /tmp/x.yaml -t; echo EXIT=$?' \
  < demo/install/base/config/single.yaml
```

A healthy start logs `upstream_ca_file=Some("/etc/praxis-ca/service-ca.crt")`.
`None` there means the gateway certificate will not verify.

## The nine-entry map, as applied

The two-branch shape above is what this README walks through, and it is what the
`base/` tree renders if you apply it without a host overlay. On `rhgaudi3s2`
the overlay extends it to nine entries, and that is the configuration that has
been graded end to end (`install/overlays/rhgaudi3s2/evidence/2026-12-17-routing-matrix.md`
and `.../2026-12-18-seven-model-routing.md`):

| Label | Model | Where |
|---|---|---|
| `SIMPLE` | `qwen25-3b-maas` | CPU pool — cost lane, not a fast lane |
| `MEDIUM` | `qwen3-14b-maas` | Intel accelerator, **two replicas** — 59–62 tok/s per stream |
| `COMPLEX` | `qwen3-14b-maas` | the same two replicas; the classifier labels difficulty, not domain |
| `REASONING` | `qwen3-30b-thinking-maas` | Intel accelerator — 30–70 s per answer, four concurrent slots |
| `CODE` | `qwen3-coder-30b-a3b-maas` | structural: code shape in the prompt. Wins over REASONING by design |
| `VISION` | `qwen3-vl-8b-maas` | structural: an image part. No text classifier can see one |
| `LONG` | `granite-31-8b-cpu-maas` | structural: a SIMPLE prompt past ~3.5k estimated tokens |
| `XLONG` | `qwen3-14b-maas` | past ~7k, too big for the CPU model as well |
| `else` | `granite-31-8b-maas` | degraded path only: classifier unreachable, or a missing label. **One** replica |

Nine labels do **not** imply nine models, and two labels sharing the 14B is a
decision rather than an omission: `COMPLEX` does not mean "code", so sending it
to `qwen3-coder-30b-a3b-maas` would misfile complex prose — which is exactly why
`CODE` is decided by structure in the shim and not by the classifier. A learned
CODE taxonomy was measured and rejected (margins of 0.001–0.4 against the shipped
classifier's 0.99–1.14; `install/overlays/rhgaudi3s2/evidence/2026-12-17-llmd-sc-code-path.md`).
The rule that shipped matches fenced blocks, declarations, imports, tracebacks,
SQL, `file.py:123` and "write … a function" — 19/19 on its corpus — and it
leaves "fix the summary so it is under 100 words" with the classifier.

Two consequences a reader of the numbers above needs:

- **`REASONING` is slow on purpose.** It emits `content: null` until reasoning
  ends (a real answer appears at ~887 tokens for arithmetic, ~1651 for a proof),
  which is why the accelerator `read_timeout_ms` is 180 s and why the canary
  gives that one row 256 tokens instead of 24.
- **`else` is no longer ordinary traffic.** It used to absorb `REASONING`; now it
  only fires when the classifier cannot be reached, or when its 2 s budget
  expires. Once that was measured, the granite pair's second replica became a
  card spent on a path nothing takes — so it went to the 14B, which carries both
  MEDIUM and COMPLEX. The fallback runs one replica now and the hot tier runs
  two, for the same five cards in total. See `install/STAGING.md` and
  `.../evidence/2026-12-17-hot-tier-scaling.md`.

Vision is the one capability that is **not** a routing label: `qwen3-vl-8b-maas`
(one card) is applied, Ready, and reachable **by name** at the gateway — nothing
in the classifier maps to it, exactly as with the coder. It shares nothing with
the tiers above, so the routing table is unchanged. Activation record, including
the four failures it took to start and the fact that video is **not** refused:
`install/overlays/rhgaudi3s2/evidence/2026-12-18-vision-activation.md`.

## What this demo does not claim

- **Not a production topology.** Two replicas of the accelerator model on one
  node, one of everything else, POC Postgres, no HA, no backup. The pair buys
  throughput, not redundancy.
- **Not a benchmark.** The per-prompt latencies above are three samples per
  branch, on a shared lab cluster, with 12 output tokens. Throughput and p95
  live in `SCALE-TESTS.md`; they are one node, one tenant, and they are not a
  benchmark either.
- **No claim that the classifier is always right.** It ranks prompts against
  anchors; a prompt can sit between two labels. The demo reports the labels it
  actually observed (0.998–0.999 confidence on the five prompts above) rather
  than asserting labels in advance.
- **No multi-tenant isolation.** Access is `system:authenticated`; there is one
  tenant.
- **No non-chat path.** `model_selection` is conditioned on
  `POST /v1/chat/completions`. Any other path bypasses selection and would hit
  the MaaS root with the client's model name, which does not route.
- **No claim that the router's endpoint split matters here.** Both clusters are
  the same Service; see the caveat above.
