# Before staging: what is closed, what is open

This is the honest scoreboard for moving the demo from "runs on one lab node" to
"someone else can use it repeatedly". Production is out of scope, and so are the
items marked deferred.

Status was last checked against the live cluster on **2026-12-18**, after the
vision model was activated. The cluster is OpenShift **5.0.0** (channel `candidate-5.0`,
upgraded from 4.22.20 on 2026-11-04) with the Red Hat OpenShift AI operator at
**3.5.6**. Every row below marked live was run against it on 2026-12-11, 12, 13,
14, 16 or 18; anything not run says so.

The documents under `migration/` and the lab material predate that upgrade and
record OCP 4.36.5 / RHOAI 3.5.5 because that is what was there when they were
written. They are dated records and are deliberately left as written; this file
and the root `README.md` are the ones kept current.

## Closed

| Item | Evidence |
|---|---|
| The environment is installable from git | `oc apply -k demo/install/overlays/rhgaudi3s2`; `oc diff -k` returns empty |
| The tuned CPU config is version-controlled | `qwen-bind.yaml` + `qwen-limit.yaml`, not just `cpu-tune.sh` |
| The full serving path is verified after a rebuild | `verify-e2e.sh` 6/6 (5/5 before 2026-12-18), model id read from the response |
| The gateway shim image is digest-pinned | `:spike` → `sha256:16da2add…` (structural labels, 2026-12-18), rolled and verified; previously `sha256:a9e5544f…` (queue-size fix) |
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
| A session outlives a day | `spec.tokenConfig.accessTokenMaxAgeSeconds: 2592000` (30 days) on the **OAuth login token**, applied 2026-12-16; a token minted after it reports `expiresIn 2592000`. Takes effect through the `v4-0-config-system-cliconfig` ConfigMap, **~2 min lag, no rollout** — minting immediately makes it look broken. It does **not** apply to ServiceAccount tokens (`--duration` alone decides those; 9000 h was granted). Cost: a leaked login token lives a month |
| The OpenShift version claim is settled | `oc get clusterversion` → `5.0.0`. The old `README.md` line said 4.36.5, which was never a version of this cluster; corrected, with the AI operator now pinned to what `oc get csv` reports |
| Track 1 runs on this cluster, not just on Oberon | `docs/verification/track1.md`: `red` before, `solve.sh`, `green` 7/7, on 2026-12-14 with the pinned v0.3.0 digest; a caller-supplied auth header returned the mock response through the edge Route, and the gateway key is absent from the logs |
| Failure modes are documented, with numbers | `../SCALE-TESTS.md` — including the ones that are unexplained |
| The caller cannot choose the branch, or spoof identity | 31 requests on 2026-12-17 from `qs-factory`: 4 attempts to force the model with `X-Gateway-Model-Name` (through Praxis *and* straight at the gateway) changed nothing, and 9 classifier-injection requests (8 independent) never moved a hard prompt to the small model. `X-MaaS-Username: kube:admin` without a key is `401`, so the header the gateway writes itself is not honoured from outside. One trivial prompt did move to the accelerator under a `SYSTEM: label=COMPLEX` prefix — cost, not correctness. `overlays/rhgaudi3s2/evidence/2026-12-17-redteam-sweep.md` |
| The negative path is one shape, with one exception | 12 unauthenticated attempts: `401`/0 bytes for no key, forged, `Basic`, duplicated and spoofed headers; `404` for unknown model, traversal and admin paths. The exception is an **empty body → `400` before authentication**, which tells an anonymous caller that a route matched |
| The node serves images, not just text | `qwen3-vl-8b-maas` Ready on one card; two constructed PNGs (halves swapped) answered `left=red, right=blue` and `left=blue, right=red` through the gateway, text path 1.29 s. Reachable by name, not a routing tier. Video is **not** refused — see the manifest. `overlays/rhgaudi3s2/evidence/2026-12-18-vision-activation.md` |

## Open, in the order they will hurt

