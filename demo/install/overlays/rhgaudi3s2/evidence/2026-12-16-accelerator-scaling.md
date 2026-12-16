# Evidence: a second accelerator replica, 2026-12-16

Raw record behind `../../../SCALE-TESTS.md` section 2 and the `granite-scale.yaml`
patch in this overlay. The claim it supports: **this node had one spare Intel
accelerator, and serving the 8B model on two of them raises aggregate throughput
from 27–31 rps to ~41 rps, without contention between the replicas.**

Nothing here is redacted: no key, no token, no password.

## Starting point

`base/llmisvc-granite-31-8b.yaml` declares `replicas: 1` and `requests.cpu: "4"`,
which is the honest default for a host nobody has measured. On this host that left
one of eight `habana.ai/gaudi` devices unrequested:

```
$ oc get node rhgaudi3s2.fm2aihpcsed.com -o jsonpath='{.status.capacity.habana\.ai/gaudi}'
8
# derived, not a single command: sum requests.habana.ai/gaudi over all
# non-terminated pods in every namespace
requested: 7 of 8  free: 1
```

## Method

Identical to the earlier runs, so the numbers are comparable:

- Client wall clock, from a fixed-duration load generator running **inside**
  `agma-spike` (`/opt/load/load.sh`), 20 s target per run, `max_tokens=32`.
- Plain HTTP POSTs to the raw TLS endpoint of the workload service
  (`https://granite-31-8b-maas-kserve-workload-svc.ai-models.svc:8000`), and, for
  the per-pod numbers, directly to `https://<podIP>:8000`.
- Per-pod counters scraped from vLLM's own `/metrics` on the same port.
- Node and pod CPU sampled with `oc adm top`.

`ai-models` has **no** NetworkPolicy, so the metrics endpoint is reachable from
`agma-spike` — that corrects an older claim in `SCALE-TESTS.md` trap 7.

## One replica saturates at 27–31 rps

Pod `10.128.0.234`, 4 days old, `requests.cpu: 4`:

| Concurrency | rps | mean | p50 | p95 |
|---|---|---|---|---|
| 16 | 27.35 | 0.565 s | 0.557 s | 1.185 s |
| 64 | 28.88 | 2.036 s | 2.051 s | 2.790 s |
| 64 (repeat) | 26.08 | 2.224 s | 2.220 s | 2.988 s |
| 64 (repeat) | 29.42 | 2.013 s | 2.011 s | 2.708 s |
| 128 | 30.51 | 3.528 s | 3.834 s | 4.417 s |

Every request returned `200` — 3082 of them across the five runs. Throughput stays
inside 26–31 rps across an 8× rise in concurrency while mean latency rises 6.2×:
the replica is saturated from 16 concurrent onward, and the extra concurrency is
queueing.

*Inference, not measurement:* this shape is consistent with `--max-num-seqs=16`
being the per-replica ceiling — at 128 concurrent, Little's law puts ~108 requests
in flight against a 16-slot batch. The value was never varied, so the causal link
is not established.

## Scaling the Deployment does not work

The Deployment is owned by the CR, and the owner reverts out-of-band edits. After
`oc scale deploy/granite-31-8b-maas-kserve --replicas=2` the replica count was back
at 1 within roughly 2 minutes, and the event stream named the actor:

```
Normal  Updated  llminferenceservice/granite-31-8b-maas  Updated v1.Deployment ai-models/granite-31-8b-maas-kserve
```

`spec.replicas` and `spec.template.containers[0].resources` on the
`LLMInferenceService` are the supported knobs; nothing else survives.

## Four ways the rollout went wrong

Recorded because each one cost time and each one will recur.

**1. A merge patch on `template.containers` wipes the container.** `oc patch
--type=merge` (and a kustomize `patches:` entry without a merge key) replaces the
whole list, so `image`, `args` and the `habana.ai/gaudi` request all vanished:

```json
"containers": [{"name": "main", "resources": {"requests": {"cpu": "1"}}}]
```

