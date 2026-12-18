# The idle-500: what goes cold is the Authorino → maas-api connection

Measured 2026-12-18 on `rhgaudi3s2`. This does **not** overturn the previous
mechanism, it completes it. `STAGING.md` item 1 already established the 200 ms
`auth-service` budget and that failures land at 192–232 ms; what it recorded as
still unknown was *what* goes cold. That is the Authorino → `maas-api`
connection, and the idle penalty is the dial+TLS cost of replacing it.

## 1. What it looks like

A bare 23-byte body, `Internal Server Error.`, from the MaaS gateway. In the
gateway's access log (the failing sample of eight, idle 150 s):

```
[2026-12-18T15:39:47.813Z] "POST /v1/chat/completions HTTP/1.1" 500 - - "-" 151 23 228 - ...
outbound|8000||qwen3-14b-maas-kserve-workload-svc.ai-models.svc.cluster.local - 10.128.1.41:443 ...
2026-12-18T15:39:48.038913Z error ... wasm log kuadrant-wasm-shim: gRPC status code is not OK
```

`23` bytes, `228` ms, and **no upstream address** — the request never reached a
model. The client-visible `time_total` (1.19 s) is far larger than the Envoy
duration because of the port-forward; it is not a useful signal.

## 2. Which hop, and why it is a budget expiry

Authorino received the request and logged `UNAVAILABLE` (gRPC 14) for it:

```
15:39:47Z incoming authorization request  request id=d3d2d3d7-...
15:39:48Z outgoing authorization response request id=d3d2d3d7... authorized=false response="UNAVAILABLE" object.code=14
```

`maas-api` logged **nothing** for it, while the next successful request shows
both of Authorino's internal calls arriving promptly:

```
15:40:07.159 POST /internal/v1/api-keys/validate       status=200 lat=3ms
15:40:07.163 POST /internal/v1/subscriptions/select    status=200 lat=0ms
```

Those paths are declared in the AuthConfig serving this host
(`kuadrant-system/00226826…`) as `metadata.apiKeyValidation` and
`metadata.subscription-info`, both `https://maas-api.redhat-ai-gateway-infra.svc.cluster.local:8443`.

The correct reading, which needs the earlier capture to get right: Authorino's
own `--timeout` is unset, so the deadline in play is the **shim's 200 ms
`auth-service` budget**, and `code 14` is how the abandoned call surfaces (the
2026-12-17 capture has the shim logging it 3.7 ms *before* Authorino's
response — the shim gives up first). What makes the call take ~200 ms is the
cold dial + TLS to `maas-api`: warm, those two calls take 0–3 ms; cold, the
replacement connection costs enough to miss the budget. The absence of any
`maas-api` log line is consistent with cancellation before the request hits the
wire, and it is why the delay cannot be attributed to `maas-api` itself.

So: the emitter, the hop and the deadline were already right. What was unknown —
and is now measured — is that the variable cost is Authorino replacing a
*connection*, not Authorino doing something slow.

## 3. It is the connection, not the request

`/proc/net/tcp` inside the Authorino pod, counting established sockets to the
`maas-api` ClusterIP (172.30.100.40:8443):

| observation | result |
|---|---|
| idle 5 s, then request | same local port observed, no failure (weak evidence on its own) |
| idle 30 s, then request | different local port observed, 1 of 15 failed |
| lifetime, 1 s sampling, 3 reps | >34 s, >34 s, closed between 25 s and 26 s |

The port comparison is recorded but is *not* the evidence — §3's caveat explains
why. The load-bearing evidence is the outcome split below, which is independent
of connection identity.

Outcome by protocol, same probe, bodies captured so only the 23-byte body counts:

| cell | n | failures | median t |
|---|---|---|---|
| idle 5 s (reuse) | 15 | 0 | 0.890 s |
| idle 30 s (re-dial) | 15 | 1 (`sig=KUADRANT`) | 0.917 s |
| idle 150 s (re-dial) | 8 | 1 (`sig=KUADRANT`) | n/a |

Pooled by *event type*, which is what the mechanism predicts: **2 failures in 23
re-dial events (~8.7%), 0 in 16 reuse events.** With n = 15–23 this does not
prove reuse never fails (Fisher p = 1.0 for the 15/15 split); it establishes
where to look, and the keepalive is designed so that the observed failure
mechanism cannot occur.

A measurement caveat that produced one wrong conclusion here and is recorded so
it is not repeated: Authorino issues its two `maas-api` calls in parallel, so it
can hold two connections at once and a single connection's local port is not a
stable identity. The first reading of this data — "the connection dies at 15 s,
confirmed because the port changed" — was wrong for exactly that reason.

## 4. What this rules out — and one thing it does not

* **Authorino's own deadline.** `--timeout` is unset on this build, so Authorino
  imposes no limit; the only deadline is the shim's.
* **`maas-api` being down, slow, or restarted.** Uptime 6d15h, 0 restarts,
  health endpoint answering `200` in 0 ms throughout; and the failing call left
  no trace in its access log, which a slow-but-arrived request would.
* **Model load.** The failing samples never selected a model — there is no
  upstream address in the access-log line.
* **A refused connection.** A refusal returns in single-digit ms; these failures
  take ~200 ms, which is a connect that is slow rather than rejected.

What it does *not* rule out, and once did: the 200 ms `auth-service` budget. That
budget is still what converts a slow auth call into a 500, which is why §2 reads
the `code 14` as a cancellation rather than an independent Authorino verdict. The
new fact is what makes the call slow, not where the deadline sits.

