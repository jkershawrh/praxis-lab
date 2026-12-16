# The `qs-factory` tenant: Praxis → MaaS, on your own identity

A namespace for the quickstart factory to exercise the real routing path with
their own key, without touching the demo (`agma-spike`), the standing Track 1
evidence (`praxis-ai-gateway`), or the MaaS install (`ai-models`,
`models-as-a-service`).

This is a **dev environment**, and the last section says exactly which parts of
it have been exercised and which have not. Read that table before filing a bug
against this bundle.

## The path, as it actually is

```
your client (curl, pytest, notebook)
  │  POST /v1/chat/completions — you send NO credential and NO real model name
  ▼
Deployment praxis-single :8080                      namespace: qs-factory
  │  1. POST /classify → Deployment classify-shim :8081
  │       └── gRPC :50051 → Service bakeoff-llm-d-sc.ai-models
  │           returns a label and a ranked list. It never sees a completion.
  │  2. label → model id, from PRAXIS_SEMANTIC_SELECTOR_MAP:
  │       SIMPLE → publishers/ai-models/models/qwen25-3b-maas        (CPU)
  │       else   → publishers/ai-models/models/granite-31-8b-maas    (Intel accelerator)
  │  3. overwrites the body's `model`, stamps X-Gateway-Model-Name,
  │     injects Authorization: Bearer <MaaS key> from secret/maas-api-key
  ▼  HTTPS :443, service CA verified
Gateway maas-default-gateway                        namespace: openshift-ingress
  │  Authorino: key → user, subscription → quota. Limitador counts tokens.
  ▼
vLLM pod in ai-models
```

**`llm-d-sc` does not route.** It is the classifier: gRPC only, no HTTP, no
metrics endpoint, `LLM_D_SC_CACHE=exact`. Placement happens in the MaaS gateway
from the header Praxis stamps. A test plan that says "llm-d-sc routes the
request to a model" will not match this environment.

## What is in the namespace

`oc apply -k demo/install/factory` renders six objects and nothing else:

| Object | Why |
|---|---|
| `Namespace/qs-factory` | the tenant |
| `ConfigMap/praxis-demo-config` | the gateway config, generated from `../base/config/single.yaml` |
| `Deployment` + `Service` `praxis-single` | the gateway |
| `Deployment` + `Service` `classify-shim` | gRPC→HTTP adapter for the classifier |

It is an overlay on `demo/install/base`, not a copy, so it cannot drift from the
demo. Everything demo-only is deleted by patch (`remove-demo-only.yaml`): both
`LLMInferenceService`s, the every-30-minutes `CronJob`, its script ConfigMap and
the demo's own Namespace object.

The images are **references, not copies**: `qs-factory/praxis-ai-semantic:main`
and `qs-factory/classify-shim:spike` are tags that point at the same manifests
already built into `agma-spike`, pinned here by digest. That is why this
namespace needs no rights in `agma-spike` to pull them, and also why deleting
`agma-spike` or its ImageStreams breaks pulls here.

## Getting in: three commands

Prerequisite: your own OpenShift user with `edit` in `qs-factory`. There is no
HTPasswd account for the factory group yet — that is a cluster-wide change and
was deliberately left out of this pass.

```sh
# 1. your own key, minted under your own identity. Printed once.
#    `oc whoami -t` gives the token to paste at the prompt; `unset T` after.
read -rs T && printf '%s\n' "$T" | demo/install/factory/mint-key.sh

# 2. put it where Praxis expects it. Never in a file, never in git.
read -rs KEY && oc -n qs-factory create secret generic maas-api-key \
  --from-literal=MAAS_API_KEY="$KEY"

# 3. the stack
oc apply -k demo/install/factory
```

`T` is your OpenShift token (`oc whoami -t`). `mint-key.sh` runs one short-lived
pod in your namespace that mounts `openshift-service-ca.crt` and calls the
gateway on **443** — the gateway has no public DNS name, and its certificate is
signed by the cluster's service CA, which your laptop does not trust. The token
goes in on stdin, so it is not in your shell history and not in the pod spec.

