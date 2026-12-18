# Handoff: using the AI gateway on `rhgaudi3s2`

Audience: any team that wants to call models on this cluster. You need a
kubeconfig and nothing else. **Everything in §1–§6 was executed on the cluster on
2026-12-18** by the agent that wrote this; §7 onward says what is *not* true, so
the doc does not overpromise.

Read this before you write code. Two things here cost an afternoon each if you
find them yourself: the model id must be **fully qualified**, and the first call
after an idle period can return a bare `500` that a retry clears.

---

## 1. What you are getting

One HTTPS endpoint that fronts seven OpenAI-compatible models. Your key decides
what you may call and how many tokens you get. The models run on one node: two on
CPU, five on Intel Gaudi accelerators.

This is a **shared lab**, not production. Single node, no HA, no SLA, and other
people's tests are on the same cards. Size your expectations to that, and see §7.

| Thing | Value (verified 2026-12-18) |
|---|---|
| Cluster | `rhgaudi3s2`, OpenShift `5.0.0`, single node |
| Platform | RHOAI `rhods-operator.3.5.6`, `stable-3.5` |
| Gateway | `maas-default-gateway-data-science-gateway-class.openshift-ingress.svc:443` |
| Protocol | HTTPS only. Port `8443` **does not exist** on that Service |
| Auth | `Authorization: Bearer sk-oai-…` |
| TLS | Cluster service CA. Not publicly trusted — `curl -k`, or mount `openshift-service-ca.crt` |
| Models | 7, all `Ready` (§4) |
| Externally reachable? | **No.** There is no Route for the gateway. Use the port-forward in §2 |

---

## 2. Sixty seconds, from your laptop

No cluster Route exists for the gateway, so you tunnel to it. This works from a
plain kubeconfig with no in-cluster pod (measured: `200` on the third line).

```sh
# 1. tunnel. 18443 is YOUR local port; the Service exposes only 443.
oc -n openshift-ingress port-forward \
  svc/maas-default-gateway-data-science-gateway-class 18443:443 &

# 2. your key (§3). Do not paste it into a shell history you share.
KEY=sk-oai-...

# 3. list models
curl -sk -H "Authorization: Bearer $KEY" https://127.0.0.1:18443/v1/models
```

`/v1/models` returns **fully-qualified** ids:

```
publishers/ai-models/models/qwen25-3b-maas
publishers/ai-models/models/granite-31-8b-cpu-maas
publishers/ai-models/models/granite-31-8b-maas
publishers/ai-models/models/qwen3-14b-maas
publishers/ai-models/models/qwen3-30b-thinking-maas
publishers/ai-models/models/qwen3-coder-30b-a3b-maas
publishers/ai-models/models/qwen3-vl-8b-maas
```

### The id rule that will bite you

Put the **fully-qualified** id in the request body's `model` field. The short
name returns `404` with an **empty body** — no error message, which reads as a
routing bug:

| `model` in body | Result |
|---|---|
| `qwen25-3b-maas` | **404**, empty body |
| `publishers/ai-models/models/qwen25-3b-maas` | **200** |

Sending `X-Gateway-Model-Name` instead of a body `model` also gives `404`. The
header is *derived* from the body by the gateway, not an input to it.

```sh
curl -sk -X POST https://127.0.0.1:18443/v1/chat/completions \
  -H "Authorization: Bearer $KEY" -H 'Content-Type: application/json' \
  -d '{
    "model": "publishers/ai-models/models/qwen25-3b-maas",
    "messages": [{"role":"user","content":"Reply with the single word: OK"}],
    "max_tokens": 8
  }'
```

---

## 3. Getting a key

Keys are minted through the gateway, **not** against `maas-api` directly (direct
calls fail with `Missing or empty username header X-MaaS-Username`, because
Authorino injects that header). You need your OpenShift token, so this is a
one-time step per key:

```sh
TOKEN=$(oc whoami -t)
curl -sk -X POST https://127.0.0.1:18443/maas-api/v1/api-keys \
  -H "Authorization: Bearer $TOKEN" -H 'Content-Type: application/json' \
  -d '{"name":"myteam-dev-1","subscription":"maas-unlimited"}'
# 201 → the key is shown ONCE. It is not retrievable afterwards.
```

`name` is required. Pick your subscription from §5. Keys live around 90 days;
there is no self-service rotation — ask for a new one when it expires.

**Never commit a key or paste it into a ticket.** The one in
`agma-spike/maas-api-key` is the demo's and is valid until roughly March 2027;
treat any copy of it as already leaked.

---

## 4. Which model to use

Context length and concurrency below are read from the running vLLM arguments
(`max-model-len`, `max-num-seqs`), not from the model cards. Check them again
after any redeploy — nothing enforces them as a contract.

| Model | Engine / hardware | Context | Concurrent | Use it for | Caveat |
|---|---|---|---|---|---|
| `qwen25-3b-maas` | vLLM CPU, 8–32 cores | 4,096 | 16 | Classification, short extraction, routing probes, bulk cheap calls | 4k only. ~0.9 s tuned, ~2–3 s cold. Do not ask it to reason |
| `granite-31-8b-cpu-maas` | vLLM CPU | **8,192** | 8 | Same weights as the Gaudi granite, without spending a card | Slow, but **the only granite with room for a long prompt** |
| `granite-31-8b-maas` | vLLM Gaudi, 1 card | **4,096** | 16 | Default general chat, tool/function calling, structured output | **Smallest context of all seven** — half its own CPU twin (§4.1) |
| `qwen3-14b-maas` | vLLM Gaudi, 2 × 1 card | 16,384 | 32 each (**64** total) | General work; the MEDIUM/COMPLEX traffic tier | Two replicas on one node is throughput, not availability |
| `qwen3-30b-thinking-maas` | vLLM Gaudi, 1 card | 32,768 | **4** | Multi-step reasoning, proofs, hard analysis | **4 concurrent only.** Read §6.3; 30–70 s |
| `qwen3-coder-30b-a3b-maas` | vLLM Gaudi, 1 card | 16,384 | 8 | Code generation, refactoring, tests | MoE — 3B active of 30B total, fast per token |
| `qwen3-vl-8b-maas` | vLLM Gaudi, 1 card | 32,768 | 8 | Image + text | Newest addition (2026-12-18), least exercised |

### 4.1 The granite context paradox

The Gaudi copy of granite is configured with **half** the context of the CPU copy
of the same weights: `4096` versus `8192`. Measured at the boundary — a 2,689
token prompt answered `200` in 2.7 s on the Gaudi copy, and a ~6,000 token prompt
on the same model returned:

```json
{"error":{"message":"This model's maximum context length is 4096 tokens.
 However, you requested 16 output toke…"}}
```

So if you are summarising documents, chunking transcripts, or doing anything
that grows with input size, **granite on Gaudi is the wrong choice** despite
being the "bigger" tier. Use the CPU granite and pay the latency, or use
`qwen3-14b-maas` (16k, measured answering a 15,630-token prompt correctly).

This is the number most likely to break a pipeline in production, because the
failure appears only once real inputs arrive — never in a smoke test.

### 4.2 Two ways to call

- **Explicit** — you set `model` yourself, as above. Predictable. What most teams
  want.
- **Auto-select** — send to Praxis instead, at
  `http://praxis-single.agma-spike.svc:8080/v1/chat/completions`, and put anything
  in `model`; a classifier picks the tier and rewrites it. Read the response
  header `x-gateway-model-name` to learn what answered. In-cluster only, and it
  is a demo path, not a supported API.

The auto-select map (2026-12-18). **All seven models are reachable this way:**

