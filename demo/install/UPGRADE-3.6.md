# Upgrading this cluster to OpenShift AI 3.6

**Status: not started.** Written 2026-12-18 against the live cluster, before
anything was touched. Every figure below was read from `rhgaudi3s2` on that date;
anything estimated says so.

Scope is the Red Hat OpenShift AI operator, `3.5.6` → `3.6.0`, and the operands
it owns. It is **not** a production procedure: this is one lab node with one
schedulable host, and the honest recovery story is "reinstall", not "roll back"
(§8). The OpenShift move that is *also* available is a separate decision (§2) —
do not take both in one window.

## 0. Revision 2 (same day): the MaaS upgrade guide changes the plan

The first draft of this document was written from the RHOAI supported-
configurations KB and the release notes. It then turned up that the MaaS
project publishes its own **upgrade-to-3.6** guide
(`opendatahub-io/models-as-a-service`, `docs/content/migration/upgrade-to-3.6.md`),
and three of its facts are not in the KB at all:

1. **RHCL 1.5.1 or later is a prerequisite.** RHOAI 3.6 requires Red Hat
   Connectivity Link ≥ 1.5.1, and "the default `stable` OLM channel installs
   RHCL 1.4.x". We are on `rhcl-operator.v1.4.3` from `stable`; a `stable-1.5`
   channel offers **v1.5.2**. So the upgrade has a prerequisite operator move
   that this document originally did not contain — and it is in the *same*
   stack as the idle-500 (§5.3).
2. **The MaaS data plane is replaced, not merely upgraded.** "Praxis ExtProc is
   now enabled automatically when you upgrade to Red Hat OpenShift AI 3.6,
   replacing the legacy inference payload processing." The version number stays
   `0.2.0`; the thing that actually handles request bodies does not (§3.1).
3. **Our tenant's migration can be *blocked*.** The controller only auto-migrates
   a `payload-processing-plugins` ConfigMap it recognizes. Ours is **not** any of
   the three documented shapes (§3.2), so the expected outcome is
   `MaasTenantConfig Ready=False` with
   `maas.opendatahub.io/payload-processing-migration=blocked` — legacy IPP keeps
   serving, and a known issue applies (§5.9).

Two further facts, both of which make tonight's window the right call rather
than a hopeful one:

- The project **explicitly recommends a short maintenance window** for 3.5 → 3.6,
  because rate-limit identity is rewritten under live subscriptions and can fail
  open mid-migration. Separately, the first reconcile rewrites the
  `payload-processing` EnvoyFilter, which rebuilds the gateway listener once and
  "cuts requests still open after the drain (about 45 s)".
- **Existing subscriptions are grandfathered.** Ours (`maas-metered`,
  `maas-unlimited`, both 7 d old) keep `selected_subscription_key` and their live
  Limitador counters. Only subscriptions *created after* the upgrade get the new
  short IDs and a fresh counter. That is the best-case version of the rate-limit
  change for a demo that cannot afford its quota to reset mid-show.

§3, §5, §6, §9 and §12 below are amended accordingly.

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
| **Model as a Service** | **0.2.0** | **0.2.0** | **the version does not move; the data plane does — §3.1** |
| Feature Store (Feast) | 0.65.0 | 0.67.0 | no |
| MLflow | 3.14.0 | 3.17.0 | no |
| KubeRay | 1.4.2 | 1.7.1 | no |
| Kubeflow Trainer v2 | 2.1.0 | 2.3.0 | no |
| Kubeflow Training Operator v1 | 1.9.0 (Deprecated) | removed | no — already `Removed` |

The single most misleading row is the one that does not move. **MaaS stays at
`0.2.0`** — so the *API surface* the demo depends on is stable: the gateway
objects, `maas-api`'s `/internal/v1/api-keys/validate` and
`/internal/v1/subscriptions/select`, and the `maas-api-key` credential our
overlay injects. But the version number is not the whole story in 3.6, and the
next two sections are why.

### 3.1 The request path changes even though the version does not

From the 3.6 what's-new: **"Praxis ExtProc is now enabled automatically when you
upgrade to Red Hat OpenShift AI 3.6, replacing the legacy inference payload
processing."** The legacy processor is the Go **IPP** serving
`ext_proc payload-pre-processing` and `ext_proc payload-processing`, configured
by the `llm-d.ai/v1alpha1 PayloadProcessorConfig` in
`openshift-ingress/payload-processing-plugins`. On upgrade, `maas-controller`
migrates a tenant to a per-tenant **Praxis ExtProc** manifest and deletes the IPP
resources.

