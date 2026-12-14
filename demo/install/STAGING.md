# Before staging: what is closed, what is open

This is the honest scoreboard for moving the demo from "runs on one lab node" to
"someone else can use it repeatedly". Production is out of scope, and so are the
items marked deferred.

Status was last checked against the live cluster on 2026-12-11, after cluster
access was lost and recovered (see "Verification" at the end). The session token
expired on 2026-12-13, so anything dated after that is **rendered, not applied**
and is labelled as such.

## Closed

| Item | Evidence |
|---|---|
| The environment is installable from git | `oc apply -k demo/install/overlays/rhgaudi3s2`; `oc diff -k` returns empty |
| The tuned CPU config is version-controlled | `qwen-bind.yaml` + `qwen-limit.yaml`, not just `cpu-tune.sh` |
| The full serving path is verified after a rebuild | `verify-e2e.sh` 5/5, model id read from the response |
| The gateway shim image is digest-pinned | `:spike` → `sha256:3ae82cfd…`, rolled and verified |
| Model pods never receive traffic while loading | readiness + startup probes on `/health`, 60 × 10 s |
| The gateway is probed over HTTP, not TCP | `/ready` on `admin.metrics_address` (`0.0.0.0:9902`); `/healthy` for liveness; admin API stays on loopback |
| The gateway exposes metrics at all | `/metrics` on 9902 — selector decisions + latency, the only internal signal the demo has |
| "Is it routing correctly" answers itself | `cronjob-verify-e2e.yaml`: `ASSERT=1`, every 30 min, fails the Job on a misroute. Negatively tested (wrong model id → `FAILED: 1 of 5`) |
| `/metrics` has a consumer | `monitoring/podmonitor-praxis.yaml` — scrapes the `metrics` container port; separate kustomization, so a cluster without the Prometheus operator still installs the demo |
| A failed run, and a *silent* run, both have an alert | `monitoring/prometheusrule-praxis.yaml` — `PraxisRoutingCheckFailed` and `PraxisRoutingCheckStale` (90 min without a success) |
| Failure modes are documented, with numbers | `../SCALE-TESTS.md` — including the ones that are unexplained |

Two of those are **written and rendered, not applied**: `monitoring/` was added on
2026-12-13 when cluster access had already expired. `oc kustomize` accepts it;
nothing has fired. Claiming otherwise would be the exact thing this file exists
to prevent.

## Open, in the order they will hurt

1. **The access path is a personal 24-hour token.** `~/.kube/config-rhgaudi3s2`
   authenticates as `kube:admin` with a `sha256~…` token, and those expire in 24
   hours. It has already expired once mid-session (2026-12-13), which is why the
   monitoring objects above are unapplied. `ACCESS.md` and `access/` are the
   replacement — ServiceAccount per operator, `edit` in `agma-spike` only, no
   `pods/exec` anywhere — but they are written, not run. Until they are, every
   session still starts with someone pasting a token.
2. **The idle-500 is unfixed.** Bare 500s on the first burst after ~80 s idle;
   root cause inferred from logs, not reproduced. The e2e script warms up for
   exactly this reason, so the scheduled check masks it rather than catching it:
   a real user's first request after a quiet period still fails. Staging traffic
   is bursty by nature, so this will be reported as "the model is broken".
3. **Monitoring is unapplied and its PromQL is untested.** The two alerts and the
   PodMonitor above are the right shape, but no series has ever been collected
   from this namespace, so the kube-state-metrics names they use
   (`kube_job_status_failed`, `kube_cronjob_status_last_successful_time`) are
   assumed. There is also no Alertmanager route to a human, so even a firing
   alert reaches a UI nobody has open. First firing is the test.
4. **Two public documents disagree on a fact.** `README.md` says this lab runs
   OpenShift **4.36.5**; the quickstart's verification record says the same
   cluster ran **5.0.0** on 2026-12-10. One is wrong. `oc get clusterversion`
   settles it, and that needs item 1.
5. **The gateway and shim images are cluster-local.** Built into
   `agma-spike`'s registry; there is no Dockerfile for the gateway in this
   repository. A staging cluster needs a build and push step, and its overlay
   needs new digests. (The CronJob's client image is a public RHOAI image, so it
   is the one piece that travels.)
6. **One replica of everything, no PDBs.** Every model-template change is a short
   outage — see the rollout policy below.
7. **The quota is shared by whoever holds the key.** Policy below.

`/ready` still cannot see a misroute. The Job plus the alerts close that in
practice — but until item 3 is exercised, the honest statement is that the
window is *covered on paper*.

## Rollout policy (no-surge)

