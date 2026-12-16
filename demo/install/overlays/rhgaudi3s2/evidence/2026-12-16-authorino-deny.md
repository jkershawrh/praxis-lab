# Evidence: what `failureMode: deny` actually returns, 2026-12-16

This file closes one narrow question left open by
`2026-12-16-idle-500.md`: the idle-500 is a **500 with a 23-byte body**, while the
shim's auth service is configured `failureMode: deny`, and a denial "should" be a
403. That mismatch was the main reason to suspect the 500 might not be the auth hop
after all.

**Answer: `deny` does not produce a 403. On an auth-service failure the shim returns
Envoy's local 500 with exactly the 23-byte `Internal Server Error.` body.** The 500 is
the deny path, not a contradiction of it.

The trigger for the *real* idle-500 is still unknown. This file explains its shape,
not its cause, and should not be read as the latter.

## What it ran against

| Fact | Value |
|---|---|
| Cluster | OpenShift `5.0.0`, channel `candidate-5.0` |
| Gateway pod | `maas-default-gateway-data-science-gateway-class-799c98469bq7r5c`, 5d1h, 0 restarts |
| Authorino | `authorino-847b74449b-mqhww`, up 5d1h, **0 restarts before and after** |
| Limitador | `limitador-limitador-56878d57ff-wpjjr`, up 5d2h |
| Probe client | pod `authn-probe` in `agma-spike`, image `rhoai/odh-maas-api-rhel9@sha256:3e8a33c4…`, `curl 7.76.1`, service CA mounted |
| Credential | secret `maas-api-key` mounted as `MAAS_API_KEY`; never printed |
| Bundle state | `oc diff -k overlays/rhgaudi3s2` empty before and after |

## Method, and why it is a NetworkPolicy

The behaviour being tested is what the shim does when the auth RPC **fails**. That
state cannot be produced by configuring it:

- `failureMode` is not a field on `AuthPolicy`. It is baked into the generated wasm
  EnvoyFilters (`kuadrant-maas-default-gateway`), which `kuadrant-operator` owns and
  rewrites — the same trap as patching the `Authorino` CR.
- Scaling `deploy/authorino` to 0 does not work either: the operator restores it.

So the failure was **induced** instead, with a one-shot `NetworkPolicy` in
`kuadrant-system` selecting `authorino-resource=authorino` with `policyTypes:
[Ingress]` and `ingress: []`. That namespace had **no NetworkPolicy at all** before
this, so there was no existing rule to reconcile against, and one `oc delete`
reversed it. Requests were not fired until 10 s after `apply`.

This emulates a *timeout*, not a refusal: the policy drops packets, so the gRPC call
hangs and the shim's **200 ms** budget expires. That is deliberately the same
mechanism the idle-500 timing implies — which is why the durations below land in the
same band. It does not reproduce whatever made the real call hang.

## Timeline (UTC)

Access-log timestamps are exact. Policy apply/delete bracket them and are not claimed
to the second.

| Time | Event |
|---|---|
| 19:00:07–19:00:11 | `praxis-e2e` CronJob traffic, 6 × `200`. Then quiet. |
| ~19:22 | baseline counters read |
| **19:26:17.094** | probe request through Praxis → **500**, 23 bytes, **208 ms** ← the idle-500, reproduced |
| 19:26:17.395 | same key, direct to gateway → `200`, 675 bytes |
| 19:26:18.288 | no `Authorization` → `401`, 0 bytes, 8 ms |
| ~19:26:55 | NetworkPolicy applied |
| 19:27:04.868–19:27:05.815 | 4 requests through Praxis → **4 × 500**, 23 bytes, 203–205 ms |
| 19:27:06.090 | direct to gateway **with** the key → **500**, 23 bytes, 205 ms |
| 19:27:06.389 | direct to gateway **without** any credential → **500**, 23 bytes, 203 ms |
| ~19:27:20 | NetworkPolicy deleted |
| ~19:27:47 | recovery: Praxis `200` (681 B), direct with key `200` (675 B), no credential `401` (0 B, 22 ms) |

## Results

