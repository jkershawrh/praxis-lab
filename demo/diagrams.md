# Diagrams: the whole chain, and one piece at a time

Two kinds of diagram, both in Mermaid so they live in git and render where the
docs render (GitHub, VS Code preview, `mmdc` for PNG):

1. **Workflow / event diagrams** — what happens *in time*, for one request end to
   end and then per component (including the components that run on a timer or a
   control loop, not just the request path).
2. **Architecture (system) diagrams** — what exists *in space*: namespaces,
   containers, ports, the one node, and who holds which credential.

This file is descriptive. It adds no claim that is not already in
`README.md`, `install/README.md`, `install/STAGING.md` or `SCALE-TESTS.md`.

## How to read the edge tags

Every edge whose shape is a *claim* rather than plain structure carries one of
three tags. They are the point of the file; a diagram without them is a drawing
of what someone believed. Untagged boxes and arrows only state that an object
exists in that namespace, which is checkable with `oc get`.

| Tag | Means | Example |
|---|---|---|
| **`[M]`** | **Measured** on `rhgaudi3s2`: a recorded response, log line, counter, or timing exists in this repo. | `x-gateway-model-name` came back fully qualified in 5/5 runs |
| **`[C]`** | **Configuration**: the shape is exact because it was read from a live CR, manifest or env var — but that edge was not itself instrumented. | the shim's 2 s selector timeout |
| **`[I]`** | **Inferred**: upstream documentation or reasoning. Not observed here, and not to be quoted as a result. | the endpoint-picker's internal choice of pod |

`[I]` appears nowhere on an edge in this file. The one inferred hop in the chain
— which pod the endpoint picker picks — is not drawn, because a drawn arrow
would imply it was observed. See §3.

Status: drawn **2026-12-16** against cluster `5.0.0` / `rhods-operator.3.5.6`,
`oc diff -k` empty at commit `b89c9ea`.

---

## 1. Workflow (event) diagrams

### 1.1 End to end: one admitted request

The happy path, with the two facts that decide everything: the **label** comes
from the classifier and the **model id** comes from a map, not from the client.

```mermaid
sequenceDiagram
    autonumber
    participant C as Client<br/>pod or CronJob
    participant P as Praxis<br/>praxis-single:8080
    participant S as classify-shim<br/>:8081
    participant D as llm-d-sc<br/>:50051 gRPC
    participant E as MaaS Envoy<br/>openshift-ingress:443
    participant AU as Authorino<br/>:50051
    participant LI as Limitador<br/>:8081
    participant MA as maas-api<br/>:8443
    participant V as vLLM pod<br/>:8000 TLS

    C->>P: POST /v1/chat/completions<br/>model = "client-sent-name" [M]
    Note over P: selection filter is conditioned on<br/>POST + /v1/chat/completions [C]
    P->>S: POST /classify, 2 s timeout [C]
    Note over S: VISION (image part) and CODE (code structure)<br/>are decided here, before llm-d-sc [C]
    S->>D: gRPC Classify
    D-->>S: 4 ranked labels + scores, no route field [M]
    S-->>P: label SIMPLE 0.9995 [M]
    Note over S: SIMPLE + >=3.5k estimated tokens -> LONG<br/>>=7k -> XLONG (the one post-classifier gate) [C]
    Note over P: PRAXIS_SEMANTIC_SELECTOR_MAP<br/>SIMPLE -> qwen25-3b-maas<br/>MEDIUM/COMPLEX/XLONG -> qwen3-14b-maas<br/>REASONING -> qwen3-30b-thinking-maas<br/>CODE -> qwen3-coder-30b-a3b-maas<br/>VISION -> qwen3-vl-8b-maas<br/>LONG -> granite-31-8b-cpu-maas<br/>else -> granite-31-8b-maas [C]
    P->>P: body model := publishers/ai-models/models/qwen25-3b-maas<br/>X-Gateway-Model-Name := same [M]
    Note over P: router matches the CPU id exactly,<br/>everything else takes maas-accel,<br/>and both clusters are the same Service [C]
    P->>E: HTTPS 443, SNI = gateway svc<br/>Authorization := Bearer MAAS_API_KEY [C]
    Note over E: ext_proc payload-pre-processing reads<br/>body model and rewrites the header verbatim [M]
    E->>AU: auth-service, 200 ms deadline, failureMode deny [C]
    AU->>MA: POST /internal/v1/api-keys/validate<br/>then /internal/v1/subscriptions/select [M]
    MA-->>AU: user, groups, subscription
    AU-->>E: 200 + identity [M]
    E->>LI: rate-limit check, 100 ms, failureMode allow [C]
    LI-->>E: allow, ledger authorized_calls +1 [M]
    Note over E: route table only contains<br/>publishers/ns/models/name<br/>and the body model is rewritten to the short id [M]
    E->>V: HTTPS 8000, per-model cluster [M]
    V-->>E: completion + usage block<br/>non-streamed in every run here
    E->>MA: payload-processing token accounting [C]
    Note over E,MA: fail-open by config, so an<br/>unavailable counter bills nothing, silently [C]
    E-->>P: 200, x-gateway-model-name fully qualified [M]
    P-->>C: body model = qwen25-3b-maas (short) [M]
```