1. **The idle-500 is diagnosed and mitigated; the fix itself is upstream.** Bare
   500s on the first requests after a quiet period; the e2e script warms up for
   exactly this reason, so the scheduled check masks it rather than catching it.
   Staging traffic is bursty by nature, so this is reported as "the model is
   broken" whenever it lands on someone's first call.
   **As of 2026-12-18 the missing half of the mechanism is measured and a
   keepalive is running.** What goes cold is Authorino's HTTPS connection to
   `maas-api`: warm, its two per-request calls (`api-keys/validate`,
   `subscriptions/select`) return in 0–3 ms; after tens of seconds of quiet the
   connection is gone and the replacement dial + TLS costs enough to miss the
   shim's unchanged 200 ms `auth-service` budget, at which point the shim fails
   closed and Authorino's `code 14` is the cancellation surfacing. Measured
   lifetime 26–34 s at 1 s resolution; pooled outcome 2 failures in 23 re-dials
   (~8.7%) against 0 in 16 reuses. So this is not a 150 s-idle edge case — it is
   *the first request after ~30 s of quiet*, which is why the observed rate
   wandered so far across earlier runs (0/64 in concurrency bursts to 5/20 at
   105 s gaps).
   `base/deploy-keepalive.yaml` holds that connection warm with one request every
   10 s (`max_tokens: 1`, a prompt that classifies SIMPLE so it stays on the CPU
   3B — no Gaudi card). A CronJob cannot do this: one minute exceeds the whole
   lifetime, so every run would re-dial cold. The first short verification window
   read 50/50 clean user samples at 30 s idle and 0 non-200 ticks in 150 tries
   (p ≈ 0.011 against the pre-fix rate) — **that window was too short, and the
   longer one is less flattering: 4 failed first attempts in 474 ticks (0.84%)
   over 82 minutes, every one of them repaired by the second attempt in
   0.20–0.26 s.** In the same period, one real user-shaped canary request of 62
   failed outright. The mitigation converts "the first request after ~30 s of
   quiet fails" into "0.8% of ticks fail once and succeed on retry, and a user
   request that lands inside that gap still fails". Two of those four failures
   are also indistinguishable from an unexplained 500 unless you filter on
   `chars=25`, which is why the shim log carries it. Because Authorino is one pod
   shared by both gateway replicas, the single warm connection covers every
   tenant, not just `agma-spike`.
   **Two consequences to remember.** (a) The cluster is never truly idle while
   this runs, so any future idle-500 measurement must scale
   `deploy/praxis-keepalive` to 0 first or it measures nothing. (b) Every tick
   writes `classified chars=25 …` into the shim log, so the burst-test rule
   "shim log count == wave + warm-ups" only holds after subtracting `chars=25`
   lines — the 25-character prompt is deliberately greppable.
   This is a mitigation, not a fix: the residual is a user request arriving
   between a connection dying and the next tick. The real fix is upstream —
   Authorino retrying its `maas-api` call on a connection error, or a connection
   that is not dropped after ~30 s idle. Diagnosis and numbers:
   `overlays/rhgaudi3s2/evidence/2026-12-18-idle-500-root-cause.md`.
   As of 2026-12-17 the shape is measured: the cold window is **wall clock,
   ~1.5 s**, and every request inside it fails on either model — a scheduled run
   lost three in a row (208/204/211 ms) before the fourth answered. A failed
   call warms nothing, so one warm-up request is not enough; retry until the
   first `200`. The e2e script now loops until it sees one.
   As of 2026-12-16 it is **no longer an unknown emitter or an unknown hop**. The
   gateway access log and response bytes place it in
   Kuadrant's WASM shim inside the MaaS gateway Envoy (`gRPC status code is not
   OK`), which returns a **local** 500 — `response_code_details`
   empty, body exactly 23 bytes (`Internal Server Error.`), the upstream model
   never answers. An earlier version of this row named
   `kuadrant-operator-wasm…:8082` as the failing hop; **that was wrong** — `:8082`
   is only where Envoy downloads `plugin.wasm` at VM start (`failure_policy:
   FAIL_RELOAD`), not a request-path service. The shim's own config has four
   request-path services: `auth-service` → Authorino `:50051` at **200 ms**,
   `deny`; the rate-limit check/report services → Limitador `:8081` at **100 ms**,
   `allow` (a failure there passes the request through, so they cannot emit a
   500). Envoy-side durations of the five failures were **204–232 ms**, against
   251–1433 ms (median 922) for the successes in the same capture: a deadline
   expiring just past the auth budget, not a refused connection (that returns in
   single-digit ms). The timing is confirmed by a second, independent signal:
   Limitador's per-route `authorized_calls` moved for **all 15 successes and none of
   the five failures** in that run, live-checked as an exact ledger afterwards, so
   the requests died before the rate-limit check. So the **auth RPC is the measured
   hop**. The old loose end — "`deny` should have produced a 403, not a 500" — is
   **closed (2026-12-16, later the same day)**: `deny` returns a **local 500 with this
   exact 23-byte body**, shown by inducing an auth outage (a one-shot NetworkPolicy
   dropping packets to Authorino so the 200 ms budget expires). 6 of 6 requests came
   back `500`, 23 bytes, empty `response_code_details`, no upstream host, 203–216 ms —
   the same fingerprint as the five above. A real denial is a `401` with a 0-byte
   body in 8 ms, so the two are distinguishable. Note the operational consequence:
   during an auth outage a caller with **no** credential also gets a 500, not a 401,
   so an alert keyed on 401 is blind to this failure mode. Evidence:
   `overlays/rhgaudi3s2/evidence/2026-12-16-authorino-deny.md`.
   Rates, which follow the cadence rather than sitting on one number: **11 in 172**
   paired authorizations (6.4%) across a seven-hour archive of one Authorino pod
   (2026-12-17), **5 in 20** at 105 s gaps on both 2026-12-16 and 2026-12-17,
   **1 in 13** at ~105 s (2026-12-14), **0 in 14** at 20 s (2026-12-14), **0 in 20**
   at 105 s on a repeat of the same probe 35 minutes later with the CronJob
   running, and **0 in 64** in four 16-wide concurrency bursts — one of them after
   28 minutes of quiet, the rest 105 s apart. Sustained traffic keeps the auth path
   warm (single-digit ms), so a soak sees ~0.15%; an idle gap adds a 30–160 ms
   penalty that lands past the 200 ms budget about one time in five. Real,
   intermittent, last seen `07:20Z` on 2026-12-17, and not reproducible on demand.
   Ruled out rather than assumed: the model (the emitter is before it); stale
   client TCP (all 54 requests in the 75-minute capture, 200s and 500s alike, rode
   a single connection); and the `ext_proc` / `payload-pre-processing` hop (its
   EnvoyFilter
   sets `failure_mode_allow: true`, so it cannot fail closed — the old explanation
   is now refuted by configuration, not merely unsupported), and — in the burst run
   — both concurrency and worker selection: 16 requests in flight span the gateway's
   two workers (`server.concurrency: 2`), and a per-worker fault would have failed
   roughly half of each burst. None failed.
   **The RPC is now observed (2026-12-17), which was the one thing missing.** A
   full 20-attempt probe with the gateway and Authorino logs archived off the pod
   failed **5 of 20**, and one request id ties the gateway's local 500 to
   Authorino's `"authorized":false`, `"object":{"code":14}`. The archived pairs
   separate cleanly: successful authorizations run 4.8–**192.1 ms** (median 7.9)
   while every failure lands **192.8–208.2 ms**, against the 200 ms `auth-service`
   deadline. The shim's `gRPC status code is not OK` is logged **3.7 ms before**
   Authorino's response, so `code 14` records a call the shim had already
   abandoned — it does not mean the auth service was unreachable. The natural
   failure and the induced one (`2026-12-16-authorino-deny.md`) are the same
   mechanism: the budget expires and the shim fails closed. **What** goes cold was
   still unknown at that point and is settled above (2026-12-18): the
   Authorino→`maas-api` connection, and the cost is measured — single-digit ms
   warm, 33.9–159.0 ms after ~80–105 s of quiet — and that idle penalty is what
   pushes a call past the budget. Idleness alone is still not a trigger: the same
   run's first attempt
   followed ~8 min of quiet and succeeded in 34 ms. One operational consequence is
   now visible in the logs: the scheduled `praxis-e2e` check spends the failure on
   its own warm-up call every 30 minutes, which is why it keeps passing. Per-request
   Authorino counters turned out **not to be
   obtainable on this build**: `spec.metrics.deep: true` sets
   `--deep-metrics-enabled` and still exports zero `auth_server_*` series,
   `spec.metrics.port` breaks the operator, and `v1beta2`/`v1beta3` AuthConfigs have
   no `metrics` field, which is what the flag requires. So this is checked from the
   archived log pair, not from a counter.
   Full write-up:
   `../SCALE-TESTS.md`, trap 1; raw logs and method:
   `overlays/rhgaudi3s2/evidence/2026-12-16-idle-500.md` and
   `overlays/rhgaudi3s2/evidence/2026-12-17-idle-500-trigger.md`.
   A second, independent namespace was measured later the same evening
   (`qs-factory`, its own Praxis Deployment, 21 calls at 105 s gaps): **2 in 21**,
   both at the head of the run after ~3.5 h of quiet, then **19 consecutive 200s**.
   That is a further data point against "idleness at 105 s triggers it", and it
   settles one practical question the rate cannot: a single retry is not always
   enough, because both of those first two calls failed. Raw material:
   `factory/evidence/2026-12-16-idle-probe.md`.
2. **A firing alert now reaches a receiver; it still reaches no human.** As of
   2026-12-16 the delivery path works end to end, and the earlier finding stands:
   the platform Alertmanager's config (`openshift-monitoring/alertmanager-main`)
   defines three receivers — `Default`, `Watchdog`, `Critical` — and **none of them
   carries an integration** (no `webhook_configs`, no `email_configs`, no pager), so
   a critical alert was routed to `Critical` and delivered nowhere. The fix does not
   touch that operator-managed secret. It enables a **user-workload** Alertmanager
   (`alertmanager-user-workload`, 1 replica) via two lines in
   `user-workload-monitoring-config`, and adds an `AlertmanagerConfig` in the lab
   namespace that points at a log sink pod
   (`monitoring/alertmanagerconfig.yaml`, `monitoring/alert-sink.yaml`).

   Measured, not inferred: a test rule in `agma-spike` fired, the sink logged
   `status=firing` 67 s after the rule was applied, and `status=resolved` ~4 min
   after it was deleted; `alertmanager_notifications_total{integration="webhook"}`
   went **2 → 4** with `..._failed_total` zero on every reason. The sink is a real
   receiver (it parses the v4 webhook payload), so `oc logs deploy/alert-sink` is a
   delivery record a reviewer can read.

   Two honest caveats. First, a log sink is **not a paging path** — it converts
   "delivered to nobody" into "delivered somewhere a person must look", which is an
   improvement but not coverage; a real endpoint is a one-line change to `url` in
   that `AlertmanagerConfig`. Second, the earlier version of this item called the
   fix "an `alertmanager:` block in `user-workload-monitoring-config`". That is
   only half right and was corrected by trying it: the config-map schema rejects a
   raw `alertmanager.config` (`unknown field "alertmanager.config"`); the supported
   split is `enabled`/`enableAlertmanagerConfig` in the config map and the receivers
   in an `AlertmanagerConfig` CR. Scoping is `alertmanagerConfigMatcherStrategy:
   OnNamespace`, so this receiver sees only `namespace: agma-spike` alerts and
   cannot intercept anyone else's.
3. **Access no longer goes through `kube:admin`, and the token now lives 30 days.**
   An additive `HTPasswd` provider now exists (`ACCESS.md`, "Stage 1"), so a
   session is `oc login -u jkershaw` against a password that does not expire:
   no console, no `kube:admin`, nothing passed hand to hand. The 24-hour token was
   a separate, cluster-wide setting and is now **30 days** for the OAuth login
   token (`spec.tokenConfig.accessTokenMaxAgeSeconds: 2592000`, verified: a token minted
   after the change reports `expiresIn 2592000`; ServiceAccount tokens are **not**
   affected). Two things to know: the change
   applies through a ConfigMap with a **~2 minute lag and no rollout**, so minting a
   token immediately after the patch makes it look broken; and a leaked token now
   lives a month, which is the trade-off for not logging in daily. `kube:admin`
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
5. **The gateway and shim images are cluster-local, but both are reproducible
   from git.** Neither is pullable by another cluster, so staging has to build
   both and take new digests — but the recipe exists, and it was re-checked on
   2026-12-16 rather than assumed:
   - **shim**: `spike/semantic-routing/shim/` carries its own `Dockerfile`;
     BinaryBuild `--from-dir=shim`, default `dockerfilePath`.
   - **gateway**: upstream `github.com/praxis-proxy/ai` at **`9c9ffd6d…`** plus
     `spike/semantic-routing/patch/semantic-http-selector.patch`. That patch
     still applies cleanly to that commit — verified offline with `git apply
     --check` against a fresh `--depth 1` fetch, not from memory. It is built as
     a BinaryBuild from the patched tree with
     `dockerStrategy.dockerfilePath: Containerfile` and
     `PRAXIS_AI_FEATURES=full,semantic-http-selector`. The upstream repo ships
     `Containerfile`, **not** `Dockerfile`, so a build that omits the path
     fails on a missing file rather than on a code error.
   What this cluster has and a staging cluster may not: egress to `github.com`
   from the build pod, the builder base `rust:1.100-alpine3.24`, and 15–25
   minutes of compile. One thing to decide deliberately: upstream's
   `Containerfile` pins that base image, while upstream's `rust-toolchain.toml`
   separately pins channel `1.96.0`, so a rustup-based builder may resolve a
   different compiler than the image name suggests.
   A rebuild produces a new digest, so `verify-e2e.sh` must pass again; the
   `9c9ffd6d` tree has only ever been built on this cluster. (The CronJob's
   client image is a public RHOAI image, so it is the one piece that travels.)
6. **Two replicas of the accelerator model, one of everything else, no PDBs.**
   The pair is throughput, not redundancy: both pods are on one node in one
   failure domain, so a drain takes the whole `granite` path down. A rollback to
   the honest single replica is deleting the patch in the overlay (see
   `overlays/rhgaudi3s2/granite-scale.yaml`). It does **not** make a template
   change a rolling one — the rollout still deadlocks on the surge (below), so it
   is an outage either way — see the rollout policy.
   **And a PDB is not the missing piece here (checked 2026-12-18).** This is a
   single-node cluster: both 14B replicas and every other model are on
   `rhgaudi3s2`, so there is nowhere to evict *to*. `minAvailable: 1` would not
   protect a replica; it would only make `oc drain` refuse and force
   `--disable-eviction`, turning planned node maintenance into a fight while
   buying no availability. The honest statement is the one above — a drain here
   is a planned outage — not a PDB.
7. **Access is no longer `system:authenticated`; the quota is still shared by
   whoever is in `maas-users`.** Tightened 2026-12-19: `MaaSAuthPolicy` and
   both subscriptions now name the `maas-users` group plus `kube:admin` (the
   identity the standing lab keys were minted under — it cannot join a group
   because its name contains a colon). Verified after the change: both tenants'
   key paths 200, the `agma-spike` canary 6/6, and an ungrouped ServiceAccount
   token is refused `403 access denied to requested subscription`. Onboarding
   a factory user is now `oc adm groups add-users maas-users <name>` instead of
   a cluster-wide grant. Policy below.
8. **Token accounting can fail open, silently.** The `payload-processing`
   EnvoyFilter (the `ext_proc` hop that counts tokens) is configured with
   `failure_mode_allow: true` and `message_timeout: 300s`. Read from the CR, not
   observed: while that hop is unavailable, Envoy **allows the request through**
   rather than returning an error. The consequence is that a served request may go
   unbilled — the quota is not enforced and nothing says so. Verified as
   configuration only; no instance of it has been caught, because this hop, like
   the wasm shim, exposes no counter the demo can read. If billing integrity ever
   matters, this needs `failure_mode_allow: false` plus an alert on the resulting
   5xx, and the 300 s timeout is worth re-checking against the real tokenizer
   latency.

9. **The thinking model returns `null` as its answer if you cap it too low.**
   Not a defect, a shape, but it reads as one. With `--reasoning-parser=qwen3`
   the chain of thought lands in `message.reasoning` and the answer in
   `message.content` — and when the reasoning spends the whole `max_tokens`
   budget, `content` is **`null`**, with `finish_reason: length`. An 800-token
   cap on a real question did exactly that. Give this model 2000+ tokens on
   anything non-trivial, or check `finish_reason` before believing an empty
   answer. Note also that the field is `reasoning`, **not** the
   `reasoning_content` most OpenAI-compatible clients know: they ignore unknown
   fields silently, so the thinking is invisible to them. Reasoning tokens are
   billed in `usage.completion_tokens` — a four-character answer cost 932.
   Detail in `overlays/rhgaudi3s2/evidence/2026-12-17-14b-and-thinking-30b.md`
   §7.

   (Its startup probe was also too short — 600 s for a cold start that needs
   ~14 min, so the pod was killed once per cold start. Raised to 1500 s and
   rolled on 2026-12-17; same evidence file, §4.)

`/ready` still cannot see a misroute, and never will: it reports process and
config health, not routing. The Job plus the alert close that window, and both
are now live. The remaining exposure is item 2 — the alert exists but does not
reach a person.

## Rollout policy (no-surge)

A CPU model replica requests 8 cores. When this section was written the node had
~3.3 free (~1.85 before the accelerator pair went in), so a new pod could not
schedule until the old one terminated: **2–5 minutes of downtime**, model reload.

**As of the end of 2026-12-17 that is no longer true.** Deleting the four
dead-weight `InferenceService`s gave back ~32 CPU requests and ~52 GiB of
resident memory; the node now requests ~237 of 287.5 allocatable cores, leaving
~50 free. A CPU replica can now surge into that headroom, so a template change
should schedule the new pod before the old one goes and the downtime is
avoidable — *verify it does* rather than assuming, and keep the dance below for
the accelerator models, where the spare card is the only thing that makes surge
possible at all.

Therefore, for accelerator models and for any CPU change that does not schedule
immediately:

- Model-template changes happen in an announced window, never during a demo.
- `../load/cpu-tune.sh` encodes the dance (apply, watch for `Pending`, delete the
  old pod). A plain `apply` that changes the template will sit `Pending`
  indefinitely — that is the expected symptom, not a crash.
- Watch for it with `oc get pods -n ai-models -w`; a `Pending` pod and a running
  old pod together mean the rollout is waiting on you.
- Gateway and shim changes are cheap (sub-second restarts) and can be applied
  freely.

**An accelerator model on two replicas cannot roll when the cards are all
spent.** It surges to three pods (`maxSurge: 25%`) against **zero free cards**,
so a template change leaves both old and new pods `Pending` until pods are
deleted — which is downtime, not a rolling update. Measured 2026-12-16:
**~6.5 minutes with no `granite` path** (16:06:03 → 16:12:43), harmless only
because the CronJob was suspended. The `LLMInferenceService` CRD exposes no
`strategy` field, so the delete-the-pods dance is the only supported path.
**As of 2026-12-17 this trap is dormant, not fixed:** three cards are free, so
the surge pod schedules (the 14B went 1 → 2 replicas today without touching a
pod by hand) — but a fourth model, or a third replica, closes the window again.
Raw record: `overlays/rhgaudi3s2/evidence/2026-12-16-accelerator-scaling.md`.

## Quota policy (staging testers)

`maas-unlimited` is **100M tokens/hour** as of 2026-12-17 (it was 1M until
then). The stack tops out at ~39 rps end to end and spends ~18M tokens/hour at
that rate, so the pool cannot exhaust the ceiling in under ~5 hours of continuous
maximum load. At ~132 tokens/request that is ~210 rps of allowed demo traffic
against a ~39 rps engine ceiling: the engines bind, not the quota.

**2026-12-20: the factory tenant has its own subscription.**
`maas-quickstart-tenant` (10M tokens/hour per model, priority 30) covers
`qs-factory` — the product components, the cross-lab endpoints, and any
seat traffic through them — so a tenant burst no longer spends the demo
canary's budget. The tenant key is recorded (id and `expiresAt`
2027-03-20) in
`overlays/rhgaudi3s2/evidence/2026-12-20-tenant-subscription-rotation.md`.
The demo (`agma-spike`) stays on `maas-unlimited` deliberately: the
canary's budget behavior is part of what it demonstrates.

The limit used to be a tester-facing rule — 1M/hour is ~2.1 rps sustained, so one
person's load test starved everyone else for the rest of the hour. That is no
longer true by budget. It is still true that a soak excludes other testers for
its duration, and a 429 still means something specific:

- Load tests are announced, or run against a subscription created for them.
- Check which subscription the key names. `maas-metered` (120 tokens/minute) is
  for demonstrating the 429 beat, and its throttle is the one to demonstrate. The
  beat is now measured on `qwen25-3b-maas` (2026-12-16, `qs-factory`): from an
  empty window, a `max_tokens: 150` call answered `200` and the next two tiny
  calls answered `429`. The check runs at the **start** of a request against
  usage already reported, so the request that crosses the ceiling succeeds and
  its successor is refused. The response is **18 bytes of `text/plain`
  `Too Many Requests`**, ~0.1 s, with **no** `ratelimit-*` header and **no**
  `Retry-After`: nothing tells the client when to come back. ~105 s of silence
  cleared it; ~50 s did not; a tight retry loop just produced more 429s. The
  count is aggregated **per subscription and model, not per key** — a second
  metered key was already refused while the first key's minute was open. It is
  unusable for load.
- Which subscription applies is the one **named when the key is minted**, not the
  highest-`priority` one: a `maas-metered` key was enforced while
  `maas-unlimited` (`priority: 20`) also covered the same identity. The earlier
  reading that priority decides was never tested and is now refuted.
- If staging gets several regular testers, that justifies per-consumer keys and
  subscriptions. It is a provisioning change, not an application change.

## Sizing, for whoever places it

| Component | Requests | Limits | Notes |
|---|---|---|---|
| `qwen25-3b-maas` (CPU) | 8 CPU, 24Gi | 48 CPU, 32Gi | The 8-core request used to be what blocked a second replica; as of the cleanup below there are ~50 cores free, so it fits |
| `granite-31-8b-cpu-maas` (CPU) | 8 CPU, 44Gi | 32 CPU, 52Gi | Added 2026-12-17. Requests the same 8 cores as the 3B, so it is a like-for-like swap for the SIMPLE branch, not new load |
| `granite-31-8b-maas` | 1 CPU, 32Gi, 1 accelerator (overlay; base declares 4 CPU) | 16 CPU, 64Gi, 1 accelerator | 8 cards allocatable on this node, **3 free** as of the end of 2026-12-17 (see below); this model holds **1** now — its second replica moved to the 14B (below). A second replica of *this* model was only schedulable because the overlay's CPU *request* drops to 1; the node is no longer 98% requested, so that is no longer the binding constraint |
| `qwen3-coder-30b-a3b-maas` | 4 CPU, 64Gi, 1 accelerator | 32 CPU, 128Gi, 1 accelerator | Added 2026-12-17, took the sixth card that day. 61 GB of weights on a 120Gi claim in `ai-models`; `--max-model-len=16384 --max-num-seqs=8` (raised from 2 the same day, see below) |
| `qwen3-14b-maas` | 2 CPU, 32Gi, **2 accelerators** | 16 CPU, 64Gi, 1 accelerator | Added 2026-12-17 at **no net cost**: it replaced the unregistered `qwen3-14b` InferenceService on the same claim, so one card in and one card out. The **second** replica was added the same day out of the fallback's spare card, so the totals did not change — see `overlays/rhgaudi3s2/evidence/2026-12-17-hot-tier-scaling.md` |
| `qwen3-30b-thinking-maas` | 4 CPU, 64Gi, 1 accelerator | 32 CPU, 128Gi, 1 accelerator | Added 2026-12-17, held the seventh card (now the fifth in use, after the cleanup below). Same 30B MoE shape as the coder but 57 GB of *different* weights and `--max-model-len=32768 --max-num-seqs=4`. **The only model here above 16k context** |
| `praxis-single` | 100m, 128Mi | 2 CPU, 512Mi | Measured ~10 millicores at 128 concurrent |
| `classify-shim` | 50m, 128Mi | 500m, 256Mi | ~130–200 rps of its *own* overhead with the classifier cache warm; **39–63 classifications/s cold-cache**, which is the honest capacity. The 0.5-CPU limit is not the constraint — see `overlays/rhgaudi3s2/evidence/2026-12-17-hot-tier-scaling.md` §4a |

A node that cannot spare 8 CPU requests, or a second accelerator card, cannot
hold a second replica of the corresponding model. That is a placement fact, not
a tuning problem. This node was at 98% of allocatable CPU *requests* while using
~30% of its cores when the accelerator replicas went in, which is why the second
replica was cheap in practice and fragile on paper: it held only because nothing
else large landed on the node. The cleanup below drops that to ~237 of 287.5
cores requested (~50 free), so the fragility is now historical rather than
current — but requests still, not usage, is what decides placement.

**Accelerator release, 2026-12-17.** Three cards were freed and are available
now: the two bare pods `kv-ladder-bench/gpu-llama` and `gpu-offload` were deleted
(no ownerReference, so nothing recreates them; their specs were captured first),
and `rhxintel-loan/tca-qwen3-coder-candidate` was scaled 1 → 0.

`kv-ladder-bench/kv-ladder-router-kserve` is `Ready: False` and holds **no**
card — its two replicas are `Pending` on a node-affinity mismatch, which is
unrelated to accelerator capacity and should not be cited as evidence of
starvation.

**Four additions later the same day** changed the Gaudi picture three times
over, taking it from 3 free back to 1 free. `granite-31-8b-cpu-maas` runs on CPU
and took no card at all. `qwen3-coder-30b-a3b-maas` took the sixth.
`qwen3-30b-thinking-maas` took the seventh. `qwen3-14b-maas` took one and gave
one back, because it replaces the unregistered `qwen3-14b` InferenceService that
had been holding a card for a model nobody could reach — that object is now
scaled to 0, not deleted, so rollback is one `scale` command.

**Dead-weight cleanup, later the same day.** Four `InferenceService`s that no
`MaaSModelRef`, no HTTPRoute and no selector map referenced were deleted, along
with the completed weights-download Job and a stale HPA on the retired 14B
deployment: `llama-31-8b-accel` and `granite-31-8b-accel` (a card each),
`qwen25-3b-cpu` and `granite-31-8b-cpu` (no cards, but 8.1 CPU and 24–44 GiB of
memory *requests* each, and ~52 GiB of resident memory between them). Manifests
are in `~/rhgaudi-gaudi-captures/leftovers-2026-12-17/`; no PVC was touched.

That took the node from **7 of 8 cards held to 5 of 8, 3 free**, and gave back
~32 CPU requests. The remaining card holders are the four Gaudi models only:
granite ×1, 14B ×2, thinking, coder — five cards, same total as before the
14B's second replica, because that replica took the card the fallback gave up.
(`qwen3-14b-predictor` is still present at 0 replicas as the rollback path and
holds nothing.)

**5 of 8 held, 3 free** at the end of 2026-12-17. Two free cards is the
comfortable floor: a Gaudi rollout needs one spare to bring the new pod up before
the old one drains, so 3 free means one card of genuine headroom rather than a
permanent surge slot at zero margin. A Gemma-4 26B attempt took
a card briefly and was withdrawn; it cannot run on this accelerator at all, see
`overlays/rhgaudi3s2/evidence/2026-12-17-gemma-26b-unsupported.md`.

**Update 2026-12-18: the vision model took one of those three. Current ledger is
6 of 8 held, 2 free.** Holders: granite ×1, 14B ×2, thinking ×1, coder ×1,
**vision ×1** (`qwen3-vl-8b-maas`, Ready). Two free is the floor the paragraph
above describes, so the node has no headroom beyond a single roll — a seventh
card spend is the point at which the surge slot disappears. Activation record and
the four failures it took: `overlays/rhgaudi3s2/evidence/2026-12-18-vision-activation.md`.
One caveat carried forward: **video is not refused** by this model (the manifest
says why), so do not advertise video to the group.

## Handoff: the `qs-factory` stack, verified 2026-12-17

`qs-factory` already runs the whole chain — `praxis-single` (1/1) and
`classify-shim` (1/1) — and is wired to the gateway models:

```
PRAXIS_SEMANTIC_SELECTOR_URL=http://classify-shim:8081/classify
PRAXIS_SEMANTIC_SELECTOR_MAP=SIMPLE=…/qwen25-3b-maas,MEDIUM=…/qwen3-14b-maas,COMPLEX=…/qwen3-14b-maas,else=…/granite-31-8b-maas
MAAS_API_KEY=<from Secret>
```

**The map in that tenant is current as of 2026-12-18 (evening):**
`qs-factory` was re-applied and now runs the nine-label map on the same shim
digest as `agma-spike`; all nine tiers verified there, 6/6 canary green plus
the three structural probes. One step the re-apply did not cover is now
recorded: every shim rebuild must also re-tag the digest into
`qs-factory`'s ImageStream or the rollout hangs in `ImagePullBackOff` while
the old shim keeps serving (`factory/README.md`,
`factory/evidence/2026-12-18-nine-tier-refresh-run.md`).

Both branches were measured end to end through `port-forward` on that earlier
map, and are kept as the shape of a valid result rather than as current latency:

| prompt | routed to | result |
|---|---|---|
| trivial (`reply with exactly: ready`) | `qwen25-3b-maas` | `200`, 0.91–1.37 s |
| COMPLEX (microservices design) | `granite-31-8b-maas` | `200`, 1.78 s — **now 14B, see below** |

The selector **overrides** whatever `model` the client sends: a trivial prompt
that asked for `granite` still answered from `qwen`. That is the design, not a
fault — read `x-gateway-model-name` on the response to see which model answered.

**There is no Route and none is needed**, because the caller runs in a namespace
on this cluster. Two consequences worth stating plainly:

- The gateway Services in `openshift-ingress` are `ClusterIP`, so they are
  reachable from a pod and **not** from a laptop over the VPN. The VPN reaches
  the API server and the `*.apps` Routes, not ClusterIP. From a workstation, use
  `oc port-forward`.
- The two Routes that *do* exist, in `praxis-ai-gateway`, are **not this stack**.
  `praxis-ai`'s config routes `/v1/` to `mock-backend:8000` (verified
  2026-12-17), so it answers with plausible mock completions and never reaches
  qwen or granite. If someone demos that URL and it "works", nothing has been
  proven; if they benchmark it, the numbers are the mock's.
- `qs-factory` has `pod-security.kubernetes.io/{audit,warn}=restricted` but **no
  `enforce` label**, so restrictive manifests produce warnings rather than
  rejections. (This differs from `agma-spike`, which enforces restricted and
  rejects pinned UIDs.)

Calling a model directly, from any pod:

```
POST https://maas-default-gateway-data-science-gateway-class.openshift-ingress.svc.cluster.local/ai-models/qwen25-3b-maas/v1/chat/completions
Authorization: Bearer $(oc whoami -t)
X-MaaS-Subscription: maas-unlimited
```

Two details that look like bugs and are not:

- **`X-MaaS-Subscription` is required** once the identity holds more than one
  subscription. Without it: `403 user has access to multiple subscriptions, must
  specify subscription using X-MaaS-Subscription header`. The value is the short
  name (`maas-unlimited`); the fully-qualified key
  (`models-as-a-service/maas-unlimited@ai-models/qwen25-3b-maas`) returns
  `403 requested subscription not found`.
- **A cluster token works as the bearer** through the `kubernetesTokenReview`
  branch, so a user with an account needs no API key: measured `200` in 1.05 s
  with no key minted. Which subscription applies is still the one named on the
  request (or on the key, when a key is used) — see "Quota policy" above.

**The key in `qs-factory` expires.** `praxis-single` sends
`MAAS_API_KEY` from `secret/maas-api-key` (created 2026-12-16), and `maas-api`
caps key lifetime at 90 days (`API_KEY_MAX_EXPIRATION_DAYS=90`); a sweep job
(`redhat-ai-gateway-infra/maas-api-key-cleanup`, every 15 min) deletes keys once
they lapse. The exact `expiresAt` was **not recorded when it was minted**, so
treat **2027-03-16** as the hard backstop and renew before it. A lapsed key is a
bare `401` with an empty body — and since Praxis logs nothing for successful
requests either, the only visible difference is `x-ext-auth-reason:
Authentication required` at the gateway, which is the same 401 a forged key gets.
Minting and recording the `id`/`expiresAt` is in `../factory/README.md`.

Traps to repeat to anyone new: Praxis writes **no log line for a successful
request** and its image has no shell, so empty logs and a failed `exec` are
normal; the idle-`500` (bare `Internal Server Error.`, 23 bytes, after a gap) is
a retry-until-first-`200`, not their code — the cold window is ~1.5 s of wall
clock, so a *burst* can lose two or three requests, and a retry that lands inside
the window fails too. Wait ~2 s, or retry with a short backoff.

### Changing models

MaaS currently registers **six** models, and both subscriptions cover exactly
those six:

| registered model | params | runs on | added | for |
|---|---|---|---|---|
| `ai-models/qwen25-3b-maas` | 3B | CPU, `vllm-cpu` | original | the SIMPLE branch; fastest thing here |
| `ai-models/granite-31-8b-maas` | 8B | 1 × Gaudi (was 2 until 2026-12-17) | original | `else`: the degraded path, and the fallback for a classifier timeout |
| `ai-models/granite-31-8b-cpu-maas` | 8B | CPU, `vllm-cpu` | 2026-12-17 | an 8B without spending a card; slow |
| `ai-models/qwen3-14b-maas` | 14B dense | 2 × Gaudi (1 until 2026-12-17) | 2026-12-17 | fast general model, non-thinking; carries MEDIUM and COMPLEX, so it got the card the fallback gave up |
| `ai-models/qwen3-30b-thinking-maas` | 30B MoE / 3B active | 1 × Gaudi | 2026-12-17 | explicit reasoning; **32k context** |
| `ai-models/qwen3-coder-30b-a3b-maas` | 30B MoE / 3B active | 1 × Gaudi | 2026-12-17 | code |

The declarative home is one file per model in the overlay
(`models-cpu-8b.yaml`, `models-qwen3-coder.yaml`, `models-qwen3-14b.yaml`,
`models-qwen3-30b-thinking.yaml`), with the access set in `models-access.yaml`.
Adding a model there and running `oc apply -k` is the whole job; the four
objects cannot be applied one at a time and still work, because a model without
its access entry is refused rather than served.

Three properties of the set are worth knowing before changing it:

- **Speed spans 25×.** Measured on a ~1000-token generation: CPU 8B **2.4
  tok/s**, CPU 3B **12.4**, thinking 30B **28**, coder 30B **42–45**, 14B dense
  **59–62**, 8B on two cards **60**. The surprise is that the 14B and the
  two-card 8B are indistinguishable — one card doing what two do. Route by what
  the branch can tolerate, not by parameter count.
- **Only the thinking model goes past 16k.** It runs 32768; everything else is
  8192 or 16384. Long-document work has exactly one home.
- **Four thinking requests at once is the ceiling** on the thinking model
  (`--max-num-seqs=4`), and eight on the coder.
- **The thinking model answers in two fields.** `message.reasoning` is the
  chain of thought, `message.content` is the answer, and `content` is `null` if
  the reasoning used up `max_tokens`. Give it 2000+ tokens. See
  `overlays/rhgaudi3s2/evidence/2026-12-17-reasoning-tier-30b.md`.

All of the above is measured, not estimated:
`overlays/rhgaudi3s2/evidence/2026-12-17-14b-and-thinking-30b.md` has the raw
samples, the KV arithmetic confirmed against the engine log, and the download
timing. Read §6 of it before quoting any throughput number, including the ones
in the older evidence files.

Measured, so nobody mistakes the 8B for an upgrade: on CPU it generates **2.4
tok/s against the 3B's 12.4** over a long generation — 5× slower, not the 3.5×
that 64-token bursts suggested, because the 8B pays prefill on every request and
its tokens are individually expensive (same 8-core request, ~2× the cores
actually used). The SIMPLE branch therefore still points at the 3B. Anything
latency-sensitive should not be moved to the CPU 8B; the group can name it
explicitly.

That makes a model change one of three jobs, in ascending cost.

(A later, longer measurement puts the pair at 2.4 against 12.4 tok/s — 5×, not
3.5×. The 3.5× came from 64-token bursts, where fixed overhead dominates. The
conclusion does not change; the gap is larger than this file said yesterday.)

**1. Re-point the classifier — cheapest, and it works for any registered
model.** Patch the map on `qs-factory/praxis-single` and roll it out (~30 s):

```
PRAXIS_SEMANTIC_SELECTOR_MAP=SIMPLE=publishers/ai-models/models/qwen25-3b-maas,MEDIUM=publishers/ai-models/models/qwen3-14b-maas,COMPLEX=publishers/ai-models/models/qwen3-14b-maas,REASONING=publishers/ai-models/models/qwen3-30b-thinking-maas,else=publishers/ai-models/models/granite-31-8b-maas
PRAXIS_SEMANTIC_SELECTOR_DEFAULT_MODEL=publishers/ai-models/models/granite-31-8b-maas
```

**This is the map applied on `agma-spike` since 2026-12-18** (with the four
structural labels added), **not a suggestion**; `oc diff -k` is clean. It is
graded in `overlays/rhgaudi3s2/evidence/2026-12-17-routing-matrix.md` and
`.../2026-12-18-seven-model-routing.md`. `qs-factory` renders the same `base/`
but is a separate `oc apply -k demo/install/factory` — re-apply it there before
assuming it matches:

```
PRAXIS_SEMANTIC_SELECTOR_MAP=SIMPLE=publishers/ai-models/models/qwen25-3b-maas,MEDIUM=publishers/ai-models/models/qwen3-14b-maas,COMPLEX=publishers/ai-models/models/qwen3-14b-maas,REASONING=publishers/ai-models/models/qwen3-30b-thinking-maas,CODE=publishers/ai-models/models/qwen3-coder-30b-a3b-maas,VISION=publishers/ai-models/models/qwen3-vl-8b-maas,LONG=publishers/ai-models/models/granite-31-8b-cpu-maas,XLONG=publishers/ai-models/models/qwen3-14b-maas,else=publishers/ai-models/models/granite-31-8b-maas
PRAXIS_SEMANTIC_SELECTOR_DEFAULT_MODEL=publishers/ai-models/models/granite-31-8b-maas
```

Names use the publisher-path form — the same string `x-gateway-model-name`
returns, and the form the gateway routes match.

| tier | model | why this and not the alternative |
|---|---|---|
| SIMPLE | `qwen25-3b-maas` | ~1 s for trivia at 12.4 tok/s, and nothing else is close on cost — but ~30 s for a paragraph, so treat it as a **cost lane, not a fast lane** |
| MEDIUM | `qwen3-14b-maas` | 59–62 tok/s — the fastest model here, on one card |
| COMPLEX | `qwen3-14b-maas` | the coder was the first choice and lost on evidence: the classifier labels *complexity*, not *domain*, so complex prose would have been misfiled onto a code-tuned model. The 14B is the strongest general model on the node |
| REASONING | `qwen3-30b-thinking-maas` | the only model that reasons before answering, and the only tier where a slow answer is the point. See the three costs below |
| CODE | `qwen3-coder-30b-a3b-maas` | structural, not semantic: code *shape* in the prompt (fenced blocks, tracebacks, `def`/`import`, SQL, "write … a function"). A learned CODE taxonomy scored a 0.030 median margin and labelled *summarise this document* as CODE — see `.../2026-12-17-llmd-sc-code-path.md`. Wins over REASONING by design: a traceback is code work regardless of difficulty |
| VISION | `qwen3-vl-8b-maas` | structural: an image part in the request. No text classifier can see one |
| LONG | `granite-31-8b-cpu-maas` | structural: a SIMPLE prompt past ~3,500 estimated tokens — too big for the 4,096 tiers, inside the CPU model's 8,192. Costs no card |
| XLONG | `qwen3-14b-maas` | past ~7,000 estimated tokens the CPU model cannot hold it either; the 16,384 tier can |
| VAGUE | — | does not occur. Gibberish scores SIMPLE 0.987, so `else` carries only the degraded path plus a rare classifier-timeout trickle |

**SIMPLE is a cost lane, and the classifier puts real work in it.** The same
question in six ordinary phrasings — "explain the difference between a mutex and
a semaphore" — lands on the 3B four times, at confidence 0.94–0.999. Appending
"with an example" moves it to the 14B. A confidence floor cannot fix this,
because the classifier is confident rather than unsure. The cost is measured:
identical prompt, 3B **29.6 s** / 1495 chars against the 14B's **5.9 s** / 1656
chars, and 60 s of CPU-lane generation is only ~740 tokens against praxis's
`read_timeout_ms: 60000`, so a long answer on a misrouted prompt can reach the
gateway's timeout. Anything that must be quick and correct should be asked of a
specific model at the gateway, not through the classifier.

Three things this table used to get wrong, all corrected by measurement:

- **COMPLEX was on the 8B.** `else` was written when the 8B *was* the only
  accelerator model, so "everything else → 8B" was right then. Adding the 14B
  and the coder inverted it without anyone rewriting `else`, which left the two
  hardest tiers on the smallest accelerator model while MEDIUM got the best.
- **VAGUE is not a label the shim emits.** The fallback is
  `PRAXIS_SEMANTIC_SELECTOR_DEFAULT_MODEL`, and its trigger is the classifier
  being unreachable. The 2026-12-16 check that scaled `classify-shim` to 0 and
  saw the 8B in 1.25 s was **re-examined on 2026-12-17 and is not proof**:
  `oc scale --replicas=0` returns before the pod stops serving, and with
  `LLM_D_SC_CACHE=exact` a dying pod answers repeats instantly. Two re-runs of
  that probe returned the *thinking model* (cache hit on a reused prompt) and the
  *3B* (a real `SIMPLE` label from the terminating pod) — neither a fallback. The
  harness now waits for zero pods and uses a prompt no case has seen. See
  `overlays/rhgaudi3s2/evidence/2026-12-17-selector-fidelity.md`.
- **The fallback is not the only traffic `else` sees.** In two consecutive
  11-case runs, one `SIMPLE` row (`simple-greet`) came back from
  `granite-31-8b-maas` at 1.0 s — praxis deciding its 2 s selector call had
  failed and taking the default, while the shim's own warm p50/p90/max were
  0.63/0.79/1.01 s over 30 calls and 30/30 distinct SIMPLE prompts routed
  correctly. Correct answers, wrong lane: the classifier latency budget is what
  puts a small share of the cost lane on a card.

**REASONING is on the thinking 30B, with three costs that are part of the
deal.** Decided 2026-12-17, applied to `agma-spike` the same day; the canary
green 5/5 with that row on `qwen3-30b-thinking-maas` (6/6 since the CODE row). The costs are all measured,
and a group using this tier should be told all three:

| cost | measurement | what it means for a client |
|---|---|---|
| No answer until reasoning ends | `content` is `null` at `max_tokens` 24, 256 and 1024; a real answer appears at ~887 tokens (arithmetic) and ~1651 (a proof) | an OpenAI-shaped client that caps tokens low gets `content: null` and a `reasoning` string. That is the model, not a fault — but it is surprising |
| It is slow on purpose | 32–53 s for arithmetic, 50–68 s for a proof, ~30 tok/s | client timeouts must be minutes, not seconds. **praxis's accelerator `read_timeout_ms` was raised 60 s → 180 s for this tier**; at 60 s the REASONING tier would have been a guaranteed `504` |
| Four slots | `--max-num-seqs=4` on that model | a fifth concurrent reasoning request queues. Under load the tier degrades by waiting, not by falling back |

Because praxis runs `model_selection` in `auto_route` and overwrites the body
`model`, there is no way for a client to *decline* the thinking model on a
reasoning-shaped prompt: the label decides. A client that wants a fast answer to
a reasoning-shaped question must call the gateway directly and name a model
(finding 5 in `overlays/rhgaudi3s2/evidence/2026-12-17-routing-matrix.md`).

**The classifier has no CODE tier, and a custom one is not trustworthy.**
`llm-d-sc` ships `complexity`, `cost` and `sensitivity`; `--classifier` also
accepts a path to a taxonomy definition JSON, which loads and classifies — but
its top-two margins are 0.001–0.4 against the shipped classifier's 0.99–1.14,
and denser anchors made it worse. Full measurement and schema in
`overlays/rhgaudi3s2/evidence/2026-12-17-llmd-sc-code-path.md`. So the coder
model is deployed and reachable **by name at the gateway**, and nothing in the
router will send it traffic.

**2. Promote a model that is already running but invisible to MaaS.** There is
now nothing to promote: the five candidates this section used to list were all
either registered (`qwen3-14b` → `qwen3-14b-maas`) or deleted as dead weight on
2026-12-17 (`qwen25-3b-cpu`, `granite-31-8b-cpu`, `granite-31-8b-accel`,
`llama-31-8b-accel`). The remaining `qwen3-14b` object sits at 0 replicas and is
kept only as the rollback path. Promotion still takes:

- a `MaasModelRef` in `ai-models` referencing the workload;
- adding that model to `maassubscription/maas-unlimited` **and** `maas-metered`
  `.spec.modelRefs` — a model outside the subscription is not served;
- adding it to `maasauthpolicy/maas-demo-access`, or the call is a `403`;
- then the selector map may name it.

Note what a plain `InferenceService` cannot do: `MaasModelRef.modelRef.kind` is
an enum of exactly `LLMInferenceService | ExternalModel`, so an existing
`InferenceService` is not registrable in place. Serving the same model through
MaaS means a second object of kind `LLMInferenceService` — that is why the CPU 8B
was built as `granite-31-8b-cpu-maas` alongside the then-Ready
`granite-31-8b-cpu` rather than pointing at it. (Both are gone now: registered
model survives, unregistered duplicate was deleted on 2026-12-17.)

When the old object holds an accelerator card, that second object is free if you
**scale the old one to 0 rather than deleting it**. That is what
`qwen3-14b-maas` does: same claim (`pvc://qwen3-14b-model`), same resource
figures, one card in and one card out. Scaling to 0 also keeps rollback cheap —
`oc scale --replicas=1` on the old `InferenceService` — where deletion would mean
rebuilding it from memory. Do not run both: the claim is `ReadWriteOnce`, and
although NFS tolerates it on a single node, two pods on one card is not what
anyone wants.

