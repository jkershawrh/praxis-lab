# The vision model, and the four ways it failed before it worked

**Date:** 2026-12-18 · **Host:** `rhgaudi3s2` · **Model:**
`ai-models/qwen3-vl-8b-maas` · **Question:** can one Gaudi card serve a vision
model that the factory can call by name through the gateway, without disturbing
the other five models?

**Short answer:** yes. `llmisvc/qwen3-vl-8b-maas` is **Ready**, it is reachable
by name at the gateway, and it answered two constructed images correctly with
the halves swapped between them. It took **four** distinct failures to get
there, and one of them is a defect in this vLLM build that changed the design:
**video is not refused.** That gap is written down here rather than papered
over, because the manifest was reviewed under a "video refused" intent.

**Cost:** one card. The node held five of eight before this and holds **six of
eight** now; **two remain free** as the surge slot.

---

## 1. Activation, in the order it happened

| step | what | result |
|---|---|---|
| 1 | create claim `qwen3-vl-8b-weights` | Bound, 40Gi, `ReadWriteMany`, `nfs-storage` |
| 2 | download Job (one-shot, kept out of the overlay) | **18 GB in 13:05**, 16 files, `config.json` at claim root |
| 3 | list `models-qwen3-vl-8b.yaml` in `kustomization.yaml` | resource now declarative |
| 4 | add model to both subscriptions + `maas-demo-access` | one edit covers both tenants |
| 5 | `oc apply -k demo/install/overlays/rhgaudi3s2` | `llmisvc` configured |
| 6 | controller reconcile | **Ready True in ~8.5 min**; `maas-trlp-qwen3-vl-8b-maas` generated |

`oc diff -k` on `overlays/rhgaudi3s2` and on `factory` is **0 lines** after the
apply. The download stayed out of the kustomization on purpose: a Job in a
kustomization is re-created by the next apply and would re-pull 18 GB.

The 13:05 download is at the low end because eight parallel streams against NFS
measured ~20 MB/s on this node (single-stream in-cluster is ~90 MB/s). The
second copy of the same weights into the pod's view is what the 8.5-minute
startup pays for.

---

## 2. Trap 1 — a download Job that "succeeded" and downloaded nothing

The first Job used a plain multi-line scalar:

```yaml
args:
  - unset HF_HUB_OFFLINE HF_HUB_DISABLE_TELEMETRY TRANSFORMERS_OFFLINE
    hf download Qwen/Qwen3-VL-8B-Instruct --local-dir /mnt/models
```

A plain scalar **folds** the two lines into one command:

```
unset A B C hf download Qwen/... --local-dir /mnt/models
```

`unset` accepts every word as a variable name, ignores the ones that are not
set, and **exits 0**. The Job reported **Complete in 50 s** with an **empty
claim** and not one line of output. `HF_HUB_OFFLINE` is baked into the vLLM
image, so the real `hf download` would have refused anyway with "offline mode is
enabled" — but it never ran.

**Fix:** a literal block (`|`), so the `unset` and the `hf download` are two
commands.
**Check:** `config.json` must exist at the **claim root**. A "Complete" Job with
no output is this bug, every time.

---

## 3. Trap 2 — `eval` brace-expands the JSON dict

`--limit-mm-per-prompt` takes a JSON object on vLLM 0.24. Written into `args`
bare:

```yaml
- --limit-mm-per-prompt={"image":4,"video":0}
```

the KServe entrypoint does `eval "exec vllm serve ... $@"`. The `eval`
re-parses, hits **brace expansion**, and produces two words:

```
--limit-mm-per-prompt=image:4   video:0
```

vLLM then dies with:

```
Value image:4 cannot be converted to <function loads ...>
```

Reproduce without a cluster:

```bash
bash -c 'eval "printf \"[%s]\\n\" $@"' -- '--limit-mm-per-prompt={"image":4}'
# [--limit-mm-per-prompt=image:4]
# [video:0]
```

---

## 4. Trap 3 — the controller strips quotes from `args`

The obvious fix is to single-quote the JSON inside the argument so `eval` sees
one word. That does not survive: the **LLMInferenceService controller strips
quote characters from `args`**, so the pod receives the dict unquoted and the
brace expansion happens anyway. (The earlier 14B work found the same behaviour;
it is why its flags live in `args` only when they are quote-free.)

**Fix that works:** put the dict in an **env value**. The controller and the
kubelet both pass an env value through byte-for-byte, and backslash-escaped
braces suppress brace expansion at the `eval`:

```yaml
env:
  - name: VLLM_ADDITIONAL_ARGS
    value: '--limit-mm-per-prompt=\{\"image\":4\}'
```

