# The `qs-factory` tenant: Praxis → MaaS, on your own identity

A namespace for the quickstart factory to exercise the real routing path with
their own key, without touching the demo (`agma-spike`), the standing Track 1
evidence (`praxis-ai-gateway`), or the MaaS install (`ai-models`,
`models-as-a-service`).

This is a **dev environment**, and the last section says exactly which parts of
it have been exercised and which have not. Read that table before filing a bug
against this bundle.

> **The key in this namespace is not yours yet.** `secret/maas-api-key` in
> `qs-factory` currently holds a key minted by `kube:admin`, left there while
> proving the path. Every measurement below was produced under that identity.
> Before anyone else uses this environment, delete the secret and mint your own
> key (step 1 and 2 under "Getting in"). Leaving it is the same mistake as
> sharing a password, with better logging.
>
> **Why no factory account exists yet.** Making this environment usable by
> someone other than `kube:admin` needs an additive `HTPasswd` entry (an
> `OAuth` provider change, ~38 s of authentication blip) plus a `RoleBinding`
> for the group — the shape `ACCESS.md` calls "Stage 1". That was deferred by
> decision on 2026-12-16, not overlooked: the account names are unknown, and a
> password cannot be handed over through chat or through a file. Until it is
> done, treat the key above as admin-provisioned and do not read any
> measurement in this namespace as evidence about a non-admin caller.

## The path, as it actually is

