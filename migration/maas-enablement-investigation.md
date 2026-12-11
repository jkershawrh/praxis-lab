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

---

# Execution log, part 2 (2026-12-11, evening) — to a working MaaS request path

Part 1 ended with Kubernetes, not MaaS, refusing to cooperate. This part is the
rest: the gateway, the database, the model onboarding, and the two real defects
that stood between "all objects Ready" and "a chat completion with an API key".

## Step 3 — `Gateway/maas-default-gateway` (done)

```yaml
# migration/maas-gateway.yaml
kind: Gateway            # gateway.networking.k8s.io/v1
metadata: {name: maas-default-gateway, namespace: openshift-ingress}
annotations:
  opendatahub.io/managed: "false"
  security.opendatahub.io/authorino-tls-bootstrap: "true"
spec:
  gatewayClassName: data-science-gateway-class     # the only class on this cluster
  infrastructure:
    parametersRef: {group: "", kind: ConfigMap, name: maas-default-gateway-config}
  listeners: [https/443, TLS Terminate, secret maas-default-gateway-tls,
              allowedRoutes.namespaces.from: All]
```

Two things had to be learned here, and both cost a cycle:

- **Without `infrastructure.parametersRef` the Gateway is stuck at
  `Programmed=False, reason=AddressNotAssigned`.** The cluster has no load
  balancer for this GatewayClass (the platform gateway is `ingressMode: OcpRoute`
  and gets its address from a Route, which a MaaS gateway does not have). Naming
  a ClusterIP Service type in the parametersRef ConfigMap is what assigns an
  address. `LoadBalancerReady=False` remains, and that is normal here.
- **The certificate must be the service-CA one for the gateway name.** A
  hand-rolled self-signed cert for the same DNS name did not help — the address,
  not the cert, was the blocker — and it would have been unverifiable by every
  in-cluster client. `maas-default-gateway-tls` is issued by the service CA
  (`service.beta.openshift.io/serving-cert-secret-name`), and the same CA is what
  `maas-api` and every pod's `service-ca.crt` already trust.

Result: `Programmed=True`, Service
`maas-default-gateway-data-science-gateway-class` ClusterIP `172.30.92.45`
ports `443,15021`.

## Step 4 — POC database (done)

`migration/maas-poc-database.yaml`: single-replica Postgres, PVC on
`nfs-storage`, plus the two secrets `maas-api` expects (`maas-db-credentials`,
and `maas-db-config` carrying `DB_CONNECTION_URL` and `sslmode=disable`).

`lvms-vg1` was the obvious storage class and it does not work on this cluster —
`LVMCluster/openshift-storage/lvmcluster` is `Failed`, so PVCs on `lvms-vg1`
never bind. `nfs-storage` binds immediately. `deploy/maas-db` is `1/1`.

This is a POC database and is labelled as such in the manifest. It is not a Red
Hat component and not an HA configuration.

## Step 5 — `maas-api` and the tenant (done)

With the Gateway and the database in place, `ModelsAsAServiceReady` flipped on
its own:

```
ModelsAsAServiceReady=True      AIGatewayReady=True
AITenant/models-as-a-service    Ready=True
MaasTenantConfig/default-tenant Ready=True
deploy/maas-api                 Running 1/1   (SECURE=true, TLS on 8443)
payload-pre-processing          Running 1/1
payload-processing              Running 1/1
```

`maas-api` logs one warning that looks alarming and is not: *"Gateway has no
external hostname configured"*. A ClusterIP gateway has no hostname; every
in-cluster model URL is built from the Service DNS name instead, which is what
`MaaSModelRef.status.endpoint` reports.

## Step 6 — onboarding a model: `LLMInferenceService` is the only door

`MaaSModelRef.spec.modelRef.kind` is an enum of exactly
`LLMInferenceService` / `ExternalModel`. Both our verified pools are plain
KServe `InferenceService`s, so **they cannot be referenced by MaaS directly**,
and there is no third option to point at an existing Service.

Rather than convert the working pool (and risk the routing proof), one new CPU
model was added — `migration/maas-model-qwen25-3b.yaml`:

| Piece | Value |
|---|---|
| `LLMInferenceService/ai-models/qwen25-3b-maas` | same `Qwen/Qwen2.5-3B-Instruct` weights, same CPU runtime, `--enable-force-include-usage` |
| served names | `qwen25-3b-maas`, `publishers/ai-models/models/qwen25-3b-maas` |
| `MaaSModelRef/ai-models/qwen25-3b-maas` | `phase=Ready`, endpoint `https://maas-default-gateway-...svc.cluster.local/` |
| generated `HTTPRoute` | `qwen25-3b-maas-kserve-route`, parent `openshift-ingress/maas-default-gateway`, paths `/ai-models/qwen25-3b-maas/v1/...`, `/publishers/ai-models/models/qwen25-3b-maas/v1/...` |

Two details worth recording because they are easy to get wrong:

- The LLMInferenceService pod serves **HTTPS on port 8000** (KServe injects
  `--ssl-certfile /var/run/kserve/tls/tls.crt`). A plain-HTTP probe against
  `:8000` fails with `RemoteDisconnected`, which reads like a crash and is not.
- The route also matches bare `/v1/chat/completions` on the gateway, but that
  path is ambiguous once a second model exists. The per-model prefix
  (`/ai-models/<model>/v1/...`) is the one to use.

## Step 7 — policies, and 401 before anything else (done)

| Object | Where | State |
|---|---|---|
| `MaaSAuthPolicy/maas-demo-access` | `models-as-a-service` | `Active`, `Ready=True`, no conflicts |
| `MaaSSubscription/maas-unlimited` | `models-as-a-service` | `1,000,000 tokens / 1h`, priority 20 |
| `MaaSSubscription/maas-metered` | `models-as-a-service` | `120 tokens / 1m`, priority 10 |
| `TokenRateLimitPolicy/maas-trlp-qwen25-3b-maas` | `ai-models` | 2 limits, each gated on `auth.identity.selected_subscription_key` |

`unlimited: true` is not usable on 3.5.5 — the admission webhook rejects it with
`tokenRateLimits: Required value` — so "unlimited" is a numeric ceiling
(1,000,000/hour). Access is granted to `system:authenticated`, which keeps the
demo free of group plumbing.

Validation harness: the gateway is a ClusterIP, so the only way in from a
workstation is

```
oc port-forward -n openshift-ingress svc/maas-default-gateway-data-science-gateway-class 8443:443
curl --resolve <gateway-svc>:8443:127.0.0.1 --cacert service-ca.crt https://<gateway-svc>:8443/maas-api/healthz
```

`ssl_verify_result=0` and **401 on `/maas-api/healthz`, `/maas-api/v1/models`
and `/v1/models` without a token** — authentication is real, and it is enforced
before any model is touched.

## Step 8 — the 86-day blocker: `rhcl-operator.v1.4.3` never finished installing

Step 1's `Kuadrant` CR had produced Authorino and Limitador, and part 1 recorded
`AuthPolicy kv-ladder-gateway-authn → Enforced=True`. What it did not record is
that **`CSV rhcl-operator.v1.4.3` had been `Installing` for 86 days**, and that
the MaaS gateway's `AuthPolicy` could therefore never settle:

```
Enforced=False  reason=Unknown
  AuthPolicy waiting for the following components to sync: [AuthConfig ... x13]
```

Root cause, from the pod itself, not from the status text:

```
kuadrant-operator-controller-manager-78d45889f8-mt7r9   0/1   CrashLoopBackOff   261 restarts   86d
resources: requests 200m/200Mi, limits 200m/300Mi
liveness:  httpGet /healthz :8081, timeoutSeconds 1, period 20, failureThreshold 3
events:    Readiness probe failed: ... context deadline exceeded
lastState: terminated exitCode 137
```

A 200m CPU limit on a node at 94% requested made the operator miss a 1-second
liveness deadline, get SIGKILLed, and restart forever. Every restart reset its
controller caches, so the AuthConfigs never reached a synced state.

The durable lever is the **CSV**, not the Deployment: OLM rewrites the
operator's Deployment from `spec.install.spec.deployments[0]`, so a direct
`oc patch deploy` is reverted (observed). The sequence that worked:

```
oc patch csv rhcl-operator.v1.4.3 -n openshift-operators --type=json -p \
  '[{"op":"replace","path":"/spec/install/spec/deployments/0/spec/template/spec/containers/0/resources",
     "value":{"requests":{"cpu":"200m","memory":"256Mi"},"limits":{"cpu":"1","memory":"1Gi"}}}]'
oc delete deploy kuadrant-operator-controller-manager -n openshift-operators
oc delete pod -n openshift-operator-lifecycle-manager -l app=olm-operator
# deleting the Deployment is NOT enough: OLM did not recreate it, even after an
# olm-operator restart. Recreate it from the patched CSV spec, with OLM's labels:
#   olm.owner=rhcl-operator.v1.4.3, olm.owner.namespace=openshift-operators, olm.managed=true
```

`ready=0 → 1` in 30 s, `CSV Installing → Succeeded` at 60 s. Then, with no other
change:

```
AuthPolicy/openshift-ingress/maas-gateway-auth      Enforced=True
MaaSAuthPolicy/maas-demo-access                     Active
```

This is the single most valuable finding of the whole exercise: **an "installed"
operator that has been crash-looping for three months makes every downstream
policy look like a MaaS bug.**

## Step 9 — the real MaaS defect: Authorino does not trust the service CA

With auth enforced, an OpenShift token worked and an **API key did not**:

```
$ curl -H "Authorization: Bearer sk-oai-…" https://<gw>/maas-api/v1/models
{"error":"Exception thrown while generating token",
 "exceptionCode":"AUTH_FAILURE","refId":"002"}                       # HTTP 500
```

The chain of evidence, each step independently checkable:

1. `maas-api` logs, for that request:
   `Missing group header while username header is present`, `X-MaaS-Username=present X-MaaS-Group=absent`.
   `internal/token/handler.go` requires both headers and 500s with `refId 002`
   when only one arrives.
2. The AuthConfig that produces those headers
   (`AuthConfig/kuadrant-system/002268…`, generated by `maas-controller`) is
   correct: `X-MaaS-Group` is built from `auth.metadata.apiKeyValidation.groups`
   and only injected when the request carries `^Bearer sk-oai-.*`. So the
   metadata call must be failing, and the header is then skipped.
3. That metadata call is `POST https://maas-api.redhat-ai-gateway-infra.svc.cluster.local:8443/internal/v1/api-keys/validate`.
4. **Those requests never reached `maas-api` at all** — the access log showed no
   `/internal/v1/api-keys/validate` or `/internal/v1/subscriptions/select`
   entries while API keys were failing.
5. Authorino's log had the actual error:
   `http: TLS handshake error from 10.128.0.104:35568: remote error: tls: bad certificate`
   — `10.128.0.104` was the Authorino pod. Authorino rejected `maas-api`'s
   certificate.

So: `maas-api` serves the service-CA cert, Authorino trusts only its image's
public roots, and there is no knob for it:

- `AuthConfig.spec.metadata[].http` has **no CA field** (verified property list:
  `body, bodyParameters, contentType, credentials, headers, method, oauth2,
  sharedSecretRef, url`). Even if it did, `maas-controller` generates these
  objects, so a hand-edit is not durable.
- The Gateway annotation that looks like it should solve this,
  `security.opendatahub.io/authorino-tls-bootstrap`, is **only a constant** in
  `opendatahub-operator` (`pkg/metadata/annotations/annotations.go:46`) with no
  handler anywhere in the operator. It is inert.
- Upstream's own e2e notes state the intended OpenShift answer:
  *"Authorino CA trust | service-ca bundle in system trust store"*
  (`test/e2e/scripts/LOCAL-DEPLOY.md`).

Fix, applied through the `Authorino` CR so the operator owns the Deployment and
nothing is hand-patched (`migration/maas-authorino-ca-trust.yaml`):