Expect a new `maas-trlp-<model>` TokenRateLimitPolicy; check that it exists. The
Gateway-level `gateway-default-deny` TRLP has no limits at all, so a model with
no allow rule is refused rather than silently served.

**3. Add a genuinely new model.** Needs a card (**2 free** as of 2026-12-18, after
the vision model took one of the three) plus whatever the workload itself wants,
and then both steps from (2). Before spending one, read the next section on what a
card actually buys.

Before spending a card on any candidate, check three things. The image is not
the constraint it looks like: `vllm 0.24.0+rhaiv.2` with `transformers 5.9.0`
reports **360 supported architectures**, so almost anything current is present.
The constraints are:

1. **Every attention head width ≤ 256.** This is the one that kills models.
2. **Weights have to fit in 128 GiB with the KV cache.** Weights are ~61 GiB for
   a 30B at bf16 and 57 GiB for the thinking MoE; KV on the Qwen3-30B-A3B shape
   is 96 KiB/token, so 32k context costs 3 GiB per sequence. A dense 32B is
   ~64 GiB of weights, and decode is bandwidth-bound, so it should land near
   half the dense 14B's 59–62 tok/s — call it 25–30, against the MoE's 42–45.
   That is an extrapolation from the two measured models, not a measurement;
   the earlier "8–10 tok/s" figure in this file was a 64-token burst artefact.