Smoke test — send a nonsense model name on purpose. If a real model comes back,
the selector overwrote it:

```sh
oc -n qs-factory port-forward svc/praxis-single 8080:8080 &
curl -s localhost:8080/v1/chat/completions -H 'Content-Type: application/json' \
  -d '{"model":"client-sent-name","messages":[{"role":"user","content":"What is the capital of Portugal?"}],"max_tokens":16}'
```

To see the label the classifier returned for a prompt, ask the shim directly:

```sh
oc -n qs-factory port-forward svc/classify-shim 8081:8081 &
curl -s localhost:8081/classify -H 'Content-Type: application/json' \
  -d '{"model":"probe","messages":[{"role":"user","content":"What is the capital of Portugal?"}]}'
# {"label": "SIMPLE", ..., "ranked": [...]}
```

`demo/install/base/scripts/verify-e2e.sh` does both steps for five prompts, but
its Service URLs are hardcoded to `agma-spike`. Copy it and rewrite those two
lines if you want it here; do not expect `PROJECT_NAME=qs-factory` to redirect
it.

## Answers to expect

| Response | Body | Means | Source |
|---|---|---|---|
| `200` + chat completion | JSON | the whole path worked | measured in `agma-spike`, **not yet here** (no key has been minted for this namespace) |
| `401` | **0 bytes**, ~0.1 s | not authenticated. Identical for a missing key, an expired key and a forged one — `www-authenticate: … realm="api-keys"` and `… realm="openshift-identities"`, `x-ext-auth-reason: Authentication required` | measured here |
| `403` | JSON | authenticated, but your subscription or policy does not cover that model | documented in the lab, not reproduced here |
| `404` `NR` `route_not_found` | 0 bytes, ~10–25 ms | no HTTPRoute matched: wrong path, or `X-Gateway-Model-Name` missing/unrecognised | measured here |
| `429` | JSON | the shared 1M tokens/hour ceiling is spent | documented, not measured |
| `500`, 23 bytes `Internal Server Error.` | plain text | the **auth hop** failed, not the model. Same shape as a deliberate Authorino outage | measured in `agma-spike` |

The `404` row is the one that wastes afternoons. Calling
`https://…/v1/chat/completions` yourself only matches the route when the
`X-Gateway-Model-Name` header equals `publishers/ai-models/models/<name>`; the
gateway's pre-processing filter derives it from the **body's** `model`. A model
string it does not recognise routes nowhere, at gateway latency, with no body —
which looks exactly like a dead deployment.

`/ai-models/<model>/v1/chat/completions` and
`/publishers/ai-models/models/<model>/v1/…` also match, without the header.

## Traps specific to this environment

- **The body's `model` is not yours to choose.** Praxis overwrites it, and a
  client-supplied `X-Gateway-Model-Name` is replaced too. Ask the shim for the
  label if you need to know why a prompt went where it went.
- **`Ready` does not mean working.** Praxis's readiness probe is `/ready` on the
  metrics listener: it reports that the process loaded its config, not that the
  MaaS gateway or the model is reachable.
- **`/maas-api/…` is rewritten to `/…`** by the HTTPRoute, so both
  `/maas-api/v1/api-keys` and `/v1/api-keys` reach `maas-api`. Port 8443 on the
  gateway hangs for the full client timeout; only 443 answers.
- **Identical prompts get cached labels** (`LLM_D_SC_CACHE=exact`). Do not
  assert that repeating a prompt produces a different classification.
- **Do not assert latency or throughput.** Measured on this cluster: 1.93–2.75 s
  per completion on the CPU branch, 0.17–0.31 s on the accelerator branch, and
  the first request after a quiet period has returned a 500. A screenshot with a
  timer in it will eventually be wrong.
- **A 500 after idleness is retryable, not a bug in your test.** Call once,
  ignore the result, then measure.

## Shared, and not yours alone

