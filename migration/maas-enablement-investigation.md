# MaaS / AI-Gateway Enablement on rhgaudi3s2 — Read-Only Investigation

**Cluster:** https://api.rhgaudi3s2.fm2aihpcsed.com:6443
**Investigated:** 2026-12-11, read-only (no create/patch/delete/scale issued)
**RHOAI:** 3.5.5 (`DataScienceCluster/default-dsc` → `status.release.version: 3.5.5`, CSV `rhods-operator.3.5.5`)
**Investigation method:** live `oc` queries plus reading the operator's own install manifests at `/opt/manifests/aigateway` inside the `rhods-operator` pod (read-only `oc exec ... cat`).

---

## TL;DR — the headline correction

The premise carried into this investigation ("the DSC CRD has no `maas`/`aigateway` property") is **wrong for the v2 API in use on this cluster**.

- `datascienceclusters.datasciencecluster.opendatahub.io` **v2** (the storage version, and the version `default-dsc` is written in) has a **top-level `spec.components.aigateway`** with sub-fields `modelsAsAService` and `batchGateway`.
- The parent session's component list (`codeflare`, `datasciencepipelines`, `modelmeshserving`, `trainingoperator`, `workbenches`…) is the **v1** schema. v2 is the storage version and the version that matters; it has `aipipelines`, `ogx`, `mlflowoperator`, `sparkoperator`, `trainer`, `mcplifecycleoperator`, and `aigateway`.

So MaaS is **not** blocked by a missing API surface. It is switched off by an explicit `Removed` value, and the operator says so verbatim:

```
AIGatewayReady:          status=False reason=Removed msg=Module ManagementState is set to Removed
ModelsAsAServiceReady:   status=False reason=Removed msg=Submodule ManagementState is set to Removed
BatchGatewayReady:       status=False reason=Removed msg=Submodule ManagementState is set to Removed
```

**There is no feature-gate environment variable.** I grepped the entire `rhods-operator` container env for `ENABLE|FEATURE|GATEWAY|MAAS|ODH_|MODULE` and found only `RELATED_IMAGE_*` entries. The only gate is the DSC field.

**Also important:** `scripts.maas-ui` is a red herring. `redhat-ods-applications/maas-ui` is the **Dashboard's MaaS UI section**, owned by `components.platform.opendatahub.io/v1alpha1 Dashboard/default-dashboard`, image `odh-mod-arch-maas-rhel9`. Its presence is not evidence that MaaS is enabled.

---

## What is installed vs. missing

| Piece | State | Evidence |
|---|---|---|
| `DataScienceCluster/default-dsc` v2 with `spec.components.aigateway` | **PRESENT** | `oc explain datasciencecluster.spec.components.aigateway` resolves, VERSION v2 |
| `aigateway` component value | **`Removed`** (default, absent from CR) | `status.components.aigateway.managementState: Removed` |
| `GatewayConfig/default-gateway` (cluster-scoped) | **PRESENT, Ready** | `phase: Ready`, `domain: rh-ai.apps.rhgaudi3s2.fm2aihpcsed.com` |
| Gateway `openshift-ingress/data-science-gateway` | **PRESENT, Programmed** | owned by `GatewayConfig/default-gateway`; `Programmed=True` |
| `GatewayClass/data-science-gateway-class` | **PRESENT, Accepted** | controller `openshift.io/gateway-controller/v1` |
| Istio control plane for gateway class | **RUNNING** | `openshift-ingress/istiod-openshift-gateway` 1/1 |
| `Auth/auth` (services.platform.opendatahub.io) | **PRESENT, Ready** | `phase: Ready`, `allowedGroups: [system:authenticated]` |
| `ModelsAsService` **CRD** (`modelsasservices.components.platform.opendatahub.io`) | **PRESENT** (v1alpha1, Cluster) | `oc get crd` |
| `ModelsAsService` **instances** | **NONE** | `oc get modelsasservices.components.platform.opendatahub.io -A` → No resources found |
| `AIGateway` **CRD** (`aigateways.components.platform.opendatahub.io`) | **MISSING** | not in `oc get crd`; exists only as manifest `crd/bases/..._aigateways.yaml` |
| Deployment `ai-gateway-operator` | **MISSING** | `oc get deploy -A \| grep -iE 'ai-gateway\|payload'` → exit 1 |
| Deployment `maas-controller` | **MISSING** | `oc get deploy -A \| grep -i maas` → only `maas-ui` |
| Deployment `maas-api` | **MISSING** | same |
| Deployment `odh-ai-gateway-payload-processing` | **MISSING** | same |
| `maas.opendatahub.io` CRDs (Config/Tenant/AITenant/MaaSSubscription/MaaSModelRef/MaaSAuthPolicy/MaaSTenantConfig) | **MISSING** | not in `oc get crd` |
| `inference.opendatahub.io` CRDs (ExternalModel/ExternalProvider) | **MISSING** | not in `oc get crd` |
| `kuadrant-operator-controller-manager` | **RUNNING** | `openshift-operators` 1/1 |
| `authorino-operator`, `limitador-operator`, `dns-operator` | **RUNNING** | `openshift-operators` 1/1 each |
| `Kuadrant` CR | **MISSING** | `oc get kuadrant -A` → No resources found |
| `Authorino` / `Limitador` CRs | **MISSING** | both → No resources found |
| `APIProduct` / `APIKey` | **MISSING** | → No resources found |
| llm-d `InferencePool` | **PRESENT** (kv-ladder-bench) | `kv-ladder-router-inference-pool` |
| `LLMInferenceService/kv-ladder-router` | **PRESENT but not serving** | `Ready=False MinimumReplicasUnavailable` |
| `llmisvc-controller-manager` | **RUNNING** | `redhat-ods-applications` 1/1 |