| Phase | Path | Credential | Status | Time (s) | Body bytes |
|---|---|---|---|---|---|
| baseline | Praxis → gateway | Praxis injects the key | **500** | 0.279 | 23 |
| baseline | direct to gateway | key | 200 | 0.839 | 675 |
| baseline | direct to gateway | none | 401 | 0.020 | 0 |
| deny | Praxis → gateway | Praxis injects the key | **500** | 0.303 | 23 |
| deny | Praxis → gateway | Praxis injects the key | **500** | 0.280 | 23 |
| deny | Praxis → gateway | Praxis injects the key | **500** | 0.251 | 23 |
| deny | Praxis → gateway | Praxis injects the key | **500** | 0.247 | 23 |
| deny | direct to gateway | key | **500** | 0.222 | 23 |
| deny | direct to gateway | **none** | **500** | 0.216 | 23 |
| recovery | Praxis → gateway | Praxis injects the key | 200 | 1.010 | 681 |
| recovery | direct to gateway | key | 200 | 0.766 | 675 |
| recovery | direct to gateway | none | 401 | 0.022 | 0 |

6 of 6 requests failed while the policy was in place, and the body was the same 23
bytes every time. The no-credential row is the one that changes an operational
assumption: **during an auth outage an unauthenticated caller gets a 500, not a 401.**

## The access log, verbatim

The natural idle-500, from Praxis (`10.128.0.94`), during the baseline — before any
policy existed:

```
[2026-12-16T19:26:17.094Z] "POST /v1/chat/completions HTTP/1.1" 500 -  - "-" 178 23 208 - "10.128.0.94" "curl/7.76.1" "0c1fac36-3938-4836-ac5b-60062dc34e52" "praxis-single.agma-spike.svc:8080" "-" outbound|8000||qwen25-3b-maas-kserve-workload-svc.ai-models.svc.cluster.local - 10.128.0.133:443 10.128.0.94:34908 maas-default-gateway-data-science-gateway-class.openshift-ingress.svc v1-model-routing
```

Induced failure, with the key, direct from the probe pod (`10.128.1.141`):

```
[2026-12-16T19:27:06.090Z] "POST /v1/chat/completions HTTP/2" 500 -  - "-" 176 23 205 - "10.128.1.141" "curl/7.76.1" "bcf6d169-dd59-481e-b995-9a8b6e069b89" "maas-default-gateway-data-science-gateway-class.openshift-ingress.svc" "-" outbound|8000||qwen25-3b-maas-kserve-workload-svc.ai-models.svc.cluster.local - 10.128.0.133:443 10.128.1.141:48470 maas-default-gateway-data-science-gateway-class.openshift-ingress.svc v1-model-routing
```

Induced failure, with **no** credential at all — the same 500, where the baseline gave
a 401:

```
[2026-12-16T19:27:06.389Z] "POST /v1/chat/completions HTTP/2" 500 -  - "-" 178 23 203 - "10.128.1.141" "curl/7.76.1" "d501aaf4-7043-4971-92cb-dcb6557c7950" "maas-default-gateway-data-science-gateway-class.openshift-ingress.svc" "-" outbound|8000||qwen25-3b-maas-kserve-workload-svc.ai-models.svc.cluster.local - 10.128.0.133:443 10.128.1.141:48480 maas-default-gateway-data-science-gateway-class.openshift-ingress.svc v1-model-routing
```

For contrast, the genuine denial in the same session — `401`, **0 bytes sent**, 8 ms,
i.e. an empty body, not 23 bytes:

```
[2026-12-16T19:26:18.288Z] "POST /v1/chat/completions HTTP/2" 401 -  - "-" 176 0 8 - "10.128.1.141" "curl/7.76.1" "1f7f3705-7427-431d-b022-45141fa47210" "maas-default-gateway-data-science-gateway-class.openshift-ingress.svc" "-" outbound|8000||qwen25-3b-maas-kserve-workload-svc.ai-models.svc.cluster.local - 10.128.0.133:443 10.128.1.141:45720 maas-default-gateway-data-science-gateway-class.openshift-ingress.svc v1-model-routing
```

All four lines share the fingerprint that identifies a local reply: `-` for response
flags, `-` for `response_code_details` (a proxied success says `via_upstream`), and
`-` where the upstream host would be. **Envoy never contacted a model pod.**