Wall clock for that round trip, `curl` total from a pod, 12–24 output tokens:
**1.93–2.75 s** on the CPU branch and **0.17–0.31 s** on the accelerator branch
`[M]` (`README.md`, "Measured run"). Those are a handful of samples, not a
benchmark.

**The one edge that lies on a bad day.** `[M]` Between the Envoy front door and
Authorino, the idle-500 dies: a 23-byte `Internal Server Error.` from inside
Kuadrant's WASM shim, before the rate-limit check, 5 times in 118 requests on
2026-12-16, never since. The diagram shows the auth hop because that is where
the evidence puts it. The body of the response is not a second mystery: this
*is* what `failureMode: deny` returns when the auth call fails — induced on
purpose the same day, 6 of 6 requests, same 23 bytes, no upstream — so a 500
here is fail-closed behaving as configured, not a stray error. What remains
unknown is why the auth call sometimes fails on its own.

### 1.2 Outcomes: every branch one request can take

Same chain, drawn as decisions. This is the useful picture for support: each
terminal state here was observed, or is configured and marked as such.

```mermaid
flowchart TD
    A["POST /v1/chat/completions<br/>body model = anything"] --> B{"path is<br/>chat completions?"}
    B -->|"no"| B1["selection skipped<br/>catch-all to maas-accel"]
    B1 --> B2["MaaS root sees the client id<br/>no route, 404 NR [M]"]
    B -->|"yes"| C{"shim answers<br/>within 2 s?"}
    C -->|"pod gone, steady state"| D["else branch: granite-31-8b-maas<br/>200, degrades up [M]"]
    C -->|"pod still terminating"| D2["500 once, transition window [M]"]
    C -->|"label + score"| E["map label to publisher id [C]"]
    E --> F["body model and header overwritten<br/>client value cannot survive [M]"]
    F --> G{"MaaS admission"}
    G -->|"no token, or a bad one<br/>(auth service answering)"| G1["401 before any model [M]"]
    G -.->|"auth service unreachable:<br/>deny applies to everyone"| G4["500, 23-byte body,<br/>even with no token [M]"]
    G -->|"key valid, subscription<br/>does not list this model"| G2["403 [M]"]
    G -->|"subscription quota spent"| G3["429 token rate limit [M]"]
    G -->|"admitted"| H{"route matches<br/>publishers/ns/models/name?"}
    H -->|"no"| H1["404 NR [M]"]
    H -->|"yes"| I["vLLM 200, served id short [M]"]
```

Two notes that the drawing cannot carry:

- The 403 in `[M]` was observed on `publishers/ai-models/models/...` because the
  policy derives its model key from the path's *publisher namespace*, not the
  model (`migration/maas-enablement-investigation.md`, Step 13). Routing was
  fine; the subscription scope was not.
- The 429 was `[C]` until it was measured on 2026-12-16 in `qs-factory`: a
  `maas-metered` key (120 tokens / 1m per model), the gateway called directly so
  Praxis is not in the path. Shape: **18 bytes of `text/plain`
  `Too Many Requests`**, ~0.1 s, **no** `ratelimit-*` header and no
  `Retry-After`. Semantics: the limit is checked at the **start** of a request
  against usage already reported, so the request that crosses the ceiling
  **succeeds** and its successor is refused — ~40-token requests give exactly
  `200, 200, 200, 429`, while one `max_tokens: 150` request gives `200` then
  `429`. The count is aggregated per subscription and model, not per key. The
  handoff's `admission-metered` beat is therefore reproducible rather than
  arithmetic; the 2026-12-11 run recorded only 200s because the window was
  empty.
- The dashed 500 branch is a different failure class, not a bigger 401. When the
  auth service itself does not answer, `failureMode: deny` returns a **local 500**
  with a 23-byte `Internal Server Error.` — and a caller with **no** token gets
  that 500 rather than the 401. Measured 2026-12-16 by inducing an outage; see
  `install/overlays/rhgaudi3s2/evidence/2026-12-16-authorino-deny.md`.