3. **`HF_HUB_OFFLINE` is set in the vLLM image.** A download job must
   `unset HF_HUB_OFFLINE HF_HUB_TRANSFORMERS_OFFLINE` or `hf download` fails
   with "offline mode is enabled" after apparently starting. Public repos need
   no token; in-cluster HF reads measured 90 MB/s, though 8 parallel streams
   writing to NFS land nearer 20 MB/s end to end (~50 min for 57 GiB). The second check is not
cosmetic — Gemma-4 26B declares `global_head_dim: 512` and the HPU PagedAttention
backend raises at engine start, unfixable by arguments (full record:
`overlays/rhgaudi3s2/evidence/2026-12-17-gemma-26b-unsupported.md`). Qwen3-Coder's
`head_dim` is 128, which is why it works.

**What a card actually buys, before you spend one.** A card bought measured
sustained throughput of 59–62 tok/s (dense 14B), 42–45 (30B MoE coder), 28 (30B
MoE thinking) and 60 for the granite 8B pair at 30 tok/s per replica. But the
cheapest capacity is usually *already paid for*: the 14B reserves 81.95 GiB of KV
(536,960 tokens) while `--max-num-seqs=16` can only hold 16 × 16384 = 262,144
tokens, so it is concurrency-capped, not memory-capped. Two sequences per card
sit idle in a pool the card already funded. Raising `--max-num-seqs` to match the
pool costs a restart; a second card on the same model costs a card and cannot be
addressed without also raising that cap. Check the engine log's `GPU KV cache
size` against `max_num_seqs × max_model_len` before concluding a model needs more
silicon. (A second *replica* is the other option, but `replicas: 2` over one
`ReadWriteOnce` claim is unproven here — the granite pair shares an OCI modelcar,
not a PVC.)

**The spend that landed: Qwen3-VL-8B, one card, applied 2026-12-18.**
`overlays/rhgaudi3s2/models-qwen3-vl-8b.yaml` is live and listed in
`kustomization.yaml`; `oc diff -k` is 0. It exists because vision was the single
capability *category* this node lacked — every other axis (fast general, coding,
reasoning, cheap) is covered.

It was screened before anything was spent, and it passes where Gemma-4 failed:
text `head_dim` 128 (cap 256), vision tower 1152/16 = 72, 17.5 GB of bf16
weights, apache-2.0 and ungated. KV is 144 KiB/token, so 8 sequences at 32k is
36 GiB against ~65 GiB available after weights and graph reserve. The strongest
signal was not the registry: `vllm_gaudi/extension/bucketing/vision.py` has a
dedicated `qwen3_vl` entry with its own patch buckets, i.e. this accelerator's
vision path was tuned for the family.

Activation took **four** fixes, not the five quiet steps the proposal assumed:
a download Job whose folded scalar let `unset` eat the command (Complete in 50 s,
empty claim); `eval` brace-expanding the JSON dict into `image:4` + `video:0`
(`Value image:4 cannot be converted to <function loads ...>`); the
LLMInferenceService controller stripping quotes from `args`, forcing the dict
into `VLLM_ADDITIONAL_ARGS`; and a `video: 0` warmup crash (`KeyError: "Modality
'video' not found. Available modalities: set()"`, 99 restarts) because the guard
tests `!= 999` rather than `> 0`. Details and the two correct image answers are
in `overlays/rhgaudi3s2/evidence/2026-12-18-vision-activation.md`.

