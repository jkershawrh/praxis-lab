# CPU pool: tune it, or let it ride?

Short answer: **let it ride.** The pool is running at the ceiling its runtime
gives it, and every remaining lever is either small, unavailable in the shipped
image, or a risk to startup. This file records the measurements behind that
call, and one correction to an earlier claim of ours.

Measured 2026-12-11 on `rhgaudi3s2`, model `granite-31-8b-cpu`.

## What the pod is actually doing

vLLM's CPU backend binds its worker to **one NUMA node** at startup:

```
[ompmultiprocessing.py:185] VLLM_CPU_OMP_THREADS_BIND='auto', auto_setup=True
[ompmultiprocessing.py:185] local_world_size=1, reserve_cpu_num=1
[ompmultiprocessing.py:185] local_rank=0, core ids=[144..166]        # 23 cores
[ompmultiprocessing.py:185] reserved_cpus=[167]
[utils.cpp:68]  NUMA binding: Using MEMBIND policy ... on the NUMA nodes (0)
```

The node is a 2-socket, 288-thread machine with **6 NUMA nodes**:

```
CPU(s) 288 · Socket(s) 2 · Core(s) per socket 72 · Thread(s) per core 2
NUMA node0 CPU(s): 0-23,144-167      <-- the 24 physical cores vLLM picked
NUMA node1..5:      24 threads each
Cpus_allowed_list:  0-287            <-- no cgroup cpuset restriction
```

So 23 + 1 reserved = node0's 24 physical cores, one hardware thread each. The
container's `limits.cpu: 32` plays no part in choosing that number.

During a 400-token generation the container used **21.5 of those 23 cores**
(`oc adm top pod`: 21511m–22076m) and sustained **2.55 tok/s** end to end —
identical to the 64-token measurement in `latency-baseline.md`, i.e. no
degradation over a long answer and no CFS throttling pattern.

Meanwhile the *node* was at **61.6 of 288 cores (21%)** actual use, against
**272.8 / 287.5 cores (94%) requested**. There is plenty of idle silicon; the
pod cannot reach it, because one NUMA node is all vLLM will use.

## The correction

Earlier notes here said "vLLM's CPU backend sizes its thread pool from the CPU
limit", and `cpu-pool-plan.md` used that to explain the ~21-core plateau. The
binding log above falsifies the mechanism: the thread count comes from the NUMA
topology, not the limit. The limit is still load-bearing, but as a **CFS quota
ceiling** — that is why the 4-core canary pinned at 4002m and could not finish a
300-token generation. Both observations stand; the mechanism did not. The
comment in `ai-models-cpu-pool.yaml` and `cpu-pool-plan.md` are corrected to
match.

## The levers, and why none of them earn a change

| Lever | Expectation | Verdict |
|---|---|---|
| More threads across NUMA nodes | Memory is `MEMBIND`-pinned to node0. Threads on other nodes would fetch node0 memory across sockets — plausibly *slower*. vLLM has no supported cross-node interleave for CPU. | **No.** Structurally wrong for this runtime. |
| Both SMT siblings inside node0 (`VLLM_CPU_OMP_THREADS_BIND=0-23,144-167`) | 47 threads on 24 physical cores. For a latency-bound GEMM, maybe +20–30%. Needs `limits.cpu` ≥ 48 to avoid starving the quota, plus a reload. | **Maybe +30%, not worth it** for a pool whose job is cheap capacity. |
| Intel OpenMP (`libiomp5.so` in `LD_PRELOAD`) | vLLM warns it is missing and recommends it. | **Unavailable.** The image ships no `libiomp5.so`; `LD_PRELOAD` is already `libtcmalloc_minimal.so.4:libomp.so`. A derived image for a demo pool is not a good trade. |
| Drop `--enforce-eager` (allow `torch.compile`) | The only lever with real upside — inductor fusions are exactly what this workload is missing. | **Rejected on reliability, not speed.** CPU compilation at startup would fight the 90 s model-loading timeout and risks a restart loop. Revisit only with a raised timeout and a warmup. |
| Lower `limits.cpu` to 24 (match the binding) | Trims dead headroom from the node's limit overcommit ledger. | **No.** 24 leaves nothing for the tokenizer/frontend process and the reserved core; the throttling risk buys zero throughput. 32 stays. |

## Why the number is what it is

At 2.55 tok/s with 16 GB of bf16 weights, the model streams ~40 GB/s and does
~40 GFLOP/s. One Granite Rapids socket has an order of magnitude more memory
bandwidth than that, and the cores are AMX-capable, so neither bandwidth nor
FLOPs is the wall. The wall is per-thread efficiency of eager bf16 GEMM across
23 threads — which is precisely what `--enforce-eager` (no inductor fusion) and
LLVM OpenMP instead of Intel OpenMP cost you. That is why the one lever with
headroom is the one we rejected for startup-risk reasons.

## What the pool is for

`qwen25-3b-cpu` at 4.6 tok/s produces a short answer in a few seconds; that is
the `SIMPLE` branch, and it is cheap. The routing map sends anything
latency-sensitive or long to the accelerator pool, which is ~20–36x faster on
decode. Tuning the CPU pool by 30% does not change that story, and pretending
otherwise would be a worse outcome than the slower tokens.

## What would change the answer

- CPU models become user-facing for long generations, or a real SLO attaches to
  them → revisit `torch.compile` with `modelLoadingTimeoutMillis` raised and an
  explicit warmup.
- A quantized modelcar (int8/int4) becomes available → that is a step change,
  not a knob, and worth its own measurement.
- The pool moves to a single-NUMA-node host → the 24-core ceiling becomes the
  whole machine, and the arithmetic changes completely.
