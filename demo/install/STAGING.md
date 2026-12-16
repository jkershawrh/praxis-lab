# Before staging: what is closed, what is open

This is the honest scoreboard for moving the demo from "runs on one lab node" to
"someone else can use it repeatedly". Production is out of scope, and so are the
items marked deferred.

Status was last checked against the live cluster on **2026-12-16**, after access
was restored. The cluster is OpenShift **5.0.0** (channel `candidate-5.0`,
upgraded from 4.22.20 on 2026-11-04) with the Red Hat OpenShift AI operator at
**3.5.6**. Every row below marked live was run against it on 2026-12-11, 12, 13,
14 or 16; anything not run says so.

The documents under `migration/` and the lab material predate that upgrade and
record OCP 4.36.5 / RHOAI 3.5.5 because that is what was there when they were
written. They are dated records and are deliberately left as written; this file
and the root `README.md` are the ones kept current.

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
| "Is it routing correctly" answers itself | `cronjob-verify-e2e.yaml`: `ASSERT=1`, every 30 min, fails the Job on a misroute. Ran unattended for an hour with three consecutive `Complete` Jobs, zero failures |
| `/metrics` has a consumer | `monitoring/podmonitor-praxis.yaml` applied; `up{namespace="agma-spike"}` = 1 on `10.128.0.94:9902`, with real `praxis_*` series behind it |
| A failed run, and a *silent* run, both have an alert | `PraxisRoutingCheckFailed` went `inactive → pending → firing` on a deliberately failed Job and cleared when it was deleted; `PraxisRoutingCheckStale` stayed `inactive` (runs were succeeding) |
| The stale rule's guard does not page a deliberate suspend | CronJob suspended for ~2 min: the series appeared, then the `unless` clause dropped it, and it returned on revert |
| There is a non-admin way to run the demo, and it works | `access/make-kubeconfig.sh` minted a `demo-operator-jkershaw` token (2 h, JWT expiry decoded), and `oc create job --from=cronjob/praxis-e2e` under it returned `OK: 5 of 5 routed as configured` in 10 s |
| That identity is narrower than `kube:admin` | `can-i` under the real token: create jobs in `agma-spike` **yes**; create projects **no**; patch namespaces **no**; `pods/exec` in `redhat-ai-gateway-infra` **no**; read `LLMInferenceService` in `ai-models` **yes** |
| A person can log in without `kube:admin` | `HTPasswd` provider added 2026-12-16 alongside `kubeadmin`; `oc login -u jkershaw` → `jkershaw`, then under that identity `make-kubeconfig.sh` minted a new SA token and `oc create job --from=cronjob/praxis-e2e` returned `OK: 5 of 5`. 38 s authentication-operator blip, no pod restarts. See `ACCESS.md` "Stage 1" |
| The OpenShift version claim is settled | `oc get clusterversion` → `5.0.0`. The old `README.md` line said 4.36.5, which was never a version of this cluster; corrected, with the AI operator now pinned to what `oc get csv` reports |
| Track 1 runs on this cluster, not just on Oberon | `docs/verification/track1.md`: `red` before, `solve.sh`, `green` 7/7, on 2026-12-14 with the pinned v0.3.0 digest; a caller-supplied auth header returned the mock response through the edge Route, and the gateway key is absent from the logs |
| Failure modes are documented, with numbers | `../SCALE-TESTS.md` — including the ones that are unexplained |

## Open, in the order they will hurt

1. **The idle-500 is unfixed.** Bare 500s on the first request after a quiet
   period; the e2e script warms up for exactly this reason, so the scheduled
   check masks it rather than catching it: a real user's first request after a
   quiet period can still fail. Staging traffic is bursty by nature, so this
   will be reported as "the model is broken".
   Re-measured 2026-12-14 from a fresh client pod, single requests: **1 failure
   in 13** at ~100–110 s gaps, **0 in 14** at 20 s gaps, `http=500` with body
   `Internal Server Error.` in 0.53 s. So it is real, it is intermittent, and it
   needs roughly 80 s or more of quiet to appear. The root cause is **not**
   identified: `praxis-single` logged 0 lines across a 10-minute window covering
   a 500, so the earlier "stale gRPC to `payload-pre-processing`" explanation
   cannot be supported by log evidence and is now recorded as an inference only.