**The gap this leaves:** `video` is omitted, so vLLM's default 999 applies and
the engine does **not** refuse video. That is against the original intent and is
accepted only to get images serving. Do not send video to this model; the fix is
one line (`--mm-processor-kwargs '{"max_frames": N}'`) through the same env
mechanism, or an upstream guard change.

Two cheaper options were considered and rejected on the evidence. Embeddings do
not get a card: MaaS-generated routes publish only `completions`,
`chat/completions`, `responses` and `messages`, so `/v1/embeddings` is unproven
through the gateway, and `granite-embedding-125m` already runs on CPU in
`rhxintel-loan` for free — with ~50 cores now free, a 278M embedder belongs
there. A 32B dense is larger *and* worse: `head_dim` 128 but 256 KiB/token of KV
and ~64 GB of weights, extrapolating to 25–30 tok/s against the 30B MoE's 42–45.

Two constraints that outlive any swap: each MaaS model gets its own HTTPRoute
with fixed paths (`/ai-models/<model>/v1/chat/completions`, or
`X-Gateway-Model-Name: publishers/ai-models/models/<model>` with `/v1/…`), so a
path hardcoded for one model breaks on the swap; and `rhxintel-loan/gemma-4-26b-tdx`
is `Ready: False`, so it is not a candidate despite appearing in the namespace.

