# The burst fixes: timeout 2 s → 4 s, shim backlog 5 → 512

**Date:** 2026-12-18 · **Host:** `rhgaudi3s2` · **Tenants:** `agma-spike` and
`qs-factory` · **Question:** the two config mitigations for the ~20% silent
fall-through at a 128-wide burst (recorded in
`2026-12-17-hot-tier-scaling.md` §3b) — applied, or still argued about?

**Short answer:** both applied and verified live. **Not yet re-measured at 128.**
That distinction is the whole point of this file: the change demonstrably did not
break routing (5/5 e2e in both tenants), and it demonstrably took effect
(`LISTEN 0 512`, env `4s`), but the failure it targets has not been re-run.

## 1. What changed

| | before | after |
|---|---|---|
| `PRAXIS_SEMANTIC_SELECTOR_TIMEOUT` | `2s` | **`4s`** |
| shim accept backlog (`request_queue_size`) | `5` (`LISTEN 0 5`) | **`512`** (`LISTEN 0 512`) |
| `classify-shim` digest (both tenants) | `sha256:3ae82cfd…` | **`sha256:a9e5544f…`** |

**Why 4 s:** at 128 concurrent the shim's classification p95 is **1.97 s**, so a
2 s budget had zero headroom. 4 s keeps ~2× that p95 while staying well inside
the client patience the handoff doc already requires (≥10 s).

**Why 512:** `socketserver.TCPServer.request_queue_size` defaults to 5. The
kernel drops connections to a full listen queue *before* the process accepts
them, which is exactly how 25 requests disappeared without a shim log line. 512
matches `SOMAXCONN` and lets the kernel hold the burst while the per-connection
threads drain it.

**How the shim change is made:** `spike/semantic-routing/shim/app.py` now defines
`class Server(ThreadingHTTPServer)` with `request_queue_size = 512` (overridable
via `SHIM_BACKLOG`), and `main()` constructs it. This is a code change, so the
image was rebuilt in-cluster:

```
oc -n agma-spike start-build classify-shim --from-dir=spike/semantic-routing/shim
# -> pushed sha256:a9e5544f… to agma-spike/classify-shim:spike
oc tag agma-spike/classify-shim:spike qs-factory/classify-shim:spike
```

`qs-factory` has no BuildConfig; it keeps its own ImageStream, so the new build
had to be tagged across namespaces or that tenant would have ImagePullBackOff'd
on a digest its registry repository never held.

`oc apply -k` then showed **exactly** the intended lines — one image digest and
one env value per tenant — and both trees are back to **0 changed lines**.

## 2. What was verified

- `classify-shim` pod in **both** tenants runs `sha256:a9e5544f…`.
- Inside the pod: `ss -ltn | grep 8081` → **`LISTEN 0 512`** (was `LISTEN 0 5`).
- `python3 -c "import app; app.Server.request_queue_size"` → **512**.
- `praxis-single` env in both tenants → `PRAXIS_SEMANTIC_SELECTOR_TIMEOUT=4s`.
- Offline shim test suite: **10/10** (`python3 shim/test_shim.py`).
- E2E assertion job in `agma-spike`: **OK: 5 of 5 routed as configured**, every
  model the map names; REASONING still ~7.7 s, so the higher timeout did not
  turn into slower answers.
- `qs-factory`: no e2e CronJob in that namespace, so a direct `/classify` call
  through its shim was used — `http=200`, `label=MEDIUM, score=0.999`.

## 3. What was NOT verified here — and is now, elsewhere

At the time of this record the 128-wide burst had not been re-run, so the 25/25
failure count from §3b stood as the last measurement and this file said: *cap
batch concurrency at ~64 until the 128-wide re-run shows zero fall-through.*

**That re-run happened later the same day: four consecutive 128-wide cache-cold
bursts on two harnesses, 512/512 requests to the 14B, 0 fall-through, 0 selector
failures, p95 6.6–6.9 s (lower than the 7.93 s measured with the defect).** The cap
is lifted; the limits that remain are about long requests and sizes above 128, not
about this fix. See `2026-12-18-burst-128-rerun.md`.

The concern recorded here — that a bigger backlog would turn dropped connections
into queued latency rather than removing the defect — was the thing to check, and
it did not happen.

## 4. Rollback

Revert the two lines (`4s` → `2s`, `app.py` subclass removed), rebuild, re-pin to
`sha256:3ae82cfd8bbb9b53f50fcd65032219c7d6495a0b6812d2bb6a7526192d5df9b9`,
`oc apply -k` both trees. The old image is still in both registries.