---

## Path A — RHOAI-native (aigateway component → AI Gateway operator → MaaS controller)

### This is supported in 3.5.5. The evidence is the shipped install manifest tree.

`/opt/manifests/aigateway` inside the `rhods-operator` pod:

```
component_metadata.yaml
crd/bases/components.platform.opendatahub.io_aigateways.yaml
manifests/ai-gateway-operator/{base,overlays/{odh,rhoai}}
manifests/batchgateway/{base,crd,default,manager,overlays,rbac,samples}
manifests/maascontroller/{base,crd,default,infra-rbac,manager,monitoring,overlays,policies,rbac,webhook}
manager/manager.yaml
network-policy/  prometheus/  rbac/
```

`component_metadata.yaml` (literal):

```yaml
releases:
  - name: AI Gateway Operator
    version: v0.1.0
    repoUrl: https://github.com/opendatahub-io/ai-gateway-operator
  - name: Batch Gateway
    version: v0.3.0
    repoUrl: https://github.com/llm-d/llm-d-batch-gateway
  - name: Async Processor
    version: v0.7.4
    repoUrl: https://github.com/llm-d/llm-d-async
  - name: Model as a service
    version: v0.2.0
    repoUrl: https://github.com/opendatahub-io/models-as-a-service
  - name: AI Gateway Payload Processing
    version: v0.1.0
    repoUrl: https://github.com/opendatahub-io/ai-gateway-payload-processing
```

### The exact gating field

From `oc explain datasciencecluster.spec.components.aigateway.modelsAsAService` (VERSION v2):

> ModelsAsAService controls the Models as a Service sub-component.
> Note: the field uses "AsA" (modelsAsAService) intentionally — this matches the ai-gateway-operator CRD field name (spec.modelsAsAService).

The shipped `AIGateway` CRD documents the semantics unambiguously:

```yaml
modelsAsAService:
  description: ModelsAsAService controls the Models as a Service sub-component.
  properties:
    managementState:
      default: Removed
      description: ManagementState controls whether the maas-controller is deployed.
      enum: [Managed, Removed]
batchGateway:
  properties:
    managementState:
      default: Removed
      description: ManagementState controls whether the batch-gateway operator is deployed.
```

### The CR you would apply (one field, one object)

```yaml
apiVersion: datasciencecluster.opendatahub.io/v2
kind: DataScienceCluster
metadata:
  name: default-dsc
spec:
  components:
    kserve:
      managementState: Managed          # already Managed
    aigateway:
      managementState: Managed          # deploys the ai-gateway-operator
      modelsAsAService:
        managementState: Managed        # deploys maas-controller
```

**Do NOT try `spec.components.kserve.modelsAsService`.** That field is deprecated and carries a CEL rule that makes it one-way. Verified from the CRD:

```
rule: self.managementState != 'Managed' || (has(oldSelf.managementState) && oldSelf.managementState == 'Managed')
msg : modelsAsService is deprecated; cannot re-enable once Removed. Use spec.components.aigateway.modelsAsAService instead
```

`default-dsc` is already at `Removed`, so `Removed→Managed` on that path is **blocked by the API server**. The current `kserve` component CR does not even carry the field any more (`oc get kserve default-kserve` spec has no `modelsAsService`).

### What gets created, and where

- Operator: `ai-gateway-operator`. The `overlays/rhoai/kustomization.yaml` is literal:
  ```yaml
  namespace: redhat-ods-applications
  namePrefix: ai-gateway-
  ```
  base deployment is `name: operator`, so the rendered Deployment is `ai-gateway-operator` in `redhat-ods-applications`.
- `maas-controller` Deployment, from `manifests/maascontroller/manager/manager.yaml` (literal):
  ```yaml
  name: maas-controller
  namespace: opendatahub          # RHOAI substitutes its apps namespace
  env:
    GATEWAY_NAME: "maas-default-gateway"
    GATEWAY_NAMESPACE: "openshift-ingress"
    INFRA_NAMESPACE: "AUTO"        # comment: opendatahub → odh-ai-gateway-infra
    MAAS_SUBSCRIPTION_NAMESPACE: "models-as-a-service"
    AITENANT_NAMESPACE: "ai-tenants"
  args: --gateway-name=$(GATEWAY_NAME) --gateway-namespace=$(GATEWAY_NAMESPACE) --infra-namespace=$(INFRA_NAMESPACE) ...
  ```
  Images come from ConfigMap `maas-parameters` (`maas-api-image`, `maas-controller-image`, `payload-processing-image`, `maas-api-key-cleanup-image`, `usage-logs-tenancy-proxy-image`), mapped onto `RELATED_IMAGE_ODH_MAAS_API_IMAGE` / `RELATED_IMAGE_ODH_AI_GATEWAY_PAYLOAD_PROCESSING_IMAGE`.