Three consequences for claims already written down in this repo:

- The stage that turns the request `model` field into `X-Gateway-Model-Name`
  (`body-field-to-header`) is part of the IPP config. Body-based routing does not
  disappear — Praxis does it natively — but it is a different implementation, and
  the red-team result "the caller cannot choose the branch" was measured against
  the IPP one (`evidence/2026-12-17-redteam-sweep.md`). Re-run it after the
  upgrade; it is a 31-request sweep, not a rewrite.
- The `ext_authz` → Authorino → `maas-api` leg, which is where the idle-500
  lives, stays in Envoy. So the upgrade does **not** fix the idle-500 by
  construction — but RHCL 1.5 replaces Authorino underneath it, and the residual
  rate must be re-measured rather than assumed either way (§5.3).
- Praxis ExtProc is what the roadmap calls the *Envoy-side* half of the story.
  The Rust-native data plane that removes `ext_proc` altogether is 3.7 (§4a).

### 3.2 The migration is gated on a ConfigMap we have customized

`maas-controller` inspects the live `payload-processing-plugins` ConfigMap
**before** deleting IPP resources. It proceeds only for three recognized
fingerprints: the exact product default, that default plus response
`api-translation`, or the earlier ODH 3.5.0 default. Anything else —
"unknown or customized" — **blocks** the migration.

What this cluster actually has (`openshift-ingress/payload-processing-plugins`,
created 2026-12-11, owner `Config/default`):

- annotation **`opendatahub.io/managed: "false"`** — i.e. taken out of controller
  management, the same annotation the MaaS guide calls out as a 3.5 workaround
  that should be removed *during* the upgrade;
- two hand-named keys, `custom-ipp-config.yaml` and
  `custom-pre-processing-ipp-config.yaml`;
- a pre-processing chain with a **`body-field-to-header`** plugin no documented
  default contains, and an empty `response:` chain with a comment explaining why.