```
# 1. combined trust bundle: the image's public roots + this cluster's service CA
oc exec -n kuadrant-system deploy/authorino -- cat /etc/pki/tls/certs/ca-bundle.crt > public-ca.pem
oc get configmap openshift-service-ca.crt -n kuadrant-system \
  -o jsonpath='{.data.service-ca\.crt}' > service-ca.pem
cat public-ca.pem service-ca.pem > ca-bundle.pem          # 146 + 1 certificates
oc create configmap authorino-trusted-ca -n kuadrant-system --from-file=ca-bundle.crt=ca-bundle.pem

# 2. mount it over the path Go reads when SSL_CERT_FILE/SSL_CERT_DIR are unset
oc patch authorino authorino -n kuadrant-system --type=merge -p '{"spec":{"volumes":{
  "defaultMode":420,
  "items":[{"name":"trusted-ca","mountPath":"/etc/pki/tls/certs",
            "configMaps":["authorino-trusted-ca"],
            "items":[{"key":"ca-bundle.crt","path":"ca-bundle.crt"}]}]}}}'
```

Why that path: in the Authorino image `/etc/ssl/certs` is a symlink to
`/etc/pki/tls/certs`, `ca-bundle.crt` is present there, and neither
`SSL_CERT_FILE` nor `SSL_CERT_DIR` is set — so Go's built-in search list reads
exactly that file. Mounting the *combined* bundle keeps public-root trust intact;
projecting only the service-ca ConfigMap would have worked too but silently
dropped every public CA.

Verified immediately after the rollout, with no other change:

```
POST /internal/v1/api-keys/validate     status=200   latency 1-100 ms
POST /internal/v1/subscriptions/select  status=200
GET  /maas-api/v1/models (API key)      200
GET  /v1/models (API key)               200
```

Two caveats, both real:

- Go loads system roots **once per process**. Rotating the service CA requires
  restarting Authorino; a projected-volume update alone will not be picked up.
- The ConfigMap is a snapshot of the image's public roots on 2026-12-11. After an
  Authorino image upgrade it must be regenerated from the new image's
  `ca-bundle.crt`.

Durability check: annotating the `Kuadrant` CR to force a reconcile left
`Authorino.spec.volumes` intact and did not recreate the pod, so the Kuadrant
operator does not own that field to the point of reverting it.

## Step 10 — end to end: 401, 200, 429

Everything below is through the gateway (ClusterIP + service-CA verified), with
`model: qwen25-3b-maas` and the per-model path.

| Request | Result |
|---|---|
| `GET /maas-api/v1/models`, no token | **401** |
| `GET /v1/models`, no token | **401** |
| `GET /v1/models`, OpenShift token | **200** |
| `GET /v1/models`, API key bound to `maas-unlimited` | **200**, one model, `subscriptions: [{name: maas-unlimited}]` |
| `POST /ai-models/qwen25-3b-maas/v1/chat/completions`, API key | **200**, `"content":"maas ok"`, `usage.total_tokens=40` |
| 4th request with a key bound to `maas-metered` (120 tok/1m) | **429 `Too Many Requests`** |

The quota proof is exact rather than approximate: each of those requests reports
`prompt_tokens=36, completion_tokens=4, total_tokens=40`; three of them are
120 tokens, which is the whole `maas-metered` window, and request four is
rejected. Token accounting reads `usage.total_tokens`, which is why the
LLMInferenceService carries `--enable-force-include-usage`.

Minting a key is itself an MaaS-authenticated operation — `POST
/maas-api/v1/api-keys` with the OpenShift token and
`{"subscription": "maas-unlimited"}` returns `sk-oai-…` exactly once, bound to
that subscription.

## Step 11 — what the gateway hop costs

Measured separately and written up with the raw numbers in
`latency-baseline.md`. Short version: on the shared CPU pool, going through
MaaS (gateway + Authorino + Limitador + token accounting) changes decode
throughput **not at all** (4.3–4.8 tok/s direct vs 4.3–4.8 through the
gateway) and adds **no TTFT that is distinguishable from run-to-run noise**
(paired A/B median −2 ms, spread −282…+522 ms). The gateway is not where
latency goes; the CPU pool is.