### 1.3 Praxis: request pipeline and its two other listeners

```mermaid
flowchart LR
    C["client"] --> L["listener demo-gateway<br/>0.0.0.0:8080"]

    subgraph CHAIN["filter_chain, in order [C]"]
        direction TB
        F1["1 selection<br/>model_selection<br/>POST /v1/chat/completions only"]
        F2["2 model-routing<br/>router + load_balancer"]
        F3["3 upstream-credentials<br/>credential_injection"]
        F1 --> F2 --> F3
    end

    L --> F1
    F1 -.->|"POST /classify 2 s"| SH["classify-shim:8081"]
    F1 -.->|"env map + default model"| MAP["selector map<br/>SIMPLE / else"]
    F3 -.->|"Bearer from secret"| SEC["secret maas-api-key"]
    F3 --> GW["maas gateway:443<br/>TLS verified with upstream_ca_file"]
    F2 -.->|"both clusters: same endpoint"| GW

    subgraph HEALTH["separate listener [C]"]
        direction TB
        H1["0.0.0.0:9902<br/>/healthy /ready /metrics"]
        H2["127.0.0.1:9901<br/>admin API, mutation endpoints"]
    end

    subgraph START["startup events [M]"]
        direction TB
        S1["config parsed, upstream_ca_file = Some(...)"]
        S2["readiness = HTTP GET /ready on 9902"]
        S3["/ready proves process + config only,<br/>never the map or the upstream"]
    end
```

What is deliberately absent from the request path: any model knowledge beyond
the two-entry map, and any check on whether the caller may use the model. Those
belong to the next hop. `[M]` `<br>` measured: ~10 millicores at 128 concurrent,
so Praxis was never the limiting hop.

### 1.4 classify-shim and llm-d-sc: label in, labels out

```mermaid
sequenceDiagram
    participant P as Praxis
    participant S as classify-shim
    participant D as llm-d-sc

    P->>S: POST /classify {"input": "..."} [C]
    S->>D: gRPC, target bakeoff-llm-d-sc.ai-models.svc:50051 [C]
    Note over D: 4 labels, 48 anchors,<br/>revision scr-default-anchors-v1 [M]
    D-->>S: ranked scores
    S-->>P: {"label":"SIMPLE","score":0.999501,<br/>"ranked":[4 pairs],"classifier_id":"complexity"} [M]
    Note over S: converts gRPC to HTTP,<br/>llm-d-sc has no HTTP and no metrics<br/>surface, so the shim is the only view [M]
```

The shim is deliberately trivial — `500m`/`256Mi` — and answers ~130–200 rps
`[M]`, which is 3–5× the accelerator pair and ~10–14× the *tuned* CPU pool. It
is not the bottleneck, and it is not a router: it returns a label, never a
model.

### 1.5 MaaS gateway: the filter chain, in order

One Envoy, three things that can each say no, in a fixed order. The order matters
more than any single policy.

```mermaid
flowchart TD
    R["request arrives on 443<br/>Host = gateway service name"] --> P1["ext_proc payload-pre-processing<br/>body model -> X-Gateway-Model-Name, verbatim [M]"]
    P1 --> P2{"Kuadrant WASM shim<br/>auth-service -> Authorino<br/>200 ms, failureMode deny [C]"}
    P2 -->|"denied: 401, or 403 on subscription scope [M]"| X1["rejected before any model [M]"]
    P2 -->|"ok: identity + subscription"| P3{"rate-limit check<br/>Limitador 100 ms, fail open [C]"}
    P3 -->|"over budget"| X2["429 [M]"]
    P3 -->|"under budget"| P4["router: route table keyed on<br/>publishers/ns/models/name [M]"]
    P4 -->|"no route"| X3["404 NR [M]"]
    P4 -->|"route found"| P5["upstream cluster to the<br/>LLMInferenceService endpoint"]
    P5 --> P6["response path:<br/>ext_proc payload-processing counts tokens [C]"]
    P6 --> P7["response to caller,<br/>usage included"]
    P2 -.->|"auth call fails and deny applies:<br/>local 500, 23-byte body [M]"| X4["500, upstream never answers [M]"]
```

The asymmetry is the design: auth **denies** on failure, rate-limit **allows**
on failure, token accounting **allows** on failure. Two of the three fail open,
and only one of those is a billing hole rather than a availability choice
(`STAGING.md` item 8). "Deny" here is fail-**closed**, and it renders as a
`500`, not a `403`: with the auth call failing, the shim replies locally before
any identity exists, so there is nothing to name in a 4xx. That is also why a
caller with no credential gets a 500 during an auth outage, and why a 401-based
alert cannot see this failure mode.

