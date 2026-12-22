# Port-to-Lab Spec — Phase 3: QS → Lab → Launchpad

> Contract: variable-N (N ≥ 2), reusable QS building blocks. Both Phase 2 and Phase 3 share the QS contract (H1 ≤ 64, short desc ≤ 160, `chart/` contract, `architecture.svg`).

## 1. `port-to-lab.sh <lab> <qs1> <qs2> ...`

Composes N quickstart repos into `jkershawrh/<lab>-lab` (its own repo; catalog only points).

| Input | Example |
|---|---|
| lab slug | `governed-inference` |
| QS slugs (ordered = pipeline order) | `semantic-routing token-cost evidence-gate` |

**Steps:**

1. **Scaffold repo** `jkershawrh/<lab>-lab` from template (README 14-section, LICENSE, ATTRIBUTION, MAINTAINERS).
2. **Copy stages:** `src/<qs> → src/<stage>` (e.g. `src/semantic-routing → src/router`). Each stage keeps its own `requirements.txt` + entrypoint.
3. **Chart merge:** `chart/Chart.yaml` declares N `dependencies:` on `jkershawrh/<qs>` charts (local or OCI). `chart/values.yaml` templates `inference_endpoint: ""` / `retrieval_endpoint: ""` — no hard-coded hosts (`${inference_endpoint}` injected at install). `chart/templates/deployment.yaml` renders one Deployment per stage (governed-inference-lab reference: router/meter/gate/frontend = 4 Deployments).
4. **Containerfile:** multi-stage `FROM ubi9/python` per stage (`AS router`, `AS meter`, `AS gate`) + final `AS frontend` Gradio stage. One file builds all images.
5. **Frontend:** Gradio app in `frontend/` shows all N stages — live label/cost/verdict headers (`X-Router-Label → X-Meter-Cost → X-Gate-Verdict`), `/spend/{caller}` + `/gate/audit` links. Single entrypoint for learner journey.
6. **Docs — dual path:** `docs/` covers terminal (`curl` chain) **and** OpenShift Console (Topology / Routes / Secrets screenshots → `docs/images/console-*.png`). Product story: Intel Xeon + Intel accelerator + Red Hat OpenShift/OpenShift AI.
7. **Wire tests:** `tests/` BDD `features/<lab>.feature` (route→price→prove), `validation_matrix.yaml` 5 stages, `docs/evidence/` bundle.

## 2. `catalog scaffold <lab>`

Generates `catalog-onboarding/<lab>.yaml` (single showroom+workload intake):

```yaml
workshop_cluster_ref: flightpath
showroom: { repo_url: "https://github.com/jkershawrh/<lab>-lab", revision: "<pinned SHA>" }
workload: { repo_url: "https://github.com/jkershawrh/<lab>-lab", revision: "<pinned SHA>" }
required_models: ["cross-lab-gaudi-fleet"]  # templated, no env host
env_anonymity: true  # ${inference_endpoint}, never *.apps.*.fm2aihpcsed.com
learning_tracks:  # one per QS stage, each with validation_refs → evidence bundle
```

Pinned `revision` SHAs resolved via `gh api repos/jkershawrh/<lab>-lab/commits/main`. Single intake (not N) — catalog platform stays single-source until composed-lab schema lands.

## 3. CLI spec

```
port-to-lab.sh <lab> <qs1> [qs2 ...] [--dry-run] [--force]
  --dry-run  print plan without writing
  --force    overwrite existing <lab>-lab

catalog scaffold <lab> [--out catalog-onboarding/<lab>.yaml] [--revision <sha>]
```

Inputs: lab slug (kebab), ≥2 QS slugs (existing `jkershawrh/<qs>-quickstart`). Outputs: lab repo + `catalog-onboarding/<lab>.yaml`.

## 4. Validation (gate before PR)

```
helm lint chart/ && helm template test chart/ --set inference_endpoint=https://example.com
python scripts/validate.py --fetch --report          # all GREEN
python scripts/inventory_yaml_sources.py             # no drift
gitleaks detect --no-git -v
# plus per-QS: H1 ≤64, short desc ≤160, architecture.svg exists
```

RAG `validate --report` must be GREEN + `readiness` before PR merge; `workflow_cluster_ref: flightpath`, `required_models` templated.

## 5. Parallelism

Phases 2 + 3 run in parallel — both depend only on the QS contract, not on each other. Live `helm install` capture (Phase 1) remains serial on kubeconfig.