> **Superseded in part 3 (Step 14).** That A/B ran from inside the model pod, so
> client and server shared a CPU cgroup. A neutral-client re-measurement with a
> `pod_a`/`pod_b` control puts the hop at +19 ms median on the accelerator pair
> (inside a ±20–35 ms noise floor) and cannot resolve it on the CPU pair. The
> decode-throughput finding stands.

## What is still not true

- **Only one model was MaaS-onboarded at this point.** `qwen3-14b`,
  `granite-31-8b-accel`, `llama-31-8b-accel`, `granite-31-8b-cpu` are plain
  KServe services; MaaS cannot reference them (`MaaSModelRef` accepts
  `LLMInferenceService` only). Part 3 adds a second, accelerator-backed
  `LLMInferenceService` rather than converting the pool.
- **The database is a POC pod**, not an operator-managed or HA Postgres.
- **The Authorino CA trust fix is a cluster-local patch**, in the sense that no
  Red Hat operator applies it for you on 3.5.5; it is applied through a
  supported CR field, but it is our configuration, not a shipped default.
- **No key rotation, expiry or revocation test**; no multi-tenant isolation test
  beyond `system:authenticated`.
- **No concurrency or load test** through the gateway.

---

# Execution log, part 3 (2026-12-11, late) — a second model, the URL contract, and a corrected hop cost

Part 2 ended with one model, a working request path, and a latency claim measured
from inside the model's own pod. This part onboards the model the demo actually
wants to show, settles what a client must put in `base_url` by trying every
candidate, and re-measures the gateway hop against a control.

## Step 12 — onboarding an accelerator model without converting the pool

The verified pool (`ai-models-accelerator-pool.yaml`) is plain KServe
`InferenceService`s, and `MaaSModelRef.spec.modelRef.kind` has no
`InferenceService` value. So the accelerator side needed its own
`LLMInferenceService`. Two options were on the table:

1. Convert `granite-31-8b-accel` in place — one workload, but it puts the
   measured, routing-verified pool at risk for a documentation feature.
2. Add a **separate** `LLMInferenceService` that mirrors it.

Option 2 wins because the pool's value is that it is untouched and already
proven: the semantic-routing proof (7/7) and the latency baseline both point at
those two ISVCs. A second workload costs one accelerator from a node with 8
allocatable / 6 in use; it risks nothing. `granite-31-8b-maas` is therefore the
same modelcar, same accelerator image digest, same vLLM args as
`granite-31-8b-accel`:

| | `granite-31-8b-accel` (pool) | `granite-31-8b-maas` (MaaS) |
|---|---|---|
| weights | `oci://…modelcar-granite-3-1-8b-lab-v2:1.5-1747378709` | same |
| image | `rhaii/vllm-gaudi-rhel9@sha256:f44bd360…` | same digest |
| `--dtype/--max-model-len/--max-num-seqs` | `bfloat16 / 4096 / 16` | same |
| extra arg | — | `--enable-force-include-usage` |
| cpu request / limit | 8 / 32 | **4 / 16** |
| accelerator | `habana.ai/gaudi: 1` | same |

Two deltas, both forced:

- `--enable-force-include-usage`. MaaS meters `usage.total_tokens`. Streaming
  chat completions omit `usage` unless the client asks for it, and the quota
  then never fires. This is a correctness requirement of the integration, not a
  tuning choice.
- cpu request 4 instead of 8. The node is at 97% CPU-requested; a request of 8
  goes `Pending`. The accelerator does the work — the direct measurements below
  show no throughput penalty. Limit stays 16.

**The preset wrapper works with a non-CUDA image, but only because it was
checked first.** The cluster preset (`v3-5-5-kserve-config-llm-template`)
wraps the container in `/bin/bash -c` that detects RoCE, then execs
`vllm serve /mnt/models --served-model-name <name> publishers/<ns>/models/<name>
--port 8000 --ssl-certfile …` and probes for a few flags. Verified by exec in
the accelerator image before writing the manifest: `bash` present, a `vllm`
console script reporting `0.24.0+rhaiv.2`, `sort -V`, and all three probed
flags (`--enable-ssl-refresh`, `--disable-access-log-for-endpoints`,
`--shutdown-timeout`). Overriding only `template.containers[0].image` and
`args` was therefore sufficient.

