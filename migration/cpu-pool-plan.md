# CPU Model-Serving Pool Plan — `ai-models`

**Cluster:** rhgaudi3s2 (single node, OCP 4.36.5 / RHOAI 3.5.5, KServe managed)
**Target namespace:** `ai-models`
**Source namespace (to be deleted later):** `cost-aware-inference-demo`
**Status:** READ-ONLY planning exercise. Nothing was created, patched or deleted.
**Snapshot time of all numbers:** 2026-12-11 ~15:40–15:56 UTC

> Naming note: the cluster hostname and kubeconfig filename carry a vendor string.
> They are reproduced verbatim only because the commands below must be runnable;
> they are not product-line references. Where an accelerator is meant, this
> document says "Intel accelerator" and nothing more specific.
>
> Caveat on precision: another process was actively creating objects in `ai-models`
> during this measurement window (an accelerator-pool `InferenceService` appeared
> 33 s before my first check, plus a failed copy Job and a verification pod).
> Node-wide request totals therefore drift by ~2 cores between snapshots. Every
> number below carries its own timestamp; the budget section shows both readings.

---

## 1. Executive summary

The existing CPU model `qwen25-3b-cpu` asks for **32 cores and 64 GiB** but actually
uses **7–9 millicores idle** and **11.9–21 cores under generation load**, with
**26.4 GiB** resident. Its CPU request is **1,500–4,500×** its idle usage and **~1.5–2.7×**
its genuine peak. That request alone is **70 %** of the 45.9 cores freed by deleting
`cost-aware-inference-demo`, which is why the cluster sits at 99 % requested while
using only 19–26 % of its cores.

Recommended CPU pool: **three models, 10 cores and 54 GiB of requests total**,
leaving **~38 cores free**. All three are OCI modelcars already running on this
node, so they need no registry pull and no Hugging Face access at cold start.

| # | Model | Role | CPU req / lim | Mem req / lim | Storage |
|---|-------|------|---------------|---------------|---------|
| 1 | `granite-embedding-125m` | primary embedding (English) | 1 / 4 | 4Gi / 6Gi | `oci://` **verified running** |
| 2 | `jina-embeddings-v3` | multilingual embedding (optional) | 1 / 2 | 6Gi / 8Gi | `oci://` **verified running** |
| 3 | `granite-3.1-8b-lab-v2` | small generative / chat fallback | 8 / 16 | 44Gi / 52Gi | `oci://` **verified running** |

---

## 2. Method / access

```bash
export KUBECONFIG=~/.kube/config-rhgaudi3s2
OC=/Users/jkershaw/bin/oc
NODE=$($OC get nodes -o jsonpath='{.items[0].metadata.name}')
```

All commands used are read-only (`get`, `describe`, `logs`, `adm top`, `exec` with
`ls`/`curl`). No `oc debug` was used because it creates a pod, which would violate
the read-only constraint — this is why a few items are listed as unverified in §8.

---

## 3. Measurement 1 — reality check on the current CPU model

### 3.1 Exact spec

```bash
$OC get isvc qwen25-3b-cpu -n cost-aware-inference-demo -o yaml
```

| Field | Value |
|---|---|
| `spec.predictor.model.runtime` | `vllm-cpu-runtime` (namespace-scoped ServingRuntime) |
| runtime image | `registry.redhat.io/rhaii/vllm-cpu-rhel9@sha256:578e9946e60a14596185937f6a083c1d42f3cff343b18648090b9ac80691d2e0` |
| `storageUri` | `hf://Qwen/Qwen2.5-3B-Instruct` |
| `args` | `--dtype=bfloat16`, `--enforce-eager`, `--enable-prefix-caching`, `--max-model-len=4096`, `--max-num-seqs=16` |
| `env` | `VLLM_CPU_KVCACHE_SPACE=8`, `VLLM_CPU_NUM_OF_RESERVED_CPU=1` |
| `minReplicas` / `maxReplicas` | 1 / 1 |
| resources (model container) | requests `cpu: 32`, `memory: 64Gi`; limits identical |
| extra | `emptyDir` (Memory, 8Gi) mounted at `/dev/shm`; `security.opendatahub.io/enable-auth=false` |