A CPU model replica requests 8 cores and the node has ~1.85 free, so a new pod
cannot schedule until the old one terminates. Expected: **2–5 minutes of
downtime**, model reload. Therefore:

- Model-template changes happen in an announced window, never during a demo.
- `../load/cpu-tune.sh` encodes the dance (apply, watch for `Pending`, delete the
  old pod). A plain `apply` that changes the template will sit `Pending`
  indefinitely — that is the expected symptom, not a crash.
- Watch for it with `oc get pods -n ai-models -w`; a `Pending` pod and a running
  old pod together mean the rollout is waiting on you.
- Gateway and shim changes are cheap (sub-second restarts) and can be applied
  freely.

## Quota policy (staging testers)

`maas-unlimited` is **1M tokens/hour** ≈ `7,500` requests/hour ≈ **2.1 rps
sustained** at ~132 tokens/request. That is not a suggestion: at the accelerator's
measured peak (~50 rps) the hour's budget is gone in ~2.5 minutes.

- Load tests are announced, or run against a subscription created for them.
- One shared key means one tester's load test starves everyone else for the rest
  of the hour, and the symptom is 429s that look like a stack limit.
- `maas-metered` (120 tokens/minute) is for demonstrating the 429 beat. It is
  unusable for load.
- If staging gets several regular testers, that justifies per-consumer keys and
  subscriptions. It is a provisioning change, not an application change.

## Sizing, for whoever places it

| Component | Requests | Limits | Notes |
|---|---|---|---|
| `qwen25-3b-maas` (CPU) | 8 CPU, 24Gi | 48 CPU, 32Gi | The 8-core request is what blocks a second replica |
| `granite-31-8b-maas` | 4 CPU, 32Gi, 1 accelerator | 16 CPU, 64Gi, 1 accelerator | 8 cards allocatable on this node, 7 held |
| `praxis-single` | 100m, 128Mi | 2 CPU, 512Mi | Measured ~10 millicores at 128 concurrent |
| `classify-shim` | 50m, 128Mi | 500m, 256Mi | ~130–200 rps capacity, ~50× the CPU pool |

A node that cannot spare 8 CPU requests, or a second accelerator card, cannot
hold a second replica of the corresponding model. That is a placement fact, not
a tuning problem.

## Deferred until after staging

HA and PDBs, autoscaling (the HPAs visible in `ai-models` belong to leftover
predictor deployments and scale on CPU, which is not an inference signal),
per-tenant identity and cost attribution, streaming, `--max-num-seqs` tuning, and
anything above 128 concurrent.

## Verification

All of the following were run against the live cluster after the health-listener
change:

- `oc diff -k demo/install/overlays/rhgaudi3s2` → empty, exit 0.
- `verify-e2e.sh` → 5/5, `SIMPLE` 0.79 s on `qwen25-3b-maas`, the other four on
  `granite-31-8b-maas`.
- Pod IP:9902 → `/ready` 200 `{"status":"ok",...}`, `/healthy` 200
  `{"status":"ok"}`, `/api/kv` 404 (the admin API is not on this listener).
- `praxis-single` Ready, 0 restarts, readiness probe
  `httpGet /ready :metrics` — kubelet is exercising the HTTP path, not TCP.
- `/metrics` returns real series (`praxis_process_open_fds …`).
- `oc create job --from=cronjob/praxis-e2e` → `Succeeded`, exit 0, log ends
  `OK: 5 of 5 routed as configured`, ~15 s wall clock.
- Negative test, same Job with `CPU_MODEL=granite-31-8b-maas` → `Failed`, exit 1,
  log `FAIL SIMPLE model qwen25-3b-maas, wanted granite-31-8b-maas (label
  SIMPLE)` then `FAILED: 1 of 5 checks`. The assertion is proven able to fail.
- CronJob left live: `*/30 * * * *`, `suspend=false`. Both test Jobs deleted.

Everything above is from 2026-12-11/12, against the live cluster. Added
2026-12-13, with the access token expired — **checked by rendering only**:

- `oc kustomize demo/install/monitoring` → 3 objects (`Namespace`, `PodMonitor`,
  `PrometheusRule`), exit 0.
- `oc kustomize demo/install/overlays/rhgaudi3s2` → unchanged, and contains no
  `monitoring.coreos.com` object, so the installable bundle's `oc diff -k` gate
  is unaffected.
- Not run: `oc apply -k demo/install/monitoring`, `oc diff -k` for it, and any
  query proving the two alert expressions match real series.

Nothing here should be read as "verified" beyond those commands — in particular,
no load has been run since the probe change, `/ready` does not prove the
selector or the upstream, and the monitoring overlay has never touched the
cluster.
