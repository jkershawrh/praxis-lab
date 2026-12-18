# `demo/install`: the demo as something you can rebuild

Before this directory existed, the demo was a set of imperative commands run
against one cluster. The most important configuration in it — the tuned OpenMP
binding and the raised CPU limit — lived **only** in cluster state, while the
only committed model manifests described the *untuned* config. Anyone rebuilding
from git would have silently lost the 2.4× CPU improvement.

`oc diff -k overlays/rhgaudi3s2` now returns empty against the live cluster.
That is the acceptance test: not "the files exist", but "git and the cluster
say the same thing".

## Layout and the rule

```
base/                     host-agnostic; identical on any cluster
  namespace.yaml            agma-spike + the user-monitoring label (ai-models belongs to MaaS)
  llmisvc-qwen25-3b.yaml    SIMPLE branch, stock `auto` binding, limit 32
  llmisvc-granite-31-8b.yaml  `else` branch, Intel accelerator, modelcar
  praxis-single.yaml        gateway Deployment + Service
  classify-shim.yaml        classifier Deployment + Service
  cronjob-verify-e2e.yaml   scheduled routing check (every 30 min)
  deploy-keepalive.yaml     one request every 10 s to keep the gateway's auth
                            connection warm; see STAGING.md item 1 — this is a
                            mitigation for the idle-500, not a liveness probe
  scripts/verify-e2e.sh     the check itself; `demo/verify-e2e.sh` symlinks here
  scripts/routing-matrix.py graded matrix: label + model + answer, concurrency,
                            cold window and classifier-down; not embedded in the
                            CronJob, because grading answers costs minutes
  config/single.yaml        the gateway config (mounted as single.yaml)
  kustomization.yaml        resources + ConfigMap generators

monitoring/               opt-in; needs the Prometheus operator
  podmonitor-praxis.yaml    scrapes /metrics on the pod's `metrics` port
  prometheusrule-praxis.yaml  alerts on a failed run and on a stale one
                            (the UWM namespace label lives in base/namespace.yaml)

access/                   how a person gets in without kube:admin; see ACCESS.md
  rbac.yaml                 edit in agma-spike, view in ai-models and the MaaS ns
  make-kubeconfig.sh        mints a ServiceAccount token, writes a 0600 kubeconfig

factory/                  a tenant for the quickstart factory, not the demo;
                          see factory/README.md for what it does and does not prove
  kustomization.yaml        overlay on base/, images pinned by digest
  namespace.yaml            qs-factory
  remove-demo-only.yaml     deletes the LLMIS objects, the canary and its script
  mint-key.sh               mints a MaaS key under the caller's own identity

overlays/rhgaudi3s2/      facts about this machine, and nothing else
  qwen-bind.yaml            VLLM_CPU_OMP_THREADS_BIND=0-47
  qwen-limit.yaml           CPU limit 32 -> 48
  granite-scale.yaml        fallback stays at 1 replica, model CPU request 4 -> 1
                            (the second replica moved to the 14B on 2026-12-17)
  gateway-capacity.yaml     gateway replicas/HPA for the load this host takes
  podlog-archiver.yaml      keeps pod logs after a pod dies; evidence depends on it
  models-cpu-8b.yaml        granite-31-8b-cpu-maas        (CPU, no accelerator)
  models-qwen3-14b.yaml     qwen3-14b-maas                (2 cards; MEDIUM + COMPLEX)
  models-qwen3-30b-thinking.yaml  qwen3-30b-thinking-maas (1 card; REASONING)
  models-qwen3-coder.yaml   qwen3-coder-30b-a3b-maas     (1 card; gateway-only)
  models-access.yaml        MaaSModelRef + subscription entries for all five above
  models-qwen3-vl-8b.yaml   qwen3-vl-8b-maas             (1 card; vision, gateway-only)
  host-facts.md             NUMA map, accelerator cards, why 48
  evidence/                 raw records behind the claims in ../STAGING.md
  kustomization.yaml        image digests, the six model files and three patches
```

Two rules, both enforced by review rather than tooling:

- **`base/` may not contain a node name, a core range, an accelerator count, a
  registry host, or a mutable tag.** Those are properties of a machine.