- `Gateway` **`maas-default-gateway` in `openshift-ingress`** — this is the MaaS-facing gateway, distinct from the existing `data-science-gateway`. Confirmed absent today (`NotFound`).

### Preconditions Path A would need (and mostly already has)

- Kuadrant stack for the generated policies. `maas-controller` ships `TokenRateLimitPolicy` (`kuadrant.io/v1alpha1`) named `gateway-default-deny` targeting `kind: Gateway, name: maas-default-gateway`, and references a primary `AuthPolicy` `maas-gateway-auth`. The CRDs for both exist; the **operator** `maas-controller` does not exist. A `Kuadrant`/`Authorino`/`Limitador` instance is **not** created by Path A's manifests — see Path B.
- Note the cluster's `KserveLLMInferenceServiceWideEPDependencies` condition is already `False / PreConditionFailed / LeaderWorkerSet not installed`. That is unrelated to MaaS but will matter for wide-EP llm-d topologies.

---

## Path B — Kuadrant-first (Kuadrant CR + Authorino + Limitador + Gateway + HTTPRoute + APIProduct)

### The blocker is a missing `Kuadrant` CR, and the cluster says so literally

```
$ oc get authpolicy kv-ladder-gateway-authn -n kv-ladder-bench -o jsonpath='{.status}'
{"conditions":[
  {"type":"Accepted","status":"True","reason":"Accepted","message":"AuthPolicy has been accepted"},
  {"type":"Enforced","status":"False","reason":"MissingResource",
   "message":"kuadrant is not installed, please create resource"}]}
```

That AuthPolicy is not hand-written — it is generated by `odh-model-controller` (`app.kubernetes.io/managed-by: odh-model-controller`, owner `Gateway/kv-ladder-gateway`) and contains a full MaaS-shaped authn/authz design (`kubernetesTokenReview` on `https://kubernetes.default.svc`, `x-maas-user` / `x-maas-groups` header overrides, `kubernetesSubjectAccessReview` against `serving.kserve.io`). So the operator already emits the policy; only enforcement is missing.

### Verified `Kuadrant` CRD surface

- `kuadrants.kuadrant.io`, **v1beta1, scope: Namespaced**
- `spec` has exactly three optional properties, **no required fields**:
  - `components` → only sub-property `developerPortal.enabled` (boolean)
  - `mtls` → `{enable, authorino, limitador}` booleans
  - `observability` → `dataPlane.defaultLevels`, …
- There are **no** `authorino` / `limitador` / `dns` sub-blocks in this version's `Kuadrant` spec. Those are created *by* the operator, not configured inline.

### Proof the Kuadrant operator creates Authorino + Limitador

`rhcl-operator.v1.4.3` CSV `clusterPermissions`:

```
res= ['limitadors']   verbs= ['create','delete','get','list','patch','update','watch']
res= ['authorinos']   verbs= ['create','delete','get','list','patch','update','watch']
res= ['authpolicies','kuadrants']                       verbs= ['get','list','watch']
res= ['dnspolicies','kuadrants','tlspolicies','tokenratelimitpolicies'] verbs= ['get','list','patch','update','watch']
```

`oc get csv rhcl-operator.v1.4.3 -o jsonpath='{.spec.installModes}'`:
```
[{"supported":false,"type":"OwnNamespace"},{"supported":false,"type":"SingleNamespace"},
 {"supported":false,"type":"MultiNamespace"},{"supported":true,"type":"AllNamespaces"}]
```

So it is an **AllNamespaces** operator; `kuadrant-operator-controller-manager` runs with no `WATCH_NAMESPACE` env, and `OPERATOR_NAMESPACE` is unset. Nothing in-cluster pins the `Kuadrant` CR to a specific namespace. The conventional `kuadrant-system` namespace does **not** exist here (`namespaces "kuadrant-system" not found`), and nothing in the installed manifests requires it — so the namespace choice is free (convention only, **not** verified as enforced).

### Minimum object set

| # | Object | Required fields (verified in CRD) |
|---|---|---|
| 1 | `Kuadrant` (kuadrant.io/v1beta1) | none — `spec` fully optional |
| 2 | `Gateway` | already exists: `openshift-ingress/data-science-gateway` (class `data-science-gateway-class`, HTTPS/443, Terminate, allowedRoutes restricted to `openshift-ingress` + `redhat-ods-applications`) |
| 3 | `HTTPRoute` in an allowed namespace | attach via `parentRefs` → the Gateway |
| 4 | `APIProduct` (devportal.kuadrant.io/v1alpha1) | `required: [approvalMode, displayName, publishStatus, targetRef]` |
| 5 | `APIKey` (devportal.kuadrant.io/v1alpha1) | exists as CRD; schema not enumerated here |
| 6 | `AuthPolicy` | generated automatically by `odh-model-controller` for LLMInferenceServices |