2. **A firing alert reaches nobody.** The rules evaluate against real series and
   were seen firing, but there is no Alertmanager receiver, so the destination is
   the console's alert list. That is a monitoring-stack change, and it is the
   difference between "we would know" and "we would notice".
3. **Access no longer goes through `kube:admin`, but the token still dies at 24 h.**
   An additive `HTPasswd` provider now exists (`ACCESS.md`, "Stage 1"), so a
   session is `oc login -u jkershaw` against a password that does not expire:
   no console, no `kube:admin`, nothing passed hand to hand. What did **not**
   change is the 24-hour token — OpenShift issues those with no refresh token, so
   nothing stays logged in overnight and nothing rotates itself. `kube:admin`
   also remains the only identity that can patch the Namespace. Separately, `edit`
   grants `pods/exec` **inside `agma-spike`** — confined to the demo's own pods,
   so it is acceptable, but the earlier claim of "no `pods/exec` anywhere" was
   wrong and is now stated precisely.
4. **The alerts depend on the platform querier.** OpenShift's user-workload
   Prometheus does not scrape kube-state-metrics: 176 series in `agma-spike`,
   zero `kube_*`. The rules only see `kube_job_status_failed` and
   `kube_cronjob_*` because `thanos-ruler-user-workload` evaluates them against
   `thanos-querier.openshift-monitoring.svc:9091`. Porting this to a plain
   Prometheus means giving that Prometheus kube-state-metrics, or the alerts
   silently never fire.
5. **The gateway and shim images are cluster-local.** Built into
   `agma-spike`'s registry; there is no Dockerfile for the gateway in this
   repository. A staging cluster needs a build and push step, and its overlay
   needs new digests. (The CronJob's client image is a public RHOAI image, so it
   is the one piece that travels.)
6. **One replica of everything, no PDBs.** Every model-template change is a short
   outage — see the rollout policy below.
7. **The quota is shared by whoever holds the key.** Policy below.

`/ready` still cannot see a misroute, and never will: it reports process and
config health, not routing. The Job plus the alert close that window, and both
are now live. The remaining exposure is item 2 — the alert exists but does not
reach a person.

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

### 2026-12-13, with access restored (live)

- `oc get clusterversion` → `5.0.0`, channel `candidate-5.0`; history shows
  4.22.20 completed 2026-11-03 and 5.0.0 completed 2026-11-04.
  `oc get csv` → `rhods-operator.3.5.6`, created 2026-12-12.
- `oc diff -k demo/install/overlays/rhgaudi3s2` → empty, before and after
  applying the monitoring overlay.
- `oc apply -k demo/install/monitoring` → `Namespace` configured, `PodMonitor`
  and `PrometheusRule` created; `oc diff -k demo/install/monitoring` → empty.
- Target health: `up{namespace="agma-spike"}` = 1, `instance=10.128.0.94:9902`,
  `endpoint=metrics`, and 176 series in the namespace include `praxis_*`.
- Ruler state from `thanos-ruler-user-workload` `/api/v1/rules`:
  `PraxisRoutingCheckFailed` `pending` at `activeAt=02:07:40Z` with one alert,
  then `firing` after the 5-minute `for:`; `PraxisRoutingCheckStale` `inactive`.
- Positive test: `praxis-e2e-verifyfail`, a Job created from the CronJob with
  `CPU_MODEL=granite-31-8b-maas` (wrong on purpose) → `Failed`, log
  `FAILED: 1 of 5 checks`. That drove the alert; deleting the Job and waiting
  one scrape returned both rules to `inactive`.
