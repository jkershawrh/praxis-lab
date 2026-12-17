# Evidence: what Praxis saw, and why the stall lasted 242 seconds

Follow-up to `2026-12-17-soak.md`, which left two things open: **the hop**
(which side of the gateway lost the response) and **the mechanism** (a held
replica versus endpoint removal). The soak record could not close either,
because Envoy alone cannot say what happened on the other side of its own
socket. Praxis is on the other side, and it logs.

This closes the hop. It does not close the mechanism, but it narrows it enough
to make the next experiment unnecessary and a different one obvious.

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
| upstream read/response timeout | **none exists** | no `timeout` key in `praxis-single-config`, `praxis-ingress-config`, `praxis-policy-config`, `praxis-demo-config` |
| the only timeout in any config | `2s` | the classifier callout in `praxis-ingress-config` -- unrelated to the model path |
| `PRAXIS_SEMANTIC_SELECTOR_TIMEOUT` | `2s` | the classifier only, same point |
| retry on upstream failure | `retry: false` | the error line itself |
| endpoint health checking on pooled connections | none observed | the four connections survived 371-373 s with zero bytes |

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
180 s hang* -- was designed to separate mechanism (a) from (b). It should not be
run as written:

- The mechanism question it targets is now answered for the operational purpose
  (the hang is unbounded because nothing times out), and the residual question
  (why `.63` went quiet) is not reachable by deleting a pod.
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
