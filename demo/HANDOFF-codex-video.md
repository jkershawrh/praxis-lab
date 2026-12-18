# Handoff: build the demo console and record a 5-minute video

Audience: Codex, working in `praxis-lab/praxis-lab` on cluster `rhgaudi3s2`.
Written 2026-12-11 by the agent that ran the chain live. Everything marked
**VERIFIED** below was executed on the cluster that day; everything marked
**UNVERIFIED** has not been run and must not be asserted in the video.

Read `demo/README.md` first — it is the measured record. This document adds
what a *frontend* needs and how to shoot it.

---

## 1. The job

Two deliverables:

1. **A demo console** (small web app, browser-reachable) that makes the chain
   visible: prompt → classifier labels → gateway decision → MaaS admission →
   answer, with the pool each model runs on.
2. **A 5-minute screen recording** of that console showing all four layers.

**There is no frontend to reuse. Build one.** Details in §3.

Hard scope: do not edit `migration/`, `spike/`, or the quickstart
(`ai-gateway-for-model-access`). All work lands in `demo/` (suggested:
`demo/ui/`). The quickstart deliberately does not mention MaaS and must not
start.

---

## 2. What the chain is, and why each layer exists

```
browser ──▶ demo console ──▶ Praxis (praxis-single:8080)
                               │
                               ├── classify-shim ──gRPC──▶ llm-d-sc
                               │        (label + ranked scores, no route)
                               │
                               ▼  body model := publishers/ai-models/models/<name>
                                  X-Gateway-Model-Name := same
                                  Authorization: Bearer <MaaS key>   (injected)
                          MaaS gateway (Kuadrant, :443)
                               │  key → subscription → token quota → metering
                               ├── qwen25-3b-maas          → CPU
                               ├── granite-31-8b-cpu-maas  → CPU
                               ├── granite-31-8b-maas      → Intel accelerator
                               ├── qwen3-14b-maas          → Intel accelerator
                               ├── qwen3-30b-thinking-maas → Intel accelerator
                               └── qwen3-coder-30b-a3b-maas→ Intel accelerator
```

The separation is the story. Each layer answers exactly one question and holds
no authority over the others:

| Question | Owner | It must NOT be shown deciding |
|---|---|---|
| Which model for *this prompt*? | llm-d-sc (via shim) | the model — it returns labels only |
| Where does it go? | Praxis | whether the caller is allowed |
| May this caller, how much? | MaaS | which model is "better" |
| Who generates tokens? | vLLM pool | anything above |

Verbatim framing for narration: *"The classifier has no route field. The
gateway has no policy. MaaS has no opinion about difficulty. Each one is
useless alone, and that is the design."*

---

## 3. Frontend: what exists, what to build

### 3.1 Nothing to reuse (VERIFIED)

- No frontend assets anywhere in the repo outside `clients/typescript`
  (an SDK, not a UI).
- `agma-spike` has **no Route at all** — nothing in the demo namespace is
  browser-reachable today. You are creating the first one.
- Two adjacent UIs exist and neither fits:
  - `kuadrant-console-plugin` (OpenShift console plugin, enabled): shows
    Gateway/HTTPRoute/policy objects. Useful as **optional b-roll** proving the
    gateway is real Kuadrant, but it cannot show per-request labels.
  - `openshell-demo/trace-ui` (python:3.12-slim + 3 Routes): a different
    project's trace viewer. Do not fork it; if you want its look, copy the
    pattern (static files + tiny API), not the code.

### 3.2 Recommended shape

One pod, one image, one Route. Backend serves the SPA and four JSON endpoints.

- Backend: FastAPI or Express. Frontend: Vite + React + TS, built at image
  build time and served as static files. Vanilla single-file HTML is acceptable
  if faster — the contract is the `/api/*` routes, not the framework.
- Deploy into `agma-spike`. Needs `Deployment`, `Service` (8080), `Route`
  (edge TLS is fine). **No RBAC needed**: mount the MaaS key as env from
  `secret/maas-api-key` (`MAAS_API_KEY`) — a Deployment field, not an API call.
- The console backend is the only thing that talks to cluster Services, so the
  browser never needs cluster network access.