Result: `LLMInferenceService/granite-31-8b-maas` `Ready=True` in ~4.5 minutes,
pod `2/2`, `MaaSModelRef` `Ready`, a
`TokenRateLimitPolicy/maas-trlp-granite-31-8b-maas` generated and ownerRef'd to
the model's HTTPRoute, and `/v1/models` listing two entries. Note the pod is
selected by name prefix (`granite-31-8b-maas-kserve-*`), not by the KServe
label the ISVCs use.

## Step 13 — what `base_url` has to be, measured

`MaaSModelRef` status and the `url` field in `GET /v1/models` both advertise the
gateway **root** (`https://…/`). That is not a usable OpenAI `base_url`, and the
only way to know which path is usable was to try them all from an in-cluster
client:

| Request | Result |
|---|---|
| `POST /v1/chat/completions` (root), short model id | **404** |
| `POST /publishers/ai-models/models/<model>/v1/chat/completions` | **403** `subscription maas-unlimited does not include model publishers/ai-models` |
| `POST /ai-models/<model>/v1/chat/completions`, short model id | **200** |
| `POST /ai-models/<model>/v1/chat/completions`, `publishers/…` id | **200** |
| `POST /ai-models/<model>/v1/chat/completions` + routing header | **200** |
| `POST /v1/chat/completions` (root) + routing header, short id | **404** |
| `POST /v1/chat/completions` (root), **fully-qualified** model id | **200** |

So the contract is:

```
base_url = https://<gateway>/ai-models/<model>     # e.g. …/ai-models/granite-31-8b-maas
```

A detail worth knowing when reading `oc get`: the `LLMInferenceService`
advertises **three** addresses, root first, and only the middle one works as a
generic chat `base_url` —

```
https://<gw>/                                                # 200 only with a fully-qualified body model
https://<gw>/ai-models/granite-31-8b-maas                    # 200
https://<gw>/publishers/ai-models/models/granite-31-8b-maas   # 403 (policy keys on publishers/ai-models)
```

while `MaaSModelRef.status.endpoint` and `GET /v1/models`'s `url` show only the
root. `oc get llmisvc` prints the working one, which is why the mismatch is easy
to miss.

The 403 on the publisher-prefixed path is worth reading precisely: the request
*routed* and the subscription rejected it, because the policy's model key is
derived from the path's publisher namespace (`publishers/ai-models`) rather than
the model. It is a policy-scoping mismatch, not a missing route.

### The bare-path 404 is the body-model header rewriting itself

This was recorded in an earlier draft as "KServe generates header routes that
never match". That was wrong, and the way it was wrong is worth keeping, because
it is the kind of trap a short-id test creates.

The chain, from the pre-processing ext_proc's own logs
(`payload-pre-processing`, `bodyfieldtoheader/body_field_to_header.go` and the
`model-provider-resolver` plugin):

```
{"msg":"parsed field from body","field":"model","value":"granite-31-8b-maas"}
{"msg":"received incoming request","path":"/v1/chat/completions"}
```

The ext_proc reads `model` out of the JSON body and sets
`X-Gateway-Model-Name` from it **verbatim**, replacing whatever the client sent.
That ext_proc stage runs before the router in the filter chain, so Envoy selects
the route on the rewritten value. The route table only contains
`publishers/<ns>/models/<model>`, so:

| Body `model` | Header after the filter | Result |
|---|---|---|
| `granite-31-8b-maas` (short) | `granite-31-8b-maas` | no route → **404 NR** |
| `publishers/ai-models/models/granite-31-8b-maas` | same | route → **200** |
| absent | client's header preserved | whatever the client's header matches |
| empty body / GET | client's header preserved | matches normally |

That explains every observation, including the ones that looked contradictory:
a request *with* a header 404'd when its body carried a short id, and a request
*without* a body routed fine. The throwaway HTTPRoute control was correct but
probe-only: its requests had no `model` field in the body, so the header was
never overwritten. The probe route has been deleted.

