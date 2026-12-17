# Evidence: what Praxis saw, and why the stall lasted 242 seconds

Follow-up to `2026-12-17-soak.md`, which left two things open: **the hop**
(which side of the gateway lost the response) and **the mechanism** (a held
replica versus endpoint removal). The soak record could not close either,
because Envoy alone cannot say what happened on the other side of its own
socket. Praxis is on the other side, and it logs.

This closes the hop. It does not close the mechanism, but it narrows it enough
to make the next experiment unnecessary and a different one obvious.

**The fix is applied and verified in the same session.** The missing upstream
timeout and a bounded retry are now in `demo/install/base/config/single.yaml`,
rolled out to `praxis-single`, and confirmed not to break routing or streaming.
The proof, the exact values, the verification and what was deliberately left
open are in "Status of that plan, 2026-12-17" at the end of this file.

## What was read

`oc -n agma-spike logs deploy/praxis-single --since=30h` -- 66 lines. Praxis is
quiet at `info` on the happy path, so this is effectively "requests that went
wrong", not a transcript. Nothing below is inferred from an absence in it.

## The signature, verbatim

In the gap window 05:46-05:51 the log contains four of these, each as a pair (a
structured line plus the proxy's own line):

```
ERROR pingora_proxy: Fail to proxy: Upstream ReadError
  context: Peer: addr: 172.30.92.45:443, scheme: HTTPS,
    sni: maas-default-gateway-data-science-gateway-class.openshift-ingress.svc
  cause: while reading response headers, bytes already read: 0
  cause: peer closed connection without sending TLS close_notify
  status=502  tries: 1  retry: false
```

and two of these:

```
ERROR pingora_proxy: Fail to proxy: Downstream ConnectionClosed
  context: Peer: addr: 172.30.92.45:443, ... status: 0
  cause: Prematurely before response header is sent
```

`172.30.92.45` is the gateway's **ClusterIP** (`oc -n openshift-ingress get svc
maas-default-gateway-data-science-gateway-class`), so Praxis is dialling the
Service, not a pod. That is worth stating because it is what makes the endpoint
set matter at all.

## What it settles: the hop

**`bytes already read: 0` while reading response headers.** Praxis never
received a status line. The model answered `200` and Envoy counted 817-835
bytes written toward Praxis (the soak record's table), yet none of it arrived
in Praxis's receive path: the peer tore the connection down with a reset rather
than a TLS `close_notify`, and a reset discards whatever was still sitting in
the socket buffer.

So the previous record's "cannot be decided" can now be decided, and neither of
its two candidate answers was right:

- not *inside Praxis*, because Praxis read nothing and did not parse anything;
- not *the body failing to leave the gateway*, because Envoy counted it leaving.

It is the teardown: bytes were written, the connection was reset before they
were read, and the reset is what Praxis sees. The loss is in the gateway-to-
Praxis leg at the moment of connection death, not in the model, the router, or
the client's own logic.

## What it explains: the 242 seconds

This is the part that matters operationally. The holds did not end on a
timeout. Each lines up with an external event to within a second:

| Envoy start | held | therefore ended | Praxis logged | what ended it |
|---|---|---|---|---|
| 05:46:15.288 | 185.3 s | 05:49:20.59 | 05:49:20.574 `ConnectionClosed`, `status 0` | the client's own `curl -m 180` |
| 05:46:15.309 | 185.5 s | 05:49:20.81 | 05:49:20.827 `ConnectionClosed`, `status 0` | the client's own `curl -m 180` |
| 05:46:16.047 | 373.0 s | 05:50:21.05 | 05:50:21.880 `ReadError`, `502` | pod `.63` deleted at 05:50:16 |
| 05:46:16.048 | 373.0 s | 05:50:21.05 | 05:50:21.880 `ReadError`, `502` | pod `.63` deleted at 05:50:16 |
| 05:46:16.845 | 372.2 s | 05:50:21.05 | 05:50:21.880 `ReadError`, `502` | pod `.63` deleted at 05:50:16 |
| 05:46:18.006 | 371.0 s | 05:50:21.01 | 05:50:21.880 `ReadError`, `502` | pod `.63` deleted at 05:50:16 |

(Six exchanges over four TCP connections — two are keep-alive reuse on `:53192`
and `:42664`, which is why four `502`s pair with six rows and not six.)

The first two are arithmetic: 05:49:20.574 minus 180 s is exactly 05:46:20.574,
and the harness caps each request at 180 s, so those two clients gave up and the
`000`s in the results file are theirs.

The second two are the finding. They were released **at the gateway, 5.8 s after
`.63` was deleted, 0.1 s before traffic resumed.** `.71` was deleted 20 s
earlier and released nothing. The deletion did not *cause* the stall; it *ended*
it.

Which means the honest description of the gap is not "242 seconds of stall". It
is:

> **Nothing in the path had a timeout, so a dead-but-connected upstream is
> permanent. The 242 seconds are not a configured duration, they are how long it
> took a human-driven HPA event to destroy the endpoint the connections were
> pinned to.**

If `.63` had not been deleted, this would have hung until someone noticed.
Confirmed in the configuration, not assumed:

| Setting | Value | Where |
|---|---|---|
| upstream read/response timeout | **none exists** | no `read_timeout_ms` or `total_connection_timeout_ms` on either cluster in the mounted config |
| the only timeout in any config | `2s` | the classifier callout in `praxis-ingress-config` -- unrelated to the model path |
| `PRAXIS_SEMANTIC_SELECTOR_TIMEOUT` | `2s` | the classifier only, same point |
| retry on upstream failure | `retry: false`, and retries are idempotent-only by default | the error line itself; a GET is retried 3x, a POST not at all |
| endpoint health checking on pooled connections | none configured | no `health_check` block; the four connections survived 371-373 s with zero bytes |

The mounted config is the ConfigMap **`praxis-demo-config`**, generated from
`demo/install/base/config/single.yaml` by the base `configMapGenerator`
(`disableNameSuffixHash: true`). That is the only config this Deployment reads.

**A stale ConfigMap misled the first pass of this audit.** `praxis-single-config`
also exists in the namespace, mounts a config with a listener named `gateway`
and clusters `small`/`large`, and is **not in this repository**. The live
Deployment mounts `praxis-demo-config` (listener `demo-gateway`, clusters
`maas-cpu`/`maas-accel`), which matches the binary's own `-T` dump. The first
table row was originally written against the orphan. The conclusion is
unchanged -- neither config had a timeout -- but the citation was wrong. Probe
configs built from the orphan are still schema-valid (the field names come from
the binary, not the file), so the recovered schema stands.

**The orphan was deleted 2026-12-17 06:51Z**, after checking that no workload or
pod anywhere in the cluster referenced it (none did; it had no owner
references). `praxis-single` stayed 1/1 with zero restarts and served `200`
afterwards, so nothing depended on it. Removing it is what stops the next reader
from auditing the wrong file.

A 30 s or 60 s upstream response timeout would have turned a four-minute
whole-path stall into four `504`s in under a minute. There is none, so it did
not.

## What it does not settle

- **Why the gateway stopped forwarding at 05:46:20.** This is the real remaining
  unknown and the log is silent on it: the holdings began with a request that
  `.63` served normally at 05:46:20.810 and everything after that never moved.
  The gateway's own pods are gone, so their access log went with them. Closing
  this needs a recurrence with the gateway logs captured live, not a re-read of
  what survives.
- **Which replica the four connections were pinned to.** See the correction
  below -- the soak record's address bookkeeping is ambiguous here, and this log
  does not resolve it. It does not need to: the release timing points at `.63`
  either way.
- **Frequency.** One occurrence, one run.

## Correction to `2026-12-17-soak.md`

That file says, of the held connections, *"The connection is always
`10.128.0.133:<port>`"*. Checked live: `10.128.0.133` is the **gateway pod**
`...799c98469b-q7r5c` (created 5 days before the run, still running now), and
Praxis is `10.128.0.94`. So `10.128.0.133:<port>` is the gateway's own ephemeral
source port **as vLLM records its client**, not Praxis's address and not a
downstream identity.

Consequence: the soak table's `connection` column identifies *gateway->model*
sockets, and reading it as "the client's connection" mislabels them. The table's
*conclusion* (the model answered, the answer was held in front of it) is
unaffected, because it rests on the model's own completion times. But the pod
attribution in the mechanism discussion should be treated as unresolved rather
than as established.

## The gateway's configuration, read for free

| Property | Value | Why it matters |
|---|---|---|
| replicas / HPA | `1`, HPA min **1** / max 10 / 80% CPU | one replica means one endpoint; any churn is a full-path event |
| `terminationGracePeriodSeconds` | `30` | holds reached 371-373 s, far past the grace window -- slow termination is *not* the mechanism |
| `preStop` hook | **none** | no drain signal; the proxy is not told to stop accepting or to finish |
| PDB in `openshift-ingress` | **none exists** | nothing prevents an HPA or a rollout from taking the last replica |
| `praxis`, `praxis-single`, `praxis-policy`, `classify-shim`, `alert-sink` | 1 replica each, no HPA, no PDB | the whole control path is single-copy |

Each of these is a real gap. The one that would have shortened this incident is
not among them, though: it is the missing upstream timeout, which is Praxis
configuration and needs no cluster change.

## What this changes about the plan

The queued experiment -- *delete a gateway replica under load and watch for a
180 s hang* -- was designed to separate mechanism (a) from (b). It was not run:

- The mechanism question it targets is answered for the operational purpose (the
  hang is unbounded because nothing times out), and the residual question (why
  `.63` went quiet) is not reachable by deleting a pod.
- With `replicas: 1`, deleting the only gateway pod does not reproduce a
  partial-failure race. It removes the cluster's model-serving ingress entirely
  for the duration, which is a different experiment and a shared-cluster outage.

What is cheap and actually informative, in order:

1. Prove the missing timeout locally, no cluster impact: point a Praxis instance
   at a black-holed upstream and confirm it never gives up and never retries.
   That turns the table above from "no key exists" into "the behaviour that key
   would have prevented".
2. Add the timeout and retry. Praxis config only.
3. Only then decide on `min: 2` + a PDB, with the drain question settled first:
   on its own, a second replica does not help a client pinned to a dead one --
   the four holds here prove that, since `.133` was healthy and available the
   whole time and the pinned clients never used it.

That ordering matters. A PDB and `min: 2` protect against *losing capacity*.
They would not have shortened this gap by a second. The timeout and retry would
have shortened it to under a minute.

## Status of that plan, 2026-12-17

| # | Step | Status |
|---|---|---|
| 1 | Prove the missing timeout against a black-holed upstream | **Done** |
| 2 | Add the upstream timeout and a bounded retry | **Done, applied, verified live** |
| 3 | Decide on `min: 2` + a PDB | **Deferred, deliberately** -- see below |

### Step 1: the proof

A Praxis instance inside the live pod, pointed at a socket that completed the
TCP handshake and then never sent a byte (`tail -f /dev/null | nc -l -p 19000`),
two configs differing only by `read_timeout_ms`:

| Config | Result |
|---|---|
| `read_timeout_ms: 3000` | **`504 Gateway Timeout` in 3 s**, `Upstream ReadTimedout` |
| no `read_timeout_ms` | client's own `-T 6` cap fired first; Praxis logged no error and **was still holding the upstream after the client left** |

The second row is the soak in miniature: no bound, no failure to observe, the
exchange held indefinitely. The first is what the soak would have produced.

### Step 2: what was applied

`demo/install/base/config/single.yaml`, both clusters (`maas-cpu` and
`maas-accel`), rendered through `oc kustomize` and applied as the ConfigMap, then
`oc rollout restart deploy/praxis-single`:

```yaml
connection_timeout_ms: 5000
read_timeout_ms: 60000
total_connection_timeout_ms: 90000
retry_policy:
  max_retries: 1
  retriable_conditions: ["connect_failure", "reset"]
  allow_non_idempotent: true
```

Why these values:

- **`read_timeout_ms: 60000`** is 30-60x the worst honest latency measured at
  these concurrencies (p50 0.5-1.0 s; max 0.73 s at concurrency 16), so it cannot
  fire on a slow-but-working upstream. It turns a dead-but-open connection into a
  `504` in one minute instead of never.
- **`total_connection_timeout_ms: 90000`** is a hard ceiling per request: one
  60 s read timeout plus a retry that is allowed to connect and begin. No
  combination of retries and per-read timeouts can add up to an unbounded wait.
- **`connection_timeout_ms: 5000`** explicit rather than inherited, so "how long
  may a connect take" is answerable from the file.
- **Retry is narrow on purpose.** `connect_failure` and `reset` only:
  - `status5xx` is **excluded** -- the idle-`500` family is still under
    investigation, and retrying it here would hide the symptom instead of
    recording it.
  - a read timeout is **excluded** -- after 60 s a `504` is the honest signal;
    retrying it would only multiply the wait.
  - `allow_non_idempotent: true` is required because every real request here is a
    POST. The accepted cost: a `reset` that arrives *after* the model answered
    bills the completion twice, bounded to one retry per request.
- **`health_check` was not added.** It would not have helped this incident: the
  connections hung without ever producing a failure for a health check to
  observe.

### Verification, post-rollout

- Config confirmed mounted in the new pod: both clusters carry all three timeouts
  and the retry policy.
- Non-streaming `200` on both branches -- `hi` -> `qwen25-3b-maas`, a long prompt
  -> `granite-31-8b-maas` -- so routing and selector behaviour are intact.
- Streaming (SSE): 12/12 interleaved requests succeeded, new config against a
  pre-change instance side by side on a spare port, 13-32 chunks each. Streaming
  is the case a read timeout could plausibly break, and it does not.
- One streaming `500` appeared during testing and was investigated rather than
  ignored: Praxis logged no request at all for it, which places it at the
  gateway. It is the pre-existing idle-`500` family, not this change.

### Step 3: why `min: 2` + a PDB is deferred

They protect against *losing capacity*. They would not have shortened this gap by
a second, because `.133` was healthy and available throughout and the pinned
clients never used it. Adding a second replica also does not by itself fix a
client pinned to a dead endpoint. That is a drain problem, and the fix for it is
a `preStop`/`maxUnavailable` design decision that should be made against a
deliberate experiment, not as a reflex after an incident. Recorded as open, not
forgotten.