### 1.6 MaaS API: minting a key through the front door

```mermaid
sequenceDiagram
    autonumber
    participant U as operator or console
    participant E as MaaS Envoy:443
    participant AU as Authorino
    participant MA as maas-api:8443
    participant DB as Postgres (POC)

    U->>E: POST /maas-api/v1/api-keys<br/>Authorization: Bearer OpenShift token<br/>{"name":"demo-praxis","subscription":"maas-unlimited"} [M]
    E->>AU: auth-service
    AU->>AU: TokenReview or API-key validation
    AU->>MA: /internal/v1/api-keys/validate<br/>/internal/v1/subscriptions/select [M]
    Note over AU,E: Authorino injects X-MaaS-Username<br/>(and X-MaaS-Group for MaaS API-key callers) [M]
    E->>MA: the original request, now with both headers
    MA->>DB: create key, bind to subscription
    MA-->>E: 201, key shown once
    E-->>U: key, valid ~90 days
    Note over U,MA: calling maas-api directly returns 500<br/>"Missing or empty username header" [M]
```

`[M]` The 8443 trap belongs to this diagram: the Service exposes **443** only;
8443 hangs for the full client timeout and reads as "the cluster is broken".
Also `[M]`: Authorino only reaches `maas-api` after the service CA is added to
its trust store — without that fix every API key minted fine and every API key
then failed admission with a 500.

### 1.7 Model pool: what happens between `apply` and Ready

```mermaid
sequenceDiagram
    autonumber
    participant H as human or CI
    participant K as LLMInferenceService<br/>controller
    participant D as Deployment + Service
    participant N as kubelet
    participant V as vLLM container

    H->>K: oc apply -k overlays/rhgaudi3s2
    K->>D: reconcile Deployment, Service, HTTPRoute<br/>parent = maas-default-gateway [C]
    D->>N: schedule pod: cpu, memory, 1 accelerator [C]
    N->>V: pull image, mount modelcar at /mnt/models [C]
    V--xV: first start can hit HFValidationError<br/>on an empty /mnt/models, then restart [M]
    V->>V: load weights, bind 8000 with KServe TLS [M]
    V-->>N: /health 200
    N-->>D: Ready, endpoints populated
    Note over N,D: readiness + startup probes mean a loading<br/>pod never receives traffic, 60 x 10 s [M]
    Note over V: warm start matters: first request after<br/>a rollout ~2.6 s even on the accelerator [M]
```

`[M]` Two consequences that are visible only here: a fresh replica restarts
once (modelcar race) and takes ~5 min to be Ready, and a **template** change
used to be unable to roll at all — with two replicas and zero free cards,
`maxSurge: 25%` creates a third pod that can never schedule, so the update was an
outage (~6.5 min measured), not a rolling update. **That condition is gone since
2026-12-17:** three accelerator cards are free, so the surge pod schedules and
the rollout rolls. The trap returns the moment the free cards are spent.

### 1.8 The reconciler: why editing the wrong object is a trap

Three separate failure modes, all measured, all from the same control loop.

```mermaid
flowchart TD
    subgraph GOOD["supported path"]
        A1["change the LLMInferenceService<br/>spec.replicas or<br/>spec.template.containers[0].resources"] --> A2["controller reconciles<br/>Deployment, Service, HTTPRoute"]
        A2 --> A3["new ReplicaSet<br/>2/2 ready [M]"]
    end

    subgraph REVERT["direct edit, reverted"]
        B1["oc patch deploy granite-...-kserve"] --> B2["controller rewrites it in ~2 min<br/>'Updated v1.Deployment ai-models/...' [M]"]
    end

    subgraph WIPE["merge patch on containers"]
        C1["strategic/merge patch on<br/>spec.template.containers"] --> C2["the whole list is replaced"]
        C2 --> C3["image, args and accelerator request lost"]
        C3 --> C4["RuntimeError: Failed to infer device type [M]"]
    end

    subgraph SURGE["replica change with no free card"]
        D1["CR update with 2 replicas and 0 free cards"] --> D2["maxSurge 25% adds a 3rd pod"]
        D2 --> D3["3rd pod Pending, old pods not deleted"]
        D3 --> D4["no granite path for ~6.5 min [M]"]
    end
```

`[M]` There is a fourth, quieter one: a **stale ReplicaSet** left behind by a
failed rollout keeps its card and CPU claim, so the next pod reports
`0/1 nodes are available: 1 Insufficient cpu` and garbage collection will not
clean it while its pods are `Pending`. The CRD exposes no `strategy` field, so
the only supported repair is deleting pods by hand, in a window.

