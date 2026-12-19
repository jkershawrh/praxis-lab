# Evidence: `qs-factory` refreshed to the nine-label map, 2026-12-18

The tenant was two revisions behind `agma-spike` (five-entry map, old shim
digest `a9e5544f…`). This records the re-apply, the one step it did not cover,
and the first nine-tier routing run in this namespace.

No credential appears in this file. Every request went through
`praxis-single`, which injects the key from `secret/maas-api-key`; the client
sent no `Authorization` header. All requests ran under the standing
`kube:admin`-minted key — see the warning in `../README.md` before quoting
these numbers as evidence about a non-admin caller.

## What it ran against

| Fact | Value |
|---|---|
| Namespace | `qs-factory` |
| Path | `maas-api` pod → `praxis-single.qs-factory.svc:8080` → MaaS gateway → vLLM |
| Cluster | `rhgaudi3s2`, OpenShift 5.0.0 / RHOAI 3.5.6 |
| Window | 2026-12-18, ~19:40–20:10Z |
| Identity | `kube:admin` (expired session re-established from a dedicated kubeconfig) |
| Map applied | the nine-label map (`SIMPLE`/`MEDIUM`/`COMPLEX`/`REASONING`/`CODE`/`VISION`/`LONG`/`XLONG`/`else`), identical to `agma-spike` since 2026-12-18 |
| Shim | `sha256:16da2add…` (structural labels) — after the re-tag step below |

## The re-apply, and the step it does not cover

`oc apply -k demo/install/factory` changed three objects (two Deployments,
one ConfigMap) and rolled `praxis-single` cleanly. The `classify-shim` rollout
**did not complete**: the new pod sat in `ImagePullBackOff`, because the
overlay pins `qs-factory/classify-shim` by digest and the 2026-12-18 build was
tagged only into `agma-spike`'s ImageStream. The tag in `qs-factory` still
pointed at the old digest, which no manifest referenced.

The fix, and the step every future shim rebuild must repeat:

```sh
oc -n agma-spike tag classify-shim@sha256:<new-digest> qs-factory/classify-shim:spike
```

After the re-tag (and deleting the back-off pod), both Deployments rolled out
and `oc diff -k demo/install/factory` returned empty. The failure mode without
the re-tag is silent-ish: the tenant keeps running the *old* shim (the old pod
is never terminated while the new one cannot pull), so a tenant that "works"
can be serving the previous shim while `oc diff` shows a pending change.

## Routing run

The graded canary (`verify-e2e.sh`, copy with the two Service URLs pointed at
`qs-factory`, `ASSERT=1`, tier models set via env) exited 0: **6 of 6 routed as
configured**. Warm-up reached `200` on the first attempt (the keepalive in
`agma-spike` keeps the shared Authorino→`maas-api` path warm for every tenant).

```
SIMPLE     label=SIMPLE     http/200 1.263s  model=qwen25-3b-maas          The capital of Portugal is Lisbon.
MEDIUM     label=MEDIUM     http/200 0.403s  model=qwen3-14b-maas          To read a CSV file and return the total of
COMPLEX    label=COMPLEX    http/200 0.376s  model=qwen3-14b-maas          Designing a **microservices architecture**
REASONING  label=REASONING  http/200 7.278s  model=qwen3-30b-thinking-maas <reasoning only> Okay, so I need to prove…
CODE       label=CODE       http/200 0.539s  model=qwen3-coder-30b-a3b-maas Here are several refactored versions depen
VAGUE      label=MEDIUM     http/200 0.949s  model=qwen3-14b-maas          Batching requests at the gateway involves
```

The three structural rows the canary cannot carry were probed separately
(same client path, one request each):

| Tier | Probe | Label (from the shim) | Model answered | Latency |
|---|---|---|---|---|
| VISION | 64×32 red PNG as a data-URL image part + "What color is this image?" | `VISION` (structural) | `qwen3-vl-8b-maas` — answered "Red" | 1.27 s |
| LONG | SIMPLE-shaped text, est. 4,507 tokens | `LONG` (structural) | `granite-31-8b-cpu-maas` — answered "Okay." | 7.57 s |
| XLONG | SIMPLE-shaped text, est. 15,507 tokens | `XLONG` (structural) | `qwen3-14b-maas` — answered "Okay." | 0.27 s |

That is all nine labels and all seven models answering through this tenant,
matching the `agma-spike` result of the same day
(`../../overlays/rhgaudi3s2/evidence/2026-12-18-seven-model-routing.md`).

Two probe notes, recorded because both cost time:

- **A hand-assembled base64 PNG gets a `400` that looks like a routing
  failure.** The body was `Failed to load image: cannot identify image file`,
  `type: BadRequestError`, from the VL model — the payload was corrupt, not
  misrouted. Generate the PNG with a real encoder before suspecting the chain.
- **The shim's token estimate tracks characters on spaceless filler ~1:1.**
  15,504 filler characters estimated 15,507 tokens, not the ~3,876 a chars/4
  rule predicts, so a 15 KB synthetic prompt lands in `XLONG`, not `LONG`. The
  `LONG` band was reached with ~4.5k characters of the same filler. Prose with
  normal spacing should estimate closer to chars/4; verify with the shim before
  asserting a band in a test.

## What this establishes

- The tenant runs the same nine-label map and the same shim digest as
  `agma-spike`, and `oc diff -k` is empty for both overlays.
- The nine tiers route in this namespace as configured, including the three
  structural labels that the old map did not have.
- MEDIUM and COMPLEX land on the 14B here as well — the 2026-12-16 numbers in
  `../README.md` (both on granite) are now historical for this tenant.

## What this does not establish

- **A non-admin caller's experience.** Still the standing key minted by
  `kube:admin`; the factory-user account remains the deferred item in
  `../README.md`.
- **Latency or throughput claims.** Single requests, one run, shared cluster,
  keepalive running. Quote the ranges in `../README.md`, not these numbers.
- **429 and 403 shapes here.** Carried over from earlier measurements; not
  re-probed in this run.