The backslashes are literal in the stored value and are consumed by the entrypoint's
`eval`, so vLLM's argv holds plain `{"image":4}`. This is the same mechanism the
14B needed; recorded there, re-learned here, now in both headers.

---

## 5. Trap 4 — `video: 0` crash-loops the multimodal warmup

The design intent was `{"image":4,"video":0}`: four images, **video refused**,
because a 30 s clip is tens of thousands of tokens at `temporal_patch_size: 2`
and one request can pin the engine on a shared node.

That dict does not start on `vllm_gaudi` 0.24. The warmup guard in
`hpu_model_runner.py` is:

```python
is_video_warmup = (mm_config is not None
                   and mm_config.limit_per_prompt.get("video") is not None
                   and "video" in self.mm_budget.mm_limits
                   and self.mm_budget.mm_limits['video'] != 999)
```

`get_limit_per_prompt` returns the sentinel **999** for any modality that is
_not_ set. So the guard fires for **`0`** (configured but zero) and skips only
for **999** (unset) — i.e. it means "unset", not "disabled". With `video: 0`
the warmup then asks for a dummy video batch the build cannot construct:

```
KeyError: "Modality 'video' not found. Available modalities: set()"
```

Observed as **99 restarts / CrashLoopBackOff**. The 35 **image** buckets
(`[Warmup][Graph/Multimodal(image)][n/35]`) had been completing fine right up to
the video bucket; the failure is purely the video path.

`VLLM_SKIP_WARMUP` exists (`skip_warmup` feature flag) but it skips **all** of
warmup, including the 35 image-bucket compiles that keep first-request latency
sane. Not acceptable.

**Decision:** omit `video` entirely, keep `{"image":4}`.

**Cost, stated plainly:** with `video` unset, vLLM applies its default of
**999**, so the engine does **not** refuse video. This is a real gap against the
original intent, accepted to get images serving today. Follow-ups, each one
line through the same env mechanism:

- `--mm-processor-kwargs '{"max_frames": N}'` to cap frames, or
- revisit when the upstream guard tests `> 0` instead of `!= 999`.

Until one lands: **do not send video to this model.** Documented in the manifest
header and in `STAGING.md`.

---

## 6. Verification

Method: client → `oc port-forward svc/maas-default-gateway-data-science-gateway-class
18443:443`, `Host: maas-default-gateway-data-science-gateway-class.openshift-ingress.svc.cluster.local`,
`Authorization: Bearer $(oc whoami -t)`, `X-MaaS-Subscription: maas-unlimited`,
body `model: publishers/ai-models/models/qwen3-vl-8b-maas`. No pod-level
port-forward; no external route.

### 6a. Text path

| request | http | wall | content | usage |
|---|---|---|---|---|
| "Reply with exactly the single word: ready" | 200 | 1.29 s | `ready` | 16 prompt / 2 completion |

So the endpoint answers text too — it is a chat model that also takes images,
not an image-only endpoint.

### 6b. Image path, two constructed images

The test images are generated in-process (64×64 PNG, left half one colour,
right half the other), so ground truth is exact and nothing needs to be *looked
at* to score the answer. The prompt asks for `left=<colour>, right=<colour>`.

| image | ground truth | model answer | prompt tokens | completion |
|---|---|---|---|---|
| A | left red, right blue | `left=red, right=blue` | 109 | 8 |
| B (halves swapped) | left blue, right red | `left=blue, right=red` | 109 | 8 |

Image B is the control: a model that guessed from the prompt or from a prior
would answer A's colours again. It did not. The vision tower is reading the
pixels.

---

## 7. State after activation

- `llmisvc/qwen3-vl-8b-maas` **Ready True**; `maas-trlp-qwen3-vl-8b-maas` exists.
- Cards: **6 of 8 held** — granite ×1, 14B ×2, thinking ×1, coder ×1, **vision
  ×1**; **2 free**.
- Access: both tenants (`maas-demo-access`, and the `maas-unlimited` /
  `maas-metered` subscriptions) list the model. Factory does not own these
  objects, so the one edit covers both groups.
- `oc diff -k` is 0 on both trees.

## 8. What this changes downstream

- The node now covers every capability category it was missing; a better text
  model would be a marginal tok/s gain, vision was a category that did not
  exist.
- It is **not** a routing tier. Nothing in the classifier maps to it; it is
  reachable by name. Do not assume a "vision" traffic class exists.
- **Video is not refused** (see §5). Treat any video request as out of scope
  until the `max_frames` cap or the upstream guard fix lands.