- **An overlay may not change an image digest or a model's arguments.** If a
  change needs to cross that line it is a design change, not an environment
  tweak.

A second environment (staging) is therefore a new `overlays/<name>/`, not a fork.

## Prerequisites (deliberately not in this bundle)

This bundle deploys the demo, not the model platform. It assumes:

| Dependency | Why it is not here |
|---|---|
| `ai-models` namespace | Created by the MaaS/KServe install. The `LLMInferenceService` objects are applied *into* it, so the platform has to exist first. |
| `maas-default-gateway` in `openshift-ingress` | Named by the `LLMIS` router refs; part of the MaaS install. |
| `MaaSModelRef` / subscription policy | `../maas-access.yaml` documents the policy side; the live objects came from the lab. A key must be bound to a subscription listing **both** models or routing works and admission 403s. |
| `bakeoff-llm-d-sc.ai-models.svc:50051` | The classifier the shim calls. Ships with the llm-d install. |
| `openshift-service-ca.crt` ConfigMap | Injected into every namespace by the service CA operator; mounted for the gateway TLS hop. |

## Apply

```sh
# 1. The key. Never in git, never in the UI. One per environment.
oc create secret generic maas-api-key -n agma-spike \
  --from-literal=MAAS_API_KEY="$KEY"

# 2. Everything else.
oc apply -k demo/install/overlays/rhgaudi3s2
```

The model pods take **2–5 minutes** to load, and a rollout **cannot surge** on
this node (each CPU replica requests 8 cores against ~3.3 available, ~1.85 before
the accelerator pair). The old pod has to terminate before the new one
schedules. `../load/cpu-tune.sh` encodes that dance; a plain `apply` that changes
the model template will sit `Pending` until the old ReplicaSet drains. Plan a
window, do not watch it.

## Verify

```sh
# Drift: empty output, exit 0.
oc diff -k demo/install/overlays/rhgaudi3s2

# Behaviour: five prompts, one per label, through Praxis.
oc exec -i -n redhat-ai-gateway-infra deploy/maas-api -- sh -s < demo/verify-e2e.sh

# The same check, on demand, as a Job (no `oc exec` into an unrelated pod):
oc create job --from=cronjob/praxis-e2e praxis-e2e-manual -n agma-spike
oc logs -n agma-spike job/praxis-e2e-manual
```

The script is the one that matters after a rebuild: it reads the label from the
classifier and the model from the response, so a wrong selector map shows up as
a wrong model rather than a 200.

It is also **scheduled**, because "is it up" should not require a person with a
shell. `cronjob-verify-e2e.yaml` runs it every 30 minutes with `ASSERT=1`, which
turns the report into a pass/fail: HTTP 200 *and* the model the selector is
supposed to pick. A failure leaves a `Failed` Job in `agma-spike` with the
offending line in its log. The check is deliberately not a probe — see "Health
and metrics" — because only a completed request can see a misroute.

Two properties worth stating, since an untested assertion is worse than none:

- **It fails when it should.** Run with `CPU_MODEL=granite-31-8b-maas` (wrong on
  purpose), it reports `FAIL SIMPLE model qwen25-3b-maas, wanted
  granite-31-8b-maas (label SIMPLE)` and `FAILED: 1 of 5 checks`, exit 1.
- **It is cheap.** Six requests per run, ~80 tokens each (`max_tokens: 24`), so
  30-minute cadence is roughly 1k tokens/hour against the 100M/hour ceiling —
  0.001%. `backoffLimit: 0` because a misroute is deterministic; retrying only
  spends quota.

## Health and metrics

The gateway has two listeners and they serve different things. Both addresses are
in `base/config/single.yaml`:

| Listener | Address | Serves |
|---|---|---|
| `admin.address` | `127.0.0.1:9901` | the admin API: kv, pipelines, log-level, stats |
| `admin.metrics_address` | `0.0.0.0:9902` | `/healthy`, `/ready`, `/metrics` |