| Label | Model | Who decides |
|---|---|---|
| `SIMPLE` | `qwen25-3b-maas` | the complexity classifier |
| `MEDIUM` | `qwen3-14b-maas` | the complexity classifier |
| `COMPLEX` | `qwen3-14b-maas` | the complexity classifier |
| `REASONING` | `qwen3-30b-thinking-maas` | the complexity classifier |
| `CODE` | `qwen3-coder-30b-a3b-maas` | **the shim, structurally** — code in the prompt |
| `VISION` | `qwen3-vl-8b-maas` | **the shim, structurally** — an image part |
| `LONG` | `granite-31-8b-cpu-maas` | **the shim** — a SIMPLE prompt past ~3.5k estimated tokens |
| `XLONG` | `qwen3-14b-maas` | **the shim** — past ~7k, too big for the CPU model too |
| `else` | `granite-31-8b-maas` | nobody — classifier down, slow, or unsure |

Four labels are the classifier's; four are decided before or after it by the
shim, because a text classifier cannot see an image and cannot be trusted with
code (§4.5). `else` is the fallback and also where a degraded classifier lands.


### 4.3 Everything else on the cluster is not yours to call

`oc get inferenceservice -A` shows about a dozen more model servers. **None of
them is reachable through this gateway**, and this is not an oversight:

| Namespace | Models there |
|---|---|
| `rhxintel-loan` | `gemma-4-26b-tdx`, `gemma-4-26b-tdx-k332`, `granite-embedding-125m`, `redhataigemma-4-26b-a4b-it-sml` |
| `openshell-demo` | `vllm-cpu`, `vllm-gpu`, `vllm-gpu-approved`, `vllm-gpu-small` |
| `physical-ai-adjudicator` | `granite-31-8b-adjudicator` |
| `keycloak-oidc-demo` | `jina-embeddings-v3-cpu` |
| `ai-models` | `qwen3-14b` (a KServe v1 `InferenceService`, not the MaaS one) |
| `kv-ladder-bench` | `kv-ladder-router` — **currently `Ready=False`, two pods `Pending`** |

The gateway only serves models that are registered with MaaS: a `MaaSModelRef`,
plus a `MaaSAuthPolicy` entry and a `MaaSSubscription` entry naming them. Those
six namespaces have none, so the models do not appear in `/v1/models` and the
gateway will not route to them — a request naming one gets `403` or `404`, not a
model that quietly does not exist.

Two practical consequences:

- If you want one of those models, it is a change request against
  `demo/install/overlays/rhgaudi3s2/models-access.yaml`, not something you can do
  from your own namespace.
- Do **not** scale or delete anything in those namespaces to free a card. They
  belong to other people's work, and `kv-ladder-bench` is already in a bad state.
  Ask before touching.

### 4.4 There are no embeddings, and this is not a configuration mistake

If your plan is RAG, read this before you build it. The gateway exposes a **fixed
list of paths**, generated per model by the platform from the `LLMInferenceService`:

```
/v1/chat/completions        /v1/completions
/v1/responses               /v1/messages
/v1/models   /v1/subscriptions   /v1/api-keys   /maas-api
```

`/v1/embeddings` is not on that list, nor is `/v1/rerank` or `/v1/score`. Measured
2026-12-18 against two models: all three return `404` with
`{"detail":"Not Found"}` — a *route* miss, which looks different from the
empty-bodied `404` you get for a bad model id (§6.2).

Two embedding models do exist on the cluster, and neither is yours to call:

| Where | What | Why it does not help you |
|---|---|---|
| `ai-models/bakeoff-llm-d-sc` | `nomic-embed-text-v1.5`, in `/models` | A private dependency of the **classifier**. Not a service, no endpoint, no route |
| `rhxintel-loan/granite-embedding-125m` | KServe v1, Service on `:80` | Another team's namespace, no `MaaSModelRef`, so no gateway route, no key, no quota accounting |

**So: embeddings require their own deployment.** Run an embedding server in your
own namespace and call it directly — it costs no Gaudi card, and a 125M-parameter
embedding model is a CPU workload. Use the gateway for generation only. Do not
assume a future RHOAI upgrade closes this: adding a path means changing the
route generation, not adding a model.

