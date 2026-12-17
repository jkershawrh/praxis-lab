# Evidence: a 14B dense and a thinking 30B, 2026-12-17

Raw record behind the six-model table in `../../../STAGING.md` and the overlay
files `../../../models-qwen3-14b.yaml` and
`../../../models-qwen3-30b-thinking.yaml`. The claims it supports:

1. `qwen3-14b-maas` costs **no accelerator capacity** — it replaces an
   unregistered `InferenceService` on the same claim, one card in and one out.
2. `qwen3-30b-thinking-maas` fills the REASONING branch at **28 tok/s** and is
   the only model here above 16k context (32k).
3. Both serve real `200`s, and so do all four models that were already
   registered.
4. **Sustained throughput is 2–3× the burst figures in the earlier evidence
   files.** The method matters more than the model; see §6.

Nothing here is redacted: no key, no token, no password.

## 1. The 14B was a card spent on a model nobody could reach

`ai-models/qwen3-14b` was `Ready` on one Gaudi card since 2026-12-11, holding
28 GB of weights on `pvc://qwen3-14b-model` (8 shards, complete, plus
`chat_template_nothink.jinja`). It had no `MaasModelRef`, so no identity could
call it. It cannot be registered in place: `MaasModelRef.modelRef.kind` is an
enum of exactly `LLMInferenceService | ExternalModel`, and that object is a
plain `InferenceService`.

So `qwen3-14b-maas` is a second workload over the **same claim and the same
resource figures**, and the old one was scaled to 0 in the same change. The old
object is kept, not deleted, so rollback is `oc scale --replicas=1`.

One trap: `spec.predictor.minReplicas: 0` is ignored in raw-deployment mode.
Patching it left `qwen3-14b-predictor` at 1/1 with a live pod. The Deployment
has to be scaled directly:

```
oc -n ai-models scale deploy qwen3-14b-predictor --replicas=0
```

## 2. The download, and the environment variable that lies

`hf download Qwen/Qwen3-30B-A3B-Thinking-2507 --local-dir /mnt/models` into a
120Gi RWX claim on `nfs-storage`.

The first attempt failed on every retry with:

> Error: Local entry not found. Cannot reach https://huggingface.co/api/models/
> Qwen/Qwen3-30B-A3B-Thinking-2507/revision/main: offline mode is enabled.

`HF_HUB_OFFLINE` is **set in the vLLM image**, so a download job running in that
image starts offline by default. Worse, the failure is quiet: the progress bar
shows files being fetched, and the error appears only after the retry loop. The
job needs:

```
unset HF_HUB_OFFLINE HF_HUB_DISABLE_TELEMETRY TRANSFORMERS_OFFLINE
```

No token is needed for a public repo.

Timing: 61,066,575,656 shard bytes in **~53 minutes**, end to end, 8 parallel
streams. That is ~19 MB/s, well below the 90 MB/s measured for a single in-cluster
HF read — the streams contend on NFS writes. Budget an hour per 60 GB, not 15
minutes.

Verification before spending the card (a throwaway pod mounting the claim
read-only):

```
files=26   shards_present=16   shard_bytes=61066575656
index_shards=16   zero_byte=0   tmp_left=0   config_at_root=yes
chat_template_file=no
```

`config.json` at the claim root is the requirement that matters: `pvc://` mounts
the claim at `/mnt/models` and vLLM is invoked with `--model=/mnt/models`.

## 3. KV arithmetic, confirmed by the runtime

48 layers, 4 KV heads, `head_dim` 128, bf16 → `2 × 4 × 128 × 2 × 48` =
**96 KiB per token**, which is 3.0 GiB per sequence at 32768.

The engine log agrees to the token:

```
Free device memory: 69.59 GiB, 64.02 GiB usable
57.61 GiB reserved for usable KV cache
GPU KV cache size: 629,120 tokens
```

629,120 × 96 KiB = 57.6 GiB. So 32768 × 4 sequences = 12 GiB of KV is
comfortable against 57.61 GiB of weights on a 128 GiB card, with the rest of the
card going to HPU graphs.

## 4. The startup probe is too short for 32k, and it fails silently

The pod was **killed once during warmup**, exit code 137, reason `Error` — not
`OOMKilled`:

```
Normal  Killing    Container main failed startup probe, will be restarted
Warning Unhealthy  Startup probe failed: Get "https://10.128.1.24:8000/health":
                   connect: connection refused
```

The probe budget is `periodSeconds 10 × failureThreshold 60` = **600 s**. This
model needs weight load (~10 min) plus a 90-step prompt warmup at 32k, which
overruns it. The coder at 16k warms 81 steps and fit. The second attempt
succeeded because the weights were in page cache by then — which means the
failure recurs on any cold start, including a node drain.