### 1.9 Scheduler and kubelet: the events that decide placement

```mermaid
flowchart LR
    P["pod spec<br/>requests.cpu, memory,<br/>habana.ai/gaudi: 1"] --> F1{"free accelerator<br/>card?"}
    F1 -->|"no, 8/8 held"| X1["Pending: insufficient<br/>habana.ai/gaudi [M]"]
    F1 -->|"yes"| F2{"free CPU request<br/>3300m on this node?"}
    F2 -->|"no"| X2["Pending: Insufficient cpu [M]"]
    F2 -->|"yes"| S["scheduled, kubelet starts"]
    S --> K1["readiness/startup probes gate traffic [M]"]
    S --> K2["cpuManagerPolicy = none:<br/>no exclusive core sets [C]"]
    S --> K3["cgroup CPU limit can throttle<br/>independently of requests [M]"]
```

`[M]` When this was written the node was at **284200m of 287500m** CPU requests
(98%) while using ~30% of its cores, and **8 of 8** cards were held. That single
sentence explained why a 4-CPU second replica would have been fragile and why a
1-CPU one fit. **Both numbers have since moved:** after the 2026-12-17 cleanup
the node is ~237 cores requested of 287 (≈50 free), and as of 2026-12-18 **6 of
8** cards are held (the vision model took one of the three that were free), so
the packing argument no longer binds — the binding constraint is now the card
count alone, with two free as the surge slot.

### 1.10 Scheduled verification and alert delivery

The only part of the system that runs on a clock rather than a request.

```mermaid
flowchart LR
    CJ["CronJob praxis-e2e<br/>*/30, Forbid, backoffLimit 0 [C]"] --> J["Job pod"]
    J --> W["warm-up request<br/>(masks the idle-500) [M]"]
    W --> E["6 prompts, label read from shim,<br/>model read from response [M]"]
    E -->|"all match"| OK["Complete, OK: 6 of 6 [M]"]
    E -->|"any mismatch"| FAIL["Failed, exit 1 [M]"]
    OK --> KM["kube_cronjob_status_last_successful_time"]
    FAIL --> KF["kube_job_status_failed"]
    KF --> R1["PraxisRoutingCheckFailed, for 5m"]
    KM --> R2["PraxisRoutingCheckStale, for 10m<br/>unless CronJob suspended"]
    R1 --> TR["thanos-ruler-user-workload<br/>reads the platform querier [M]"]
    R2 --> TR
    TR --> AM["alertmanager-user-workload"]
    AM --> AC["AlertmanagerConfig, OnNamespace<br/>namespace: agma-spike only [M]"]
    AC --> SINK["alert-sink pod log<br/>firing in 67 s, resolved ~4 min [M]"]
    SINK -.->|"no pager, no human [M]"| GAP["delivered, not escalated"]
```

`[M]` The warm-up is load-bearing and is also the honesty problem: a scheduled
check that warms up cannot catch a first-request-after-idle failure.

---

## 2. Architecture (system) diagrams

### 2.1 Whole system: namespaces, containers, and the two planes

Solid = request/data plane. Dashed = control plane or telemetry. No edge here is
inferred: the one unmeasured hop in the whole chain is the endpoint picker's
internal choice of pod, and it is deliberately not drawn (see section 3).