A third, learned the hard way: weights must be reachable from the namespace the
`MaaSModelRef` lives in. A pod can only mount PVCs from its own namespace, so a
weight claim owned by another namespace means either a copy (`qwen3-coder-weights`
in `ai-models` is one, 61 GB pulled over HTTP from `rhxintel-loan`) or an
unregistered model. Also note that `uri: pvc://<claim>` mounts the claim at
`/mnt/models` and hands vLLM `--model=/mnt/models`, so the `config.json` has to be
at the claim **root**, not one directory down.

## What is left, in order

**One thing is left; items 1–3 are closed and kept because the reasoning is the
record.**

**1. ~~Re-apply `qs-factory` so its map matches `agma-spike`.~~ Done 2026-12-17.**
It rendered the same `base/` but was applied separately and had been one revision
behind; `oc apply -k demo/install/factory` brought it level, `oc diff -k` on that
tree was clean (0 changed lines) and both tenants reported the five-entry map at
the time. Since 2026-12-18 `agma-spike` runs the nine-entry map and `qs-factory`
has not been re-applied.
Verified end to end in `qs-factory` itself, not just in the demo tenant.

**2. ~~Decide where the fallback's second card goes.~~ Done and applied
2026-12-17: `granite-31-8b-maas` 2 → 1 replica, `qwen3-14b-maas` 1 → 2.** Cards
did not move: **5 of 8 held, 3 free**, because the 14B took the card the fallback
gave up. CPU requests +1 core, memory net zero.

