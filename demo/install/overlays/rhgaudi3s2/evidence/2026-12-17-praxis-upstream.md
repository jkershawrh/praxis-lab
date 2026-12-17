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
  The gateway's own pods are gone, so their access log went with them. This is
  now *observable* rather than *unanswerable*: the access log is archived off the
  pod, so the next occurrence will have it (see "Retention" below). A re-read of
  what survives still cannot answer it.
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

The first four rows were the state **at capture time** and are the state the
incident ran against. Three of them have since changed -- replicas, PDB and
`preStop` -- see "Step 3" below for the values now in force and for how each was
verified.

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
| no `read_timeout_ms` | client's own `-T 6` cap fired first; the upstream socket was **still held open after the client left** (read from connection state -- Praxis emits no log line in either case, so a log cannot show this) |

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
  ignored. An earlier draft of this bullet argued it from "Praxis logged no
  request at all for it"; **that reasoning is retired** -- Praxis emits no log
  line for a successful request either, so absence proves nothing (measured:
  zero lines over 25 minutes while it answered `200`s). The `500` is still the
  pre-existing idle-`500` family rather than this change, but on different
  evidence, produced later that day with the logs archived:
  `2026-12-17-idle-500-trigger.md`.

### Step 3: `min: 2` + a PDB, closed 2026-12-17

Previously deferred as *"protects capacity, not a pinned client."* That was true
and remains true: it would not have shortened the 242 s gap. It is closed anyway
because it addresses the other failure in the same run -- the one that *did*
remove the ingress. At 05:50:16 the single replica was deleted and four requests
took a `502` within 1.3 ms. That is a capacity loss, and this is the fix for it.

Three settings, all delivered through the Gateway's `parametersRef` ConfigMap
rather than by patching the objects directly:

| Setting | Value | Effect |
|---|---|---|
| HPA `minReplicas` | `1` -> `2` | there is always a second endpoint to serve during churn |
| PDB | `maxUnavailable: 1` | no voluntary disruption can take the last serving pod |
| `preStop` | `sleep 10`, grace `30` -> `60` | a terminating proxy stops being routed to before it stops accepting |

`maxUnavailable: 1` rather than `minAvailable: 1` because they differ once the HPA
scales past two: `minAvailable: 1` would permit evicting everything but one,
`maxUnavailable: 1` permits one at a time at any scale.

**Why the ConfigMap and not `oc patch`.** The Deployment, the HPA and (as it turns
out) the PDB are all owned by Gateway `openshift-ingress/maas-default-gateway`.
A direct patch is reverted: `spec.minReplicas` was patched to `2` and read back
as `1` five seconds later. The supported path is
`spec.infrastructure.parametersRef` -> ConfigMap `maas-default-gateway-config`,
and `pilot-discovery` on this cluster (istiod v1.30) contains all four keys --
`service`, `deployment`, `horizontalPodAutoscaler`, `podDisruptionBudget` -- so
each is declarative and survives reconcile.

The merge was checked, not assumed. The `deployment` overlay is a strategic merge
on the generated pod template: after applying it the container name, image, args
(`proxy router --domain ...`), ports and all eight volumes were unchanged, and
only `lifecycle.preStop` and `terminationGracePeriodSeconds` moved. A replacement
semantics would have produced a container with no image, which is why the merge
was inspected before the rollout was allowed to finish.

**Verification.**

- Rollout: `1` -> `2` ready, then the `preStop` rollout, both clean.
- PDB status: `currentHealthy: 2`, `desiredHealthy: 1`, `disruptionsAllowed: 1`.
- The experiment that the earlier note declined to run, run properly: with two
  replicas, **60 seconds of continuous load while one replica was deleted** ->
  **60/60 `200`**. The surviving replica's access log shows 47 of those requests,
  all `200`, and no `UF`/`UC` flag anywhere in the window. This is the same action
  that produced 4 x `502` at 05:50:16; with two replicas it produces none.
- Corroboration from the archive: the deleted pod's log continues for ~12 s past
  its deletion timestamp, which is the `preStop` window doing its job.

**The limit, stated plainly.** `rhgaudi3s2` is a single node
(`control-plane,master,worker`). Both replicas run on it. So:

- A full node drain will evict one gateway pod, then **block** on the second,
  because the replacement cannot schedule onto a cordoned node. That is correct
  PDB behaviour -- it is the point at which a human has to accept that draining
  this node means an ingress outage -- but it does mean `oc adm drain` on this
  node now stalls unless `--disable-eviction` is passed on purpose.
- No PDB setting avoids this on a single node while still protecting the last
  pod. The choice is between a drain that stops and a drain that takes the
  ingress down silently, and this picks the first.
- What it protects against here is therefore voluntary *pod-level* disruption --
  evictions, rollouts, HPA churn -- not node loss. On a multi-node cluster the
  same three settings do both.

## Retention: making the next occurrence answerable

Two of the three open items are not decisions. They are questions that can only
be answered by *catching an occurrence*, and both of them were losing their own
evidence.

- The gateway's access log is written by Envoy to the `istio-proxy` container's
  **stdout**. Deleting the pod deletes the log. That is precisely why "why `.63`
  went quiet" is unanswerable: the replica that stopped forwarding is the replica
  whose log is gone.