This is a real defect, not a one-off: it costs a double restart (~30 min) and
looks like an OOM if you only read the exit code.

**Fixed the same day.** The overlay now sets an explicit `startupProbe` with
`periodSeconds 10 × failureThreshold 150` = 1500 s on this model only. Rolled
alongside `--reasoning-parser=qwen3` in one restart, because both need the same
20 minutes.

Honest about what that proves: the rollout that followed reached `Ready` in
**~450 s with `restartCount: 0`**, but from page cache — a warm start, which
would have fit inside the old 600 s too. The budget is verified present on the
live pod; that a *cold* start now survives is arithmetic (≈10 min load + the
90-step warmup) rather than observation. The next node drain will be the real
test, and the event to look for is its absence.

## 5. All six models serve

Same method as the earlier evidence files: one client on the cluster,
`oc port-forward` to the gateway Service (18443 → 443), POST to
`/v1/chat/completions` with `Host: maas-default-...svc.cluster.local`,
`Authorization: Bearer $(oc whoami -t)`, `X-MaaS-Subscription: maas-unlimited`,
body `model: publishers/ai-models/models/<name>`.

Sustained figures are one generation of 700–1900 completion tokens,
`temperature 0`, single stream, wall clock over `usage.completion_tokens`.

| model | hardware | completion tokens | wall | tok/s |
|---|---|---|---|---|
| `qwen3-14b-maas` | 1 Gaudi | 736 | 11.8 s | **62.3** |
| | | 736 | 12.5 s | **58.8** |
| `granite-31-8b-maas` | 2 Gaudi | 935 | 15.5 s | **60.3** |
| `qwen3-coder-30b-a3b-maas` | 1 Gaudi | 1397 | 30.7 s | **45.5** |
| | | 910 | 21.7 s | **42.0** |
| `qwen3-30b-thinking-maas` | 1 Gaudi | 1897 | 68.1 s | **27.9** |
| | | 1034 | 36.5 s | **28.4** |
| `qwen25-3b-maas` | CPU | 937 | 75.9 s | **12.4** |
| `granite-31-8b-cpu-maas` | CPU | 500 | 206.4 s | **2.4** |

Answer quality, spot-checked rather than scored: the thinking model was given a
two-leg average-speed problem, 58 prompt tokens, and returned **52.5 km/h** with
its working shown in 1034 tokens, `finish_reason: stop`. The coder returned
correct iterative Fibonacci and a heap implementation. No model produced
truncated or malformed replies when given room — the only `finish_reason:
length` cases were self-inflicted low `max_tokens`.

One transient `500` was seen on the first request to `granite-31-8b-maas`, then
`200` on the immediate retry: the known cold-window behaviour, not a regression.

## 6. Burst measurements understate fast models by 2–3×

`2026-12-17-cpu-8b-and-qwen3-coder.md` reports the coder at "~20 tok/s" from
`max_tokens=64` bursts. That number is arithmetically correct and practically
misleading: a 64-token generation spends most of its wall clock in prefill and
the ~1.5 s cold window, so the cost per token is dominated by fixed overhead.
Over 1400 tokens the same model on the same card does 45 tok/s.

Both figures are below. Use the sustained column for planning; use the burst
column only to compare short interactive replies.

| model | burst (≈64 tok) | sustained (≈1000 tok) |
|---|---|---|
| `qwen3-coder-30b-a3b-maas` | ~20 | **42–45** |
| `qwen25-3b-maas` | 7.2–8.0 | **12.4** |
| `granite-31-8b-cpu-maas` | 2.0–2.2 | **2.4** |

## 7. Two consequences worth acting on

**The 14B is the fastest model on the node.** 59–62 tok/s from **one** card,
against 60 tok/s from the 8B's **two**. It is also newer and stronger per
parameter. Nobody needs to act on this today, but if a card is ever short, the
`granite-31-8b-maas` pair is the thing to question — not the 14B.

**The thinking model now separates its reasoning, but under a name clients do
not expect.** It first shipped with no parser, so the chain of thought arrived
glued to the front of `content`. `--reasoning-parser=qwen3` was added on
2026-12-17 and does split it — verified, not assumed:

```
usage.completion_tokens = 932, finish_reason = stop
message.reasoning = 2031 chars, starts "Okay, let's see. I need to figure out…"
message.content   = "391"          (correct: 17 × 23)
```

Two traps, both of which surface as "the model is broken":