The measured difference, cache-cold, unique prompt per request, one script against
two settled deployments:

| in flight | 1 replica | 2 replicas | gain |
|---|---|---|---|
| 32 | 909.5 tok/s · 4.50 s | 1155.0 tok/s · 3.55 s | 1.27× |
| 64 | 1041.1 tok/s · 7.87 s | 1232.1 tok/s · 6.65 s | 1.18× |
| 128 | 1112.8 tok/s · 14.72 s | **2047.0 tok/s** · 8.00 s | **1.84×** |

At 128 it also halves p50 (10.76 → 5.59 s). Single-card throughput plateaus at
~1.1k tok/s, so the second card is worth having exactly where a group's batch work
lands. Full method, the defects found on the way, and the receipt for every number:
`overlays/rhgaudi3s2/evidence/2026-12-17-hot-tier-scaling.md`.

**The caveat that came with it, and how it was closed.** At 128 concurrent ~20%
of requests silently took the fallback path: 25 selector failures at burst start,
matched exactly by 25 requests the shim never saw. The classifier was *not* the
constraint (39–63 classifications/s cold, 3–6× headroom), so replicating it would
have changed nothing. Both config fixes went in on 2026-12-18:
`PRAXIS_SEMANTIC_SELECTOR_TIMEOUT` 2 s → **4 s** (p95 at 128 was 1.97 s, so 2 s
left zero headroom) and the shim's accept backlog `request_queue_size` 5 → **512**
(`LISTEN 0 5` → `LISTEN 0 512`, new digest `sha256:a9e5544f…`, both tenants).

