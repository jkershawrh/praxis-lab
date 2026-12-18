# Upgrading this cluster to OpenShift AI 3.6

**Status: not started.** Written 2026-12-18 against the live cluster, before
anything was touched. Every figure below was read from `rhgaudi3s2` on that date;
anything estimated says so.

Scope is the Red Hat OpenShift AI operator, `3.5.6` → `3.6.0`, and the operands
it owns. It is **not** a production procedure: this is one lab node with one
schedulable host, and the honest recovery story is "reinstall", not "roll back"
(§8). The OpenShift move that is *also* available is a separate decision (§2) —
do not take both in one window.

## 1. What is actually on offer

| Fact | Value |
|---|---|
| Our Subscription | `redhat-ods-operator/rhods-operator`, channel `stable-3.5`, CSV `rhods-operator.3.5.6`, state `AtLatestKnown` |
| Target | channel `stable-3.6` → CSV `rhods-operator.3.6.0` |
| Catalog entry created | `2026-12-08` (so ~10 days of field time) |
| Catalog default channel | `stable-3.x`, which now also resolves to `3.6.0` |
| Approval policy | **`installPlanApproval: Automatic`** |

That last row is the only one that changes the plan's shape: **switching the
channel starts the upgrade within minutes, with no gate.** Setting `Manual`
first (§6, step 1) is not tidiness — it is what turns "decide the window later"
into a true statement. Without it, the window is the moment you patch the
channel.

Nothing here drifts by itself: we are pinned to `stable-3.5`, so the catalog
moving to 3.6 changes nothing until we move.

## 2. There are two upgrades in front of you, not one

`oc adm upgrade` offers **5.0.4, 5.0.5, 5.0.6, 5.0.7**, and the channel list
includes **`stable-5.0`** — so the payload we are running (`5.0.0` on
`candidate-5.0`) is behind a released stream, not merely behind a candidate
stream.

That matters for the support claim. Red Hat's matrix for 3.6 says *OCP 4.20,
4.21, 4.22, 5.0*; it means a released 5.0, not a candidate nightly. Two clean
orders exist, and both are defensible:

1. **RHOAI first** (this document): one variable at a time, and the RHOAI
   upgrade is the one with a deadline (OGX, §4).
2. **OCP first** (`stable-5.0` → 5.0.7, reboot, steady, then RHOAI): gets us onto
   the supported payload before asking 3.6 to run on a pre-release one.

What is not defensible is doing both in one window and then trying to attribute
a failure. If the group is using the cluster this week, order 1 is the smaller
disruption; if they are not, order 2 makes every later claim stronger.

## 3. What moves

Component versions from the 3.5 and 3.6 columns of the supported-configurations
KB, with the ones that touch this cluster marked:

| Component | 3.5.6 | 3.6.0 | Touches us |
|---|---|---|---|
| Red Hat AI Inference (vLLM) | 3.5.0 | **3.6.0** (RHEL 9.8 base) | **yes** — all 8 model pods re-pull and restart |
| KServe | 0.19.0 | **0.21.0** | **yes** — two minors of controller over 10 objects in `ai-models` |
| llm-d-router | 0.10.0 | **1.0.0** | **yes** — `bakeoff-llm-d-sc` is in this path |
| OGX operator / OGX | 0.13.0 / 1.2.1 | **0.17.2 / 1.4.1** | **yes** — we run `ogx: Managed` |
| **Model as a Service** | **0.2.0** | **0.2.0** | **no change** |
| Feature Store (Feast) | 0.65.0 | 0.67.0 | no |
| MLflow | 3.14.0 | 3.17.0 | no |
| KubeRay | 1.4.2 | 1.7.1 | no |
| Kubeflow Trainer v2 | 2.1.0 | 2.3.0 | no |
| Kubeflow Training Operator v1 | 1.9.0 (Deprecated) | removed | no — already `Removed` |

The single most useful row is the one that does not move. **MaaS stays at
0.2.0**, which is the component the whole demo depends on: the gateway objects,
`maas-api`'s `/internal/v1/api-keys/validate` and
`/internal/v1/subscriptions/select`, and the `maas-api-key` credential our
overlay injects. The demo's risk is therefore concentrated in the *inference*
layer, not in the auth/routing layer it was built on.