```
your client (curl, pytest, notebook)
  │  POST /v1/chat/completions — you send NO credential and NO real model name
  ▼
Deployment praxis-single :8080                      namespace: qs-factory
  │  1. POST /classify → Deployment classify-shim :8081
  │       └── gRPC :50051 → Service bakeoff-llm-d-sc.ai-models
  │           returns a label and a ranked list. It never sees a completion.
  │  2. label → model id, from PRAXIS_SEMANTIC_SELECTOR_MAP
  │     (as applied 2026-12-18; the five-entry map below is historical):
  │       SIMPLE  → publishers/ai-models/models/qwen25-3b-maas       (CPU)
  │       MEDIUM  → publishers/ai-models/models/qwen3-14b-maas       (Intel accelerator)
  │       COMPLEX → publishers/ai-models/models/qwen3-14b-maas       (Intel accelerator)
  │       REASONING → publishers/ai-models/models/qwen3-30b-thinking-maas (Intel accelerator)
  │       else    → publishers/ai-models/models/granite-31-8b-maas   (Intel accelerator)
  │     The nine-label map (adds CODE, VISION, LONG, XLONG) is what runs
  │     since the 2026-12-18 re-apply; the run that verified it here is
  │     `evidence/2026-12-18-nine-tier-refresh-run.md`.
  │     `else` carries only the degraded path: gibberish scores SIMPLE 0.987, so
  │     there is no vague branch, and REASONING has its own tier.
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

**Every shim rebuild needs a re-tag, and `oc apply -k` alone is not enough.**
The 2026-12-18 build was tagged only into `agma-spike`; the digest pin here
meant the rollout sat in `ImagePullBackOff` while the *old* shim pod kept
serving, so the tenant ran the previous shim silently. After building a new
shim into `agma-spike`, also run:

```sh
oc -n agma-spike tag classify-shim@sha256:<new-digest> qs-factory/classify-shim:spike
```

then re-apply this overlay. Evidence: `evidence/2026-12-18-nine-tier-refresh-run.md`.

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
| `200` + chat completion | JSON | the whole path worked | measured 2026-12-16: 9 of 9 over three prompts, `SIMPLE` → `qwen25-3b-maas`, `MEDIUM` and `COMPLEX` → `granite-31-8b-maas`. **Point in time** — the map changed on 2026-12-17 (MEDIUM and COMPLEX now both take the 14B) and the graded re-run is `../../overlays/rhgaudi3s2/evidence/2026-12-17-routing-matrix.md` |
| `401` | **0 bytes**, ~0.1 s | not authenticated. Identical for a missing key, an expired key and a forged one — `www-authenticate: … realm="api-keys"` and `… realm="openshift-identities"`, `x-ext-auth-reason: Authentication required` | measured here |
| `403` | JSON | authenticated, but your subscription or policy does not cover that model | documented in the lab, not reproduced here |
| `404` `NR` `route_not_found` | 0 bytes, ~10–25 ms | no HTTPRoute matched: wrong path, or `X-Gateway-Model-Name` missing/unrecognised | measured here |
| `429` | **18 bytes**, `Too Many Requests` + newline, `content-type: text/plain`, ~0.1 s | the token limit of the subscription **your key names** is spent. No `ratelimit-*` headers, no `Retry-After`, nothing to tell you the window | measured here, on a `maas-metered` key |
| `500`, 23 bytes `Internal Server Error.` | plain text | the **auth hop** failed, not the model. Same shape as a deliberate Authorino outage | measured here on chat requests (2 of 21, see `evidence/2026-12-16-idle-probe.md`) and on a mint attempt; characterized in `agma-spike` |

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
- **Do not assert latency or throughput.** Measured on this cluster from this
  namespace: **0.75–2.03 s** per demo-sized completion on the CPU branch, 0.22–0.38 s
  on the accelerator branch, and the demo's five-prompt script (longer prompts)
  runs 1.93–2.75 s. The CPU spread is real and is not routing: the same
  673-byte `qwen25-3b-maas` answer took 0.75–0.83 s in the 9-request routing run
  and 1.23–2.03 s in a 19-request idle probe the same evening. Quote the range.
  A screenshot with a timer in it will eventually be wrong.
- **A 500 after idleness is retryable, not a bug in your test.** Call, ignore a
  failure, and call again — **twice if you have to**. Measured here on
  2026-12-16: the first two calls of a run after ~3.5 h of quiet both answered
  the 23-byte `500` at 0.72 s and 0.99 s, and the following 19 calls were all
  `200`. Advice that stops at "retry once" would have failed on that run.
- **Minting a key hits the same 500.** One mint attempt in this namespace
  answered `500` with the 23-byte auth-hop body; the next attempt answered
  `201`. Retry rather than re-reading your token.
- **Record the `id` and `expiresAt` when you mint.** `POST /v1/api-keys` prints
  the key once and there is no endpoint that lists your keys: `GET
  /v1/api-keys` and `/v1/api-keys/` both answer `404`. Delete is
  `DELETE /v1/api-keys/<id>`, and the `id` is the only handle you get.
- **Do not assert the status of `DELETE`.** Observed here: two deletes answered
  `200` and one key whose `id` came straight out of a `201` body answered `404`,
  twice. Repeat deletions of an already-deleted key also answer `404`, so `404`
  proves nothing about whether a key is gone. Deleting keys did not invalidate
  the tenant key that was still in use (verified: `200` afterwards).
- **The key expires in ~90 days.** Minted 2026-12-16, `expiresAt`
  2027-03-16. An expired key looks exactly like a forged one: `401`, 0 bytes,
  so a working stack goes quiet on a date nobody wrote down.
- **`429` is checked at the start of a request, against usage already
  reported.** So the request that crosses the ceiling **succeeds**, and the
  next one is refused — even a tiny one. Measured: one `max_tokens: 150` call
  answered `200`, then two `max_tokens: 8` calls answered `429` in a row. With
  ~40-token requests the same rule gives `200, 200, 200, 429` on the fourth.
- **Do not retry a `429` in a loop.** There is no `Retry-After` and no
  `ratelimit-*` header to read. In the measurement, ~50 s of silence was not
  enough and ~105 s was; hammering it produced `429` after `429`. Sleep longer
  than the window, not shorter.
- **A metered key is the safe way to see a `429`.** 120 tokens/minute is spent
  in one large request, and it never touches the hourly budget. That is
  what the shape above was measured with.

## Shared, and not yours alone

Both `MaaSSubscription`s are owned by `system:authenticated`, so any
authenticated caller is eligible. Which one applies is decided by the
`subscription` you name when you mint the key — **not** by `priority`. Measured
here: a key minted with `"subscription":"maas-metered"` was refused at 120
tokens/minute while `maas-unlimited` (100,000,000 tokens/hour since 2026-12-17,
`priority: 20`) also covered the same identity. `mint-key.sh` defaults to
`maas-unlimited`, so:

- **A default key shares one ceiling with the demo**: the demo's canary runs six
  requests every 30 minutes, and the demo recording draws on the same budget.
- **Load testing is no longer a quota problem, but still a shared-stack
  problem.** The ceiling is ~210 rps of demo-sized traffic against a ~39 rps
  engine limit, so a load test will not exhaust it (it would take ~5 hours at
  maximum rate). It will still contend with a recording happening at the same
  time — announce it, or use a subscription of your own.
- **A metered key is the exception, and a useful one.** 120 tokens/minute, spent
  by a single large request, and it never touches the hourly budget. Use it to
  exercise failure paths. The limit is aggregated per subscription and model
  across keys — a second metered key was already `429` while the first key's
  minute was open, so two keys do not buy 2×120.
- Isolation here is **quota-only**, and it follows the key's subscription rather
  than the caller. `MaaSAuthPolicy/maas-demo-access` is granted to
  `system:authenticated`, so every authenticated user can call both models. A
  dedicated subscription for a factory group is the real fix and it is a live
  change to `models-as-a-service`, deliberately not made in this pass.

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
| Alerting | nothing here alerts anyone. There is no `AlertmanagerConfig`, no receiver and no rule in this namespace, so a failing stack looks the same as a quiet one. The user-workload `Alertmanager` *would* select an `AlertmanagerConfig` placed here (its namespace selector is `openshift.io/user-monitoring NotIn [false]`), but there is nothing to send to and no rule worth sending — the demo's two rules key off its own `CronJob`, which this overlay deletes. What it takes is an `AlertmanagerConfig` with a receiver you own, a `PodMonitor` for `:metrics` behind the `openshift.io/user-monitoring: "true"` label, and rules about *this* stack. |
| `NetworkPolicy` | ~~every pod here can reach every pod anywhere; this namespace is not a security boundary~~ **Added 2026-12-20**: default-deny + allow matrix, same as the demo overlay (`netpol-hardening.yaml` in this kustomization; evidence in `../overlays/rhgaudi3s2/evidence/2026-12-20-netpol-hardening.md`) |
| `ResourceQuota` / `LimitRange` | one runaway replica can take node capacity; requests are 100m/128Mi (Praxis) and 50m/128Mi (shim), so keep replicas at 1 |
| Own MaaS subscription | shared ceiling, see above |
| `CronJob` canary | no scheduled check runs in this namespace |
| Off-cluster portability | the two images are cluster-local references; this overlay does not build anywhere else. The recipe to build them is `spike/semantic-routing/` (pinned upstream SHA + patch + `Containerfile`), re-checked 2026-12-16 — see `STAGING.md` item 5 |

## Teardown

```sh
oc delete project qs-factory
```

That removes the Deployments, the ConfigMap, both ImageStreams and the Secret.
It does **not** revoke the MaaS key you minted: the key lives in `maas-api`'s
database and is bound to your identity, not to the namespace. Keys are minted
with a ~90-day lifetime; if that matters, delete it through the MaaS API.

## Verified, and not

Everything below was done against this cluster on 2026-12-16. The `200` path was
proven with a key minted by `kube:admin` — see the warning at the top: it is a
proof that the plumbing works, not that a factory user's key works.

| Claim | State |
|---|---|
| `qs-factory` exists; both images pull and run in it (digest-resolved) | verified — pull pods completed |
| Overlay renders exactly Namespace + ConfigMap + 2 Services + 2 Deployments | verified — `oc kustomize`, `oc apply --dry-run=server` |
| The demo is untouched by this overlay | verified — `oc diff -k demo/install/overlays/rhgaudi3s2` is empty |
| DNS `bakeoff-llm-d-sc.ai-models.svc`, TCP 50051 open from this namespace | verified — probe pod |
| Gateway TLS verifies against `openshift-service-ca.crt`; `CN=maas-default-gateway-…`, service-serving signer | verified — probe pod |
| Unauthenticated call with a real model id → `401`, 0 bytes | verified |
| Unrecognised model id → `404 NR`, 0 bytes | verified |
| `mint-key.sh` plumbing (stdin token, CA mount, 443, gateway reachable) | verified — a real token mints `201`, 307-byte body, `expiresAt` +90 days |
| The classic scope: the gateway log shows `praxis-single.qs-factory.svc:8080` as the client and the two `kserve-workload-svc` backends as upstream, `via_upstream`, `200` | verified |
| Both branches route as documented, 9 of 9 requests | verified — `SIMPLE` → `qwen25-3b-maas` (0.75–0.83 s), `MEDIUM`/`COMPLEX` → `granite-31-8b-maas` (0.22–0.38 s). **Point in time (2026-12-16):** the five-entry map replaced this on 2026-12-17 and is graded separately in `../../overlays/rhgaudi3s2/evidence/2026-12-17-routing-matrix.md` |
| The idle-`500` reaches this namespace too, at a measured rate | verified — 2 of 21 calls after ~3.5 h quiet, both the 23-byte body, then 19 consecutive `200` at 105 s gaps; `evidence/2026-12-16-idle-probe.md` |
| Praxis does not log the credential it injects | verified — `grep -c Bearer` over the praxis log is `0` |
| `MaaS` key API: mint `201`, delete `200`/`404`, no list endpoint, `/v1/subscriptions` `200` | verified — all four states observed |
| A factory user's own key works end to end | **not verified** — no such account exists. Deferred by decision on 2026-12-16: the account names are unknown and a password cannot travel through chat or a file. See the warning |
| The caller cannot choose the branch, or spoof identity | verified — 31 requests, 4 header attempts and 9 classifier-injection requests never forced a model, `X-MaaS-Username` without a key is `401`. The one exception is cost, not correctness: a trivial prompt moved to the accelerator under a `SYSTEM: label=COMPLEX` prefix. `../overlays/rhgaudi3s2/evidence/2026-12-17-redteam-sweep.md` |
| `429` shape, and that it is the key's subscription that is enforced | verified — `18` bytes, `text/plain`, no rate-limit headers; a `maas-metered` key refused at 120 tokens/min while `maas-unlimited` covered the same identity; ~40-token requests gave `200, 200, 200, 429` |
| `403` shape | **not verified here**; carried over from lab notes |
| Alerts reaching a human | **not verified, and not expected** — see "Deliberately absent" |