- Stale rule, by substitution and by guard: `time() - last_success > 60` returned
  `129.7` (true); with the CronJob suspended, the `unless` clause dropped the
  series; on revert (`suspend=false`) it returned. Note the guard lags a suspend
  by one kube-state-metrics scrape (~30–60 s), which `for: 10m` absorbs.
- Access: `demo/install/access/rbac.yaml` applied; `demo-operator-jkershaw`
  ServiceAccount created and bound; `make-kubeconfig.sh … --by-ip` wrote a 0600
  kubeconfig with `tls-server-name` (no `insecure-skip-tls-verify`) and reported
  `expires: 2026-12-14 04:11 UTC`.
- `oc create job --from=cronjob/praxis-e2e praxis-e2e-sa-run` under that
  ServiceAccount token → `Complete`, `OK: 5 of 5 routed as configured`, 10 s.
  Test Job deleted afterwards.
- CronJob left live: `*/30 * * * *`, `suspend=false`.

### 2026-12-14, control load run (live)

- `probe.sh praxis 16 16 32` from a fresh `ubi-minimal` pod in `agma-spike`, once
  with `PROMPT=cpu` and once with `PROMPT=accel`: 16/16 HTTP 200 on each branch,
  `qwen25-3b-maas` / `granite-31-8b-maas` in every response, `attempts=1`
  throughout (no 500, no retry).
- CPU mean 3.91 s but bimodal (4 × ~1.65 s, 12 × ~4.67 s); accelerator mean
  0.98 s, p95 1.46 s. Numbers and caveats in `../SCALE-TESTS.md`.

### 2026-12-14, Track 1 on this cluster (live)

Full record in `../../docs/verification/track1.md`. Brief:

- `validate.py` before → `"state": "red"` (7/7 checks failing on a missing
  namespace); `solve.sh` → all three rollouts complete; `validate.py` after →
  `"state": "green"`, 7/7.
- Pinned Praxis `v0.3.0` (`sha256:ef1f8e21…`), node `amd64`, pods under
  `restricted` pod security with `RuntimeDefault` seccomp.
- Edge Route, caller-supplied `Authorization: Bearer` → HTTP 200 in 0.51 s,
  `model: lab-model`, mock assistant message; gateway-owned key and the caller's
  header both absent from the Praxis log.
- `/healthy` answers on the admin listener `127.0.0.1:9901`, and is 404 on the
  public `:8080` listener in this version.
- The project is **still running** on this cluster as standing evidence (three
  Ready pods). It is not part of the demo bundle and not in either `oc diff -k`
  gate; remove it with `oc delete project praxis-ai-gateway` when it is no
  longer wanted, and `solve.sh` recreates it.

### 2026-12-11/12 (live, unchanged)

- `verify-e2e.sh` → 5/5, `SIMPLE` 0.79 s on `qwen25-3b-maas`, the other four on
  `granite-31-8b-maas`.
- Pod IP:9902 → `/ready` 200 `{"status":"ok",...}`, `/healthy` 200
  `{"status":"ok"}`, `/api/kv` 404 (the admin API is not on this listener).
- `praxis-single` Ready, 0 restarts, readiness probe
  `httpGet /ready :metrics` — kubelet is exercising the HTTP path, not TCP.
- `/metrics` returns real series (`praxis_process_open_fds …`).
- Negative test, same Job with `CPU_MODEL=granite-31-8b-maas` → `Failed`, exit 1,
  log `FAIL SIMPLE model qwen25-3b-maas, wanted granite-31-8b-maas (label
  SIMPLE)` then `FAILED: 1 of 5 checks`.

### What is still not verified

- A 16-wide control burst per branch was re-run on 2026-12-14, after the health
  listener and monitoring changes: 16/16 HTTP 200 on each branch, the expected
  model in every response, no retries. Concurrency 32 and above, and every peak
  figure, still predate those changes; see `../SCALE-TESTS.md`.
- `/ready` does not prove the selector map or the upstream — by design.
- The alert's *delivery* is untested because there is no receiver; "firing in the
  ruler" is as far as this goes.