- Praxis is **not** a log source here: it writes nothing for a successful request
  or for a failed one (measured: zero lines over 25 minutes of `200`s). The only
  record that any request existed is the gateway's access log line and
  Authorino's authorization log line for the same request id -- so for a `500`
  these two *are* the evidence, and they are the two being kept.

There is no log store on this cluster to fall back on: no OpenShift Logging
operator, no `ClusterLogForwarder`, no `LokiStack`, no `TempoStack`. Installing a
stack to answer two questions is heavier than the questions, so the fix is the
smallest thing that outlives a pod.

`podlog-archiver` (`../podlog-archiver.yaml`) is one Deployment in `agma-spike`
that polls the pod log API every 15 s and appends to a PVC. Design points that
matter:

| Choice | Why |
|---|---|
| poll `sinceTime`, not `follow` | a follow stream reconnects badly across pod restarts and cannot resume; the last line on disk is an exact resume point |
| one file per pod per container | so a deleted pod's history is still identifiable afterwards |
| state file on the PVC | survives archiver restarts; a restart resumes instead of re-reading |
| `Recreate`, never two writers | two processes appending to one file is worse than a gap |
| `Role` in two namespaces, not a `ClusterRole` | it reads logs in `openshift-ingress` and `kuadrant-system` and nowhere else |

It reads exactly the two sources the open questions need: pods labelled
`gateway.networking.k8s.io/gateway-name=maas-default-gateway` (container
`istio-proxy`) and `authorino-resource=authorino` (container `authorino`).

Verified, not assumed:

- First poll archived 530 lines into three files.
- **Deletion test:** a gateway replica was deleted. Its file still exists, is
  complete, and runs ~12 s past the deletion timestamp -- the `preStop` window --
  and the replacement's file appeared automatically, with no manifest change.
  That is the case this exists for, tested directly.
- Duplicate lines were checked rather than waved through: `sort | uniq -d` shows
  a handful of exact repeats, and each is a line the application really emits
  twice (`disabled: true` twice in a startup config dump, two `Starting
  Controller` lines). None are archiver artifacts.

Two provisioning facts worth keeping, because both cost time to find:

- `lvms-vg1` has **no spare capacity** on this node -- `Requested storage (10Gi)
  is greater than available capacity on any node` / `no available topology
  found`. The PVC is on `nfs-storage` (`Retain`).
- `agma-spike` enforces **restricted** PodSecurity *and* rejects a pinned
  `runAsUser`/`fsGroup` of `1001` (`must be in the ranges: [1001450000,
  1001459999]`). The pod runs `runAsNonRoot` with an OpenShift-assigned UID
  instead of a pinned one.

## Why the idle-`500` still has no metric

The goal was a counter that increments on the failing request, so that a `500`
could be *counted* instead of *hunted*. It is not available on this build, and
the reason is worth recording so nobody re-runs the experiment.

Authorino sits on every request and would be the natural place for it: its log
shows `incoming authorization request` and `outgoing authorization response` with
`authorized:true` for each model call, and it carries the same request id as the
gateway's `x-request-id`. The counter names exist in the binary
(`auth_server_response_status`, `auth_server_authconfig_total`,
`auth_server_evaluator_total`, `auth_server_evaluator_duration_seconds`).

They are not exported:

| Attempt | Result |
|---|---|
| `spec.metrics.deep: true` | applied; sets `--deep-metrics-enabled` on the Deployment and restarts the pod; `:8080/metrics` still exports only `controller_runtime_*`, `go_*`, `process_*` -- **zero** `auth_server_*` series, before and after driving a request through |
| `spec.metrics.port: 8089` | breaks the operator: `failed to update authorino-controller-metrics service, err: Service "authorino-controller-metrics" is invalid: spec.ports[1].name: Duplicate value: "http"`; CR goes `Ready=False` |
| Any `metrics` field on the `AuthConfig` | does not exist. `v1beta2` and `v1beta3` are `authentication, authorization, callbacks, hosts, metadata, patterns, response, when` |

The flag's own help text explains the gap: deep metrics are *"exported by the
metrics server ... when requested in the AuthConfig"*. There is no `metrics`
field on an AuthConfig on this build, so the request cannot be expressed and the
feature cannot be turned on from the CR.

`spec.metrics.port` had to be cleared with a JSON patch replacing the whole
object (`[{"op":"replace","path":"/spec/metrics","value":{}}]`); a merge patch of
`{}` leaves it in place and the CR stays `Ready=False`. Recorded because the
revert is not obvious from the error.

The substitute is the archived pair of logs. Together they answer the question
the counter was wanted for: the gateway line gives the status, the upstream flags
and the request id; the Authorino line gives the same request id with the
authorization outcome. Across a seven-hour archive the pair also yielded the rate
a counter would have measured -- 11 `authorized:false` events against 161 `OK`,
separated cleanly from the successes (192.8-208.2 ms versus a 192.1 ms maximum) --
and, with the shim's error arriving 3.7 ms earlier, showed that `code 14` is
Authorino recording a call abandoned at the 200 ms budget rather than an auth
service that was down. What it does not give is a series to alert on, which is the
one thing the counter was for. See `2026-12-17-idle-500-trigger.md`.