They are separate on purpose. The admin API is a set of **mutation** endpoints, so
it stays on loopback; the health listener is the one the kubelet has to reach, so
it binds beyond loopback. Splitting them is what makes an HTTP readiness probe
possible without handing the pod network the ability to change the log level or
write KV entries. `/metrics` on 9902 is also where the selector-decision counter
lives — this is the only internal metric the demo has, because the model's own
`/metrics` is blocked by a NetworkPolicy (see `../SCALE-TESTS.md`).

Probes: `GET /ready` for readiness, `GET /healthy` for liveness. Liveness is
deliberately the weaker check — `/healthy` does not care whether MaaS is
answering, so a model outage does not restart the gateway.

**What `/ready` does not prove.** It reports
`{"status":"ok","clusters":{"total":0,...}}` — the cluster counters are passive
and empty here, so it confirms the process, the config file, and the health
registry are up. It does **not** exercise the selector map or the MaaS upstream.
A wrong `PRAXIS_SEMANTIC_SELECTOR_MAP` still reports `Ready` and still returns
200s; it just routes to the wrong model. `verify-e2e.sh` remains the check for
that, and it is the one to run after a rebuild.

## Monitoring (opt-in, separate)

```sh
oc apply -k demo/install/monitoring
```

That gives `/metrics` a consumer and gives the scheduled check a voice:

- **`PodMonitor praxis-single`** scrapes the container's `metrics` port (9902).
  It is a PodMonitor, not a ServiceMonitor, because the Service deliberately
  exposes only 8080 — putting 9902 on the Service would hand the metrics
  listener a stable cluster DNS name.
- **`PraxisRoutingCheckFailed`** fires when a `praxis-e2e-*` Job has failed
  (`kube_job_status_failed > 0`, 5 m). With `backoffLimit: 0` that is one
  failed run of the routing check.
- **`PraxisRoutingCheckStale`** fires when no scheduled run has *succeeded* in
  90 minutes. This is the failure mode a failed-Job alert cannot see: a
  suspended CronJob, a quota that blocks pod creation, or an edited schedule
  produces no failed Job at all, just silence.

Three reasons it is a **separate** kustomization rather than part of `base/`:

1. The objects are `monitoring.coreos.com` CRDs. A cluster without the
   Prometheus operator rejects them, and if they were in `base/` that would mean
   **the whole demo fails to install** because monitoring is unavailable.
2. `base/` has one acceptance test — `oc diff -k` empty. Keeping the optional
   part out preserves it as a single, meaningful gate.

The namespace label OpenShift requires (`openshift.io/user-monitoring: "true"`)
is **not** in this overlay; it is in `base/namespace.yaml`. It sat here at first,
and applying it proved why that was wrong: the overlay then owned a field of an
object the install bundle also owns, so after `oc apply -k monitoring` the
bundle's `oc diff -k` gate stopped being empty. One owner per object. The label
is inert metadata on a cluster with no Prometheus operator, so `base/` can carry
it unconditionally.

**Status: applied and proven on rhgaudi3s2, 2026-12-13.** What was measured:

- `oc apply -k demo/install/monitoring` → `Namespace` configured, `PodMonitor`
  and `PrometheusRule` created; `oc diff -k` for both this overlay and the
  install bundle is empty afterwards.
- `up{namespace="agma-spike"}` is `1` on `10.128.0.94:9902` with real
  `praxis_*` series behind it — the scrape actually happens.
- The two expressions were evaluated against the series that matter, as the
  ruler's own ServiceAccount: `kube_job_status_failed` and
  `kube_cronjob_status_last_successful_time` are readable there.
- A deliberately failed `praxis-e2e` Job drove `PraxisRoutingCheckFailed`
  `inactive → pending → firing` (5 m), and deleting the Job returned it to
  `inactive`. The stale rule stayed `inactive` because runs were succeeding.
- The stale rule's arithmetic and its `unless` guard were each exercised
  directly: threshold substituted to 60 s (true), then the CronJob suspended
  temporarily, after which the guard dropped the series and it came back on
  revert.

Two things that are still true, and are not small:

- **The user-workload Prometheus does not scrape kube-state-metrics**, so these
  series are invisible to `federate` inside the namespace. The rules work only
  because they are evaluated by `thanos-ruler-user-workload`, which queries the
  platform querier. Anyone who copies this pattern into a plain Prometheus
  deployment needs to know that.
