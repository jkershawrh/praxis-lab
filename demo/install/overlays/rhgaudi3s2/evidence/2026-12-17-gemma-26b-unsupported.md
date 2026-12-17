# Evidence: Gemma-4 26B cannot run on this vLLM/Gaudi build, 2026-12-17

Raw record behind the absence of a Gemma model in this overlay. The claim it
supports: **`gemma-4-26b-a4b-it` was attempted on one Gaudi card and failed at
engine start-up with a hard backend limit, not a misconfiguration. The model is
supported on CPU by this cluster and unsupported on the HPU attention backend.**

Nothing here is redacted: no key, no token, no password.

## Why it was tried

The ask was "17-32B on Gaudi". Gemma-4 26B A4B was the cheapest candidate to
attempt because the weights were already on the machine twice over: an 80Gi PVC
in `rhxintel-loan` (verified complete, 49 GiB of safetensors) and a modelcar
image already pulled because a CPU predictor in that namespace runs from it. No
download was needed, so the only open question was whether the architecture
worked on the accelerator.

## What was applied

An `LLMInferenceService` in `ai-models` on
`registry.redhat.io/rhaii/vllm-gaudi-rhel9@sha256:f44bd360...` (the same digest
that serves `granite-31-8b-maas`), `uri: oci://registry.redhat.io/rhai/modelcar-redhatai-gemma-4-26b-a4b-it:3.0`,
one `habana.ai/gaudi`, args `--dtype=bfloat16 --max-model-len=16384 --max-num-seqs=4`.
It was removed after the failure below; the manifest is not kept in the overlay
because a file that cannot work is a trap for the next reader.

## What happened

The pod started, the modelcar init container succeeded, the model was read, and
the HPU platform initialised. Then it crash-looped with exit code 1 and this
root cause:

```
INFO  [model.py:598] Resolved architecture: Gemma4ForConditionalGeneration
INFO  [config.py:100] Gemma4 model has heterogeneous head dimensions
      (head_dim=256, global_head_dim=512). FA4 not available, forcing TRITON_ATTN backend.
INFO  [platform.py:245] [HPU] Forcing CompilationMode.NONE compilation mode
ERROR [core.py:1231]   File "vllm_gaudi/attention/backends/hpu_attn.py", line 467, in __init__
ERROR [core.py:1231]     raise ValueError(f"Head size {head_size} is not supported by PagedAttention. "
ERROR [core.py:1231] ValueError: Head size 512 is not supported by PagedAttention.
      Supported head sizes are: [1, 2, 3, ..., 256].
RuntimeError: Engine core initialization failed. See root cause above.
```

The `RuntimeError` is the wrapper; the `ValueError` above it is the cause.

## Why this is not a flag

Three facts chain together and none of them is tunable from the command line:

1. Gemma-4 declares two attention head widths in its own config:
   `head_dim=256` for local attention and `global_head_dim=512` for the global
   layers.
2. vLLM wants FA4 for that heterogeneous shape and does not find it on HPU, so
   it falls back to `TRITON_ATTN`.
3. On Gaudi that backend is `vllm_gaudi/attention/backends/hpu_attn.py`, which
   accepts head sizes 1-256 and raises for anything larger. 512 is outside it.

There is no `--head-dim`, no backend switch that reaches a happy path (the log
shows the backend being *forced*, not chosen), and splitting a head in two is a
model surgery, not a serving argument. Raising `--max-model-len`, lowering
`--max-num-seqs`, adding shared memory or changing dtype cannot affect which
attention widths the model declares.

## What this does not say

- It does not say Gemma-4 is broken. The same model serves on CPU in this
  cluster (`rhxintel-loan/redhataigemma-4-26b-a4b-it-sml`, and
  `gemma-4-26b-tdx-k332`), because x86 PagedAttention has no such width limit.
- It does not say newer HPU builds will fail. The limit is a list in one file of
  `vllm_gaudi`; a build that supports 512 would change the answer, and the test
  to repeat is one `kubectl logs` away.
- It says nothing about other Gemma sizes. Only this model's config was read.

## Consequence

Card count returned to 5 of 8 held after the object was deleted, and the
17-32B slot was filled by `qwen3-coder-30b-a3b-maas` instead, whose
`head_dim` is 128 -- see `../../../models-qwen3-coder.yaml`.

Reproduction, in full: apply an `LLMInferenceService` with the modelcar above on
the Gaudi image and read the `main` container's previous log. The failure takes
about 25 seconds from container start and needs no load.