Consequence for clients: use the per-model path, because a stock OpenAI client
sends the short id in the body and would get a 404 on the root. The root *does*
work if the body model is the fully-qualified publisher id — verified 200 on
both onboarded models — but no ordinary SDK does that by default.

A second, useful fact from the same logs: the resolver rewrites the body's
`model` back to the short name before it reaches the backend
(`LLMISvc BBR: rewrote body model field original=publishers/… rewritten=<short>`),
which is why the response echoes `served=granite-31-8b-maas` either way.

## Step 14 — the gateway hop, re-measured with a control

Part 2's claim ("no TTFT distinguishable from noise, paired median −2 ms") was
measured **from inside the model pod**, so client and server shared one CPU
cgroup. On a contended CPU node that is not a measurement of the gateway. It is
superseded.

The re-measurement runs from a neutral pod (`bench-client`, `sleep`, no model
work) and adds a control arm that the earlier run lacked: the *same direct URL*
called twice per round (`pod_a`, `pod_b`). The difference between those two arms
is the noise floor of the whole harness; a gateway delta is only real if it is
larger than that.

Accelerator pair, 64 completion tokens, 1 warm-up + 5 interleaved rounds:

| Path | TTFT (ms, median) | Total for 64 tok (s) | Decode (tok/s) |
|---|---|---|---|
| `granite-31-8b-accel` direct ISVC | 42 | 0.71 | 95.5 |
| `granite-31-8b-maas` direct pod | 52 | 0.64 | 106.8 |
| `granite-31-8b-maas` via MaaS gateway | 67 | 0.67 | 110.1 |

TTFT here is still prefill-dominated and noisy; decode throughput is the stable
number, and it is **the same within spread on all three paths**. The gateway
does not slow token generation.

The control, `max_tokens=1` (pure TTFT), 20 rounds, 18 measured, rotating arm
order:

| Arm | TTFT median (ms) |
|---|---|
| `pod_a` (direct) | 28 |
| `pod_b` (direct, same URL) | 28 |
| `gw` (MaaS) | 46 |
| control delta `pod_b − pod_a` | **−0** (−12…+36) |
| **gateway delta `gw − mean(pod_a,pod_b)`** | **+19** (−45…+36) |

On the accelerator model the noise floor is ±20–35 ms, and the gateway delta has
the same magnitude: **about +19 ms at the median, not resolved above noise**.
That is a real bound though: it is small enough that no client would notice, and
large enough that claiming "zero" would be wrong.

The same control on the CPU model (`qwen25-3b-maas`) does not resolve anything:

| Arm | TTFT median (ms) |
|---|---|
| `pod_a` | 458 |
| `pod_b` | 430 |
| `gw` | 491 |
| control delta | −50 (−143…+310) |
| gateway delta | +55 (−227…+272) |

A ±300 ms noise floor against a ~55 ms candidate effect — on a model whose TTFT
is ~450 ms because it is CPU-bound — means this pool cannot measure the hop at
all. That is the honest statement, and it is a statement about the CPU pool, not
about the gateway.

Reliability over later loops: 40/40 granite gateway chats clean (p50 55 ms,
p95 205 ms, max 255 ms at 1 token), 20/20 qwen clean (p50 347 ms, p95 846 ms).

## Step 15 — quota, now on both models and per model

The metered key (`maas-metered`, 120 tok/1m) against `granite-31-8b-maas`, each
request reporting `usage.total_tokens=100`:

| Request | Result |
|---|---|
| 1 | 200 |
| 2 | 200 |
| 3–6 | **429** |

Immediately afterwards the **same key** called `qwen25-3b-maas` and got 200. The
counter key is per model
(`models-as-a-service/<subscription>@<model-namespace>/<model-name>`), so
exhausting granite does not block qwen. Both models are listed in both
subscriptions, and `maas-metered` carries a 120 tok/1m limit for each.

## Step 16 — the intermittent 500: where it is, and where it is not

Roughly 3 of ~13 requests in one window returned a 23-byte
`Internal Server Error.` after 207–234 ms. It is not the model:

- Envoy logs the request as `500` with the upstream cluster already selected, so
  routing succeeded and the model was the destination.