1. **The field is `reasoning`, not `reasoning_content`.** vLLM 0.24 uses the
   newer name. Most OpenAI-compatible clients and SDKs know only
   `reasoning_content`; they ignore unknown fields silently, so the thinking is
   simply invisible to them. Reading it means reading the raw JSON.
2. **`message.content` is `null` when reasoning spends the whole budget.** A
   2000-token question capped at 800 tokens returned
   `finish_reason: length`, `completion_tokens: 800`, `content: null`. Not
   empty — `null`. Anything under ~1500 `max_tokens` on a real problem will do
   this, and a client that concatenates `content` will either blank or crash.

Reasoning tokens are counted in `usage.completion_tokens`, so MaaS metering
bills the thinking. That is correct but worth knowing: a four-character answer
cost 932 tokens.

## 8. Card accounting

State at the time of the measurements above:

```
7 of 8 Gaudi cards held, 1 free
  granite-31-8b-maas       2
  granite-31-8b-accel      1   (unregistered; duplicate of the above)
  llama-31-8b-accel        1   (unregistered)
  qwen3-14b-maas           1   (net zero: replaced qwen3-14b at 0 replicas)
  qwen3-coder-30b-a3b-maas 1
  qwen3-30b-thinking-maas  1
```

The coder's rollout briefly overlapped two pods and filled all 8 cards; it
settled to one pod. The Gemma-4 26B card from earlier the same day was released.

**Later the same day, after the measurements: 5 of 8 held, 3 free.**

```
  granite-31-8b-maas       2
  qwen3-14b-maas           1
  qwen3-coder-30b-a3b-maas 1
  qwen3-30b-thinking-maas  1
```

The two unregistered card holders above — `granite-31-8b-accel` and
`llama-31-8b-accel` — were deleted along with `qwen25-3b-cpu` and
`granite-31-8b-cpu`. Nothing referenced any of the four: no `MaaSModelRef`, no
`HTTPRoute`, and the live `praxis-single` selector map named only MaaS models
(`SIMPLE=publishers/ai-models/models/qwen25-3b-maas`,
`else=publishers/ai-models/models/granite-31-8b-maas`), so the SIMPLE branch was
never at risk. The CPU pair carried 8.1 CPU and 24–44 GiB of memory *requests*
each on a node that was 98% requested, and ~52 GiB of resident memory between
them. Manifests: `~/rhgaudi-gaudi-captures/leftovers-2026-12-17/`. No PVC was
touched, so any of them can be rebuilt.

Card arithmetic for a *later* capacity decision, from the 14B's own engine log
(§3): it reserves 81.95 GiB of KV, 536,960 tokens, while `--max-num-seqs=16`
× 16384 = 262,144 tokens is all it can ever hold. 536,960 / 16384 = 32.7, so
`--max-num-seqs=32` uses the pool the card already paid for — a second card on
the 14B would add KV it has no way to address.

## 9. Object inventory

Applied with `oc apply -k demo/install/overlays/rhgaudi3s2`, `oc diff -k` clean
afterwards:

- `LLMInferenceService` + `MaaSModelRef`: `qwen3-14b-maas`,
  `qwen3-30b-thinking-maas`
- `PersistentVolumeClaim`: `qwen3-30b-thinking-weights` (120Gi RWX)
- `MaaSAuthPolicy/maas-demo-access` and both `MaaSSubscription`s: six models
- Controller-generated and confirmed present: `maas-trlp-qwen3-14b-maas`,
  `maas-trlp-qwen3-30b-thinking-maas`
- `qwen3-coder-30b-a3b-maas`: `--max-num-seqs` 2 → 8, verified on the live pod
  args as `--max-num-seqs=8`

Removed the same day, none of it declared in the repo, all captured first in
`~/rhgaudi-gaudi-captures/leftovers-2026-12-17/`:

- `InferenceService`: `llama-31-8b-accel`, `granite-31-8b-accel`,
  `qwen25-3b-cpu`, `granite-31-8b-cpu`
- `Job/qwen3-30b-thinking-download` — `Complete`, weights already on the claim
- `HorizontalPodAutoscaler/qwen3-14b-predictor` — `minReplicas: 1 maxReplicas: 1`
  still pointing at the retired 14B Deployment at 0 replicas. CurrentReplicas was
  `None` and `ScalingActive` was `False (ScalingDisabled)` only because the
  target was already gone; if anything had scaled that Deployment back up, a
  card would have been taken by a model nothing routes to.

Left in place deliberately: the old `InferenceService/qwen3-14b` at 0 replicas,
which is the rollback path for `qwen3-14b-maas` and holds no card.