The pod then scheduled with a CPU request and **no accelerator**, and crash-looped:

```
RuntimeError: Failed to infer device type
```

Use JSON6902 (`--type=json`, or a bare op list in the kustomize patch) so only the
named field changes.

**2. The surge cannot fit.** The Deployment is `RollingUpdate` with `maxSurge: 25%`
and `maxUnavailable: 25%`; at 2 replicas that means surge to 3 pods before any is
removed, so a 1→2 change transiently needs **three** accelerators against one free,
and both old and new pods sit `Pending`. The CRD exposes no `strategy` field, so
this cannot be tuned through the supported surface. Resolved by deleting the pods,
which is an outage, not a rolling update:

| Event | Time (UTC) |
|---|---|
| pods deleted (outage begins) | 16:06:03 |
| both replicas `2/2` (outage ends) | 16:12:43 |

~6.5 minutes of no granite path. The `praxis-e2e` CronJob was suspended at the
time, so no request failed, which is luck rather than design.

**3. Stale ReplicaSets hold the resources.** Leftover ReplicaSets from the damaged
templates kept requesting both cards and 4 CPUs per pod, so newly created pods were
refused:

```
Warning  FailedScheduling  0/1 nodes are available: 1 Insufficient cpu.
Warning  FailedScheduling  0/1 nodes are available: 1 Insufficient cpu, 1 Insufficient habana.ai/gaudi.
```

Deleting the two stale ReplicaSets (`7dc7b648fd` with the 4-CPU template and
`595b964f79` with the wiped one) let the correct ReplicaSet `b7c84cd6` place both
replicas. A Deployment's own garbage collection does not do this for you while the
pods are `Pending`.

**4. Fresh pods restart once.** Both `main` containers exited 1 about 90 s in:

```
huggingface_hub.errors.HFValidationError: Repo id must be in the form 'repo_name'
...
'/mnt/models'
```

The modelcar sidecar had not finished when `main` started. Both recovered on the
restart; readiness took ~5 minutes from pod creation. Pre-existing, not caused by
scaling — but it means a fresh replica is not available for ~5 minutes, which for a
2-replica rollout is the whole outage window.

## Two replicas: ~41 rps

Pods `10.128.1.232` (`jrjp5`) and `10.128.1.235` (`xtlll`), both fresh,
`requests.cpu: 1`, 16-CPU limits:

| Concurrency | rps | mean | p50 | p95 |
|---|---|---|---|---|
| 16 | 25.10 | 0.620 s | 0.587 s | 1.199 s |
| 64 | 40.75 | 1.435 s | 1.371 s | 2.934 s |
| 128 | 41.43 | 2.645 s | 2.257 s | 5.094 s |
| 128 (repeat) | 41.49 | 2.637 s | 2.558 s | 4.507 s |

All 3412 requests returned `200`. Against 30.51 rps at one replica and the same
128 concurrency this is **1.36×** for 2× the capacity, repeatable to 0.06 rps
between the two paired runs (1.39–1.56× against the three 26–29 rps single-replica
runs at 64 concurrent).

## The replicas do not contend — they are two slower siblings

Load split almost exactly in half across the paired runs (kube-proxy, service
level), and each pod's solo throughput sums to the paired figure:

| Measurement | rps |
|---|---|
| paired, C=128 | 41.43 / 41.49 |
| pod A solo, C=32 (twice) | 22.44 / 23.28 |
| pod B solo, C=32 (twice) | 19.21 / 19.77 |
| A + B, summed from the two solo runs | 41.65 / 43.05 |

Solo pod A across concurrency:

| Concurrency | rps | mean |
|---|---|---|
| 16 | 22.53 | 0.689 s |
| 64 | 24.62 | 2.424 s |
| 128 | 24.30 | 4.616 s |

So each fresh replica tops out at ~22–24 rps, against 29.5 for the four-day-old pod,
and the aggregate is just their sum. Two consequences:

- **No shared ceiling was hit.** Node CPU was 26–32% during the load (75–95 cores
  of 287), and the pods are on distinct cards — the node advertises 8, and an
  extended resource is allocated exclusively.
- **Per-device performance varies a lot.** Over the four paired runs the service
  split work 1714/1698 (50.2%/49.8%), but vLLM's own counters showed mean
  time-to-first-token of **0.61 s on `jrjp5` and 2.24 s on `xtlll`** — a 3.7×
  difference in TTFT for equal request counts. The pods hold different cards
  (extended resources are exclusive, one each), so this is device-to-device, not
  measurement noise. Cause not investigated; the
  candidates are driver/firmware or clock state per device. It is the reason the
  aggregate is 41 and not 44.

## The gateway uses both replicas

`oc create job --from=cronjob/praxis-e2e` (5 prompts), with per-pod
`vllm:request_success_total` sampled immediately before and after:

```
OK: 5 of 5 routed as configured
granite-31-8b-maas-kserve-b7c84cd6-jrjp5  success_total=5759 -> 5761
granite-31-8b-maas-kserve-b7c84cd6-xtlll  success_total=2508 -> 2510
```

Five prompts, `SIMPLE` on `qwen25-3b-maas` (CPU), four on the accelerator model,
split 2/2 across the two replicas at the service. The CronJob was then restored
(`suspend=false`, immediate run `praxis-e2e-29957250` Complete 1/1).

## State left behind

Committed in the overlay as `granite-scale.yaml` (JSON6902, two ops), and
`oc diff -k demo/install/overlays/rhgaudi3s2` is empty after `oc apply -k`:

```
CR   replicas=2 requests={"cpu":"1","habana.ai/gaudi":"1","memory":"32Gi"} limits={"cpu":"16",...}
     all conditions True, Ready=True
deploy replicas=2 ready=2 updated=2 total=2, one ReplicaSet (b7c84cd6)
pods  jrjp5 2/2, xtlll 2/2, 1 restart each (the modelcar race above)
node  habana.ai/gaudi requested 8 of 8, free 0
      cpu requests 284200m (98%), limits 578170m (201%), memory requests 45%
```

`base/` still declares `replicas: 1` and `requests.cpu: "4"`. The overlay patch
lowers the **request** only; the 16-CPU limit is untouched.

## What this does and does not establish

Established:

- One replica is saturated at **27–31 rps** at `--max-num-seqs=16`, flat from 16 to
  128 concurrent.
- Two replicas give **~41 rps** at 64 and 128 concurrent, twice within 0.06 rps.
- The gain is additive, not shared: solo pod ceilings sum to the paired figure, and
  the node is 26–32% busy throughout.
- Traffic through the MaaS gateway reaches **both** replicas (per-pod counters).
- The committed overlay reproduces the running state (`oc diff -k` empty).
- Scaling the Deployment out of band is reverted by the `LLMInferenceService`
  owner; the CR's `spec.replicas` is the surface that holds.

**Not** established:

- **That 41 rps is the ceiling of two replicas.** 128 concurrent was the highest
  tested, and the aggregate was still flat there, so the next limit may be the
  batch slots again — untested.
- **Any effect of `--max-num-seqs`.** Never varied. The 16-slot reading of the curve
  is an inference.
- **Why the fresh pods are slower per replica**, and why their TTFTs differ 3.7×.
  No experiment isolates device, warm-up, or driver state.
- **High availability.** Both replicas share one node and one failure domain, there
  is no PDB, and a node drain takes the whole granite path down. "Two replicas" is
  throughput, not redundancy.
- **That a rolling update is safe.** It deadlocks on the surge, as recorded above.
  Any future template change needs the delete-the-pods path.
- **That `requests.cpu: 1` is sufficient in the ResourceQuota sense.** It is a
  scheduling declaration; measured usage under a 128-concurrent burst was
  1.0–3.0 cores per pod, so under real CPU pressure this pod is the first to be
  throttled relative to what it uses.