## 4. Why 3.5 is the branch with a clock on it

From the same KB, footnote 4: OGX is supported through the **Full Support phase
of 3.5 only**, which ends **2027-03-29**; after that, anyone needing OGX must be
on 3.6 or later. We run `ogx: Managed`. So this upgrade is not only
"3.6 looks nice" — it is the supported direction for a component we have
enabled, and the clock is about three months.

## 5. What can go wrong here, ranked

Each item is specific to this cluster, not generic upgrade advice.

1. **The card roll — this is the one that will bite.** Five Gaudi-backed pods
   hold **6 of 8 cards**, so the whole cluster has **2 free cards**, and the
   surge budget is per deployment, not per cluster. `LLMInferenceService` exposes
   no `strategy` field, so each GPU deployment surges to `maxSurge: 25%` and
   *waits* for a card: the 14B pair would want a third pod, and the three
   single-replica 30B/vl models would each want a second. Three such rollouts
   overlapping is already more surge pods than there are cards, which is exactly
   the measured failure mode in `STAGING.md` "Rollout policy (no-surge)": old and
   new `Pending` together until pods are deleted by hand — **~6.5 minutes with no
   `granite` path** on 2026-12-16. So expect to do the delete-the-old-pod dance
   during this window, and plan for it rather than discovering it. Two of the
   eight models (`qwen25-3b`, `granite-31-8b-cpu`) are CPU-only and roll for
   free against the ~50 free cores.
2. **Disk.** `/var` has **240 GB free at 74% used**, on the only node. 3.6 pulls
   RHEL 9.8-based images for every runtime plus KServe 0.21 and the operator.
   Fine — but assert a floor before starting (§6) and watch it, because "image
   pull failed on the only node" is a bad way to learn the number.
3. **The auth stack moves under the idle-500.** We have `rhcl-operator 1.4.3`,
   `authorino-operator 1.4.3`, `limitador 1.4.2`, `servicemesh 3.4.2`. The 3.6
   operator updates its dependencies, and Authorino's pooled connection to
   `maas-api` is precisely the mechanism in
   `overlays/rhgaudi3s2/evidence/2026-12-18-idle-500-root-cause.md`. The residual
   rate must be re-measured afterwards, and the evidence file must be dated as
   "measured on 3.5.6" or it will be quoted as if it were current.
4. **OGX 1.4.1 with no Postgres.** The KB says PostgreSQL 14+ is required for
   *all* OGX deployments since 3.5, and this cluster has no OGX database (the
   only Postgres instances are MaaS, model-catalog, Keycloak and search). OGX
   reports `Ready` today anyway; a stricter 1.4.1 may not. `OGXReady` going
   `False` is a plausible, non-fatal outcome — know it in advance so it is not
   mistaken for a broken upgrade.
5. **New components defaulting on.** 3.6 GA adds an MCP server (1.1) and a batch
   gateway. We currently show `MCPLifecycleOperatorReady=False (Removed)` and
   `BatchGatewayReady=False (Removed)`. `mcplifecycleoperator` exists as a v2
   component field, so pin it to `Removed` *before* the upgrade; `batchgateway`
   is not a component field in 3.5's CRD, so it can only be checked once the new
   operator is running — watch the first few minutes and set it back if it flips.
6. **llm-d 1.0 needs the Leader Worker Set operator**, which is **not installed**
   here. `KserveLLMInferenceServiceWideEPDependencies` is already
   `False/PreConditionFailed` today. Expect that condition to stay false, and
   treat any `bakeoff-llm-d-sc` change as unexplained until LWS is installed.
7. **The DSC is `v2`, and `trainingoperator` disappears.** The live DSC is
   `datasciencecluster.opendatahub.io/v2`; `trainingoperator` is a valid v2 field
   today (`Removed`) and gone in 3.6. A stale key is ignored by a CRD with field
   pruning, so this is cosmetic — but it means "our DSC applies cleanly" is not a
   gate you can use afterwards.
8. **No supported downgrade** (§8), on a single node with no failover.

Two things that are *not* risks, checked rather than assumed:

- **API keys survive.** `maas-db` mounts PVC `maas-db-data` (5 Gi, `nfs-storage`,
  `Bound`, 7 d), so the gateway keys live on storage, not in an `emptyDir`.