So the expected outcome is **blocked**, which is not a failure but is not "done"
either: `MaasTenantConfig` goes `Ready=False` naming the force annotation, the
legacy IPP keeps serving, and — the part that matters — a blocked tenant's
payload processor is **not tenant-scoped**, so it also acts on other tenants'
`ExternalModel`s (new ones `403` for a few minutes; a reused model name can `500`
someone else's model).

The two escape routes, both requiring a decision before the window:

1. **Restore the fingerprint.** Back the ConfigMap up, remove the
   `managed: "false"` annotation and our custom keys, let the controller write its
   own default, then upgrade. Cleanest migration, and it deletes the customization
   we currently depend on — so the red-team sweep has to be re-read as "measured
   with a config we no longer run".
2. **Force it.** Back the ConfigMap up first (the controller does not keep the
   previous data), then
   `kubectl annotate maastenantconfig default-tenant -n models-as-a-service maas.opendatahub.io/force-payload-processing-migration=true --overwrite`.
   The customized ConfigMap is replaced with the Praxis plugins schema; anything
   still needed must be re-applied in the new shape.

One piece of good news, checked: **there are no `ExternalModel` objects at all**
— neither `externalmodels.maas.opendatahub.io` nor
`externalmodels.inference.opendatahub.io` returns anything — so the compatibility
check that blocks on unsupported provider bindings has nothing to reject. The
blocker here is the fingerprint, not a model binding. (It also means the 3.6+
admission webhook that rejects *new* legacy `ExternalModel`s costs us nothing.)

## 4. Why 3.5 is the branch with a clock on it

From the same KB, footnote 4: OGX is supported through the **Full Support phase
of 3.5 only**, which ends **2027-03-29**; after that, anyone needing OGX must be
on 3.6 or later. We run `ogx: Managed`. So this upgrade is not only
"3.6 looks nice" — it is the supported direction for a component we have
enabled, and the clock is about three months.

## 4a. Where Praxis actually is: 3.6 vs 3.7

Worth stating plainly, because "is Praxis in 3.6?" has two different answers for
two different things, and the docs use four different status words.

**In 3.6 it is already on your request path, but it is not the product yet.**

- **MaaS data plane — shipped, automatic.** Praxis **ExtProc** replaces the IPP
  when the tenant migrates (§3.1). This is not opt-in and not tagged preview in
  the what's-new; it is the new default path for MaaS.
- **Standalone Praxis Responses API — Technology Preview.** Explicitly separated
  from MaaS, with no MaaS authn/authz or token enforcement (Red Hat AI 3.6 blog,
  2026-12-09).
- **OGX deployed behind Praxis — Developer Preview only** (`develop-con_ogx_on_praxis`,
  RHOAI 3.6 docs: "Using Praxis in your OGX deployment is a Developer Preview
  only feature"). This is the `OGXServer` path that overlaps with our hand-rolled
  `agma-spike/praxis-single` + `qs-factory` deployments — overlapping in *shape*,
  not in namespace or image, so nothing collides on upgrade; it is an option,
  not a replacement.
- Roadmap wording (Q4 2026 deck): "**Praxis Preview**: a standalone Rust-based AI
  proxy for evaluation alongside the existing Envoy-based MaaS gateway".

**3.7 (Q1 2027) is where Praxis becomes the gateway.**

- Roadmap summary, Inference row, RHOAI 3.7 column: "**Praxis-based AI Gateway
  (GA)**".
- The 3.7 detail slide: "Standalone Praxis: **move AI processing out of
  Envoy/ext_proc**. Existing deployments transition through Envoy → Praxis";
  "Native policy enforcement: PPE authentication and authorization, plus request
  and weighted-token limits required by MaaS, **removing the external RHCL
  enforcement dependency**"; "MaaS integration: evolve MaaS APIs to configure
  Praxis through the Core Praxis API, including KServe LLMInferenceService
  integration".
- And, directly relevant to this repo: 3.7 "What's Next" includes "**Semantic
  routing Developer Preview: demonstrate intelligent model selection using
  llm-d-sc**" — the thing `demo/` builds by hand becomes a product feature.

So the honest framing: **3.6 gives us Praxis as Envoy's `ext_proc` and calls it
the bridge; 3.7 is the release that removes Envoy and RHCL from the path.** The
upgrade tonight is worth doing for the OGX clock (§4) and for staying on the
supported side of that transition — not because it makes our routing architecture
obsolete, and not because it makes the Praxis work in `agma-spike` redundant.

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
3. **RHCL has to move first, and it is the stack the idle-500 lives in.**
   RHOAI 3.6 *requires* Red Hat Connectivity Link **≥ 1.5.1**, and the `stable`
   channel it installs from gives 1.4.x. We are on `rhcl-operator.v1.4.3`
   (`authorino-operator.v1.4.3`, `limitador-operator.v1.4.2`,
   `servicemeshoperator3.v3.4.2`), and `stable-1.5` offers **v1.5.2** — so this is
   a second channel move that the upgrade needs, done *by us*, before the RHOAI
   channel switch. Do not take 1.5.0: the MaaS guide records that on RHCL 1.5.0
   the gateway closes every request still open after ~45 s. Authorino's pooled
   connection to `maas-api` is precisely the mechanism in
   `overlays/rhgaudi3s2/evidence/2026-12-18-idle-500-root-cause.md`, so the
   0.84 % residual is measured on a stack that stops existing tonight. Re-measure
   it afterwards, and date the evidence file "measured on 3.5.6 / RHCL 1.4.3" or
   it will be quoted as if it were current.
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

Two more, added in revision 2. They are numbered last but **9 outranks
everything above it in probability, and 10 in blast radius**:

9. **The payload-processor migration may be blocked, and that is the most likely
   single outcome tonight.** Our `payload-processing-plugins` ConfigMap is
   `managed: "false"` with `custom-*` keys and a plugin chain that matches none
   of the three documented defaults, so the controller should refuse to infer
   Praxis behavior (§3.2). The result is not an outage: `MaasTenantConfig`
   `Ready=False`, legacy IPP keeps serving the tenant. It is a *stuck* upgrade
   state that needs a decision, so decide it before the window rather than
   discovering it in it.
10. **While blocked, the payload processor is not tenant-scoped.** The MaaS guide
    records this as a known issue: the leftover IPP also acts on other tenants'
    `ExternalModel`s — new ones can `403` for a few minutes, and a reused model
    name can make another tenant's model return `500`. We have no `ExternalModel`
    objects today, so the exposure is theoretical here; if one gets added between
    now and the window, re-read this.

Two things that are *not* risks, checked rather than assumed:

- **API keys survive.** `maas-db` mounts PVC `maas-db-data` (5 Gi, `nfs-storage`,
  `Bound`, 7 d), so the gateway keys live on storage, not in an `emptyDir`.
- **The models are rebuildable.** Every `LLMInferenceService`/`InferenceService`
  in `ai-models` is in git under `overlays/rhgaudi3s2/models-*.yaml` — 10
  objects, all declarative.
- **Our subscriptions keep their quotas.** Both (`maas-metered`,
  `maas-unlimited`) predate the upgrade, so they stay on
  `selected_subscription_key` and their Limitador counters are not reset. Only
  subscriptions created *after* 3.6 is running start at zero on short IDs.

## 6. Pre-flight

Run all of this with nothing on fire. The order matters: the **baseline has to be
measured before RHCL moves**, or there is nothing to compare against (§5.3), and
the ConfigMap decision has to be made **before** the window, not in it (§3.2).

```sh
export KUBECONFIG=$HOME/.kube/config-rhgaudi3s2
STAMP=$(date -u +%Y%m%dT%H%MZ); B=~/praxis-upgrade/$STAMP; mkdir -p "$B"

# 0. Export what we are leaving. Several of these have no copy outside the cluster.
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

# 0b. The MaaS data plane, which 3.6 will rewrite or refuse to rewrite.
oc -n openshift-ingress get cm payload-processing-plugins -o yaml \
                                                          > "$B/plugins-configmap.yaml"
oc get maastenantconfigs -A -o yaml                       > "$B/tenantconfig.yaml"
oc get maassubscriptions -A -o yaml                       > "$B/subscriptions.yaml"
oc get maasmodelrefs,maasauthpolicies -A -o yaml          > "$B/maasrefs.yaml"
oc get sub -A -o custom-columns='NS:.metadata.namespace,NAME:.metadata.name,CHANNEL:.spec.channel,CSV:.status.installedCSV' \
  | grep -Ei 'rhcl|authorino|limitador'                   > "$B/rhcl-before.txt"
```

`maas-api-key` is referenced by `base/praxis-single.yaml` but is **not** in git —
that export is the only copy of it outside the cluster. The plugins ConfigMap is
the same kind of artefact: the controller deletes it during a successful
migration and does not retain the previous data.

```sh
# 1. Stop the keepalive first: the baseline is worthless with it running.
oc -n agma-spike scale deploy/praxis-keepalive --replicas=0
oc -n agma-spike get deploy praxis-keepalive          # expect 0/0

# 2. Measure the pre-upgrade numbers now, because RHCL 1.5 invalidates them.
#    - idle probe: overlays/rhgaudi3s2/evidence/2026-12-17-idle-probe-manifest.yaml
#      expect the 23-byte `Internal Server Error.` at some rate; record it
#    - canary x2, 10 min apart: expect `OK: 5 of 5`
#    - the 512 burst per demo/SCALE-TESTS.md: expect 512/512 labelled
oc -n agma-spike create job --from=cronjob/praxis-e2e \
  "praxis-preupgrade-$(date +%s)"                     # expect: OK: 5 of 5
```

Then, still before anything is approved:

```sh
# 3. Turn off the automatic approval. Without this, the next patch starts the upgrade.
oc -n redhat-ods-operator patch sub rhods-operator --type=merge \
  -p '{"spec":{"installPlanApproval":"Manual"}}'

# 4. Prerequisite: RHCL >= 1.5.1. stable gives 1.4.x; 1.5.0 has the 45 s cut-off bug.
oc -n openshift-operators patch sub rhcl-operator --type=merge \
  -p '{"spec":{"channel":"stable-1.5"}}'
oc -n openshift-operators get installplan             # approve the v1.5.2 plan
#    then verify authorino/limitador came back and re-run the canary once

# 5. Pin the component that 3.6 would otherwise add.
oc patch dsc default-dsc --type=merge \
  -p '{"spec":{"components":{"mcplifecycleoperator":{"managementState":"Removed"}}}}'

# 6. Floors, asserted rather than eyeballed.
oc describe node | grep 'habana.ai/gaudi'       # expect capacity 6 used, 2 free
oc debug node/$(oc get node -o name | cut -d/ -f2) -- \
  chroot /host df -h /var                        # refuse to start under ~150G free
```

Step 4 is the one that is easy to skip and expensive to skip: an upgrade that
wants RHCL 1.5.1 while the cluster runs 1.4.3 is exactly the combination the MaaS
guide says to avoid.

Two decisions to make here, not mid-flight:

- **The payload processor** (§3.2): restore the recognized ConfigMap fingerprint,
  or plan to force the migration with the annotation. Pick one now and write down
  why, because the blocked state looks like a broken upgrade if nobody expected it.
- **What counts as a failed upgrade** for you. The gate I would use is "any model
  `Pending` for more than 15 minutes, or `ComponentsReady` still `False` after
  60". Pick a number before you need it.

## 7. The switch

```sh
oc -n redhat-ods-operator patch sub rhods-operator --type=merge \
  -p '{"spec":{"channel":"stable-3.6"}}'

oc -n redhat-ods-operator get installplan          # a new plan appears, unapproved
oc -n redhat-ods-operator patch installplan <install-xxxxx> --type=merge \
  -p '{"spec":{"approved":true}}'
```

Then watch five things, in this order:

```sh
oc -n redhat-ods-operator get csv -w
oc get dsc default-dsc -o jsonpath='{range .status.conditions[*]}{.type}={.status} {.reason}{"\n"}{end}'
oc get maastenantconfigs -A -o yaml            # ready? blocked annotation? §3.2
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
3. **The MaaS data plane is on Praxis, or explicitly blocked.** Either
   `MaasTenantConfig default-tenant` is `Ready=True` and the payload processor is
   the Praxis one, or it is `Ready=False` with
   `maas.opendatahub.io/payload-processing-migration=blocked` and you know
   *why* (§3.2). A tenant still on IPP with nobody having decided that is the
   failure this gate exists to catch.
4. `oc -n ai-models get deploy` → every model `1/1`, `qwen3-14b` `2/2`, and
   **6 of 8 cards** allocated. Fewer than 6 means something did not come back.
5. Canary twice, 10 minutes apart: `OK: 5 of 5 routed as configured`.
6. The 512-request burst per `demo/SCALE-TESTS.md`, expecting **512/512**
   labelled with the usual `chars=25` subtraction now moot (keepalive is at 0).
7. The idle probe from `evidence/2026-12-17-idle-probe-manifest.yaml`, **with the
   keepalive still at 0** — that is the whole point of stopping it.
8. The red-team sweep from `evidence/2026-12-17-redteam-sweep.md`, because the
   stage that produces `X-Gateway-Model-Name` changed implementation (§3.1). The
   claim to re-prove is "the caller cannot choose the branch", not every number
   in that file.

Then, and only then, `scale deploy/praxis-keepalive --replicas=1`.

## 10. Re-baselining the numbers we publish

The upgrade invalidates nothing in git, but it dates it. Specifically:

- `evidence/2026-12-18-idle-500-root-cause.md` is a measurement **on 3.5.6 with
  RHCL 1.4.3**. Add a one-line header when 3.6 lands, or the next reader will
  quote it as current. The mechanism it describes (Authorino's pooled connection
  to `maas-api`) may or may not survive the RHCL 1.5 hop — that is exactly the
  open question the post-upgrade probe answers.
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
  keeps answering — but a request routed to a restarting backend is an error, not
  a queue, and the MaaS guide's own `~45 s` drain on the EnvoyFilter rewrite is
  real. Plan the window as **RHCL roll + RHOAI roll + card roll**, not one number.

## 12. Open questions this document cannot answer

Answered in revision 2, kept here so the change is visible:

- ~~What RHCL/Authorino version 3.6.0 pins.~~ **Rhcl ≥ 1.5.1 is required, and we
  install it ourselves** (`stable-1.5` → v1.5.2). What is *still* unknown is
  whether the 1.5 Authorino changes the idle-500 mechanism or its rate.

Still open:

1. **Whether `batchgateway` defaults to `Removed`** in 3.6 when the field is
   unset on an upgraded DSC (§5.5).
2. **Whether a 3.6 vLLM Gaudi image needs the same per-card memory** as 3.5's.
   If a runtime change raises the floor, the 2-card surge slot may stop being
   enough to roll the 14B.
3. **Whether OCP 5.0.7 is a prerequisite in practice** — supported on paper at
   5.0.0, untested here (§2).
4. **Whether our customized plugins ConfigMap is really rejected**, or whether it
   happens to hit one of the three fingerprints by content. The names and the
   annotation say no; only the controller's `MaasTenantConfig` condition says for
   sure, and it says it after the window has started (§3.2).
5. **What Praxis ExtProc does with the `body-field-to-header` plugin we currently
   rely on** — whether an equivalent `X-Gateway-Model-Name` appears, or whether
   the header simply stops existing and the red-team result changes shape (§3.1).