`APIProduct` does **not** point at a Gateway. It points at an HTTPRoute, enforced by CEL in the CRD:

```yaml
targetRef:
  required: [group, kind, name]
  x-kubernetes-validations:
    - rule: self.group == 'gateway.networking.k8s.io'
      message: Invalid targetRef.group. The only supported value is 'gateway.networking.k8s.io'
    - rule: self.kind == 'HTTPRoute'
      message: Invalid targetRef.kind. The only supported value is 'HTTPRoute'
approvalMode:   enum [automatic, manual]
publishStatus:  enum [Draft, Published]
```

Required-field shapes for the two sub-CRs the operator will create (verified from CRDs, if you ever need to override them):

- `Authorino` (operator.authorino.kuadrant.io/v1beta1, Namespaced): `required: [listener, oidcServer]`
- `Limitador` (limitador.kuadrant.io/v1alpha1, Namespaced): `required: []`

### Caveat on Path B vs. MaaS

Path B gives you an enforced API gateway with authn, rate limiting, API products and API keys. It does **not** give you `/maas-api`, model subscriptions, tenants, or the MaaS UI semantics. Those need `maas-controller` (Path A). Conversely, Path A's `maas-controller` emits Kuadrant policies, so **Path A is a superset of Path B** — the sane order is: create `Kuadrant` (+ let Authorino/Limitador materialize), then enable `aigateway.modelsAsAService`.

---

## Path C — llm-d routing only

**The llm-d routing control plane is already running and healthy.** Only the model workload is absent.

`LLMInferenceService/kv-ladder-router` in `kv-ladder-bench`:

```
GatewaysReady=True
HTTPRoutesReady=True
InferencePoolReady=True
PresetsCombined=True
RouterReady=True
SchedulerWorkloadReady=True
MainWorkloadReady=False  MinimumReplicasUnavailable  Deployment does not have minimum availability.
WorkloadsReady=False     MinimumReplicasUnavailable
Ready=False              MinimumReplicasUnavailable
```

The reason is a deliberate unschedulable pin, not a broken install:

```yaml
spec:
  template:
    nodeSelector:
      kv-ladder-placeholder: never
```

Deployed and Running:

```
kv-ladder-bench   kv-ladder-gateway-data-science-gateway-class-6c7d64f-65dbn   1/1  Running
kv-ladder-bench   kv-ladder-router-inference-pool                               (InferencePool)
redhat-ods-applications   llmisvc-controller-manager-...-z6nbg                1/1  Running
openshift-ingress         istiod-openshift-gateway-...-ghx9s                  1/1  Running
```

CRDs present: `inferencepools.inference.networking.k8s.io/v1`, `inferencepools.inference.networking.x-k8s.io/v1alpha2`, `inferencemodelrewrites` / `inferenceobjectives` in both `inference.networking.x-k8s.io/v1alpha2` and `llm-d.ai/v1alpha2`, `inferencepoolimports`. No `InferenceModelRewrite` / `InferenceObjective` instances exist.

The `KV` scheduler config is real llm-d (`llm-d.ai/v1alpha1 EndpointPickerConfig` with `queue-scorer`, `kv-cache-utilization-scorer`, `prefix-cache-scorer`, `no-hit-lru-scorer`, `max-score-picker`).

**Verdict:** Path C is the already-working path. Routing, gateway attachment, InferencePool and endpoint-picker all reconcile. You get model-aware routing without any MaaS. You do **not** get authn (the AuthPolicy is unenforced — `Enforced=False / MissingResource / kuadrant is not installed`), API keys, subscriptions, or metering.

---

## Evidence appendix

All commands run with `KUBECONFIG=~/.kube/config-rhgaudi3s2`, `OC=/Users/jkershaw/bin/oc`.

### Q1 — what gates the AI Gateway / payload-processing

```
$ $OC get datasciencecluster default-dsc -o yaml     # spec excerpt
    kserve:
      managementState: Managed
      modelsAsService:
        managementState: Removed
      ...
    (no aigateway stanza at all)
```
```
$ $OC get datasciencecluster default-dsc -o jsonpath='{.status.components.aigateway}'
{"managementState":"Removed"}
```
```
$ $OC get datasciencecluster default-dsc -o yaml | grep -iE "aigateway|gateway|maas|batch"
    aigateway:
    batchGateway:
    type: AIGatewayReady
    type: BatchGatewayReady
```
```
$ (condition dump) 
AIGatewayReady: status=False reason=Removed msg=Module ManagementState is set to Removed
ModelsAsAServiceReady: status=False reason=Removed msg=Submodule ManagementState is set to Removed
BatchGatewayReady: status=False reason=Removed msg=Submodule ManagementState is set to Removed
```
```
$ $OC get crd datascienceclusters.datasciencecluster.opendatahub.io -o json   # v2 components
   aigateway, aipipelines, dashboard, feastoperator, kserve, kueue, llamastackoperator,
   mcplifecycleoperator, mlflowoperator, modelregistry, ogx, ray, sparkoperator, trainer,
   trainingoperator, trustyai, workbenches
# v1 (non-storage) components:
   codeflare, dashboard, datasciencepipelines, feastoperator, kserve, kueue,
   llamastackoperator, modelmeshserving, modelregistry, ray, trainingoperator,
   trustyai, workbenches
```