```mermaid
flowchart TB
    subgraph CLIENT["client side"]
        OP["operator with oc<br/>or the verify-e2e client"]
        CJ["CronJob praxis-e2e"]
    end

    subgraph AGMA["agma-spike - demo application"]
        PX["praxis-single<br/>8080 / 9901 / 9902"]
        SH["classify-shim<br/>8081"]
        CM["ConfigMap praxis-demo-config<br/>key: single.yaml"]
        SEC["Secret maas-api-key"]
        SINK["alert-sink"]
    end

    subgraph AIM["ai-models - model platform"]
        SC["llm-d-sc<br/>50051 gRPC"]
        Q["LLMInferenceService<br/>qwen25-3b-maas x1"]
        G["LLMInferenceService<br/>granite-31-8b-maas x1"]
        M["LLMInferenceService<br/>qwen3-14b-maas x2"]
        TH["LLMInferenceService<br/>thinking 30B x1, coder x1<br/>(since 2026-12-17)"]
        VL["LLMInferenceService<br/>vision 8B x1<br/>(since 2026-12-18, by name)"]
    end

    subgraph ING["openshift-ingress - MaaS gateway"]
        GW["Gateway maas-default-gateway<br/>Envoy pod 1/1, 443 only"]
        PP["payload-pre-processing<br/>payload-processing x2<br/>ext_proc in the filter chain"]
        RT["HTTPRoute per LLMInferenceService<br/>publishers/ns/models/name"]
    end

    subgraph KUAD["kuadrant-system"]
        AU["Authorino 50051"]
        LI["Limitador 8081"]
        KO["kuadrant-operator<br/>+ AuthConfig x13"]
    end

    subgraph MAAS["redhat-ai-gateway-infra"]
        MA["maas-api 8443"]
        DB["maas-db, Postgres POC"]
    end

    subgraph CRS["models-as-a-service - CRs only"]
        SUB["MaaSSubscription<br/>maas-unlimited / maas-metered"]
        POL["MaaSAuthPolicy<br/>MaaSModelRef, TokenRateLimitPolicy"]
    end

    subgraph OBS["observability"]
        UWP["UWM Prometheus"]
        TR["thanos-ruler-user-workload"]
        UWA["alertmanager-user-workload"]
    end

    OP --> PX
    CJ --> PX
    PX --> SH
    SH --> SC
    PX --> GW
    GW --> AU
    GW --> LI
    AU --> MA
    GW --> RT
    RT --> Q
    RT --> G
    MA --> DB
    GW -.->|"ext_proc"| PP
    UWP -.->|"scrape 9902"| PX
    TR -.->|"evaluate rules"| UWP
    UWA -.->|"webhook"| SINK
    CM -.-> PX
    SEC -.-> PX
    POL -.->|"generates policy + AuthConfig"| KO
    SUB -.->|"quota ceiling"| KO
    KO -.->|"reconciles"| AU
    KO -.->|"reconciles"| LI
    KO -.->|"generates"| RT
```

The placement asymmetry is worth stating: **`agma-spike` is the demo**,
**`ai-models` belongs to the platform**, and the gateway lives in
`openshift-ingress` because that is what the MaaS install owns. The bundle
creates none of the platform namespaces — that is why `install/README.md` lists
them as prerequisites rather than resources.

Namespace placement above was read back from the live cluster on 2026-12-16
(`oc get pods -A`), not inferred from the install manifests. One correction that
came out of doing that: the two `payload-*` ext_proc deployments run in
`openshift-ingress` next to the gateway, **not** beside `maas-api` in
`redhat-ai-gateway-infra`. `maas-controller` is in `redhat-ods-applications`.

### 2.2 Piece: `agma-spike`

```mermaid
flowchart LR
    subgraph NS["namespace agma-spike - restricted SCC"]
        SVC["Service praxis-single<br/>8080 only"]
        DEP["Deployment praxis-single<br/>1 replica"]
        CM["ConfigMap praxis-demo-config<br/>single.yaml"]
        SEC["Secret maas-api-key<br/>env MAAS_API_KEY"]
        CA["ConfigMap openshift-service-ca.crt<br/>mounted /etc/praxis-ca"]
        SH["Deployment classify-shim<br/>+ Service 8081"]
        CR["CronJob praxis-e2e<br/>+ ConfigMap praxis-e2e-script"]
        SNK["Deployment alert-sink<br/>+ Service"]
        PM["PodMonitor praxis-single<br/>opt-in kustomization"]
        SA["ServiceAccount<br/>demo-operator-jkershaw<br/>edit here, view elsewhere"]
        OLD["pre-existing lab objects<br/>praxis, praxis-policy<br/>not in this bundle"]
    end

    SVC --> DEP
    CM --> DEP
    SEC --> DEP
    CA --> DEP
    CR -->|"POST via Service DNS"| SVC
    PM -.->|"scrape container port metrics"| DEP

    subgraph PORTS["one pod, three listeners"]
        P1["8080 public<br/>data plane"]
        P2["9902 all interfaces<br/>/healthy /ready /metrics"]
        P3["9901 loopback<br/>admin, mutation"]
    end
    DEP --- PORTS
```

The Service deliberately exposes only 8080. Putting 9902 on it would give the
metrics listener a stable cluster DNS name, which is why the scrape is a
PodMonitor rather than a ServiceMonitor. `[M]`

`[M]` Two Deployments in this namespace, `praxis` and `praxis-policy`, predate
the bundle and belong to the Track 1 lab project. They are drawn separately
because they are not part of `oc diff -k` and would otherwise look like drift.

### 2.3 Piece: `ai-models`