**SCC gotcha (cost the previous agent 20 minutes):** the namespace is
`restricted`. An image whose `USER` is a *name* (non-numeric) fails with
`container has runAsNonRoot and image has non-numeric user`. Build with a
numeric `USER` (e.g. `USER 1001`) or set `runAsUser: 1001450000` (inside the
namespace's `sa.scc.uid-range`). Also: the running pod's `/tmp` may be
read-only — do not write temp files; stream to stdout/pipes.

### 3.3 Backend endpoints (the data is already there)

| Endpoint | Upstream | Returns |
|---|---|---|
| `POST /api/classify` | `http://classify-shim.agma-spike.svc.cluster.local:8081/classify` | `{label, score, ranked:[{label,score}×4], classifier_id}`; response header `X-Complexity` also carries the label |
| `POST /api/ask` | `http://praxis-single.agma-spike.svc:8080/v1/chat/completions` | `{answer, responseModel, gatewayModelName, httpStatus, latencyMs}` |
| `GET /api/models` | `https://maas-default-gateway-data-science-gateway-class.openshift-ingress.svc:443/v1/models` + `Authorization: Bearer $MAAS_API_KEY` | both models, `ready:true`, `subscriptions:[{name}]` — real admission data |
| `GET /api/health` | both above | reachability of praxis + shim + gateway |

Exact shapes as observed today (**VERIFIED**):

```jsonc
// POST /api/classify  (shim)
{"label": "SIMPLE", "score": 0.999501,
 "ranked": [{"label":"SIMPLE","score":0.999501}, {"label":"MEDIUM","score":-0.10}, ...],
 "classifier_id": "complexity", "classifier_request_id": "..."}
// header: X-Complexity: SIMPLE

// POST /api/ask → Praxis
// request body model: "spike-client"   (deliberately meaningless)
// response headers:
//   x-gateway-model-name: publishers/ai-models/models/qwen25-3b-maas
//   via: 1.1 praxis
// response body:
{"model": "qwen25-3b-maas", "choices":[{"message":{"content":"The capital of Portugal is Lisbon."}}], ...}
```

**Note the asymmetry**: the header carries the fully-qualified id
(`publishers/ai-models/models/qwen25-3b-maas`); the body carries the short id
(`qwen25-3b-maas`). Show the header as "what the gateway chose" and the body as
"what answered" — that pair is the proof the client did not pick the model.

### 3.4 The one honesty problem in the UI

**Praxis does not expose the classifier's label.** Its `model_selection` filter
has exactly two config fields (`mode`, `header`) and only ever rewrites the
model header; there is no label/reason header and no per-request metrics
surface (all admin paths 404 on the deployed build). So a UI cannot read "SIMPLE"
from the gateway response.

Two acceptable designs:

- **A (recommended).** Call `/api/classify` and `/api/ask` for the same prompt
  and render them side by side, with a visible caption: *"the classifier was
  asked this text directly; the gateway asks it again internally — same text,
  same model, so the labels agree."* Add a self-check: if `label→model` per
  the map disagrees with `x-gateway-model-name`, flash **INCONSISTENT**. It
  never fires; that is the point, and it makes the demo self-asserting.
- **B.** Show only `x-gateway-model-name` and skip labels. Cheaper, but the
  classifier — the thing the video is about — becomes invisible. Not
  recommended.

Do not fake the label by echoing what you expect. If `/api/classify` fails, the
panel must say `unavailable`.

### 3.5 What the console should render

Plan for a 16:9 screen; the recording is a full-window capture.

1. **Left column — request.** Prompt input (pre-filled with one of the five
   known prompts), a "client model" field pinned to `spike-client`, and a
   Run button. Below it, the honest caption from §3.4.
2. **Centre — architecture strip.** Four boxes with an animated pulse on the
   hop taken: `Praxis` → `llm-d-sc` → `MaaS` → `CPU`/`accelerator`. Light the
   pool box that answered. Static SVG is fine; animate opacity/stroke.
3. **Right column — the three decisions.**
   - *Classifier*: four score bars (ranked), winner highlighted, raw score to
     3 decimals. This is llm-d-sc's answer, proxied through the shim.
   - *Gateway*: `model: spike-client → publishers/ai-models/models/qwen25-3b-maas`
     with a strike-through on the client value.
   - *MaaS*: key present, subscription `maas-unlimited`, quota window, HTTP
     status, and — for the 429 beat — the rejection.
4. **Bottom — answer + timing.** Answer text, wall-clock ms, tokens.

Typography for video: ≥18px body in the console, monospace for ids, no
grey-on-grey. Avoid scrolling during beats; everything important above the fold.

### 3.6 Things the console must never display

- The MaaS API key (`sk-oai-…`) in any form, including masked. Render
  "key: present". Screenshots of a live key are a leak; it is valid until
  March 2027.
- Cluster credentials, kubeconfigs, `oc login` output, or a terminal with a
  password typed.
- Any latency claim not measured on the recording machine that day. Re-run
  before recording (§6) and let the UI show its own numbers.

---

## 4. Cluster facts (all VERIFIED today)

| Thing | Value |
|---|---|
| Cluster / console | `rhgaudi3s2`, console `https://console-openshift-console.apps.rhgaudi3s2.fm2aihpcsed.com/` |
| Demo namespace | `agma-spike` (no NetworkPolicies; `restricted` SCC) |
| Praxis | `install/base/praxis-single.yaml`, Service `praxis-single:8080`, image `image-registry.openshift-image-registry.svc:5000/agma-spike/praxis-ai-semantic@sha256:5450db6a…` |
| Praxis config | ConfigMap `praxis-demo-config` (generated from `install/base/config/single.yaml`), key **`single.yaml`** (args are `--config /etc/praxis/single.yaml`) |
| Praxis env | `PRAXIS_SEMANTIC_SELECTOR_MAP=SIMPLE=…qwen25-3b-maas,MEDIUM=…qwen3-14b-maas,COMPLEX=…qwen3-14b-maas,REASONING=…qwen3-30b-thinking-maas,CODE=…qwen3-coder-30b-a3b-maas,VISION=…qwen3-vl-8b-maas,LONG=…granite-31-8b-cpu-maas,XLONG=…qwen3-14b-maas,else=…granite-31-8b-maas` (changed 2026-12-18; this row previously recorded the five-entry map), `PRAXIS_SEMANTIC_SELECTOR_DEFAULT_MODEL=…granite-31-8b-maas`, `MAAS_API_KEY` from `secret/maas-api-key` |
| Praxis TLS | `runtime.upstream_ca_file: /etc/praxis-ca/service-ca.crt`, mounted from ConfigMap `openshift-service-ca.crt`; startup log must say `upstream_ca_file=Some(...)` |
| Classifier | `deploy/classify-shim`, Service `classify-shim:8081`, `POST /classify`, gRPC target `bakeoff-llm-d-sc.ai-models.svc:50051` |
| llm-d-sc | gRPC **only** (50051). No HTTP, no metrics endpoint — a UI cannot scrape it; its output is only visible via the shim's `ranked` array |
| MaaS gateway | `maas-default-gateway-data-science-gateway-class.openshift-ingress.svc:443` — **443 only; 8443 hangs** (burned one 120s timeout already) |
| MaaS key | Secret `agma-spike/maas-api-key`, key `MAAS_API_KEY`, subscription `maas-unlimited` (100,000,000 tok/1h since 2026-12-17; was 1,000,000) |
| Quota scene | Subscription `maas-metered` exists: 120 tokens / 1m per model |
| Models | seven registered, all `Ready`: `qwen25-3b-maas` and `granite-31-8b-cpu-maas` (no accelerator request → CPU), and `granite-31-8b-maas`, `qwen3-14b-maas`, `qwen3-30b-thinking-maas`, `qwen3-coder-30b-a3b-maas`, `qwen3-vl-8b-maas` (1 × `habana.ai/gaudi` each). Since 2026-12-18 the router reaches all seven: CODE→coder, VISION→VL, LONG→CPU granite, XLONG→14B, alongside the four classifier tiers |
| Accelerator capacity | 8 allocatable, **6 held** (granite ×1, 14B ×2, thinking 30B, coder, **vision 8B since 2026-12-18**), **2 free** — two free is the surge floor, so no seventh card without giving one up |

Minting a key (must go through the gateway; `maas-api` directly 500s because
Authorino injects `X-MaaS-Username`):

```sh
POST https://maas-default-gateway-data-science-gateway-class.openshift-ingress.svc:443/maas-api/v1/api-keys
Authorization: Bearer <openshift token>
{"name": "demo-<something>", "subscription": "maas-unlimited"}   # name is required
# 201 → key shown once, expires in ~90 days
```

For the 429 beat, mint one with `"subscription": "maas-metered"`.

Calling the gateway from inside the cluster needs `-k` (curl) or the service CA
in the trust store — the certificate is **not** publicly signed. That is exactly
why Praxis carries `runtime.upstream_ca_file`.

---

## 5. Demo-driven development (the contract you asked for)

Treat each scene as an executable assertion. The video may only be recorded
when every beat passes, and the console should have a "Run all beats" button
that returns pass/fail per beat — so the recording is a replay of a green run,
not a hope.

Define beats in `demo/ui/beats.yaml`:

```yaml
- id: simple-cpu
  prompt: "What is the capital of Portugal?"
  expect: {label: SIMPLE, model: qwen25-3b-maas, pool: cpu, http: 200}
- id: medium-accel
  prompt: "Write a Python function that reads a CSV file and returns the total of one column."
  expect: {label: MEDIUM, model: qwen3-14b-maas, pool: accelerator, http: 200}
- id: complex-accel
  prompt: "Design a microservices architecture for an online store with inventory, orders and payments."
  expect: {label: COMPLEX, model: qwen3-14b-maas, pool: accelerator, http: 200}
- id: reasoning-accel
  prompt: "Prove by induction that the sum of 1 to n equals n(n+1)/2."
  expect: {label: REASONING, model: qwen3-30b-thinking-maas, pool: accelerator, http: 200}
  # FILMING NOTE, and it is not cosmetic. This row is the thinking model: at a
  # small max_tokens it returns `message.content: null` and puts the work in
  # `message.reasoning`, and it takes 30-70 s. Send it 2048 tokens, raise the
  # client timeout above 180 s, and either show the `reasoning` field on purpose
  # with one sentence of narration ("a reasoning model thinks before it answers,
  # so the answer field stays empty while it does") or cut the row. A viewer who
  # sees an empty answer and no explanation reads it as a broken demo.
- id: vague-medium
  prompt: "Summarise the tradeoffs of batching requests at the gateway."
  expect: {label: MEDIUM, model: qwen3-14b-maas, pool: accelerator, http: 200}
- id: admission-metered
  do: mint-key(subscription=maas-metered) then send 4 identical chat requests
  expect: {http: [200,200,200,429]}      # tokens 120/1m
  # measured 2026-12-16 in qs-factory, direct to the gateway: 200,200,200,429
  # with ~40-token requests. The 4th is refused because the check runs before
  # the request's own tokens are counted. Refusal body: 18 bytes, text/plain
  # "Too Many Requests", no Retry-After. Wait > 60 s before repeating the beat.
- id: degraded-classifier
  do: scale classify-shim to 0, wait for 0 pods, send the SIMPLE prompt
  expect: {label: null, model: granite-31-8b-maas, http: 200, note: "degrades up"}
  cleanup: scale classify-shim back to 1
```

Pass criteria: `label` from the shim matches `expect.label`; `model` from the
response header's short form matches `expect.model`; pool follows the model;
`http` matches. All seven must be green before you hit record.

**Known trap**: on the day of recording, one request issued a few seconds after
`scale --replicas=0` returned **500** while the shim pod was still terminating.
The `degraded-classifier` beat must wait for zero pods (`oc wait --for=delete
pod -l app=classify-shim`) and then send three requests; all three must be 200
granite. Steady-state absence degrades cleanly; the transition window does not.
Do not "fix" this by hiding it — the README already records it.

**Do not add beats you cannot run.** If streaming, TTFT, HA, or a third model
is not implemented, it is not a beat.

---

## 6. Numbers you may say, and numbers you may not

Measured on `rhgaudi3s2` 2026-12-11, curl total from a pod to
`praxis-single:8080`, **not** from a browser through a Route:

| Branch | Wall clock | Samples |
|---|---|---|
| `SIMPLE` → CPU | **0.83 – 1.00 s** tuned; 1.93 – 2.75 s stock | 3 tuned / 5 stock |
| everything else → accelerator | **0.17 – 0.31 s** | 9 |

The CPU branch on the live cluster currently runs the tuned thread binding
(`load/cpu-tune.sh apply`), which is where the ~0.9 s comes from. If the change
is reverted, `SIMPLE` goes back to ~2–2.75 s — re-measure after any revert
rather than mixing the two.

Rules:

- Re-measure before recording through the console's own path; browser → Route →
  console → Praxis adds a hop, so quote the console's numbers, not these.
- These are 12–24 output tokens. Longer answers are decode-bound and slower —
  if you raise `max_tokens` for a prettier answer, re-measure.
- Say "a handful of samples on a shared lab cluster", never "benchmark",
  "p95", "throughput", or "production latency".
- The 36× decode gap on identical weights is already recorded in
  `migration/latency-baseline.md`; you may cite that file, not invent a new one.
- The **8B-vs-14B** distinction does not exist in the two-branch shape this
  README walks through. A 14B *is* deployed on `rhgaudi3s2` as `qwen3-14b-maas`,
  and the map that `base/` carries (nine entries since 2026-12-18) routes to it
  for MEDIUM, COMPLEX and XLONG. Do not imply the two-branch narrative is
  testing a 14B.

Vocabulary: say **"Intel accelerator"** in prose. Do not name the product line,
and do not mention NVIDIA or AMD anywhere.

---

## 7. Five-minute shot list

Total 300 s. Record in one take per beat; cut on beat boundaries.

| Time | Beat | On screen | Narration gist |
|---|---|---|---|
| 0:00–0:35 | Cold open | Architecture strip, nothing lit | One endpoint, two very different pools. Show how one prompt reaches the right one. |
| 0:35–1:45 | `simple-cpu` | Type the Portugal prompt, Run. Bars animate to SIMPLE 0.999. Pulse Praxis→llm-d-sc→MaaS→**CPU**. Client model crossed out, header shows qwen id. Answer + ~1 s. | The classifier ranked four labels and returned no route. The gateway turned a label into a model id. MaaS admitted it. The CPU pool answered. |
| 1:45–2:50 | `complex-accel` | Same input, new prompt, no config change. Label COMPLEX → granite. Pulse to **accelerator**. Answer + ~0.3 s. Put the two timings side by side. | Same code path, different pool; the only thing that changed is which model the label mapped to. |
| 2:50–3:45 | `admission-metered` | MaaS panel: models, `ready:true`, subscriptions. Switch to metered key; 3× 200 then 429 with the quota reason. | Praxis routed; MaaS is what said no. Policy lives in the subscription, not the proxy. |
| 3:45–4:30 | Separation + config | Show the `PRAXIS_SEMANTIC_SELECTOR_MAP` env var for 5 s; optionally `kuadrant-console-plugin` b-roll of the Gateway/HTTPRoute. | Routing is a config change, not a rebuild. Change the map, change the pool. |
| 4:30–5:00 | Honest close | "What this does not claim" card: two accelerator replicas on one node (throughput, not HA), one tenant, handful of samples, router endpoint split cosmetic today. | Small, honest, shippable. |

Production notes:

- 1920×1080, browser at 100% zoom, hide bookmarks bar, no notifications.
- Do not show a terminal with `oc login`. If you need CLI b-roll, use
  `oc get maasmodelref -n ai-models` and `oc get pods -n ai-models` — they
  contain no secrets.
- Pre-warm once before the take: first request after a rollout is ~2.6 s even
  on the accelerator, which will look like a regression if it lands in the
  `complex` beat.
- Keep the answer panel's `max_tokens` modest so answers stay on screen.

---

## 8. Gotchas that will otherwise cost you a day

1. `8443` on the MaaS Service does not exist — use **443**. The 8443 attempt
   hangs for 120 s, which reads as "cluster broken".
2. Key minting must pass through the gateway host, not `maas-api`
   directly (`Missing or empty username header X-MaaS-Username`).
3. ConfigMap key must be `single.yaml` — the Deployment args are
   `--config /etc/praxis/single.yaml`. A key named `maas.yaml` boots and dies
   with `failed to read metadata`.
4. `praxis` flags are `-c/--config` and `-t/--validate`; there is **no** bare
   path argument (`unexpected argument` is the tell). Validate from inside the
   running pod: `oc exec -i deploy/praxis-single -- sh -c 'cat >/tmp/x.yaml &&
   MAAS_API_KEY=dummy praxis -c /tmp/x.yaml -t'` — and yes, `/tmp` is writable
   inside *that* image; do not assume it is inside yours.
5. `oc run` with the praxis image fails `runAsNonRoot ... non-numeric user`.
   Use a numeric UID.
6. The shim's JSON is `{"label": "SIMPLE", ...}` **with a space after the
   colon**, and `ranked` repeats the `label` key — a greedy regex like
   `s/.*"label": *"\([^"]*\)".*/\1/` silently returns the **last ranked**
   label. Anchor at `^{`. This produced a whole run of wrong labels once.
7. Cross-namespace calls need the FQDN form
   `classify-shim.agma-spike.svc.cluster.local` from outside `agma-spike`.
8. Response header is fully-qualified (`publishers/…`), body model is short
   (`qwen25-3b-maas`). Comparing them naively looks like a bug; it is not.
9. `MAX_TOKENS`/timeouts: Praxis's selector timeout is 4 s
   (`PRAXIS_SEMANTIC_SELECTOR_TIMEOUT`, raised from 2 s on 2026-12-18). Do not set
   a client timeout below
   ~10 s for the CPU branch — it legitimately takes ~1 s tuned (~2–3 s stock,
   and longer under a cold start or contention).
10. If you change the demo Deployment, take a copy first; the previous agent
    left `demo/.praxis-single-backup.yaml` (gitignored, contains cluster state)
    for rollback.
11. **`oc port-forward` to the MaaS gateway does not work with a plain
    `localhost` URL.** Measured: a request through the tunnel with no `Host`
    header returns **500**; the same request with
    `Host: maas-default-gateway-data-science-gateway-class.openshift-ingress.svc`
    returns **200**. The gateway routes on Host. A browser cannot set it, so:
    for the demo, run the console in-cluster and never forward; for local dev,
    forward and have the *backend* set `Host` on its outbound request (works in
    `requests` and Node); `/etc/hosts` + a privileged 443 forward is the only
    browser-only option and is not worth it. Forwarding `8443:443` is fine —
    8443 is your local port; the Service exposes only 15021 and 443. If the
    tunnel dies with `lost connection to pod`, the gateway did not crash
    (check restarts: 0) — the SPDY stream dropped; forward to the pod name
    instead of the Service to remove one indirection.

---

## 9. Acceptance checklist

- [ ] `demo/ui/` builds one image with a numeric `USER`; `Deployment` + `Service`
      + `Route` apply cleanly in `agma-spike`; pod is `1/1 Ready`.
- [ ] `GET <route>/api/health` reports praxis, shim and gateway reachable.
- [ ] All seven beats in `beats.yaml` return PASS, twice in a row.
- [ ] The console never renders the API key; grep the built bundle for `sk-oai`
      and for the secret value before recording.
- [ ] `SIMPLE` beat shows a model different from the client-sent `spike-client`,
      and the header id is fully qualified.
- [ ] Degraded beat waits for zero shim pods and is 3/3 `200` granite.
- [ ] Recording: 5:00 ±10 s, every beat green, no terminal passwords, no key on
      screen, "Intel accelerator" phrasing only.
- [ ] `demo/README.md` linked from `demo/ui/README.md`, and the video path
      noted there — but do not rewrite the measured record.
- [ ] Nothing under `migration/`, `spike/`, or the quickstart modified
      (`git status` clean outside `demo/`).

---

## 10. What to ask the human for

- Cluster credentials for `rhgaudi3s2` — **ask, never commit**. The demo
  namespace already contains a working MaaS key, so no new key is needed for
  the main beats; only the metered key for the 429 beat must be minted.
- Approval if you want to leave the `Route` (and therefore the console) running
  on a shared lab cluster after recording.
- Whether the recording should show the browser only, or a picture-in-picture
  of the architecture diagram. Both are in the shot list as optional.