GatewayConfig:

```
$ $OC get crd gatewayconfigs.services.platform.opendatahub.io -o json
kind: GatewayConfig  listKind: GatewayConfigList  plural: gatewayconfigs  scope: Cluster
versions: ['v1alpha1']
spec props: authProxyTimeout, authTimeout, certificate, cookie, domain,
            enableK8sTokenValidation(default True), ingressMode(enum OcpRoute|LoadBalancer),
            networkPolicy, oidc, providerCASecretName, subdomain,
            verifyProviderCertificate(default True)
# no `required` list
```
```
$ $OC get gatewayconfigs -A
NAME              READY   REASON
default-gateway   True
```
```
$ $OC get gatewayconfig default-gateway -o yaml     # spec + status excerpt
spec:
  authProxyTimeout: 5s
  certificate: {secretName: data-science-gatewayconfig-tls, type: OpenshiftDefaultIngress}
  cookie: {expire: 24h0m0s, refresh: 1h0m0s}
  enableK8sTokenValidation: true
  ingressMode: OcpRoute
  verifyProviderCertificate: true
status:
  conditions: [Ready=True, ProvisioningSucceeded=True, GatewayConfigReady=True "Gateway is ready"]
  domain: rh-ai.apps.rhgaudi3s2.fm2aihpcsed.com
  observedGeneration: 2
  phase: Ready
ownerReferences: [DSCInitialization/default-dsci, controller: true]
```
```
$ $OC get gateway data-science-gateway -n openshift-ingress -o json
labels: {"istio.io/rev":"openshift-gateway","platform.opendatahub.io/part-of":"gatewayconfig"}
ownerReferences: [GatewayConfig/default-gateway, controller: true]
spec.gatewayClassName: data-science-gateway-class
spec.infrastructure.parametersRef: {group:"", kind:ConfigMap, name:data-science-gateway-config}
spec.listeners[0]: name https, port 443, protocol HTTPS, tls Terminate,
  allowedRoutes namespaces selector In [openshift-ingress, redhat-ods-applications]
status: Accepted=True, Programmed=True, LoadBalancerReady=False (LoadBalancerPending)
```
```
$ $OC get gatewayclass
NAME                         CONTROLLER                           ACCEPTED   AGE
data-science-gateway-class   openshift.io/gateway-controller/v1   True       154d
```

CSV (`rhods-operator.3.5.5`): `install.spec.deployments` has exactly **1** entry (`rhods-operator`), `alm-examples` count = **0**. Relevant `relatedImages`:

```
odh_ai_gateway_operator_image      = registry.redhat.io/rhoai/odh-ai-gateway-operator-rhel9@sha256:e599e9d8...
odh_ai_gateway_payload_processing_image = registry.redhat.io/rhoai/odh-ai-gateway-payload-processing-rhel9@sha256:c61f13f8...
odh_maas_api_image                 = registry.redhat.io/rhoai/odh-maas-api-rhel9@sha256:3e8a33c4...
odh_maas_controller_image          = registry.redhat.io/rhoai/odh-maas-controller-rhel9@sha256:c6c3e267...
odh_mod_arch_maas_image            = registry.redhat.io/rhoai/odh-mod-arch-maas-rhel9@sha256:22d18512...
odh_llm_d_batch_gateway_{apiserver,gc,operator,processor}_image
# total relatedImages: 149
```
RBAC (`clusterPermissions`, sa `redhat-ods-operator-controller-manager`) — note it grants `aigateways` even though that CRD is not installed:

```
groups ['components.platform.opendatahub.io'] resources ['aigateways', 'dashboards', ..., 'mcplifecycleoperators', ...] verbs [create,delete,get,list,patch,update,watch]
groups ['gateway.networking.k8s.io'] resources ['gatewayclasses','gateways','httproutes'] verbs [create,delete,get,list,patch,update,watch]
groups ['operator.authorino.kuadrant.io'] resources ['authorinos'] verbs [get,list,watch]
groups ['services.platform.opendatahub.io'] resources ['auths','gatewayconfigs','monitorings'] verbs [create,delete,get,list,patch,update,watch]
```

Operator Deployment env — **no** feature-gate variables. Full match set for `ENABLE|FEATURE|GATEWAY|MAAS|ODH_|RELATED_IMAGE|MODULE` is 149 `RELATED_IMAGE_*` entries plus none of the others; the MaaS ones are:

```
RELATED_IMAGE_ODH_AI_GATEWAY_OPERATOR_IMAGE            = registry.redhat.io/rhoai/odh-ai-gateway-operator-rhel9@sha256:e599e9d8...
RELATED_IMAGE_ODH_AI_GATEWAY_PAYLOAD_PROCESSING_IMAGE  = registry.redhat.io/rhoai/odh-ai-gateway-payload-processing-rhel9@sha256:c61f13f8...
RELATED_IMAGE_ODH_MAAS_API_IMAGE                       = registry.redhat.io/rhoai/odh-maas-api-rhel9@sha256:3e8a33c4...
RELATED_IMAGE_ODH_MAAS_CONTROLLER_IMAGE                = registry.redhat.io/rhoai/odh-maas-controller-rhel9@sha256:c6c3e267...
RELATED_IMAGE_ODH_MOD_ARCH_MAAS_IMAGE                  = registry.redhat.io/rhoai/odh-mod-arch-maas-rhel9@sha256:22d18512...
```
Deployment args: `["--health-probe-bind-address=:8081","--metrics-bind-address=0.0.0.0:8080","--leader-elect"]`, command `["/manager"]`. Operator log tail is only 85 lines and contains zero `aigateway|modelsasservice|maas` mentions.

### Q2 — what installs the MaaS API/controller

Not a separate operator, and not a separate CSV. It is a **sub-component of the `aigateway` DSC component**, shipped as manifests inside the `rhods-operator` image and rendered by the ODH module handler. From `/opt/manifests/aigateway/manifests/ai-gateway-operator/base/kustomization.yaml`:

> ODH-facing deploy overlay for the ai-gateway-operator itself (the module operator). opendatahub-operator's module handler renders this via kustomize (ManifestDir) instead of a Helm chart.

The `AIGateway` CRD (shipped, not installed) is the handoff object, and it is the authoritative statement that `modelsAsAService.managementState` "controls whether the maas-controller is deployed".

MaaS CRDs that would be installed with it (`manifests/maascontroller/crd/bases/`), all **absent** today:

```
inference.opendatahub.io_externalmodels.yaml
inference.opendatahub.io_externalproviders.yaml
maas.opendatahub.io_aitenants.yaml
maas.opendatahub.io_configs.yaml
maas.opendatahub.io_externalmodels.yaml
maas.opendatahub.io_maasauthpolicies.yaml
maas.opendatahub.io_maasmodelrefs.yaml
maas.opendatahub.io_maassubscriptions.yaml
maas.opendatahub.io_maastenantconfigs.yaml
maas.opendatahub.io_tenants.yaml
```
`manifests/maascontroller/default/config-default.yaml`:
```yaml
# Cluster-scoped anchor for MaaS platform resources. The ODH operator may apply this object;
# maas-controller also ensures it exists at startup. Operand ownerReferences point here.
apiVersion: maas.opendatahub.io/v1alpha1
kind: Config
metadata: {name: default}
```

`ModelsAsService` (the CRD that *does* exist) is the current-generation MaaS config surface, cluster-scoped, v1alpha1, `spec` properties `apiKeys.maxExpirationDays`, `externalOIDC.{clientId,issuerUrl,ttl}`, `gatewayRef.{name,namespace}`, `telemetry.{enabled,metrics.{captureGroup,captureModelUsage,captureOrganization,captureUser}}`. Notable defaults:

```
gatewayRef.name      default: maas-default-gateway
gatewayRef.namespace default: openshift-ingress
telemetry.enabled    default: true
```
`externalOIDC` description: *"When set, the operator patches the AuthPolicy to accept JWTs from the specified issuer alongside OpenShift TokenReview and API key authentication."* — i.e. MaaS is Kuadrant-AuthPolicy-based even in the native path.

### Q3 — Kuadrant-first path

```
$ $OC get kuadrant -A             → No resources found
$ $OC get authorino -A            → No resources found
$ $OC get limitador -A            → No resources found
$ $OC get apiproducts -A          → No resources found
$ $OC get apikeys -A              → No resources found
$ $OC get authconfigs -A          → No resources found
$ $OC get ns kuadrant-system      → Error from server (NotFound): namespaces "kuadrant-system" not found
$ $OC get authpolicies -A
NAMESPACE         NAME                      AGE
kv-ladder-bench   kv-ladder-gateway-authn   47h
$ $OC get ratelimitpolicies -A     → No resources found
$ $OC get tokenratelimitpolicies -A → No resources found
```
Operators running (`oc get deploy -A | grep -iE "rhcl|kuadrant|authorino|limitador|dns-operator|istio"`):
```
openshift-operators   authorino-operator                         1/1
openshift-operators   dns-operator-controller-manager            1/1
openshift-operators   kuadrant-console-plugin                    1/1
openshift-operators   kuadrant-operator-controller-manager       1/1
openshift-operators   limitador-operator-controller-manager      1/1
openshift-dns-operator dns-operator                              1/1
openshift-ingress     istiod-openshift-gateway                   1/1
```
`kuadrant-operator` env: `ISTIO_GATEWAY_CONTROLLER_NAMES=openshift.io/gateway-controller/v1`, `OPERATOR_NAMESPACE` unset, `RELATED_IMAGE_{WASMSHIM,DEVELOPERPORTAL,CONSOLE_PLUGIN_*}` set, args `['--leader-elect']` — no `WATCH_NAMESPACE`.
Existing HTTPRoutes (the only ones that could back an APIProduct today):
```
kv-ladder-bench           kv-ladder-router-kserve-route
openshift-ingress         oauth-callback-route
redhat-ods-applications   model-catalog
redhat-ods-applications   rhods-dashboard
```
ReferenceGrant: `rhoai-model-registries/allow-gateway-httproutes`.

