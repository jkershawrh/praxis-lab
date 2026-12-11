# Retiring `cost-aware-inference-demo`, standing up `ai-models`

Cluster: `rhgaudi3s2` (OCP 4.36.5, RHOAI 3.5.5, single node, 287.5 cores,
2.3 TiB, 8 Intel accelerators).

The point of the move: one central model-serving and routing example — MaaS with
Praxis as the gateway and llm-d-sc as the semantic selector — covering a CPU
pool and an accelerator pool, instead of a demo namespace with four unrelated
InferenceServices in it.

## Inventory: what actually needs rescuing

| Model | Where the weights live | Survives namespace deletion? |
|---|---|---|
| `gaudi-granite-31-8b` | `oci://registry.redhat.io/rhelai1/modelcar-granite-3-1-8b-lab-v2:1.5-1747378709` | yes — public modelcar |
| `gaudi-llama-31-8b` | `oci://registry.redhat.io/rhelai1/modelcar-llama-3-1-8b-instruct:1.5` | yes — public modelcar |
| `gaudi-qwen3-14b` | `pvc://qwen3-14b-model`, 45 Gi NFS | **no** — rescued, see below |
| `qwen25-3b-cpu` | `hf://Qwen/Qwen2.5-3B-Instruct` | yes, but re-downloads on cold start |

So "the models are in the registry" is true for the two modelcars and for
nothing else. The PVC is the only irreplaceable *model* artifact. But the
namespace was also the only home of two images that exist nowhere else, and the
routing layer depends on one of them, so both were mirrored into `ai-models`
before deletion. Each copy keeps the source digest exactly, which is what
proves it is a real copy rather than a new tag on old layers:

| Artifact | Digest (same in source and `ai-models`) |
|---|---|
| `bakeoff-llm-d-sc` (classifier binary) | `sha256:a786997b…db53314` |
| `bakeoff-sc-model` (classifier weights) | `sha256:f622b471…d504e169` |
| `great-cpu-bake-off` -> `retired-great-cpu-bake-off` | `sha256:fc340435…7519eccc` |
| `presentation` -> `retired-presentation` | `sha256:8fcd76c6…c407cf2b` |
| `proof-api` -> `retired-proof-api` | `sha256:4e78c2f2…e86d512c` |

The classifier is not optional decoration: `agma-spike/classify-shim` speaks
gRPC to it, and the shim is what Praxis calls to choose a backend. Losing it
would have broken the routing example even though every model survived. The
three demo app images are mirrored under a `retired-` prefix rather than
redeployed — they are not models, but they were the only copies.

The internal registry held exactly one model artifact before this migration
(`rhxintel-loan/modelcar-redhatai-gemma-4-26b-a4b-it`), which is the pattern to
copy for future models: weights as OCI, served by `oci://`.

## Rescuing the 45 Gi PVC

The NFS provisioner runs with `archiveOnDelete: true`, so deleting the PVC
renames the directory rather than leaving the path intact. A second PVC pointing
at the same path would break at deletion time, so the weights get a real copy:

1. `qwen3-14b-source.yaml` — read-only import PV/PVC over the original NFS path
   (the original PVC keeps serving the old namespace meanwhile).
2. `qwen3-14b-copy.yaml` — creates `qwen3-14b-model` (45 Gi) and copies the
   tree into it with `cp -a`.
3. `qwen3-14b-verification.md` — SHA256 of 15 files, all `src == dst`.

Result: 29,552,622,074 bytes of weights in `qwen3-14b-model`, 18.8 GB of the
45 Gi claim free. The 12.3 GB `.cache` (a Hugging Face download cache, unused by
`pvc://` serving) was dropped from the copy.

The copy job reports `Failed` because `set -e` plus two harmless `cp` errors
(one unreadable cache file, and `cp: preserving times for '/dst/.'`, which
restricted-SCC pods cannot do). The data itself copied in full.

## The new stack in `ai-models`