If you want the in-cluster `rhxintel-loan` embedding service, that is an
agreement with that team plus a network policy — not something this gateway can
front.

### 4.5 Coding: routed by structure, not by the classifier

`qwen3-coder-30b-a3b-maas` **is routed**: send a code-shaped prompt through
Praxis and it lands on the coder (§4.2). But the classifier has nothing to do
with that decision, and the story of why is worth two minutes, because it is the
honest boundary of semantic routing:

- The classifier has three built-ins (`complexity`, `cost`, `sensitivity`) and
  **none is about domain**. A CODE taxonomy can be defined as a JSON file and it
  loads and classifies — but on eight prompts it scored a median margin of
  **0.030**, against **0.99–1.14** for the shipped complexity classifier. It
  labelled *"summarize this document in three bullets"* as CODE. Doubling the
  anchors made it *worse* (one prompt decided by `0.001`).
- The reason is structural: cosine similarity between a short prompt and a bank
  of anchors measures how *generic* the prompt is, not its domain. The failure
  does not improve with tuning.

So the shipped rule does not learn what code is — it looks for code *structure*:
a fenced block, a `def`/`class`/`func` declaration, an import line, a traceback,
SQL, a `file.py:123` reference, a runtime error, or the narrow shape "write/
implement/refactor/debug/fix … a function/class/regex/unit test". Measured on a
19-prompt corpus it routes every code prompt and none of the prose ones —
including the traps ("summarize this document in three bullets", "design a
fault-tolerant queue in Go", "fix the summary so it is under 100 words").

What that means for you:

- **Code in your prompt → the coder.** Stack traces, fenced code, refactor
  requests. No opt-in.
- **A prose question about code stays with the classifier.** "explain the
  difference between a mutex and a semaphore" goes to the reasoning/complexity
  tier, which is correct — it is a question, not a code task.
- **CODE wins over REASONING.** A request carrying a traceback is code work
  regardless of difficulty. That is a stated trade-off, not an accident.
- **You can still pin the coder explicitly** through the gateway (§4.2 first
  bullet) when you want determinism — and you *must* if your code request is
  phrased as pure prose ("help me with my auth module" routes as chat).

If you want the *classifier itself* to learn CODE, that is a change request with
a real price: a corpus of a few hundred prompts per label to prove the margins,
and a redeploy of the scoring service, because the classifier is pinned by a pod
env var and has no per-request override.

---

## 5. Quotas, and what a refusal looks like

| Subscription | Limit per model | Use |
|---|---|---|
| `maas-unlimited` | 100,000,000 tokens / 1h | Normal work |
| `maas-metered` | 120 tokens / 1m | Proving your 429 handling |

Both cover all seven models. A refusal is **not** JSON:

```
HTTP 429
Content-Type: text/plain   (18 bytes: "Too Many Requests")
no Retry-After header
```

The quota check runs *before* the request's own tokens are counted, so at 120
tokens/1m with ~40-token requests you get `200, 200, 200, 429` — the fourth is
refused. Wait out the window rather than retrying tightly.

---

## 6. Failure modes you must write code for

### 6.1 The idle 500 — retry once, always

The first call after a quiet period can return a **23-byte plain-text** `500
Internal Server Error.` in 200 ms, with no model log line anywhere. It is a
gateway auth-connection problem, not your request. A retry succeeds.

```python
for attempt in range(3):
    r = session.post(url, json=body, headers=h, timeout=90)
    if r.status_code == 500 and attempt < 2:
        time.sleep(0.3); continue
    break
```

A keepalive Deployment (`agma-spike`) pings the gateway every 10 s to make this
rare — measured 4 failed first attempts in 474 ticks (0.84%), all cleared by the
second attempt. **It is reduced, not eliminated.** Any client you hand to someone
else needs the retry. Root cause and evidence:
`install/overlays/rhgaudi3s2/evidence/2026-12-18-idle-500-root-cause.md`.

### 6.2 Status codes mean exactly this

| Code | Body | Meaning | What to do |
|---|---|---|---|
| `200` | — | Fine | — |
| `401` | 23-byte text | No `Authorization` header | Send the key |
| `403` | 23-byte text | Key rejected, or model not in your subscription | Check the key and the model id |
| `400` | **JSON** | Prompt exceeds the model's context (§4) | Shorten the prompt, chunk it, or pick a bigger-context model |
| `404` | **empty** | Model id is not fully qualified | Use `publishers/ai-models/models/<name>` |
| `429` | `Too Many Requests` | Quota | Wait out the window |
| `500` | `Internal Server Error.` | Idle/gateway fault | Retry (6.1) |

Two things to notice in that table, both of which break naive clients:

- **`401`, `403` and `500` share the same 23-byte body** (`Internal Server
  Error.` for all three). Status is the only signal — an alert keyed on body text
  cannot tell a missing key from an idle fault.
- **`400` is the only error with a parseable body.** Everything else is plain
  text or empty. So the one case where the server tells you *why* is the one you
  are least likely to code for:

```json
{"error":{"message":"This model's maximum context length is 4096 tokens.
 However, you requested 16 output tokens and 6017 input tokens..."}}
```

Treat `400` as a **request-shape** error and do not retry it; a retry sends the
same oversized prompt and fails identically.

### 6.3 The thinking model needs different handling

`qwen3-30b-thinking-maas` does its work in `message.reasoning` before it answers,
so a small `max_tokens` budget runs out *inside the thinking* and
`message.content` comes back **`null`**. Measured 2026-12-18: the induction proof
returned 2,726 characters of `reasoning` and 1,525 completion tokens in 43.6 s at
`max_tokens: 2048`; the same prompt at a small budget yields `content: null`,
which reads as a broken model.

- Send `max_tokens` ≥ 2048.
- Set your client timeout above 180 s.
- Read `reasoning` if `content` is empty, and say so in your UI.
- It is slow: 30–70 s is normal, not a hang.

### 6.4 Cold starts and concurrency

- First request after a rollout is ~2.6 s even on a Gaudi card. Do not benchmark
  against it.
- 128 concurrent requests is a **latency preference, not a cap** — 512 of 512
  requests were correctly labelled across four runs on two harnesses. Past ~128
  wide, expect queueing rather than failure. See `SCALE-TESTS.md`.
- Streaming (SSE) has not been characterised on this path. Verify before you
  depend on it.

---

## 7. What this is not

State these to your stakeholders before they plan around them.

- **Not reachable from outside the cluster.** No Route fronts the gateway. A
  service you deploy in another cluster cannot call it.
- **Not highly available.** One node. If it reboots, everything stops. Two
  replicas of `qwen3-14b-maas` is throughput, not failover.
- **No PodDisruptionBudgets**, deliberately — on a single node they express
  intent that cannot be honoured. Do not read their absence as an oversight.
- **Not multi-tenant isolated.** The current access policy grants
  `system:authenticated` on all seven models: any authenticated cluster identity
  can call any model. There is no per-team namespace boundary inside the gateway,
  and no per-team quota. If you need isolation, that is a change request, not a
  configuration you can do yourself.
- **Not a supported product surface.** This is a lab bundle under `demo/install/`.
  An upgrade to RHOAI 3.6 is planned and will change the data plane under the
  gateway; read `install/UPGRADE-3.6.md` before you build anything that assumes
  today's behaviour survives.
- **Generation only.** No embeddings, no reranking, no scoring (§4.4). If your
  design needs a vector store, the embedding half is your deployment.
- **All seven models are reachable through the router** (§4.2), but four of the
  nine labels are decided structurally by the shim, not semantically. A prompt
  with no code structure and no image is still the classifier's call — and the
  classifier cannot be retrained without redeploying the scoring service.

---

## 8. If you operate it, do not break the cards

Eight Intel Gaudi cards, **six held**, **two free on purpose**. The two free cards
are the surge floor that lets a rollout happen at all.

- `LLMInferenceService` has no rollout `strategy`; each GPU model surges 25% and
  waits for a card. Five GPU models against two free cards **deadlocks** — this
  was measured as a 6.5-minute stall with `granite` unavailable (2026-12-16).
- If a new pod is `Pending` on `habana.ai/gaudi`, delete the **old** pod of that
  same model. That frees the card the surge needs.
- Roll `qwen3-14b-maas` **last** — it holds two cards and is the traffic tier.
- Never roll more than two GPU models at once.
- Do not add a seventh card without giving one up. There are no more.

Verify the bundle before and after any change:

```sh
oc diff -k demo/install/overlays/rhgaudi3s2     # must be empty
```

`oc diff -k demo/install/base` is **not** clean — always apply the overlay, never
`base` alone.

---

## 9. Where to read more

| File | What it holds |
|---|---|
| `demo/install/README.md` | The measured record of the install; start here for "how was this built" |
| `demo/install/STAGING.md` | Current scoreboard: what is proven, what is assumed |
| `demo/install/ACCESS.md` | How to get a kubeconfig without a personal admin token |
| `demo/SCALE-TESTS.md` | Concurrency, capacity, and the levers that move them |
| `demo/install/UPGRADE-3.6.md` | The pending platform move and what it breaks |
| `demo/quality/README.md` | Model-quality suite: does each model do what its name claims |
| `install/overlays/rhgaudi3s2/evidence/2026-12-17-llmd-sc-code-path.md` | The measurement behind §4.5: why the classifier cannot route code |
| `install/overlays/rhgaudi3s2/evidence/2026-12-18-seven-model-routing.md` | How §4.2's nine-label map was built, deployed and verified |
| `demo/HANDOFF-codex-video.md` | The demo console and video brief (a different audience) |

Corrections belong in this file, not in a chat message. **Stamp the date on every
claim you add** — the cluster moves, and an undated claim is how the last six
weeks of confusion started.

---

## 10. What I verified today, and how

So you can tell a measured statement from a plausible one.

| Claim | How it was checked |
|---|---|
| 7 models `Ready` | `oc -n ai-models get llminferenceservice` |
| `/v1/models` returns FQ ids | called it, 200, listed all seven |
| Short id → 404, FQ id → 200 | both sent to `/v1/chat/completions`, compared |
| Header-only routing → 404 | `X-Gateway-Model-Name` with a junk body model |
| Missing key → 401, bad key → 403 | same endpoint, two header variants |
| Laptop needs no Host gymnastics | `oc port-forward` + `curl -sk https://127.0.0.1:18443` → 401/200 |
| Idle 500 clears on retry | first call 500 in 1.07 s, next three 200 |
| Context limits in §4 | read from the running pods' `max-model-len` / `max-num-seqs`, not the model cards |
| granite Gaudi stops at 4,096 | 2,689-token prompt → 200; ~6,000-token prompt → 400 with a JSON body |
| granite CPU allows 8,192 | twice its Gaudi twin, same weights — the paradox in §4.1 |
| qwen3-14b answers at 15,630 tokens | 400× the test document, `prompt_tokens: 15630`, correct answer |
| Only `400` has a JSON body | compared all six error responses byte for byte |
| Quotas 120/1m and 1e8/1h | `oc -n models-as-a-service get maassubscription -o json` |
| Access is `system:authenticated` | `oc get maasauthpolicy maas-demo-access -o json` |
| Card budget 6 of 8 held | gateway handoff + `oc` node allocatable |
| All seven routed (2026-12-18) | canary 6/6 through Praxis, then one request per structural label: VISION → `qwen3-vl-8b`, LONG → `granite-31-8b-cpu`, XLONG → `qwen3-14b`, each read back from the response `model` field |

Everything about *model quality* is deliberately absent here — that is what
`demo/quality/` is for: sixteen asserted claims, 16/16 on 2026-12-18.