- **The models are rebuildable.** Every `LLMInferenceService`/`InferenceService`
  in `ai-models` is in git under `overlays/rhgaudi3s2/models-*.yaml` — 10
  objects, all declarative.

## 6. Pre-flight

Run all of this with nothing on fire. Steps 1 and 2 remove the two ways this
goes wrong silently.

```sh
export KUBECONFIG=$HOME/.kube/config-rhgaudi3s2
STAMP=$(date -u +%Y%m%dT%H%MZ); B=~/praxis-upgrade/$STAMP; mkdir -p "$B"

# 0. Baseline: what we are leaving, and that it is healthy right now.
oc get clusterversion version -o yaml                     > "$B/ocp.yaml"
oc get sub -n redhat-ods-operator rhods-operator -o yaml  > "$B/sub.yaml"
oc get csv -n redhat-ods-operator -o yaml                 > "$B/csv.yaml"
oc get dsc default-dsc -o yaml                            > "$B/dsc.yaml"
oc get dsci default-dsci -o yaml                          > "$B/dsci.yaml"
oc get llmisvc,isvc,servingruntime -n ai-models -o yaml   > "$B/models.yaml"
oc get pvc -A -o yaml                                     > "$B/pvc.yaml"
oc get secret -n agma-spike maas-api-key -o yaml          > "$B/maas-api-key.yaml"
oc -n redhat-ai-gateway-infra get secret \
  maas-db-config maas-db-credentials -o yaml              > "$B/maas-db-secrets.yaml"
oc -n agma-spike create job --from=cronjob/praxis-e2e \
  "praxis-preupgrade-$(date +%s)"                         # expect: OK: 5 of 5
```

`maas-api-key` is referenced by `base/praxis-single.yaml` but is **not** in git —
that export is the only copy of it outside the cluster.

```sh
# 1. Turn off the automatic approval. Without this, the next patch starts the upgrade.
oc -n redhat-ods-operator patch sub rhods-operator --type=merge \
  -p '{"spec":{"installPlanApproval":"Manual"}}'

# 2. Pin the component that 3.6 would otherwise add.
oc patch dsc default-dsc --type=merge \
  -p '{"spec":{"components":{"mcplifecycleoperator":{"managementState":"Removed"}}}}'

# 3. Stop the keepalive: it must not pollute the post-upgrade baseline,
#    and a failed tick during the roll adds noise to an already noisy window.
oc -n agma-spike scale deploy/praxis-keepalive --replicas=0
oc -n agma-spike get deploy praxis-keepalive    # expect 0/0

# 4. Floors, asserted rather than eyeballed.
oc describe node | grep 'habana.ai/gaudi'       # expect capacity 6 used, 2 free
oc debug node/$(oc get node -o name | cut -d/ -f2) -- \
  chroot /host df -h /var                        # refuse to start under ~150G free
```

Also worth deciding here, not mid-flight: **what counts as a failed upgrade**
for you. The gate I would use is "any model `Pending` for more than 15 minutes,
or `ComponentsReady` still `False` after 60". Pick a number before you need it.

## 7. The switch

```sh
oc -n redhat-ods-operator patch sub rhods-operator --type=merge \
  -p '{"spec":{"channel":"stable-3.6"}}'

oc -n redhat-ods-operator get installplan          # a new plan appears, unapproved
oc -n redhat-ods-operator patch installplan <install-xxxxx> --type=merge \
  -p '{"spec":{"approved":true}}'
```

Then watch four things, in this order:

```sh
oc -n redhat-ods-operator get csv -w
oc get dsc default-dsc -o jsonpath='{range .status.conditions[*]}{.type}={.status} {.reason}{"\n"}{end}'
oc -n ai-models get pods -w
oc describe node | grep 'habana.ai/gaudi'
```

`rhods-operator.3.6.0` reaching `Succeeded` is not the end — the operator then
rolls KServe, the runtimes, OGX and the gateway dependencies. The interesting
stretch is after the CSV, when cards start trading places.

When a GPU pod goes `Pending` while its old pod is still serving, the rollout is
waiting on a card that does not exist — that is §5.1, not a broken image. Delete
the old pod to release it, per the "Rollout policy (no-surge)" dance in
`STAGING.md`. Do it deliberately, one model at a time, and prefer the model whose
traffic you can afford to lose; `qwen3-14b` carries MEDIUM and COMPLEX, so it
goes last.