- **The platform Alertmanager has no receiver, so `monitoring/` adds one.** A
  firing alert used to reach the console's alert list, which nobody has open. The
  platform config's three receivers carry no integration, and the secret is
  CMO-owned. `monitoring/` now enables a user-workload Alertmanager and routes
  this namespace's alerts to a log sink (`alert-sink`), which was verified firing
  and resolved. A log sink is not a pager — see `STAGING.md`.

## The platform under this bundle is about to move

OpenShift AI **3.6.0** is GA in this cluster's catalog (`stable-3.6`, CSV created
2026-12-08), and the operator's approval policy is `Automatic` — so moving the
Subscription channel would start an upgrade with no gate. **[UPGRADE-3.6.md](UPGRADE-3.6.md)**
is the pre-flight for that: what moves, the eight ways it goes wrong on this
particular host (the card-surge trap first), the commands, the acceptance gates,
and why there is no supported rollback.

## Known gaps

These are why this is a staging starting point, not a finished install. The
maintained list, with status and the policies that go with it, is
**[STAGING.md](STAGING.md)**; this is the summary:

1. **Readiness is HTTP but not end-to-end.** It validates process + config, not
   the selector map or the upstream — see above. The scheduled Job covers that,
   `monitoring/` covers the Job, and both are now live and were seen to fire.
2. **Alerts are delivered, but to a log sink rather than a human.** The rules
   evaluate and fire, and the platform Alertmanager's receivers carry no
   integration at all (checked 2026-12-16). `monitoring/` therefore enables a
   user-workload Alertmanager and routes this namespace's alerts to an
   `AlertmanagerConfig` pointing at a log sink pod; a test alert was measured
   firing and resolving through it. That converts "delivered to nobody" into
   "delivered somewhere readable" — pointing `url` at a pager or relay is the
   remaining step, and it is one line.
3. **Access has moved off `kube:admin`, but it is still a bearer token on disk.**
   `ACCESS.md` documents the ServiceAccount replacement and the `htpasswd`
   identity, both run end to end on 2026-12-16. Nothing rotates automatically, and
   the OAuth login token lifetime is now 30 days cluster-wide (a leaked login token
   lives a month; ServiceAccount tokens are separate and uncapped by that policy).
   `~/.kube/config-rhgaudi3s2` remains `kube:admin` on purpose: it is the
   only identity that can patch the Namespace. `edit` also grants `pods/exec`
   inside `agma-spike` — unavoidable with the stock role, and confined to the
   demo's own pods.
4. **Two replicas of the accelerator model, one of everything else, and no
   PDBs.** The pair is throughput, not HA: one node, one failure domain, so a drain
   takes the `granite` path down. Every model change is still an outage — worse
   for the accelerator pair, whose rollout deadlocks on the surge (see
   `STAGING.md`, rollout policy).
5. **Images come from the cluster's own registry.** `praxis-ai-semantic` and
   `classify-shim` are built in-cluster (no Dockerfile in this repo for the
   gateway), so the digest in the overlay is only resolvable on a cluster whose
   registry holds those builds. A staging cluster needs a build+push step, and
   the digests change.
6. **`--max-num-seqs=16` is untested but now bounded.** It was never varied.
   What is measured (2026-12-16) is the throughput *at* 16: 27–31 rps sustained
   per accelerator replica, flat from 16 to 128 concurrent, and ~41 rps on the
   two-replica pair. Changing it here would still be a guess.
7. **The tuned overlay is opt-in.** `base/` alone runs the stock `auto` binding,
   which is what any other host should get until its own NUMA layout is checked.

## Finding that the config was in the wrong namespace

Worth recording, because it is the failure mode this directory exists to
prevent. The first render of this bundle had a `ConfigMap` with no namespace
(the generator was in `base/`, where nothing else carries one). `oc diff` then
resolved it against the *operator's current* namespace and reported a
difference in an unrelated namespace. Nothing was written — `diff` is read-only —
but `apply` would have put the gateway config in the wrong place and left the
mount empty. The generator now carries `namespace: agma-spike` explicitly.