```mermaid
flowchart TB
    subgraph NS["namespace ai-models - owned by the platform"]
        SC["Service bakeoff-llm-d-sc<br/>50051 gRPC only"]

        subgraph CPU["CPU pool"]
            QCR["LLMInferenceService<br/>qwen25-3b-maas"]
            QD["Deployment 1/1<br/>req 8 CPU / 24Gi<br/>limit 48 CPU / 32Gi"]
            QP["vLLM CPU pod<br/>HF weights, no accelerator request"]
        end

        subgraph ACC["accelerator pool"]
            GCR["LLMInferenceService<br/>granite-31-8b-maas"]
            GD["Deployment 2/2<br/>req 1 CPU / 32Gi / 1 card each"]
            GP1["vLLM pod, modelcar<br/>OCI image, /mnt/models"]
            GP2["vLLM pod, modelcar"]
        end

        R1["HTTPRoute qwen25-3b-maas-kserve-route"]
        R2["HTTPRoute granite-31-8b-maas-kserve-route"]
        NP["no NetworkPolicy<br/>no ServiceMonitor [M]"]
    end

    QCR --> QD --> QP
    GCR --> GD
    GD --> GP1
    GD --> GP2
    QCR --> R1
    GCR --> R2
    R1 -->|"parent gateway"| GW["maas-default-gateway<br/>openshift-ingress"]
    R2 -->|"parent gateway"| GW
```

Three facts that belong on the picture because they constrain everything else:
`qwen` cannot have a second replica (8-core request vs 3300m free); `granite`
holds 2 of the 8 cards; and the absence of a NetworkPolicy is why vLLM
`/metrics` is readable from another namespace by pod IP, with no history behind
it because no ServiceMonitor scrapes it. `[M]`

### 2.4 Piece: the gateway and the MaaS control plane

```mermaid
flowchart TB
    subgraph ING["openshift-ingress"]
        GWCR["Gateway maas-default-gateway<br/>listener 443, TLS"]
        ENV["Envoy pod 1/1<br/>server.concurrency 2 [C]"]
        PRE["payload-pre-processing<br/>body model to header"]
        POST["payload-processing x2<br/>token counting"]
        HR["HTTPRoute per LLMInferenceService<br/>prefixes /ai-models/... and /publishers/..."]
    end

    subgraph KUAD["kuadrant-system"]
        AUTH["Authorino<br/>trust store = image roots + service CA"]
        LIM["Limitador<br/>per-route counters"]
        AC["AuthConfig x13<br/>generated by maas-controller"]
        OP["kuadrant-operator"]
    end

    subgraph INFRA["redhat-ai-gateway-infra"]
        API["maas-api<br/>key minting, subscription select"]
        PG["maas-db, Postgres POC"]
    end

    subgraph POLICY["models-as-a-service"]
        AP["MaaSAuthPolicy"]
        SS["MaaSSubscription x2"]
        MR["MaaSModelRef x2"]
    end

    GWCR --> ENV
    ENV --> HR
    ENV -.->|"auth-service 200 ms, deny"| AUTH
    ENV -.->|"rate-limit 100 ms"| LIM
    ENV -.->|"ext_proc request"| PRE
    ENV -.->|"ext_proc response"| POST
    AUTH -.->|"validate + select"| API
    API --> PG
    AP -->|"generates"| AC
    SS -->|"token ceilings"| AC
    MR -->|"publishes ids"| HR
    OP -->|"reconciles"| AC
    AC --> AUTH
```

`[M]` One detail on the Authorino box is not cosmetic: its trust store had to be
patched through the `Authorino` CR to include the cluster service CA. Without
it, every API key failed admission with a 500 that looked like a MaaS bug and
was a TLS handshake error.

### 2.5 Piece: this node, and why anything fits

```mermaid
flowchart TB
    subgraph NODE["rhgaudi3s2.fm2aihpcsed.com - one node, one failure domain"]
        direction LR
        subgraph POOL["model pools"]
            Q["qwen25-3b-maas<br/>8 CPU request, 1 replica"]
            G1["granite replica 1<br/>1 CPU, 1 card"]
            G2["granite replica 2<br/>1 CPU, 1 card"]
        end
        subgraph PLAT["platform and demo pods"]
            X["gateway, Authorino, Limitador,<br/>maas-api, ext_proc x3, Postgres,<br/>llm-d-sc, Praxis, shim, sink"]
        end
    end

    subgraph LEDGER["capacity ledger, 2026-12-16 [M]"]
        direction TB
        L1["CPU requests 284200m of 287500m = 98%"]
        L2["CPU limits 201% of allocatable"]
        L3["free request 3300m"]
        L4["accelerator cards 8 allocatable, 8 held<br/>granite 2, other workloads 6"]
        L5["measured use under C=128:<br/>26-32% CPU, granite 1.0-3.0 cores each"]
    end

    subgraph NUMA["NUMA layout [M]"]
        direction TB
        N1["node 0: cores 0-23 + SMT 144-167"]
        N2["node 1: cores 24-47 + SMT 168-191"]
        N3["qwen bound 0-47 (overlay); memory<br/>still bound to node 0"]
        N4["cpuManagerPolicy = none, no<br/>exclusive core sets"]
    end

    Q --> L1
    G1 --> L4
    G2 --> L4
    Q --> N3
```