The pod therefore holds **32.1 cores** (32 for `kserve-container` + 100m for the
`kube-rbac-proxy` sidecar) and 64 GiB.

### 3.2 Actual usage

```bash
$OC adm top pod -n cost-aware-inference-demo --containers      # repeated 3×
$OC adm top pod <pod> -n cost-aware-inference-demo --containers # sampled during load
```

| Condition | CPU | Memory | Command |
|---|---|---|---|
| Idle (3 consecutive samples) | **7m, 7m, 7m** | 26,996 Mi | `oc adm top pod` |
| Idle (later sample) | 9m | 27,048 Mi | `oc adm top pod` |
| Generation, 250 tokens | **11,910m peak** | 26,991 Mi | sampled every 2 s during a `POST /v1/completions` |
| Generation, 400 tokens + long prompt | **20,978m plateau** | 26,983 Mi | sampled every 1 s, 11 consecutive samples |

Load was generated from inside the pod, which doubles as the "does it actually
answer" check:

```bash
$OC exec -n cost-aware-inference-demo <pod> -c kserve-container -- \
  curl -s -X POST http://localhost:8080/v1/completions \
    -H 'Content-Type: application/json' \
    -d '{"model":"qwen25-3b-cpu","prompt":"...","max_tokens":250,"temperature":0}'
# → HTTP 200, total_time 24.52 s  ≈ 10.2 tok/s
# → HTTP 200, total_time 40.74 s (400 tokens) ≈ 9.8 tok/s
```

### 3.3 Requested vs actual

| | Requested | Actual idle | Actual peak | Over-request |
|---|---|---|---|---|
| CPU | 32,100m (pod) | 7–9m | 11.9–21 cores | **4,571× idle**, **1.5–2.7× peak** |
| Memory | 64 GiB | 26.4 GiB | 26.4 GiB | **2.4×** |