- `payload-pre-processing` logs the request id 7×; `payload-processing` logs it
  **0×**. The failure sits between the two ext_proc stages — i.e. inside the
  Kuadrant wasm shim that runs between them, which is where auth, API-key
  validation and rate limiting happen.
- In the same second, `maas-api` logged `POST /internal/v1/api-keys/validate`
  **500** with body text `lookup maas-db…: operation was canceled` /
  `context canceled`, at 174–197 ms.
- Every `AuthConfig` metadata HTTP call to
  `https://maas-api…:8443/internal/v1/…` has `timeout: None`.

That is consistent with: the wasm shim's metadata call to `maas-api` is canceled
or fails, the shim turns that into a 500, and the client sees a body-less 500.
What is not established is *why* the validate call is canceled — no Limitador
errors, no Authorino errors at those timestamps, and 60 later requests were
clean, so it is intermittent rather than a steady misconfiguration. It is
recorded as an open defect with a bounded location, not fixed.

### The 200 ms theory is dead, and load is the wrong axis

The failure latencies (207–234 ms) sit suspiciously just over Envoy's *default*
`ext_proc` `message_timeout` of 200 ms, which makes an Envoy timeout the obvious
suspect. The live config rules it out: both IPP filters set
`message_timeout: 300s` with `grpc_service.timeout: 300s`
(`ipp-pre` also has `failure_mode_allow: true`), and the third ext_proc filter
sets 1000s. Envoy is not giving up at 200 ms.

Load is also the wrong axis:

- **0 failures in 200 sequential gateway requests** (p50 52 ms, p95 137 ms,
  max 358 ms), and 0 errors across the concurrency sweep up to 16 wide
  (see `latency-baseline.md`).
- Every observed 500 came from a window of *sparse* requests with idle gaps
  between them.

So the shape is "something whose first call after an idle period fails", not
"something that fails under pressure". The `maas-api` error
(`lookup maas-db…: operation was canceled`) carries Go's resolver-error prefix
(`lookup`), so the failing step is a **DNS lookup**, not the SQL query itself.
That points at the cold-start of the shim's metadata path — connection
re-establishment or a cert/token refresh more than the database — and it is a
hypothesis, not a finding: it has not been reproduced deliberately, and the
defect stays open.

## What part 3 corrects in the earlier record

- **"Only one model is MaaS-onboarded."** No longer true: two are, one per pool.
- **"The gateway adds no TTFT distinguishable from noise (paired median −2
  ms)."** That measurement was taken from inside the model pod and is withdrawn.
  The neutral-client control puts the hop at **+19 ms median on the accelerator
  pair**, still within a ±20–35 ms noise floor, and unresolvable on the CPU pair.
- **The `url` in `/v1/models` is the gateway root**, and the root is not a usable
  chat base path — use `https://<gateway>/ai-models/<model>`.

## What is still not true (part 3)

- **The bare `/v1/chat/completions` path only routes when the body `model` is
  the fully-qualified publisher id**, because the pre-processing ext_proc
  overwrites `X-Gateway-Model-Name` from the body and a short id matches no
  route. That is why a stock OpenAI client must use the per-model path.
- **A second accelerator workload is the price of MaaS onboarding.** MaaS cannot
  reference the plain-KServing pool, and converting it was declined.
- **The intermittent 500 is bounded but not fixed** — and it does not reproduce
  under load (0/200 sequential, 0 errors to 16 concurrent), so it is an
  idle-path defect, not a capacity one.
- **Concurrency is measured only as a short burst.** 32 requests at
  1/2/4/8/16 wide, one model, one replica: 0 errors, 742 tok/s at 16 concurrent
  vs 77 at 1. There is no soak, nothing above 16 (`max-num-seqs`), no
  mixed-model traffic, and Authorino/Limitador are not ruled out as bottlenecks
  under real traffic.
- **The MaaS subscription model list is duplicated across two subscription
  objects**; adding a model means editing `maas-access-and-quota.yaml`, not just
  the model file.
- **A client-supplied `X-Gateway-Model-Name` is not honoured when the body has a
  `model` field.** It is overwritten. Any client that tries to select a model by
  header alone, with a normal chat body, silently loses its selection.