## 8. Rollback: what is true

- Setting the channel back to `stable-3.5` will install `3.5.6` again. That is
  **not a rollback**: the 3.6 operator will already have rewritten CRDs, defaulted
  fields and rolled operands. RHOAI does not support downgrades, and this note
  will not pretend otherwise.
- There is no second node to fail over to, so "roll back" in practice means
  **rebuild**: reinstall the operator, then re-apply
  `oc apply -k demo/install/overlays/rhgaudi3s2` and the model overlays from git.
  Everything the demo owns is in git; the two things that are not are the
  `maas-api-key` secret and the `maas-db` PVC contents, both exported above.
- The `maas-db-data` PVC is on `nfs-storage`, so keys survive a rebuild of the
  namespace — provided the PVC is not deleted.

## 9. Accepting the result

Do not accept on "the pods came back". In order:

1. `oc get csv -n redhat-ods-operator` → `rhods-operator.3.6.0  Succeeded`.
2. DSC: `Ready`, `ComponentsReady`, `ModelsAsAServiceReady`, `AIGatewayReady`
   all `True`. `KserveLLMInferenceServiceWideEPDependencies` may stay `False`
   (§5.6); anything else `False` is a finding.
3. `oc -n ai-models get deploy` → every model `1/1`, `qwen3-14b` `2/2`, and
   **6 of 8 cards** allocated. Fewer than 6 means something did not come back.
4. Canary twice, 10 minutes apart: `OK: 5 of 5 routed as configured`.
5. The 512-request burst per `demo/SCALE-TESTS.md`, expecting **512/512**
   labelled with the usual `chars=25` subtraction now moot (keepalive is at 0).
6. The idle probe from `evidence/2026-12-17-idle-probe-manifest.yaml`, **with the
   keepalive still at 0** — that is the whole point of stopping it.

Then, and only then, `scale deploy/praxis-keepalive --replicas=1`.

## 10. Re-baselining the numbers we publish

The upgrade invalidates nothing in git, but it dates it. Specifically:

- `evidence/2026-12-18-idle-500-root-cause.md` is a measurement **on 3.5.6**. Add
  a one-line header when 3.6 lands, or the next reader will quote it as current.
- The mitigation's residual is understated in `STAGING.md` item 1, which still
  carries the early "0 non-200 ticks in 150 tries". The longer window says
  **4 failed first attempts in 474 ticks (0.84%)**, all repaired by the immediate
  retry, plus **1 real canary failure in 62 user-shaped requests**. That
  correction should land whether or not 3.6 is installed, and the pre-upgrade
  figure should be recorded before the channel moves, so the comparison across
  the upgrade is possible at all.

## 11. Cost, honestly estimated

- Operator + operand rollout: **45–90 minutes** of churn on one node, most of it
  image pull and the five-pod card roll. Not measured on this cluster — no
  previous RHOAI upgrade here to measure from — but the *floor* is measured: a
  single 14B rollout against zero free cards cost **6.5 minutes** of no `granite`
  on 2026-12-16 (§5.1), and there are five GPU models to move.
- Model unavailability is not all-at-once, but expect the 2-card surge slot to be
  gone for the duration, and one model at a time to be restarting.
- The demo is down for a user for as long as their model is rolling; the gateway
  keeps answering (MaaS is unchanged) but a request routed to a restarting
  backend is an error, not a queue.

## 12. Open questions this document cannot answer

1. **What RHCL/Authorino version 3.6.0 actually pins.** The CSV is not installed,
   so the catalog cannot tell us; the dependency versions become visible only in
   the new operator's `relatedImages` after approval. This decides §5.3.
2. **Whether `batchgateway` defaults to `Removed`** in 3.6 when the field is
   unset on an upgraded DSC (§5.5).
3. **Whether a 3.6 vLLM Gaudi image needs the same per-card memory** as 3.5's.
   If a runtime change raises the floor, the 2-card surge slot may stop being
   enough to roll the 14B.
4. **Whether OCP 5.0.7 is a prerequisite in practice** — supported on paper at
   5.0.0, untested here (§2).