Both `MaaSSubscription`s are owned by `system:authenticated`, so any
authenticated caller is eligible, and `maas-unlimited` (1,000,000 tokens/hour,
priority 20) wins over `maas-metered` (120 tokens/minute, priority 10). That
means:

- **You share one ceiling with the demo**: the demo's canary runs six requests
  every 30 minutes, and the demo recording draws on the same budget.
- **Functional testing is fine; load testing is not.** 1M tokens/hour is roughly
  2.1 requests/second of demo-sized traffic. A burst test can `429` a recording
  that is happening at the same time.
- Isolation here is **quota-only**. `MaaSAuthPolicy/maas-demo-access` is also
  granted to `system:authenticated`, so every authenticated user can call both
  models. A dedicated subscription for a factory group is the real fix and it is
  a live change to `models-as-a-service`, deliberately not made in this pass.

## Boundaries

- `edit` in `qs-factory`. That is expected to be the whole grant.
- Nothing in `ai-models`, `models-as-a-service`, `redhat-ai-gateway-infra`,
  `kuadrant-system`, `openshift-ingress`, `agma-spike`, `praxis-ai-gateway`.
- You do not need to read anything in `ai-models` to use this environment: the
  classifier is reached by Service DNS and its output is visible through the
  shim.
- `praxis-single` needs `secret/maas-api-key` to exist before it will start
  (`CreateContainerConfigError` otherwise). That is step 2 above, not a bug.

## Deliberately absent

| Missing | Consequence |
|---|---|
| `Route`, learner UI | reach the gateway with `oc port-forward` only |
| Alerting | `AlertmanagerConfig` is scoped to `agma-spike`, so **nothing in this namespace alerts anyone**. A failing stack looks the same as a quiet one. |
| `NetworkPolicy` | every pod here can reach every pod anywhere; this namespace is not a security boundary |
| `ResourceQuota` / `LimitRange` | one runaway replica can take node capacity; requests are 100m/128Mi (Praxis) and 50m/128Mi (shim), so keep replicas at 1 |
| Own MaaS subscription | shared ceiling, see above |
| `CronJob` canary | no scheduled check runs in this namespace |
| Off-cluster portability | the two images are cluster-local references; this overlay does not build anywhere else |

## Teardown

```sh
oc delete project qs-factory
```

That removes the Deployments, the ConfigMap, both ImageStreams and the Secret.
It does **not** revoke the MaaS key you minted: the key lives in `maas-api`'s
database and is bound to your identity, not to the namespace. Keys are minted
with a ~90-day lifetime; if that matters, delete it through the MaaS API.

## Verified, and not

Everything below was done against this cluster on 2026-12-16. Nothing here was
applied with a real key, so the `200` path is the one claim still open.

| Claim | State |
|---|---|
| `qs-factory` exists; both images pull and run in it (digest-resolved) | verified — pull pods completed |
| Overlay renders exactly Namespace + ConfigMap + 2 Services + 2 Deployments | verified — `oc kustomize`, `oc apply --dry-run=server` |
| The demo is untouched by this overlay | verified — `oc diff -k demo/install/overlays/rhgaudi3s2` is empty |
| DNS `bakeoff-llm-d-sc.ai-models.svc`, TCP 50051 open from this namespace | verified — probe pod |
| Gateway TLS verifies against `openshift-service-ca.crt`; `CN=maas-default-gateway-…`, service-serving signer | verified — probe pod |
| Unauthenticated call with a real model id → `401`, 0 bytes | verified |
| Unrecognised model id → `404 NR`, 0 bytes | verified |
| `mint-key.sh` plumbing (stdin token, CA mount, 443, gateway reachable) | verified up to the answer: a forged token returns `401` |
| Minting returns `201` for a real token, and the stack then answers `200` | **not verified** — needs a factory key |
| `403` and `429` shapes | **not verified here**; carried over from lab notes |
| Alerts reaching a human | **not verified, and not expected** — see "Deliberately absent" |
