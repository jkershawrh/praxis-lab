# Console Topology — Placeholder

> **Status:** PLACEHOLDER — real PNG not yet captured. See `docs/images/README.md` for capture steps.

This file is the placeholder description for the OpenShift Console **Topology** screenshots referenced by `docs/pipeline/index.html`.

## Expected images

- `docs/images/console-topology-governed-inference-lab.png` — Developer → Topology filtered to `governed-inference-lab`, 5 pods Running (router, meter, gate, frontend + supporting), Praxis Intel Xeon + Intel accelerator annotation visible if present, namespace `launchpad-flightpath-candidate`, 2 Routes edge TLS (shown via Topology route badges).
- `docs/images/console-topology-finops-lab.png` — Same view filtered to `finops-lab`, 3 pods Running (internal registry `image-registry.openshift-image-registry.svc:5000/launchpad-flightpath-candidate/finops-lab`).
- `docs/images/console-topology.png` — Generic alias → copy/symlink of the governed lab image for backward compat with roadmap checklist.
- `docs/images/console-routes-governed-inference-lab.png` / `console-routes-finops-lab.png` — Administrator → Networking → Routes (per lab), Host `*.apps.flightpath.fm2aihpcsed.com`, TLS Edge, Admitted True.
- `docs/images/console-secrets-governed-inference-lab.png` / `console-secrets-finops-lab.png` — Administrator → Workloads → Secrets list view only (no values).

All six are referenced in `docs/pipeline/index.html` (card: "OpenShift Console — Topology / Routes / Secrets") with graceful fallback notes when PNGs are absent.

## What the real screenshot must show

**Topology (governed-inference-lab):**
- Project dropdown = `launchpad-flightpath-candidate`
- 5 pod rings, all dark-green / Running, no CrashLoop
- Labels: `app.kubernetes.io/name=governed-inference-lab` or helm release name
- Route URL badge on frontend/service (if Topology shows exposed Route)
- Node hint: Praxis Intel Xeon + accelerator (when node label visible)

**Topology (finops-lab):**
- Same project, filtered to `finops-lab`
- 3 pods Running

**Routes (per lab):**
- Table columns: Name, Namespace, Host, Service, TLS Termination, Created
- Host pattern: `governed-inference-lab-launchpad-flightpath-candidate.apps.flightpath.fm2aihpcsed.com` (and finops equivalent)
- TLS = Edge

**Secrets (per lab):**
- List view: Name, Type (Opaque, kubernetes.io/dockerconfigjson, etc.), Created
- Confirm pull secret for `image-registry.openshift-image-registry.svc:5000/launchpad-flightpath-candidate/` exists
- **Do not** screenshot secret data / reveal values

## `oc` alternative (until Console access)

```bash
oc get pods -n launchpad-flightpath-candidate
oc get routes -n launchpad-flightpath-candidate
oc get secrets -n launchpad-flightpath-candidate
```

Save outputs to `docs/evidence/$(date +%F)-oc-console-alt.md` as interim proof; sales piece accepts terminal evidence until PNGs land.

## Console URL

https://console-openshift-console.apps.flightpath.fm2aihpcsed.com

- Path: Developer → Topology (Topology), Administrator → Networking → Routes (Routes), Administrator → Workloads → Secrets (Secrets)
- Login via OpenShift OAuth; Project = `launchpad-flightpath-candidate`

## Placeholder vs Real

- **Now (placeholder):** This MD + `README.md` describe required shots; no `*.png` binaries committed; `docs/pipeline/index.html` shows fallback notes over broken `<img>` tags.
- **After capture:** Commit the 6 PNGs; this MD remains as alt-text source; `roadmap.md` Phase 1 checkbox for `console-*.png` can be checked; pipeline page thumbnails render live.

## References

- `docs/roadmap.md` Phase 1 checklist: "Capture `docs/images/console-topology.png` / `console-routes.png` / `console-secrets.png` live"
- `docs/port-to-lab-spec.md` §6: dual path terminal + Console, `docs/images/console-*.png`
- `docs/pipeline/index.html` — sales piece pipeline page (pipeline section + Live Output)
- Lab repos: `jkershawrh/governed-inference-lab`, `finops-lab` (internal registry image)