`[M]` The gap between 98% requested and ~30% used is the whole story of the
second replica: it is cheap in practice and fragile on paper. A 4-CPU request
would fit by ~300m and stay one unrelated pod away from `Pending`; 1 CPU leaves
~3.3 cores.

### 2.6 Piece: who holds which credential

Only one hop in the request path holds a secret: Praxis, which injects the MaaS
key. Everything else is a token, a certificate, or nothing.

```mermaid
flowchart LR
    B["browser or CLI<br/>holds no upstream key"] -->|"plain request"| PX
    PX["Praxis<br/>MAAS_API_KEY from Secret<br/>replaces client Authorization [C]"]
    PX -->|"Bearer &lt;MaaS key&gt;, injected.<br/>The client never holds it [C]"| GW
    GW["MaaS Envoy"]
    GW -->|"X-MaaS-Username / Group<br/>injected by Authorino"| API["maas-api"]
    AU["Authorino<br/>trusts service CA via mounted bundle [M]"]
    GW -.-> AU
    CL["curl from a pod<br/>needs -k or the service CA"] --> GW
    KC["kubeconfig<br/>SA token, pinned CA,<br/>tls-server-name [M]"] -.->|"oc only, not the data plane"| K8S["API server"]
    PX -.->|"a caller-supplied Authorization<br/>is replaced, not forwarded [M]"| GW
```

`[M]` The client never holds the upstream key: `credential_injection` replaces
whatever `Authorization` the caller sent. That replacement was observed on
Track 1, where a caller-supplied header produced a 200 from the mock upstream
and appeared nowhere in the gateway log; here it is also the reason the demo
console can render "key: present" without rendering a key.

`[C]` The key itself is in `secret/maas-api-key`, mounted as `MAAS_API_KEY`. It
is not in git, not in the video, and not in this file. Redacting it in a diagram
is the same rule as redacting it in a UI.

---

## 3. What these diagrams do not show

- **No high availability.** One node, one failure domain, no PDBs. The two
  `granite` pods are throughput, not redundancy, and a drain takes that path
  down.
- **No external client path.** `agma-spike` has no Route; everything measured
  originates from a pod. The browser path through a console Route is a build
  target in `HANDOFF-codex-video.md`, not a measured edge.
- **No network isolation.** `ai-models` has no NetworkPolicy, so the picture's
  lack of a wall is accurate.
- **No second tenant.** Access is `system:authenticated`, one subscription, one
  shared key.
- **No streaming.** All measured requests are non-streamed totals.
- **No endpoint-picker detail.** The hop from the gateway's per-model route to a
  specific vLLM pod is drawn as one arrow; the picker's internal choice is `[I]`.
- **No image portability.** The Praxis and shim images are cluster-local; the
  diagram shows the namespaces, not a registry you can pull from.

## 4. Where each claim comes from

| Claim in a diagram | Source |
|---|---|
| model ids, header/body asymmetry, five prompts, wall clock | `README.md` "Measured run" |
| body model to header rewriting, 404 NR, 403 scope, TLS 8000 | `migration/maas-enablement-investigation.md` Step 13 |
| Authorino CA trust, key minting 500, X-MaaS-Username | same, Step 9 and Step 5–7 |
| gateway delta +19 ms, decode unchanged, CPU pool unmeasurable | same, Step 14 |
| idle-500 hop, 23-byte body, ledger evidence, rates | `SCALE-TESTS.md` trap 1; `overlays/rhgaudi3s2/evidence/2026-12-16-idle-500.md` |
| two replicas, 27–31 vs ~41 rps, revert, merge-patch wipe, surge deadlock | `evidence/2026-12-16-accelerator-scaling.md`; `SCALE-TESTS.md` |
| 98% requests, 3300m free, 8/8 cards, NUMA, why 48 | `overlays/rhgaudi3s2/host-facts.md` |
| sizing table, rollout and quota policy, open items 1–8 | `install/STAGING.md` |
| listeners, filter chain order, clusters, CA file | `install/base/config/single.yaml` |
| probes, PodMonitor, rules, alert delivery | `install/README.md`; `evidence/2026-12-16-alert-delivery.md` |
| component inventory, ports, 443-only, SCC | `HANDOFF-codex-video.md` section 4 |