**Conclusion:** the 32-core request is not a runtime requirement — it is a
*throughput* setting, though not by the mechanism first assumed. vLLM's CPU
backend does not size its thread pool from the CPU limit: on the v0.24 CPU
image it picks **one NUMA node** worth of cores and binds the worker to them
(`VLLM_CPU_OMP_THREADS_BIND=auto` → 23 workers on core ids 144–166, which is
exactly NUMA node0's 24 physical cores minus one reserved). The CPU limit acts
as a *CFS quota ceiling* on top of that binding, which is why a 4-core limit
throttled the canary at 4002m and why the observed plateau (~21 cores) tracks
the binding rather than the limit. Cutting the request costs tokens/sec, not
correctness. Roughly **2× throughput is being bought for ~21 cores of
permanently-reserved capacity.** See `cpu-pool-tuning.md` for the measurement
that settled this.

### 3.4 How long it took to become ready

```bash
$OC get pod <pod> -n cost-aware-inference-demo -o json   # condition timestamps
$OC logs <pod> -n cost-aware-inference-demo -c kserve-container | head -40
$OC logs <pod> -n cost-aware-inference-demo -c storage-initializer --tail=40
```

Last restart cycle (all times UTC):

| Event | Timestamp | Delta |
|---|---|---|
| `PodReadyToStartContainers` | 20:11:36 | — |
| init `storage-initializer` start | 20:12:20 | +44 s |
| init finished (exit 0) | 20:12:23 | 3 s |
| `kserve-container` start | 20:16:55 | **+4 m 32 s gap** |
| vLLM import / plugin load | 20:16:56 → 20:17:05 | ~9 s |
| EngineCore init | 20:17:29 | +24 s |
| `Ready=True` | 20:18:15 | **80 s after container start** |

- **Container-start → Ready = 80 s** for a 3B model.
- Of that, **~34 s is fixed Python/vLLM import overhead** (TSan warnings, plugin
  discovery, Triton probe) and **~46 s is weight load + KV-cache init**.
- The **4 m 32 s gap** between init exit and container start is real and worth
  planning for; the most likely explanation is image/ layer setup on a 288-core
  node with an already-saturated scheduler, but it was not proven (see §8).
- Comparison point: the 8B CPU model in `physical-ai-adjudicator` took
  **128 s** from container start to Ready (20:18:17 → 20:20:25).

**Restarts are a real quality signal:** `kserve-container` restartCount **17**,
`storage-initializer` **15**, total pod restarts 33. No liveness probe is
configured (only a `tcpSocket` readiness probe), so these are not probe-kills;
last-state reason was `ContainerStatusUnknown` / exit 137, consistent with
sandbox recreation rather than an application crash. Events from that far back
have aged out, so the root cause is **not confirmed**.

---

## 4. Measurement 2 — every CPU-servable model on the cluster

```bash
$OC get isvc -A -o json          # all InferenceServices
$OC get servingruntime -A        # all namespace-scoped runtimes
$OC get clusterservingruntime    # → "No resources found"
```

Five `InferenceService` objects use the `vllm-cpu-rhel9` image family. There is
**no** ClusterServingRuntime in play; every runtime is namespace-scoped.

| Namespace / Name | Runtime | Runtime image | `storageUri` | Model args | CPU req/lim | Mem req/lim | Ready |
|---|---|---|---|---|---|---|---|
| `cost-aware-inference-demo/qwen25-3b-cpu` | `vllm-cpu-runtime` | `…vllm-cpu-rhel9@sha256:578e99…d2e0` | `hf://Qwen/Qwen2.5-3B-Instruct` | dtype=bfloat16, enforce-eager, prefix-caching, len=4096, seqs=16 | 32 / 32 | 64Gi / 64Gi | True |
| `rhxintel-loan/granite-embedding-125m` | `vllm-cpu-embed` | `…vllm-cpu-rhel9:3.5` | `oci://registry.redhat.io/rhai/modelcar-ibm-granite-granite-embedding-125m-english:3.0` | `--runner=pooling --dtype=bfloat16 --max-model-len=512` | 4 / 4 | 8Gi / 8Gi | True |
| `keycloak-oidc-demo/jina-embeddings-v3-cpu` | `jina-embeddings-v3-cpu` | `…vllm-cpu-rhel9@sha256:f05e77…` | `oci://quay.io/atarazana/modelcar-catalog:jina-embeddings-v3` | `--max-model-len 8192 --distributed-executor-backend=mp --trust-remote-code` | 1 / 2 | 4Gi / 8Gi | True |
| `openshell-demo/vllm-cpu` | `vllm-cpu-x86-runtime` | `…vllm-cpu-rhel9@sha256:578e99…d2e0` | `hf://Qwen/Qwen2.5-1.5B-Instruct` | `--served-model-name=Semantic-Qwen --max-model-len=8192 --enable-auto-tool-choice --tool-call-parser=hermes` | 8 / 8 | 16Gi / 16Gi | True* |
| `physical-ai-adjudicator/granite-31-8b-adjudicator` | `vllm-cpu-runtime` | `…vllm-cpu-rhel9@sha256:578e99…d2e0` | `oci://registry.redhat.io/rhelai1/modelcar-granite-3-1-8b-lab-v2:1.5-1747378709` | dtype=bfloat16, enforce-eager, prefix-caching, len=8192, seqs=8 | 16 / 16 | 48Gi / 48Gi | True |

\* `openshell-demo/vllm-cpu` reports `Ready=True` on the InferenceService but
`minReplicas: 0` and its Deployment is scaled **0/0**. It has **never been observed
running**, so its `hf://` model is untested.

### 4.1 Observed cost of each model

```bash
$OC adm top pod -n <ns> --containers
```

| Pod | Idle CPU | Steady CPU | Memory | Notes |
|---|---|---|---|---|
| `qwen25-3b-cpu` | 7–9m | 11.9–21 cores under load | 26.4 GiB | `hf://`, 5.8 GB weights |
| `granite-embedding-125m` | 7m | 7m (40 concurrent reqs, all HTTP 200) | 2.4 GiB | cheapest by far |
| `jina-embeddings-v3-cpu` | **936m** | 1,125m | 4.8 GiB | burns ~1 core *permanently* |
| `granite-31-8b-adjudicator` | 6m | 2.6 cores observed (metrics lag); **4.2 tok/s at a 16-core limit** | 42.0 GiB | heaviest |

`jina`'s 936 m floor is not a measurement artefact — it repeats across samples and
is inherent to that pooling runtime at a 2-core limit. It is a genuine argument
for preferring `granite-embedding-125m`.

### 4.2 `hf://` vs `oci://` — provenance matters here

`oci://` is strictly better on this cluster, for a concrete reason. The
`hf://` model's storage initializer **failed to reach Hugging Face**:

```
INFO [kserve_storage.py:download():168] Copying contents of hf://Qwen/Qwen2.5-3B-Instruct to local
Returning existing local_dir `/mnt/models` as remote repo cannot be accessed in `snapshot_download`
   ((MaxRetryError('HTTPSConnectionPool(host='huggingface.co', port=443):
     ... NameResolutionError("... Failed to resolve 'huggingface.co'
     ([Errno -2] Name or service not known)")))
INFO [kserve_storage.py:download():243] Successfully copied ... Model downloaded in 0.39 seconds.
```

It reported "Successfully copied … in 0.39 seconds" **only because the weights
already existed** in the pod's `emptyDir` (file mtimes `Oct 13 21:13`, 5.8 GB):

```
$OC exec <pod> -c kserve-container -- ls -l /mnt/models
-rw-r--r-- 3968658944 Oct 13 21:13 model-00001-of-00002.safetensors
-rw-r--r-- 2203268048 Oct 13 21:13 model-00002-of-00002.safetensors
```

**Two consequences:**

1. The `hf://` download is **network-dependent and has already failed once** at
   cold start. Network *is* available now (verified: `curl -4 https://huggingface.co`
   from inside the pod returns **HTTP 200** in 20 ms; `getent ahostsv4` resolves),
   but pods resolve `huggingface.co` **IPv6-first** and the namespace carries
   `ndots:5` with a long search list — both make transient resolution failures
   plausible. It is flaky, not broken.
2. **The Qwen2.5-3B weights live only in that pod's `emptyDir`.** There is no PVC
   holding them. When `cost-aware-inference-demo` is deleted, those 5.8 GB are
   gone and must be re-downloaded. If you want to keep a 3B chat model, copy the
   weights to a PVC **before** deletion.

---

## 5. Measurement 3 — capacity budget

### 5.1 Node allocatable and current requests

```bash
$OC get node $NODE -o json | jq '.status.allocatable'
$OC describe node $NODE | sed -n '/Allocated resources/,/Events/p'
$OC adm top node
```

| Resource | Allocatable | Requested | Free requests | Actual used |
|---|---|---|---|---|
| CPU | **287,500m** | 285,256m (99 %) | **2,244m** | 57,314m–75,698m (19–26 %) |
| Memory | 2,203.3 GiB | 945.4 GiB (42 %) | **1,257.9 GiB** | ~747 GiB (33 %) |

(Earlier in the same window the CPU request total read 283,156m; 285,256m is the
later, more conservative reading. Capacity 288 vs allocatable 287.5 ⇒ the kubelet
reserves only 0.5 core; the sole `KubeletConfig` sets `maxPods: 500` and nothing else.)

### 5.2 Per-namespace CPU requests (top consumers)

```bash
$OC get pods -A -o json | jq …   # sum of container requests, Running pods only
```

| Namespace | CPU requests | Share |
|---|---|---|
| `rhxintel-loan` | 93,740m | 32.6 % |
| `openshell-demo` | 74,500m | 25.9 % |
| **`cost-aware-inference-demo`** | **45,870m** | **15.9 %** ← freed |
| `kv-ladder-bench` | 23,100m | 8.0 % |
| `physical-ai-adjudicator` | 16,110m | 5.6 % |
| `redhat-ods-applications` + platform | ~20,000m | 7.0 % |
| everything else | ~5,500m | 1.9 % |
| **Total** | **~278,800m** | |

Inside `cost-aware-inference-demo`, **32,100m of the 45,870m is the single
`qwen25-3b-cpu` pod.** Deleting that one model returns 32.1 cores on its own.

### 5.3 Budget available without evicting anything

```
allocatable                                    287,500m
− current requests                            −285,256m
─────────────────────────────────────────────────────────
free today                                       2,244m
+ freed by deleting cost-aware-inference-demo  +45,870m
─────────────────────────────────────────────────────────
AVAILABLE FOR NEW REQUESTS                      48,114m  =  48.1 cores
```

The accelerator pool's `InferenceService` already in `ai-models` requests
**2,000m** and **1 Intel accelerator**; that is already inside the 285,256m
figure, so it is *not* double-counted. No eviction, no resize, no node drain is
required.

**Memory:** 1,257.9 GiB of requests free, 33 % actually used. Memory is not a
constraint for anything proposed here.

---

## 6. Measurement 4 — recommended CPU pool

### 6.1 Why these three

Selection rules, in priority order:
1. `oci://` only — `hf://` has already failed once and re-requires the internet.
2. Must be **already running on this node**, so the image is in the local store
   and `imagePullPolicy: IfNotPresent` means **no registry access at cold start**.
3. Cover both an embedding path (RAG) and a generative path (chat fallback).
4. Cheap requests, sized from §4.1 rather than copied.

Verified-running OCI candidates were `granite-embedding-125m`,
`jina-embeddings-v3` and `granite-3.1-8b-lab-v2`. **There is no OCI modelcar for
Qwen2.5-3B or Qwen2.5-1.5B on this cluster**, so a 3B-class generative CPU model
cannot be offered without falling back to `hf://`.

### 6.2 Sizing rationale (defensible numbers)

| Model | Measured | Chosen request | Chosen limit | Why |
|---|---|---|---|---|
| `granite-embedding-125m` | 7m, 2.4 GiB, 40/40 reqs OK | 1 core / 4Gi | 4 cores / 6Gi | 1 core is >100× measured; limit gives burst for batch embedding |
| `jina-embeddings-v3` | 936m steady, 1,125m peak, 4.8 GiB | 1 core / 6Gi | 2 cores / 8Gi | matches its own live config; do **not** request less than 1 or it starves at 936m |
| `granite-3.1-8b-lab-v2` | 6m idle, 42.0 GiB, 4.2 tok/s at 16-core limit | 8 cores / 44Gi | 16 cores / 52Gi | request = half the proven limit (schedulable, still ~2–3 tok/s); limit preserves proven throughput; memory = measured + 2 GiB |

Totals: **10 cores, 54 GiB** of requests.

```
48,114m available − 10,000m requested = 38,114m  ≈  38.1 cores free
1,257.9 GiB      −     54 GiB         = 1,203.9 GiB free
```

Even if all three are later re-sized upward to their limits, that is 22 cores —
still inside the budget.

### 6.3 ServingRuntime

`ai-models` **already contains** a `vllm-cpu-runtime` whose image digest is
identical to the one required
(`registry.redhat.io/rhaii/vllm-cpu-rhel9@sha256:578e9946e60a14596185937f6a083c1d42f3cff343b18648090b9ac80691d2e0`,
args `--port=8080 --model=/mnt/models --served-model-name={{.Name}}`). Verify
before applying; if it is absent, clone it from `cost-aware-inference-demo`:

```bash
$OC get servingruntime vllm-cpu-runtime -n cost-aware-inference-demo -o yaml \
  | sed 's/namespace: cost-aware-inference-demo/namespace: ai-models/; /resourceVersion:/d; /uid:/d; /creationTimestamp:/d' \
  | $OC apply -f -
```

### 6.4 Predictor YAML — model 1: `granite-embedding-125m`

```yaml
apiVersion: serving.kserve.io/v1beta1
kind: InferenceService
metadata:
  name: granite-embedding-125m
  namespace: ai-models
  annotations:
    serving.kserve.io/deploymentMode: Standard
    security.opendatahub.io/enable-auth: "false"
    opendatahub.io/model-type: embedding
    openshift.io/display-name: Granite Embedding 125M (CPU)
spec:
  predictor:
    minReplicas: 1
    maxReplicas: 1
    model:
      modelFormat:
        name: vLLM
      runtime: vllm-cpu-runtime
      storageUri: oci://registry.redhat.io/rhai/modelcar-ibm-granite-granite-embedding-125m-english:3.0
      args:
        - --runner=pooling
        - --dtype=bfloat16
        - --max-model-len=512
        - --max-num-seqs=8
        - --tensor-parallel-size=1
      env:
        - name: VLLM_CPU_KVCACHE_SPACE
          value: "1"
        - name: VLLM_CPU_NUM_OF_RESERVED_CPU
          value: "1"
      resources:
        requests:
          cpu: "1"
          memory: 4Gi
        limits:
          cpu: "4"
          memory: 6Gi
```

### 6.5 Predictor YAML — model 2: `jina-embeddings-v3` (optional)

```yaml
apiVersion: serving.kserve.io/v1beta1
kind: InferenceService
metadata:
  name: jina-embeddings-v3
  namespace: ai-models
  annotations:
    serving.kserve.io/deploymentMode: Standard
    security.opendatahub.io/enable-auth: "false"
    opendatahub.io/model-type: embedding
    openshift.io/display-name: Jina Embeddings v3 (CPU)
spec:
  predictor:
    minReplicas: 1
    maxReplicas: 1
    model:
      modelFormat:
        name: vLLM
      runtime: vllm-cpu-runtime
      storageUri: oci://quay.io/atarazana/modelcar-catalog:jina-embeddings-v3
      args:
        - --runner=pooling
        - --dtype=bfloat16
        - --max-model-len=8192
        - --max-num-seqs=8
        - --tensor-parallel-size=1
        - --trust-remote-code
      env:
        - name: VLLM_CPU_KVCACHE_SPACE
          value: "2"
        - name: VLLM_CPU_NUM_OF_RESERVED_CPU
          value: "1"
      resources:
        requests:
          cpu: "1"
          memory: 6Gi
        limits:
          cpu: "2"
          memory: 8Gi
```

### 6.6 Predictor YAML — model 3: `granite-3.1-8b-lab-v2`

```yaml
apiVersion: serving.kserve.io/v1beta1
kind: InferenceService
metadata:
  name: granite-31-8b-cpu
  namespace: ai-models
  annotations:
    serving.kserve.io/deploymentMode: Standard
    security.opendatahub.io/enable-auth: "false"
    opendatahub.io/model-type: generative
    openshift.io/display-name: Granite 3.1 8B (CPU)
spec:
  predictor:
    minReplicas: 1
    maxReplicas: 1
    model:
      modelFormat:
        name: vLLM
      runtime: vllm-cpu-runtime
      storageUri: oci://registry.redhat.io/rhelai1/modelcar-granite-3-1-8b-lab-v2:1.5-1747378709
      args:
        - --dtype=bfloat16
        - --enforce-eager
        - --enable-prefix-caching
        - --max-model-len=8192
        - --max-num-seqs=8
        - --tensor-parallel-size=1
      env:
        - name: VLLM_CPU_KVCACHE_SPACE
          value: "8"
        - name: VLLM_CPU_NUM_OF_RESERVED_CPU
          value: "1"
      resources:
        requests:
          cpu: "8"
          memory: 44Gi
        limits:
          cpu: "16"
          memory: 52Gi
      volumeMounts:
        - mountPath: /dev/shm
          name: shm
    volumes:
      - name: shm
        emptyDir:
          medium: Memory
          sizeLimit: 8Gi
```

> Note on arguments: `--served-model-name={{.Name}}` is supplied by the runtime
> template, so it must **not** be repeated in `model.args`. `--runner=pooling` is
> not in the base runtime, so it is passed per-model here (the alternative is a
> second runtime cloned from `rhxintel-loan/vllm-cpu-embed`, which bakes it in).

### 6.7 Acceptance check per model (must pass before deleting the old namespace)

```bash
NS=ai-models
for m in granite-embedding-125m jina-embeddings-v3 granite-31-8b-cpu; do
  $OC wait --for=condition=Ready isvc/$m -n $NS --timeout=15m
done

# embeddings
$OC exec -n $NS deploy/granite-embedding-125m-predictor -c kserve-container -- \
  curl -s -X POST http://localhost:8080/v1/embeddings -H 'Content-Type: application/json' \
    -d '{"model":"granite-embedding-125m","input":"hello"}' | head -c 200

# generative
$OC exec -n $NS deploy/granite-31-8b-cpu-predictor -c kserve-container -- \
  curl -s -X POST http://localhost:8080/v1/chat/completions -H 'Content-Type: application/json' \
    -d '{"model":"granite-31-8b-cpu","messages":[{"role":"user","content":"Say OK"}],"max_tokens":8}'
```

A model is only "verified" when it returns **HTTP 200 with a non-empty body**, not
merely `Ready=True` — §4.2 shows `Ready` can coexist with a broken data path.

---

## 7. What could make a CPU model fail to schedule or fail to start

Checked explicitly; status per item.

| # | Risk | Finding | Verdict |
|---|---|---|---|
| 1 | **Internet egress** | `hf://` failed once with `Failed to resolve 'huggingface.co'`; works now (HTTP 200 in 20 ms). `oci://` needs no egress because the images are already local | **Mitigated** by choosing OCI only |
| 2 | **Image pull at cold start** | All three modelcars use `imagePullPolicy: IfNotPresent` and run on this node **now**, so layers are in the local store | **Low risk** |
| 3 | **StorageClass** | `nfs-storage` (default) + `lvms-vg1` (default) both present. `ai-models/qwen3-14b-model` is `Bound` on `nfs-storage` | **OK.** The proposed pool needs no PVC at all |
| 4 | **SCC / PodSecurity** | `ai-models` carries `pod-security.kubernetes.io/audit,warn=restricted` with **no `enforce` label**; uid-range `1001430000/10000`; pod-security standard `restricted`. An accelerator-pool pod is already running there | **OK — proven by an existing pod** |
| 5 | **Modelcar init symlink** | Observed in `keycloak-oidc-demo`: `modelcar` container errored with `ln: failed to create symbolic link '/mnt/models/models': Permission denied` (21 restarts), and `kserve-container` then died with `OSError: Can't load the configuration of '/mnt/models'` (344 restarts). The same pattern succeeded in `rhxintel-loan` and `physical-ai-adjudicator` | **Real risk — watch on first deploy.** Has a 2-in-3 success rate on this node |
| 6 | **NetworkPolicy** | **No** NetworkPolicy in `ai-models` (verified: `No resources found`). `rhxintel-loan`'s `models-namespace-only` policy blocks cross-namespace ingress — proven, since `granite-embedding-125m` timed out from another namespace while `jina` and the 8B model answered 200 | **OK for reachability**; note `ai-models` models will be reachable cluster-wide |
| 7 | **ResourceQuota / LimitRange** | None in `ai-models` (`No resources found`) | **OK** — nothing will reject the request |
| 8 | **CPU manager policy** | `kubelet.kubernetes.io/configuration` annotation is absent; only `KubeletConfig{mountPods:500}`-style config exists (`maxPods: 500`). No static CPU-manager, so **no exclusive core pinning** | **OK, but no isolation** — vLLM competes for cores with neighbours |
| 9 | **Kubelet reserved** | capacity 288 vs allocatable 287.5 ⇒ only 0.5 core reserved | **OK** |
| 10 | **Pod count** | `maxPods: 500`; the node runs well under that | **OK** |
| 11 | **Throughput collapse when reducing requests** | vLLM binds one CPU worker per physical core of a single NUMA node and then runs under a CFS quota. Lowering the limit below the binding starves it (observed: 4-core limit ⇒ pinned at 4002m, and the 23-thread binding otherwise ⇒ 21-core plateau) | **Expected trade-off**, stated openly |
| 12 | **`VLLM_CPU_KVCACHE_SPACE` memory floor** | `=8` reserves 8 GB of KV cache unconditionally; it is a large part of the 26.4 / 42.0 GiB RSS | Set to `1`/`2` on the embedding models; kept at `8` for the 8B |
| 13 | **Single node** | One node, control-plane+worker. No rescheduling target; a node drain stops every model | **Structural** |
| 14 | **Readiness probe is `tcpSocket`** | Port 8080 opens during engine init, before weights are servable ⇒ traffic can arrive early. No liveness probe, so a wedged engine never self-heals | **Pre-existing pattern**; unchanged by this plan |

---

## 8. Explicit "unverified" list

1. **Whether a 3B-class generative CPU model can be provided at all.** No OCI
   modelcar for Qwen2.5-3B or Qwen2.5-1.5B exists on this cluster. Only `hf://`
   is available for those. **Not verified as OCI.**
2. **`openshell-demo/vllm-cpu` (`hf://Qwen/Qwen2.5-1.5B-Instruct`) never actually
   ran** — `minReplicas: 0`, Deployment `0/0`. Its start-up behaviour is untested.
3. **Whether the tag `registry.redhat.io/rhaii/vllm-cpu-rhel9:3.5` resolves to the
   pinned digest** `sha256:578e99…d2e0`. Could not resolve a tag to a digest
   without pulling. `physical-ai-adjudicator` runs the pinned digest successfully;
   `rhxintel-loan` runs the tag.
4. **The contents of `default/nfs-pvc-ai-models` (2000 Gi, RWX)** — the obvious
   place to stage CPU weights for `pvc://` use. Listing it would require creating
   a pod, which the read-only constraint forbids.
5. **The cause of the 17 `kserve-container` / 15 initializer restarts** on
   `qwen25-3b-cpu`. Events aged out (1 h TTL). `ContainerStatusUnknown`/137 only
   indicates sandbox recreation.
6. **The 4 m 32 s gap** between the storage initializer finishing and the model
   container starting. Hypotheses (image layer setup, scheduler pressure) are not
   distinguished.
7. **Peak CPU for `granite-3.1-8b-lab-v2`.** The `2617m` reading is a
   metrics-server average over ~15 s against a 48 s generation, so it
   **understates** the true peak. Only the 3B model produced a reliable plateau
   (11 consecutive 1 s samples at 20,978m).
8. **Provenance/permanence of `quay.io/atarazana/modelcar-catalog:jina-embeddings-v3`.**
   An individual's Quay repository; `ai-models` has no external pull secret
   configured. It relies on the node image cache. **If it disappears upstream, a
   pod rebuilt on a different node could not pull it.**
9. **Whether the modelcar symlink step succeeds in `ai-models`.** It failed in
   `keycloak-oidc-demo` (see risk #5) and succeeded in two other namespaces.
   Untested in `ai-models`.
10. **Whether `hf://` will work at a given cold start.** DNS for
    `huggingface.co` failed on 2026-11-19 and succeeds on 2026-12-11. Non-deterministic.
11. **Accelerator-pool interaction.** The `ai-models` accelerator pool was being
    created during this measurement (one pod in `1/2 Running` with
    `Readiness probe failed: dial tcp …:8080: connection refused`). Its final
    steady-state request footprint was not observable.
12. **Whether the Qwen2.5-3B weights survive migration.** They are only in an
    `emptyDir`; no PVC holds them. Unverified that a copy-out was ever made —
    as of this snapshot, none exists.

---

## 9. Action summary (ordered)

1. Confirm `ai-models/vllm-cpu-runtime` still matches the required digest (§6.3).
2. Apply the three `InferenceService` manifests in §6.4–6.6.
3. Run the acceptance checks in §6.7 — HTTP 200 with a body, not just `Ready`.
4. **Before** deleting `cost-aware-inference-demo`: if a 3B chat model is wanted,
   copy `/mnt/models` (5.8 GB) out of
   `qwen25-3b-cpu-predictor-…` onto a PVC. Otherwise it is lost and must be
   re-downloaded from the internet on next start.
5. Only then delete `cost-aware-inference-demo` — that releases 45.9 cores, of
   which the new pool consumes 10.