## 5. Why the fix is a 10 s Deployment and not a CronJob

A keepalive only helps if it fires inside the idle window that precedes
expiry. A CronJob's finest granularity is one minute, which exceeded the
connection lifetime on every sample taken (the longest was ~34 s), so every run
would re-dial cold — the exact operation that fails. Hence a sleep loop, at
10 s, leaving margin for scheduling jitter.

It requests `praxis-single` rather than the gateway directly because Praxis
injects the upstream MaaS credential from a Secret: one in-cluster request
traverses Praxis → gateway → shim → Authorino → `maas-api`, the whole cold path,
with no credential held by the keepalive pod.

The prompt is chosen to classify SIMPLE so the request lands on the CPU 3B
(`qwen25-3b-maas`) and never occupies a Gaudi card; measured cost is ~0.1 QPS
(8640 requests/day, `max_tokens: 1`, ~0.3 s each).

Because Authorino is a single pod shared by both gateway replicas, one kept-warm
connection covers every tenant, not just `agma-spike`.

## 6. Verification

`praxis-keepalive` was applied at 16:29Z on 2026-12-18 (one object changed;
`oc diff -k overlays/rhgaudi3s2` showed only the new Deployment). Two
measurements follow, and they answer different questions.

**Does the user-visible failure go away?** 50 requests through
`svc/praxis-single`, each after exactly 30 s of user silence — the same protocol
that produced 1 failure in 15 (`with-keepalive.txt`):

| metric | result |
|---|---|
| 200s | **50 / 50** |
| `sig=KUADRANT` (23-byte body) | **0** |
| body size | 643 bytes on 49, 644 on 1 — normal completions |
| latency | median 0.86 s, p95 1.6 s, max 4.14 s |

Against the pooled pre-fix dial-failure rate of 2/23 (~8.7%), 0/50 gives
p ≈ 0.011. That is the primary statistic: weak on its own, but measured on the
exact protocol that was failing, with bodies captured so a lookalike error would
not be counted.

**Did the keepalive itself ever have to repair?** 150 ticks over the same
window, from its own log:

| metric | result |
|---|---|
| ticks | 150 |
| non-`200` | **0** |
| retries used (`attempt=2`/`3`) | **0** |
| model | `qwen25-3b-maas` on all 150 — CPU, no Gaudi card |
| tick latency | median 0.23 s, p95 0.63 s, max 0.79 s |

So the loop never entered its retry path: the residual gap described in §8 did
not occur in 32 minutes. These 150 are a monitor rather than 150 further
independent trials — they are the requests keeping the path warm, so they cannot
be multiplied with the user samples into a single p-value. Reported separately
for that reason.

The 4.14 s outlier at sample 16 is worth recording only so it is not mistaken for
the defect: it returned `200` with a normal body, i.e. a slow completion, not a
cold auth path.

## 7. Raw material

Reproduction, in order. Each step is what produced the numbers above.

```sh
# 1. the failing hop: Authorino's verdict for one cold request
oc -n kuadrant-system logs <authorino-pod> --since=5m | grep 'd3d2d3d7'
# 2. the missing arrival: maas-api logs nothing for that request id
oc -n redhat-ai-gateway-infra logs deploy/maas-api --since=5m | grep internal/v1
# 3. connection lifetime, counted not inferred (1 s sampling)
oc -n kuadrant-system exec <authorino-pod> -- sh -c \
  'cat /proc/net/tcp /proc/net/tcp6 | grep -c 28641EAC:20FB'
# 4. outcome by protocol: 15 requests at 5 s idle, 15 at 30 s, body captured
#    so only the 23-byte `Internal Server Error.` counts as the defect
# 5. with the keepalive running: 50 requests at 30 s idle
```

Files on the workstation that ran this (point-in-time, not committed):
`reuse-vs-dial.txt` (the 30 samples of step 4), `with-keepalive.txt` (the 50 of
step 5), `cold-baseline.txt` (the 8 of §3), and the keepalive's own 150-tick log.

Two parsing notes, because both cost time here:

* `grep -o 't=[0-9.]*'` on the keepalive log matches `attemp**t=**1` and
  `**t**ick=1` as well as the latency field, which doubles the sample count and
  reports a fake median. Anchor it: `grep -oE ' t=[0-9.]+'`.
* The client's `time_total` and the gateway's access-log duration differ by the
  port-forward's own overhead (1.19 s vs 228 ms on the same request). Only the
  gateway-side number describes the failure.

## 8. Residual limits

* A failed call warms nothing, so the keepalive retries up to twice within a
  tick: that is what converts a failure into a repair for the next real user.
* The keepalive occupies one connection but does not stop the pool from
  replacing connections occasionally. A user request arriving in the gap between
  a connection dying and the next tick still takes the cold path. The residual
  rate is therefore small but not zero, and §6 reports it rather than asserting
  zero.
* This cluster is never truly idle while the keepalive runs. Any future
  idle-500 measurement must scale it to 0 first or it will measure nothing.
* It adds one `classified chars=25 …` line per tick to the classifier log. Burst
  counts must subtract `chars=25` lines; the 25-character prompt is deliberately
  greppable, so do not shorten it.
* The real fix belongs upstream: either Authorino retrying its `maas-api` call on
  a connection error, or a connection that is not dropped after ~30 s idle. That
  is MaaS/Kuadrant configuration, not this bundle's.