### Q4 — llm-d usable without MaaS

See Path C. Additional evidence:
```
$ $OC get inferencepools.inference.networking.k8s.io -A
kv-ladder-bench   kv-ladder-router-inference-pool   47h
$ $OC get llminferenceservices -A
kv-ladder-bench   kv-ladder-router   http://kv-ladder-gateway-data-science-gateway-class.kv-ladder-bench.svc.cluster.local/kv-ladder-bench/kv-ladder-router   False   MinimumReplicasUnavailable   47h
```
`odh-model-controller` Deployment env is only `GOMEMLIMIT=1800MiB`, `POD_NAMESPACE`, `NIM_STATE=managed`, `KSERVE_STATE=managed`, `MODELREGISTRY_STATE=managed` — no MaaS/gateway toggles.

### Q5 — documented supported flow in the cluster itself

```
$ $OC get csv -A | grep -i maas        → exit 1 (no match)
$ $OC get deploy -A | grep -i maas
redhat-ods-applications   maas-ui   1/1   1   1   106d
$ $OC get deploy -A | grep -iE "ai-gateway|payload-processing"   → exit 1
$ $OC get deploy -A | grep -i gateway
agent-audit-trail-gaudi      gateway                                          1/1
cost-aware-inference-demo    mcp-gateway                                      1/1
kv-ladder-bench              kv-ladder-gateway-data-science-gateway-class     1/1
openshift-ingress            data-science-gateway-data-science-gateway-class  1/1
openshift-ingress            istiod-openshift-gateway                         1/1
```
`maas-ui` is Dashboard-owned, so it is not a MaaS control-plane artifact:
```
$ $OC get deploy maas-ui -n redhat-ods-applications -o yaml   (owner + image)
ownerReferences: [components.platform.opendatahub.io/v1alpha1 Dashboard/default-dashboard]
labels: {app.kubernetes.io/component: maas, platform.opendatahub.io/part-of: dashboard}
image: registry.redhat.io/rhoai/odh-mod-arch-maas-rhel9@sha256:22d18512...
```
The Dashboard's MaaS parameter ConfigMap (`maas-params`, `section-title: OpenShift Self Managed Services`) already points at the **platform** gateway, not the MaaS gateway:
```
gateway-domain: rh-ai.apps.rhgaudi3s2.fm2aihpcsed.com
maas-ui-image:  registry.redhat.io/rhoai/odh-mod-arch-maas-rhel9@sha256:22d18512...
rhoai-dashboard-params also has: gateway-name: data-science-gateway
```
No Dashboard doc or app advertises MaaS: `odhdocuments` and `odhapplications` searches for `maas` returned nothing.

`ogx` is unrelated — `OGX` CRD spec has only `managementState`; `default-ogx` is `Managed / AllDependentsHealthy`, operator image `odh-ogx-module-operator-rhel9`.

---

## Things I could NOT verify

1. **The rendered `AIGateway` instance.** No instance exists (component is `Removed`), so I could not observe whether `rhods-operator` sets `spec.modelsAsAService` on it, nor the exact ownerReference/generation flow from DSC → AIGateway → maas-controller.
2. **Whether `maas-controller` lands in `redhat-ods-applications` or a new `opendatahub`/`odh-ai-gateway-infra` namespace.** The manifest literally says `namespace: opendatahub` and `INFRA_NAMESPACE: AUTO` ("opendatahub → odh-ai-gateway-infra"). The RHOAI namespace substitution is not observable with the component Removed. Same for `MAAS_SUBSCRIPTION_NAMESPACE: models-as-a-service` and `AITENANT_NAMESPACE: ai-tenants` — those namespaces do not exist and I could not confirm they are auto-created.
3. **Whether the `aigateway` module auto-creates the `Kuadrant`/`Authorino`/`Limitador` instances.** The `aigateway` manifests ship policies that *assume* Kuadrant, but I found no `Kuadrant`/`Authorino`/`Limitador` CR in the shipped tree. Whether the module operator creates them or expects them pre-existing is unresolved. This is the single biggest unknown for Path A and worth resolving before a change window.
4. **Exact rendered name of the AI Gateway operator Deployment.** Derived, not observed: `overlays/rhoai` sets `namespace: redhat-ods-applications` + `namePrefix: ai-gateway-` and the base object is `name: operator`, implying `ai-gateway-operator`. The parent session's guess `odh-ai-gateway-operator` may be wrong.
5. **Whether `aigateways.components.platform.opendatahub.io` is created by the DSC reconcile.** The CRD is absent, yet the CSV RBAC already grants `aigateways`. I confirmed the CRD file ships in the image but could not confirm the trigger that installs it (module install vs. CRD bundle at operator upgrade).
6. **`APIKey` schema/required fields** — CRD exists but I did not enumerate its spec.
7. **`Kuadrant` CR namespace requirement** — ClusterRole/AllNamespaces and an unset `WATCH_NAMESPACE` strongly imply any namespace works, but nothing in-cluster *enforces* a namespace, so I cannot claim a required one. `kuadrant-system` is convention only.
8. **Any `DataScienceCluster` v2 → v3 upgrade path implications** for the deprecated `kserve.modelsAsService` field beyond the stated "preserved for backward compatibility at least through 3.6".
9. **Network reachability / pull-through of the `registry.redhat.io/rhoai/*` MaaS images** on this cluster. The internal registry and 200Gi PVC exist, but I did not verify the images are mirrored or pullable.
10. **Actual behaviour of `GatewayConfig` vs. MaaS gateway separation.** `GatewayConfig/default-gateway` produced `data-science-gateway`; MaaS expects `maas-default-gateway`. Whether MaaS *reuses* the platform gateway via `gatewayRef` override or creates a second one is not verifiable until enabled.