| File | What it creates | Verified |
|---|---|---|
| `ai-models-runtimes.yaml` | `vllm-cpu-runtime`, `vllm-accel-runtime`, digest-pinned | created |
| `ai-models-qwen3-14b.yaml` | `qwen3-14b` on 1 Intel accelerator, `pvc://qwen3-14b-model` | **Ready, answered a completion** |
| `ai-models-cpu-pool.yaml` | `qwen25-3b-cpu` (hf://), `granite-31-8b-cpu` (oci://) | **both Ready, both answered a completion** |
| `ai-models-accelerator-pool.yaml` | `granite-31-8b-accel`, `llama-31-8b-accel` | **both Ready, both timed below** |
| `ai-models-classifier.yaml` | `bakeoff-llm-d-sc` + preserved classifier weights | **Running, `READY` from the preserved weights** |

Both pools have now answered a real completion from inside `ai-models`, and all
five models are `READY`. That is the precondition for deleting the old namespace
— the move is proven in the destination before the source goes away.

The accelerator pool gives the demo its one-variable comparison:
`granite-31-8b-accel` and `granite-31-8b-cpu` load the **same modelcar
weights**, so the pool names differ and the hardware is the only other
difference. Measured in `latency-baseline.md`: 90.9 vs 2.5 decode tok/s, ~36x.

CPU proof (canary sizing, 1 core requested / 4 limit while the old namespace
still held its 45.9 cores; the pool now requests 8 cores and caps at 32 so the
vLLM CPU thread pool has threads to use):

```
POST http://qwen25-3b-cpu-predictor.ai-models.svc.cluster.local:8080/v1/chat/completions
{"model":"qwen25-3b-cpu","messages":[{"role":"user","content":"Reply with exactly the word READY"}],"max_tokens":8,"temperature":0}
-> 200 {"model":"qwen25-3b-cpu","choices":[{"message":{"content":"READY"},...}],
        "system_fingerprint":"vllm-0.24.0+rhaiv.9-2215759f"}
```

Measured proof for the accelerator pool, through the service, from inside the
predictor:

```
POST http://qwen3-14b-predictor.ai-models.svc.cluster.local:8080/v1/chat/completions
{"model":"qwen3-14b","messages":[{"role":"user","content":"Reply with exactly the word READY"}],"max_tokens":8,"temperature":0}
-> 200 {"model":"qwen3-14b","choices":[{"message":{"content":"READY"},...}],
        "system_fingerprint":"vllm-0.24.0+rhaiv.2-4c534a30"}
```

Note the KServe predictor Services here are headless (`clusterIP: None`), so the
address is `:8080`, not port 80 — same as the old namespace, easy to get wrong.

## The sequencing problem, and what it forced

The node sits at **285 of 287.5 cores requested (99%)** while actually using
~19%. New pods fail on requests, not capacity: the CPU pool began life
`Pending / Insufficient cpu` because the namespace it is replacing still holds
45.9 cores of requests.

Deadline passed: `qwen25-3b-cpu` was temporarily shrunk to a 1-core request / 4-core
limit canary and answered a completion in `ai-models`, so the CPU path is proven
while the old namespace still exists. After `cost-aware-inference-demo` is
deleted, re-apply `ai-models-cpu-pool.yaml` to restore the 8-core/16-core sizing.

Two defects were found by running the canary rather than by reading the old
manifest, and both are now fixed in the file:

- vLLM's CPU backend reserves `--gpu-memory-utilization` (default **0.92**) of
  the container *memory limit* as KV cache. With a 16 Gi limit it demanded
  14.72 GiB against 14.11 available and refused to start. Set to 0.60 explicitly.
- The CPU backend's multiprocessing worker needs a real `/dev/shm`; the default
  64 MiB is not enough. The old ISVC mounted an 8 Gi memory emptyDir and the new
  manifest does the same.

Requests are right-sized from measurement rather than copied: the old
`qwen25-3b-cpu` asked for 32 cores and used 7-9 millicores at idle, plateauing
at ~21 cores on a long request. vLLM's CPU backend sizes its thread pool from
the container CPU *limit*, so the limit is the throughput dial, not a
correctness requirement. Details in `cpu-pool-plan.md`.

## Order of operations

1. ~~Copy and verify the qwen3-14b weights.~~ Done.
2. ~~Create the ServingRuntimes and serve `qwen3-14b` from the copy.~~ Done, answered.
3. ~~Prove a CPU model in `ai-models` (canary sizing).~~ Done, answered.
4. ~~Delete `cost-aware-inference-demo` — only now, with the replacement serving.~~ Done; freed 44.8 cores (99% -> 83% requested).
5. ~~Restore CPU pool sizing; add back the accelerator models from public modelcars.~~ CPU pool done; accelerator re-add is next.
6. ~~Repoint the routing layer (`agma-spike`) at `ai-models`; re-run the proof.~~ Done, verified below.
7. ~~Enable MaaS on the routing layer.~~ Done — gateway, two onboarded models,
   policies and quota, measured end to end; see `maas-enablement-investigation.md`.

## After the move: the routing chain, verified

Everything below ran with `cost-aware-inference-demo` already deleted, through
`praxis-single` (the one-hop semantic selector), which is the whole point of the
migration — the routing layer no longer depends on the retired namespace.

```
POST http://praxis-single.agma-spike.svc.cluster.local:8080/v1/chat/completions
{"model":"ignored","messages":[{"role":"user","content":"Say hi."}],"max_tokens":8}
-> model: qwen25-3b-cpu        (CPU pool)

{"model":"ignored","messages":[{"role":"user","content":"Derive the transformer attention
  mechanism step by step, prove its complexity, and compare it against recurrent
  architectures in detail."}],"max_tokens":8}
-> model: qwen3-14b            (Intel accelerator pool)
```

Selector counter, read from the pod IP (the Service only exposes 8080, so port
9901 must be addressed at the pod, not the VIP):

```
praxis_semantic_selector_decisions_total{outcome="mapped"}   1
praxis_semantic_selector_decisions_total{outcome="fallback"} 1
```

### What the repoint actually changed

Only `agma-spike` referenced the old namespace (checked cluster-wide across
Deployments, ConfigMaps and HTTPRoutes — one Deployment, two ConfigMaps):

| Object | Change |
|---|---|
| `deploy/classify-shim` | `LLM_D_SC_TARGET` -> `bakeoff-llm-d-sc.ai-models.svc.cluster.local:50051` |
| `cm/praxis-single-config` | both upstream endpoints -> `ai-models` predictors |
| `cm/praxis-policy-config` | both upstream endpoints -> `ai-models` predictors |
| `deploy/praxis-single` env | `MAP` -> `SIMPLE=qwen25-3b-cpu,else=qwen3-14b`, default `qwen3-14b` |

The map changed with the endpoint because the accelerator ISVC is named
`qwen3-14b` here, and the selector writes the backend's *served* model name into
the body. Old snapshots kept as `agma-spike-*-before.yaml`.

## Two failure modes worth remembering

- **OCI modelcar startup race.** On first start `granite-31-8b-cpu` failed with
  `HFValidationError: Repo id must be in the form 'repo_name' ...: '/mnt/models'`.
  Cause: for `oci://`, KServe points `/mnt/models` at
  `/proc/<modelcar-pid>/root/models`, and vLLM started before that symlink
  resolved, so it read the path as a Hugging Face repo id. After the container
  restart the same path resolved and the model loaded. It is a race, not a spec
  error — but it means "Ready=False + HFValidationError" on an `oci://` model is
  worth one restart before debugging. It then hit *both* accelerator-pool
  models on first start, and both recovered on their own restart; the pool has
  come up cleanly since.
- **Shrinking the CPU limit wrecks latency.** Measured on the canary: idle 9
  millicores, then a 300-token generation pinned at 4002m against a 4-core limit
  and did not finish inside 300 s. Requests and limits do different jobs here:
  request reserves schedulable capacity (8 cores), limit sets vLLM's thread pool
  (32 cores).

## MaaS: what is actually missing

Not images, and not a feature flag. The `DataScienceCluster` CRD *v2* schema has
`spec.components.aigateway.modelsAsAService.managementState`; on this cluster
`AIGatewayReady` and `ModelsAsAServiceReady` both report
`reason=Removed ... Module ManagementState is set to Removed`. Turning that one
value on is the enablement path, and the operator already ships the manifests
in `/opt/manifests/aigateway` inside the `rhods-operator` pod.

Two traps, both verified in cluster:

- `spec.components.kserve.modelsAsService` is one-way deprecated and rejects
  `Removed -> Managed` by CEL rule, so use the `aigateway` path.
- `maas-ui` is not MaaS; it is the dashboard's UI section.

Kuadrant is installed as an operator but has no `Kuadrant` CR, and the cluster
says so itself: `AuthPolicy kv-ladder-bench/kv-ladder-gateway-authn` reports
`Enforced=False, reason=MissingResource, message: "kuadrant is not installed,
please create resource"`. The llm-d routing control plane, by contrast, is
already working (`LLMInferenceService kv-ladder-router` has `RouterReady`,
`SchedulerWorkloadReady`, `InferencePoolReady` all True) and is only held out of
service by a deliberate `nodeSelector` placeholder.

### MaaS is now enabled end to end

As of 2026-12-11 the path is live and measured. `DSC.spec.components.aigateway`
with `modelsAsAService: Managed` is on, and a request authenticated with an
`sk-oai-…` key gets a 200 and a token-counted completion through
`maas-default-gateway`.

| Piece | Manifest in this directory | State |
|---|---|---|
| `Gateway/maas-default-gateway` | `maas-gateway.yaml` | `Programmed=True`, ClusterIP, service-CA cert |
| POC Postgres for `maas-api` | `maas-poc-database.yaml` | `1/1`, `nfs-storage` (not `lvms-vg1`) |
| `LLMInferenceService/qwen25-3b-maas` (CPU) + `MaaSModelRef` | `maas-model-qwen25-3b.yaml` | `Ready` |
| `LLMInferenceService/granite-31-8b-maas` (accelerator) + `MaaSModelRef` | `maas-model-granite-31-8b-accel.yaml` | `Ready`, ~4.5 min from apply |
| `MaaSAuthPolicy` + `maas-unlimited` / `maas-metered` (both models) | `maas-access-and-quota.yaml` | `Active`, per-model counters |
| Authorino → `maas-api` CA trust | `maas-authorino-ca-trust.yaml` | applied via `Authorino.spec.volumes` |

One model per pool, so the gateway is demonstrated on the fast path and the
cheap path rather than only on the slow one. The accelerator model is a
**separate** `LLMInferenceService` — same modelcar, same accelerator image digest
and same vLLM args as `granite-31-8b-accel` — because MaaS can only reference an
`LLMInferenceService` and converting the verified pool was declined. The
five-model pool, its `READY=True` state and the semantic-routing proof are
untouched.

**Client contract, measured rather than assumed:**

```
base_url = https://<gateway>/ai-models/<model>       # /ai-models/granite-31-8b-maas
```

The `url` that `/v1/models` advertises is the gateway **root**, and the root
returns 404 for a normal chat request; `/publishers/...` paths route but the
subscription rejects them with 403. (`oc get llmisvc` prints the *working*
address, which makes the mismatch easy to miss.) The reason the root 404s is
that the pre-processing stage copies the body's `model` verbatim into the
routing header and a short id matches no route — so the root only works if the
body carries the fully-qualified `publishers/<ns>/models/<name>` id. Full matrix
and mechanism in `maas-enablement-investigation.md` (Step 13).

Proven: 401 with no credentials, 200 with an OpenShift token, 200 with an API
key, and **429 on the third request** against a 120 tok/1m subscription on the
granite path — two requests of `usage.total_tokens=100` exhaust the window, and
the same key still gets 200 on the qwen path, because the counters are per
model.

Two things were real defects rather than configuration, and both are worth
knowing before trying this anywhere else:

- **`CSV rhcl-operator.v1.4.3` had been `Installing` for 86 days.** A 200m CPU
  limit starved the operator, a 1s liveness timeout killed it, and it
  crash-looped 261 times; every restart reset its caches, so MaaS policies could
  never sync. Raising the limit through the CSV (not the Deployment — OLM
  reverts that) fixed it.
- **Authorino does not trust the service CA.** `maas-api` serves a service-CA
  cert; Authorino only trusts its image's public roots, so the AuthConfig's
  `apiKeyValidation` metadata call failed the handshake and API keys 500'd while
  OpenShift tokens worked. Fixed by overlaying Authorino's CA bundle with the
  service CA.

Only `LLMInferenceService` workloads can be onboarded:
`MaaSModelRef.spec.modelRef.kind` accepts `LLMInferenceService` or
`ExternalModel`, so the verified KServe pool is not referenceable as-is. The two
MaaS workloads mirror pool models rather than replace them.

Gateway-hop latency, including the control experiment that replaced the earlier
"−2 ms" claim: `latency-baseline.md`.

Full execution log, evidence and open gaps:
`maas-enablement-investigation.md` (parts 1–3).

