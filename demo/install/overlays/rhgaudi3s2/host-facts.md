# Host facts: rhgaudi3s2

Everything in this overlay is true of **this machine only**. Nothing here is
portable, and none of it was chosen by preference — it was measured. Re-derive
each line before reusing the overlay elsewhere.

## Node

| Fact | Value |
|---|---|
| Node | `rhgaudi3s2.fm2aihpcsed.com` |
| CPUs | 288 (287,500m allocatable) |
| CPU **requests** | 284,200m — **98% of allocatable** (2026-12-16, with two `granite` replicas at 1 CPU each) |
| CPU **limits** | 201% of allocatable (over-committed, deliberately) |
| Free CPU request | **3,300m** |
| Accelerator cards | 8 allocatable, **8 held** (two are `granite`) |
| Measured physical use | 26–32% CPU under a 128-concurrent burst, ~36% memory (the two are unrelated: requests ≠ use) |

The free-request number is the one that decides what is possible. A CPU replica
requests 8 cores, so a second one cannot schedule. The accelerator replica's
request was lowered from 4 to 1 for the same reason: ~3.3 cores of headroom is
enough for a 1-CPU pod and not for a 4-CPU one, on a node whose *use* is half its
*committed requests*. Raising a **limit** is free; raising a **request** is not.

## NUMA layout

```
node 0:  0-23   + SMT siblings 144-167
node 1:  24-47  + SMT siblings 168-191
```

SMT siblings are paired (`0`↔`144`). One thread per physical core means 24 cores
per NUMA node, 48 for both.

## Why the binding is `0-47`

vLLM's default `VLLM_CPU_OMP_THREADS_BIND=auto` picks `allowed_numa_nodes[local_rank]`
— index 0 — so it binds **node 0 only**: `core ids=[144..166]`,
`reserved_cpus=[167]`, `MEMBIND ... nodes (0)`. That is 23 of the 48 cores the
node offers, and it is identical for every pod, which is why replicas would have
shared the same 23 cores instead of adding any.

`0-47` takes node 0 **and** node 1, one thread per physical core. Measured
effect: single request 2.19 s → 0.90 s; 16-concurrent batch 3.3 → 8.5 rps.

## Why the limit is 48

Not a round number: it is exactly the set of cores the binding touches. With the
stock limit of 32 and a 48-thread binding, the cgroup becomes the cap — measured
**90 of 159** periods throttled in one 32-concurrent burst. At 48, **16 of 137**
(0.22 s total), and the pod uses ~24 of the 48 cores under load.

The request stays at 8. It is not a capacity statement; it is what fits on a
98%-committed node.

## Two things this overlay cannot fix

- **Memory stays bound to NUMA node 0** (`MEMBIND ... nodes (0)`) while half the
  threads run on node 1 — remote memory on every decode step. The image
  (`vllm 0.24.0+rhaiv.9`) exposes no env knob for it. Plausible reason the gain
  is 2.4× rather than ~4×, not a measured cause.
- **`cpuManagerPolicy` is `none`.** No exclusive core sets, so the kubelet cannot
  separate two replicas even if they could both schedule.