---

## Recommended sequence (for whoever holds the change window)

1. **Path C is live** — avoid it as a migration target only if you need authn/metering.
2. Create a `Kuadrant` CR first (any namespace; `spec` can be empty). Verify `Authorino`/`Limitador` CRs and pods appear, and that `AuthPolicy/kv-ladder-bench/kv-ladder-gateway-authn` flips to `Enforced=True`. This is a cheap, reversible, independently verifiable step that also unblocks MaaS later.
3. Only then set `spec.components.aigateway.modelsAsAService.managementState: Managed` on `default-dsc` (plus `aigateway.managementState: Managed`), watch `AIGatewayReady` / `ModelsAsAServiceReady` flip from `Removed`, and confirm `maas-controller` + `Gateway/maas-default-gateway` appear.
4. Watch out: `KserveLLMInferenceServiceWideEPDependencies=False / PreConditionFailed / LeaderWorkerSet not installed` is a pre-existing gap that will bite wide-EP llm-d deployments regardless of MaaS.

---

# Execution log (2026-12-11, after the investigation)

The investigation above is preserved unedited as the read-only record. This
section is what actually happened once changes were allowed.

## Step 1 — Kuadrant CR (done)

```
kind: Kuadrant  apiVersion: kuadrant.io/v1beta1
metadata: {name: kuadrant, namespace: kuadrant-system}   # namespace created for it
spec: {}
```

Result, ~60 s later, with no other change:

```
kuadrant-system  authorino/authorino      Running 1/1
kuadrant-system  limitador/limitador      Running 1/1
AuthPolicy kv-ladder-bench/kv-ladder-gateway-authn -> Enforced=True (reason Enforced)
```

That last line is the useful one: the policy that had been reporting
`Enforced=False, reason=MissingResource` since the investigation is now
enforced. Nothing else on the cluster was touched by this step, so the CR was
the only missing piece.

## Step 2 — DSC `aigateway` (done, partially ready)

```
oc patch datasciencecluster default-dsc --type=merge -p \
  '{"spec":{"components":{"aigateway":{"managementState":"Managed",
    "modelsAsAService":{"managementState":"Managed"}}}}}'
```

What appeared, in order:

| Object | Result |
|---|---|
| `AIGatewayReady` condition | `False(DeploymentsNotReady)` → **`True`** within 60 s |
| `AIGateway/default-aigateway` | created, `Ready=True`, module `1.27.3` |
| `deploy/ai-gateway-operator` (redhat-ods-applications) | `1/1` |
| `deploy/maas-controller` (redhat-ods-applications) | `1/1` |
| MaaS CRDs (`maas.opendatahub.io`, `inference.opendatahub.io`) | installed, 10 CRDs |
| namespaces `ai-tenants`, `models-as-a-service`, `redhat-ai-gateway-infra` | created |

`ModelsAsAServiceReady` is still `False(NotReady)`, and it says exactly why:

```
AITenant: gateway openshift-ingress/maas-default-gateway not found: the Gateway
must be created by a network or cluster administrator before AITenant can be
provisioned; MaasTenantConfig: gateway openshift-ingress/maas-default-gateway not
found: the specified Gateway must exist before enabling MaaS platform reconcile
```

So the "does the module create Kuadrant?" question from the investigation is now
answered: **no, it does not** — it expects Kuadrant to exist (step 1 was
required, not optional) and it expects the Gateway to exist. Both are the
documented RHOAI sequence, not a workaround.

## Still missing for a working MaaS

1. **`Gateway/maas-default-gateway` in `openshift-ingress`**, with
   `opendatahub.io/managed: "false"` and
   `security.opendatahub.io/authorino-tls-bootstrap: "true"`. The only
   GatewayClass on this cluster is `data-science-gateway-class` (there is no
   `openshift-default`), and the platform gateway's TLS secret
   (`data-science-gateway-service-tls`) carries SANs for *its own* service DNS
   only — so a MaaS gateway needs its own certificate, not a reference to that
   one.
2. **A PostgreSQL instance and the `maas-db-config` secret** in
   `redhat-ai-gateway-infra`. Per the RHOAI 3.5 MaaS docs the database is
   **customer-provided**: `maas-api` crash-loops until it can reach one and
   finish schema migration. This is the one piece of the stack that is *not* a
   Red Hat component — the docs explicitly ship `scripts/setup-database.sh` only
   as a development/POC aid.
