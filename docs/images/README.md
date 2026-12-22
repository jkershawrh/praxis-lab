# OpenShift Console Screenshots — Capture Guide (PENDING — placeholders)

> **Status:** PLACEHOLDER — no browser automation available in this session. Real screenshots must be captured manually via OpenShift Console or via `oc` CLI alternative below. This directory currently contains only placeholder docs; `*.png` files listed are expected paths referenced by `docs/pipeline/index.html`.

## Cluster & Namespace

- **Console URL:** https://console-openshift-console.apps.flightpath.fm2aihpcsed.com
- **Login:** OpenShift OAuth (same user that can `oc login` to Flightpath candidate)
- **Namespace:** `launchpad-flightpath-candidate`
- **Registry (image source):** `image-registry.openshift-image-registry.svc:5000/launchpad-flightpath-candidate/` (internal registry)
- **Labs live:**
  - `governed-inference-lab` — 5 pods Running (router / meter / gate / frontend via Praxis Intel Xeon + Intel accelerator — 2 Routes edge TLS)
  - `finops-lab` — 3 pods Running (all via internal registry)

## Required Screenshots — 3 per lab (6 total)

All screenshots are taken **inside the Console** with Project = `launchpad-flightpath-candidate` selected in the top Project dropdown. Capture at 1440×900 or larger, with browser chrome hidden, showing full left nav.

| # | Lab | View | File (expected path) | Console navigation |
|---|-----|------|----------------------|--------------------|
| 1 | governed-inference-lab | **Topology** | `docs/images/console-topology-governed-inference-lab.png` | Developer → Topology → filter by `governed-inference` — should show 5 pods (router, meter, gate, frontend, etc.) all green/Rings, Running |
| 2 | governed-inference-lab | **Routes** | `docs/images/console-routes-governed-inference-lab.png` | Administrator → Networking → Routes → Project: launchpad-flightpath-candidate → filter `governed-inference` — 2 Routes, Host, TLS = Edge |
| 3 | governed-inference-lab | **Secrets** | `docs/images/console-secrets-governed-inference-lab.png` | Administrator → Workloads → Secrets → filter `governed-inference` / related pull secrets — show type Opaque / kubernetes.io/dockerconfigjson without exposing values |
| 4 | finops-lab | **Topology** | `docs/images/console-topology-finops-lab.png` | Developer → Topology → filter `finops` — 3 pods Running |
| 5 | finops-lab | **Routes** | `docs/images/console-routes-finops-lab.png` | Administrator → Networking → Routes → filter `finops` — Routes + TLS Edge |
| 6 | finops-lab | **Secrets** | `docs/images/console-secrets-finops-lab.png` | Administrator → Workloads → Secrets → filter `finops` |

Generic aliases (used by older roadmap checklist) should symlink or copy the governed lab's images:

- `console-topology.png` → `console-topology-governed-inference-lab.png`
- `console-routes.png` → `console-routes-governed-inference-lab.png`
- `console-secrets.png` → `console-secrets-governed-inference-lab.png`

Annotated in `docs/images/console-topology.md`.

## Step-by-step Console capture

1. Open https://console-openshift-console.apps.flightpath.fm2aihpcsed.com → Log in → select **Developer** perspective.
2. Top bar: Project → `launchpad-flightpath-candidate` (confirm it shows Active).
3. **Topology:** Left nav → Topology → wait for workload graph → Filter (top) → type `governed-inference-lab` → verify 5 pods, then `finops-lab` → 3 pods. Screenshot each filtered view (Cmd+Shift+4 on macOS, or Console's browser screenshot). Save as `console-topology-*.png`.
4. Switch to **Administrator** perspective (top-left dropdown).
5. **Routes:** Networking → Routes → Project already set → capture table showing Name, Host (e.g., `governed-inference-lab-launchpad-flightpath-candidate.apps.flightpath.fm2aihpcsed.com`), Service, TLS termination = Edge, Created. Do for both labs. Save as `console-routes-*.png`.
6. **Secrets:** Workloads → Secrets → capture list with Name, Type, Created — redact actual secret data (never screenshot secret *values*; list view only). Save as `console-secrets-*.png`.
7. Commit PNGs to this dir; `docs/pipeline/index.html` will render them (see that file's "OpenShift Console — Topology / Routes / Secrets" card).

### What to verify in each shot

- **Topology:** Pod rings green, `Running` count matches spec (5 vs 3), labels show `app.kubernetes.io/name` or lab name, Intel accelerator node hint if visible ("Praxis Intel Xeon" annotation).
- **Routes:** Host ends with `apps.flightpath.fm2aihpcsed.com`, TLS = Edge, Admitted = True, no hard-coded external hosts.
- **Secrets:** Names match `oc get secrets` output; no plaintext exposure.

## Alternative: `oc` CLI (when Console unavailable)

Run against Flightpath candidate (kubeconfig from `oc login`):

```bash
# Login (once)
oc login --server=https://api.flightpath.fm2aihpcsed.com:6443 --token=$TOKEN
oc project launchpad-flightpath-candidate  # or: oc get projects | grep flightpath

# 1. Pods — expect 5 governed + 3 finops = 8 Running
oc get pods -n launchpad-flightpath-candidate -o wide
oc get pods -n launchpad-flightpath-candidate -l app.kubernetes.io/name=governed-inference-lab
oc get pods -n launchpad-flightpath-candidate -l app.kubernetes.io/name=finops-lab
# Save terminal output as evidence: docs/evidence/$(date +%F)-oc-pods.txt

# 2. Routes — expect 2 per lab, TLS edge
oc get routes -n launchpad-flightpath-candidate
oc get routes -n launchpad-flightpath-candidate -o yaml | grep -E 'name:|host:|termination:'
# Host pattern: *-launchpad-flightpath-candidate.apps.flightpath.fm2aihpcsed.com

# 3. Secrets — list only, never dump values
oc get secrets -n launchpad-flightpath-candidate
oc get secrets -n launchpad-flightpath-candidate -o custom-columns=NAME:.metadata.name,TYPE:.type,AGE:.metadata.creationTimestamp

# 4. Full evidence bundle (attach to sales piece)
oc get all -n launchpad-flightpath-candidate
oc describe route/governed-inference-lab -n launchpad-flightpath-candidate
oc describe route/finops-lab -n launchpad-flightpath-candidate
```

Terminal captures can substitute for Console PNGs in `docs/pipeline/index.html` — that page shows both `oc` code blocks and `<img>` tags with fallback notes when PNGs are missing.

## Browser automation note

No browser MCP/browser tool was available in this automation session (searched via `search()` — none registered for `browser`, `chrome`, `playwright`). Hence this guide is manual. If `browser`/`chrome-browser` skill becomes available, re-run with:

- Navigate to Console URL
- Project = launchpad-flightpath-candidate
- Capture Topology, Routes, Secrets per lab
- Save to `docs/images/console-*.png`

## Placeholder vs Real

- **PLACEHOLDER (now):** This README, `console-topology.md`, and `docs/pipeline/index.html` card referencing `docs/images/console-*-*.png` (images show "pending" fallback when missing). `roadmap.md` checkbox for console screenshots remains unchecked.
- **REAL (after manual capture):** 6 PNGs listed above, each < 800 KB, committed; `roadmap.md` checkbox can be ticked; `docs/pipeline/index.html` thumbnails will render without fallback.

## Naming convention

Use per-lab filenames (preferred for this two-lab sales piece). Generic `console-topology.png` etc. are kept as symlinks for backward compat with `port-to-lab.sh` scaffolding and roadmap checklist.