**And then it was re-measured, which is the part that counts.** Four consecutive
128-wide cache-cold bursts through `svc/praxis-single`, on two independent
harnesses (one thread pool, and the repo's own `probe.sh`): **512/512 requests
routed to the 14B, 0 fell through to `else`, 0 selector failures**, with the
shim's log count exactly *wave + warm-ups* in every window. p95 is **6.6–6.9 s**,
*below* the 7.93 s of the run that carried the defect — so the dropped connections
did not merely become queued latency. Against the most favourable pre-fix rate
(1.6%), 0/512 has probability ~0.03%; against the 20% that motivated the fix,
~1e-50.

**So the ~64 concurrency cap is lifted.** It was a correctness cap against silent
fall-through; at 128 concurrent the remaining cost is latency (~5.7 s p50, ~6.9 s
p95), so treat 128 as a latency preference and set client timeouts ≥30 s. Two
limits still apply: this proves the *short-request* shape (99–128 completion
tokens) in `agma-spike`, not full-length requests — the engine is still capped at
`--max-num-seqs=32`, so 128 full-length requests queue by design. Method, all
four runs and the residual limits:
`overlays/rhgaudi3s2/evidence/2026-12-18-burst-128-rerun.md`; the config change
and its rollback: `overlays/rhgaudi3s2/evidence/2026-12-18-selector-burst-fixes.md`.

**3. ~~Add the vision model.~~ Done 2026-12-18 in its own window.**
`models-qwen3-vl-8b.yaml` is applied and Ready; `maas-trlp-qwen3-vl-8b-maas`
exists; both image tests answered correctly with halves swapped; cards went to
**6 of 8, 2 free**. It was the right call to give it a window: it took four fixes
to start, and three of them would have looked like a routing failure if they had
landed beside a map edit. Running record in
`overlays/rhgaudi3s2/evidence/2026-12-18-vision-activation.md`. Open caveat:
video is not refused — see the manifest header.

**4. Rotate the `kubeadmin` password.** It has appeared in session history. Not a
routing item, but it is the one item on this list with a security clock on it.

## Deferred until after staging

HA and PDBs, autoscaling (`ai-models` holds no HPA at all since the stale 14B one
was deleted on 2026-12-17; the HPAs elsewhere scale on CPU, which is not an
inference signal), per-tenant identity and cost attribution, streaming, and
anything above 128 concurrent. `--max-num-seqs` tuning is no longer deferred: 32
on the 14B is applied and measured, and 16 parallel requests complete in 2.9 s
wall because of it.

## Verification

### 2026-12-18, all seven models routed (live, `agma-spike`)

- Shim rebuilt (`classify-shim-6`, Complete) and the digest in the overlay bumped:
  `sha256:a9e5544f…` → `sha256:16da2add…`.
- `oc diff -k` showed exactly four objects before applying: `praxis-single`
  (map), `praxis-e2e` CronJob (four `*_MODEL` env), and the two ConfigMaps
  (`praxis-demo-config` comment, `praxis-e2e-script` canary).
- Both rollouts clean; `oc diff -k` afterwards → **0 changed lines**. No model
  pod restarted, no card consumed.
- Canary → `OK: 6 of 6 routed as configured`, including the new CODE row landing
  on `qwen3-coder-30b-a3b-maas`.
- VISION / LONG / XLONG probed through `port-forward`: `qwen3-vl-8b-maas`,
  `granite-31-8b-cpu-maas`, `qwen3-14b-maas` — read from the response `model`.
- Full record: `overlays/rhgaudi3s2/evidence/2026-12-18-seven-model-routing.md`.
- **`qs-factory` was NOT re-applied.** It is two map revisions behind and runs
  the old shim digest; the combination is safe but the new labels are inert
  there until `oc apply -k demo/install/factory` runs.

### 2026-12-17, REASONING tier applied to both tenants (live)

- `oc diff -k` showed exactly four objects in `agma-spike` (map, config,
  canary script, CronJob) and two in `qs-factory` (map, config) before applying —
  nothing else, no image churn.
- `oc apply -k demo/install/overlays/rhgaudi3s2` and
  `oc apply -k demo/install/factory`, then both rollouts:
  `deployment "praxis-single" successfully rolled out` in each namespace.
- Live env, read back from the Deployment, on **both** tenants:
  `REASONING=publishers/ai-models/models/qwen3-30b-thinking-maas`; and
  `read_timeout_ms: 180000` is the value in the mounted config, not just the file.
- `oc diff -k` on both trees afterwards → **0 changed lines**.
- Canary (a Job created from the CronJob) → `OK: 5 of 5 routed as configured`,
  REASONING answering from `qwen3-30b-thinking-maas` in 6.5 s with the honest
  `answer` column reading `<reasoning only> Okay, so I need to prove by induction…`
  rather than `<no content>`.
- `qs-factory` spot check on the three short tiers through its own praxis:
  SIMPLE → `qwen25-3b-maas` 2.2 s, MEDIUM → `qwen3-14b-maas` 1.2 s,
  COMPLEX → `qwen3-14b-maas` 1.3 s.
- Graded matrix re-run: 11 cases, including two graded REASONING answers and one
  tiny-budget case. Numbers in
  `overlays/rhgaudi3s2/evidence/2026-12-17-reasoning-tier-30b.md`.
- Two harness defects found and fixed rather than papered over: the fallback
  probe measured a terminating pod (`scale --replicas=0` returns before the pod
  stops), and it reused a prompt that the shim's exact-match cache could answer
  itself. Both recorded in
  `overlays/rhgaudi3s2/evidence/2026-12-17-selector-fidelity.md`.
- Both `MaaSSubscription` objects (`maas-unlimited`, `maas-metered`) list all six
  `MaaSModelRef`s, so no tier is admitted by the router and refused by the
  gateway.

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
- The alert's *delivery* is now measured: a test rule fired and resolved through
  the user-workload Alertmanager into a log sink, with
  `alertmanager_notifications_total{integration="webhook"}` moving 2 → 4 and no
  failures. What is *not* covered is a human: the sink is a pod log, so the alert
  is retrievable but nobody is paged. See `STAGING.md` item 2.