The two failure shapes are indistinguishable: 23 bytes, 203–208 ms, no upstream. The
one that was *not* induced is the one this file was meant to explain.

## Counters

`wasmcustom.kuadrant.*` from the gateway admin port, before and after the outage
window (6 failed requests in between):

| Counter | Before | After | Δ |
|---|---|---|---|
| `allowed` | 5272 | 5278 | **+6** |
| `denied` | 144 | 150 | +6 |
| `errors` | 115 | 121 | +6 |
| `hits` | 5211 | 5217 | +6 |
| `misses` | 61 | 61 | 0 |

**`wasmcustom.kuadrant.allowed` is not a success counter.** It advanced 1:1 with six
total failures — 100% of requests broken and the "allowed" counter still moving. Read
against the baseline (3 requests: `allowed` +3, `hits` +3, `errors` +1, `denied` +2 for
one 500, one 200 and one 401), the consistent reading is that `allowed` and `hits`
count requests that *entered* the filter, `errors` counts auth gRPC failures, and
`denied` counts requests that did not pass. That is a reading of four deltas, not
documented behaviour, and it is stated as such.

Why this matters: anything alerting on `allowed` as a health signal would have shown
a **healthy gateway during a total auth outage**. The idle-500 write-up did not lean
on this counter — its hop proof used Limitador's `authorized_calls`, which is an
independent and exact ledger — and this is a second reason not to.

## One incidental observation, recorded because it is checkable

The natural 500 at `19:26:17.094` came after **26 minutes** of quiet (the 19:00 CronJob
was the last traffic). That is the "first request after idleness" shape.

It is **one sample**, and it contradicts nothing already on record — but it is worth
noting that the previous 26-minute gap in the record is the closest analogue to run
3's 28-minute burst, which returned 0 failures in 64. One sample does not settle a
question that 64 clean requests did not, and no rate is claimed here.

What it does settle is narrower and useful: **0.3 s after the 500, the same key on a
different connection returned 200.** At the instant of the failure the credential was
valid, the subscription covered the model, and the quota had room. So the natural
failure was not a policy decision and not a spent quota — consistent with a failed
auth call, and inconsistent with "the key was rejected".

## What this establishes

- **`failureMode: deny` yields a local 500, not a 403.** Configured `deny`, observed
  `500` + 23-byte `Internal Server Error.` + empty `response_code_details` + no
  upstream, 6 of 6, on both the Praxis path and a direct call.
- **The idle-500's shape is the deny path's shape.** The unexplained 500 and the
  induced one are indistinguishable in body length, status, response-code detail,
  upstream field and duration band. The objection "a 500 is not what `deny` describes"
  is retired.
- **During an auth outage, a caller with no credential also gets a 500.** The
  no-auth path stops being a 401. Any alert or dashboard keyed on 401 to detect
  "authentication is broken" is blind to this failure mode.
- **`wasmcustom.kuadrant.allowed` does not indicate success** (6/6 failures, `allowed`
  +6).
- **The failure is contained in the gateway.** Envoy returned a local reply; no model
  pod was contacted, so neither pool is implicated.

## What this does not establish

- **The trigger of the real idle-500.** Unchanged. This file did not make the real
  auth call fail; it made it impossible. Nothing here says why it sometimes hangs on
  its own.
- **The RPC itself.** Not observed. The duration argument (203–216 ms against a
  200 ms budget) is the same inference the earlier write-up made, and it is still an
  inference. Authorino's `spec.metrics: {}` still exposes no per-request counter.
- **That the natural 500 and the induced one share a cause.** They share a *shape*.
  Identical observables are consistent with a shared cause and do not prove one.
- **Anything about Authorino's internal state.** Packets were dropped before it; it
  saw nothing. That is the point of the method and also its limit.
- **A production-shaped rate.** This is a deliberate, total, 30-second outage, not a
  failure probability.
- **That this is safe to do to a running system.** It is not an operational technique:
  it deliberately broke auth for every request through that gateway, including the
  `kv-ladder-bench` namespace that shares it. It was acceptable here because this is
  a single-tenant lab. Do not copy it as a routine check.
