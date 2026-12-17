# Evidence: a CPU 8B and a 30B on Gaudi, 2026-12-17

Raw record behind the model table in `../../../STAGING.md` and the two overlay
files `../../../models-cpu-8b.yaml` and `../../../models-qwen3-coder.yaml`. The
claims it supports:

1. An 8B on CPU is **available** and is **3.5× slower** than the 3B that serves
   the SIMPLE branch today — so it is an option, not an upgrade.
2. A 30B MoE on one Gaudi card serves at **~20 tok/s**, about ten times the CPU
   8B, from a 61 GB weight set copied into `ai-models`.
3. Both additions left the node's CPU usage where behaviour looks unchanged
   (30% of cores used) and left **2 of 8** accelerators free.

Nothing here is redacted: no key, no token, no password.

## Method

One client machine on the cluster, `oc port-forward` to the gateway Service
(`maas-default-gateway-data-science-gateway-class`, 18443 → 443), plain
`curl -k` POSTs to `/v1/chat/completions` with:

- `Host: maas-default-gateway-data-science-gateway-class.openshift-ingress.svc.cluster.local`
- `Authorization: Bearer $(oc whoami -t)`, `X-MaaS-Subscription: maas-unlimited`
- body `model: publishers/ai-models/models/<name>`

Throughput is `usage.completion_tokens` divided by curl's wall clock, so it
includes gateway, Authorino, and Praxis-side overhead — not vLLM's internal
decode rate. Every figure below is one of three consecutive samples on a warm
model.

## 1. The CPU 8B is honest but slow

`granite-31-8b-cpu-maas`, `--max-model-len=8192 --max-num-seqs=8`, 8 CPU /
44Gi request, 32 CPU / 52Gi limit. Prompt "Write one sentence about Lisbon",
`max_tokens=64`:

| model | wall clock | completion tokens | tok/s |
|---|---|---|---|
| `granite-31-8b-cpu-maas` | 14.82 s | 30 | 2.02 |
| | 19.80 s | 42 | 2.12 |
| | 18.44 s | 41 | 2.22 |
| `qwen25-3b-maas` (the incumbent) | 4.94 s | 38 | 7.69 |
| | 3.59 s | 26 | 7.24 |
| | 4.23 s | 34 | 8.03 |

Ratio: **~3.5× slower for 2.7× the parameters.** The 8B used 20.7 cores against
the 3B's 11.1 — so it is not starved by its own request, and raising the CPU
limit would not close the gap. A single factual prompt ("capital of Portugal",
32 tokens) cost 6.9–10.0 s against the 3B's 1.5–2.1 s.

Node-wide at the time: `oc adm top node` reported **86264m (30%) of 287.5
cores** and 36% memory in use. Requested CPU is a separate and much tighter
number (~88-98%); this model's 8-core request came out of ~33.6 free cores.

**Consequence:** the SIMPLE branch stays on `qwen25-3b-maas`. Repointing it
would make every trivial prompt 3.5× slower in exchange for a model the
classifier does not need. The 8B is registered so the group can name it.

## 2. The 30B on Gaudi works, and the card is well spent

`qwen3-coder-30b-a3b-maas`: `Qwen3MoeForCausalLM`, 30B total / 3B active,
`head_dim: 128`, `--max-model-len=16384 --max-num-seqs=2`, one `habana.ai/gaudi`,
128Gi memory limit. Prompt "Write a Python function that reverses a linked
list, with a docstring", `max_tokens=160`:

| run | wall clock | completion tokens | tok/s |
|---|---|---|---|
| 1 | 8.18 s | 160 | 19.5 |
| 2 | 8.00 s | 160 | 20.0 |
| 3 | 8.05 s | 160 | 19.9 |

The three samples are within 2% of each other, which is the more interesting
number: a 30B at 16k context with `--max-num-seqs=2` is *stable*, not merely
fast. A trivial 16-token prompt answers in 1.9 s. Output was correct Python with
a `ListNode` class and a docstring — the code path, not just the HTTP path.

Start-up cost: **~17 minutes** to `Ready` — about 10 minutes loading 61 GB of
weights into HBM, then an 81-step prompt warmup at roughly 2–3 s per step that
the image runs before it reports healthy. That is a fact worth knowing before
anyone restarts it casually.

## 3. Why the weights are a copy

The loaner copy at `rhxintel-loan/qwen3-coder-weights` (RWX, verified
`Qwen3-Coder-30B-A3B-Instruct/` complete) could not be used directly:

- a `MaaSModelRef` resolves its `LLMInferenceService` inside its own namespace,
  and MaaS objects live in `ai-models`;
- a pod can only mount PVCs from its own namespace;
- with `uri: pvc://<claim>` the claim is mounted at `/mnt/models` and vLLM is
  invoked with `--model=/mnt/models`, so `config.json` must be at the claim
  root, and the loaner copy has it one level down.

So `ai-models/qwen3-coder-weights` (120Gi) was populated over HTTP from a
read-only `httpd` pod in `rhxintel-loan`:

- source read rate, `dd iflag=direct`: **114 MB/s**; end-to-end copy **~40–45
  MiB/s** (read and write share one NFS export);
- 61,066,575,656 bytes of safetensors, 16 shards, 27 files, **~48 minutes**;
- verified after the fact: shard bytes on the destination equal the source's
  exactly (61,066,575,656 both sides), zero zero-byte files, zero `.tmp`
  leftovers.

No checksum file exists upstream for this model, so byte-size equality plus the
index's shard list is the verification available. The model loading and serving
correctly is the stronger evidence.

## 4. What the additions cost

| | before | after |
|---|---|---|
| accelerators held | 5 of 8 | **6 of 8** (2 free) |
| registered MaaS models | 2 | **4** |
| new CPU requests | — | 8 cores (the 8B) |

The three MaaS access lists (`maas-demo-access` auth policy and both
subscriptions) were extended in the same commit; an unregistered model is
refused by `gateway-default-deny`, not served, so a model added without them
would have looked like a routing bug.

All four registered models were re-checked after the change, same trivial
prompt: `qwen25-3b-maas` 0.92 s, `granite-31-8b-maas` 0.86 s,
`granite-31-8b-cpu-maas` 2.14 s, `qwen3-coder-30b-a3b-maas` 1.88 s — all `200`,
all echoing their own model name.

The sixth card was briefly held by a Gemma-4 26B attempt that cannot run on this
accelerator at all; that experiment and its root cause are a separate record,
`2026-12-17-gemma-26b-unsupported.md`.
