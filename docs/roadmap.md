# Roadmap: Prompt → QS → Lab on Launchpad

> **Goal:** One workload prompt creates a quickstart, composes N quickstarts into a lab (each `jkershawrh/*` its own repo, catalog just points), and orders on Flightpath — repeatably, with proof.

## How we gate: TDD / EDD / CDD / BDD / CBT + RAG matrix + rubric + evidence

Every phase is gated, not just shipped. The lab is durable because the grade is external:

* **TDD** — Test-Driven: `validation_matrix.yaml` has 5 stages (Contracts → Infra → Unit → Integration → Publication) all RED at `factory init`; code turns them GREEN via `make test-all`.
* **EDD** — Evidence-Driven: `docs/evidence/*.md` bundles prove claims pod-side (e.g., semantic-routing 3-tier, key-surface 991) — fingerprints, not values; `docs/evidence/README.md` is the rubric's source of truth.
* **CDD** — Contract-Driven: `chart/values.yaml` + `Chart.yaml`/`templates/` Helm contract + `inference_endpoint` templated (`${inference_endpoint}`), no hard-coded hosts; `helm lint` + `helm template` must pass.
* **BDD** — Behavior-Driven: BDD scenarios in `tests/integration/` / `features/` — "given mixed traffic when routed then label=code, meter increments, gate passes" — the learner's journey is the spec.
* **CBT** — Competency-Based Training: `learning_tracks` + `competency_rubric` — learner proves `route → price → prove` in terminal *and* OpenShift Console; leave-artifacts are the assessment (ledger JSON for Finance, audit JSON for Compliance).
* **RAG matrix** — `validation_matrix` RAG (RED → AMBER → GREEN) per stage; lab cannot promote (1→5→25 seats) unless all GREEN.
* **Rubric + proof** — `factory grade --receipt-dir` emits receipt JSON; `docs/ATTRIBUTION.md` + `docs/MAINTAINERS.md` + `LICENSE` are required; catalog `activation_blockers`/`production_blockers` are honest debt, not hidden.

---

## Where things live (cohesion)

* `quickstart-factory` + `jkershawrh/*-quickstart` (9) — building blocks, reusable, each its own repo
* `jkershawrh/*-lab` (e.g., `governed-inference-lab` 3→1, future `finops-lab` 2→1) — compositions, each its own repo, Helm dependencies on QS charts
* `praxis-lab` — the lab (itself `jkershawrh/praxis-lab`) + `docs/composed-labs/` guides — the sales piece, Intel Xeon + Intel accelerator + Red Hat OpenShift story
* `intel-ai-launchpad` — catalog pointers only (`catalog-onboarding/*.yaml` → `repo_url` + pinned revision), no code

---

## Phase 0 — Foundation (done)

- [x] 9 QS repos green (`ALL STAGES GREEN`, `helm lint` clean, `architecture.svg` via mermaid, `work-in-progress`)
- [x] PR #5 `merge/flightpath-migration-to-main` functionally green (33 intakes, 26 flightpath; cluster `enabled: true`, `model_endpoint` + `${inference_endpoint}`)
- [x] Cohesion: composed-lab docs in `praxis-lab/docs/composed-labs/`, Launchpad reverted to pointers + `env-anonymity` (no flightpath/rhgaudi hosts)
- **Gate:** `make test-all` GREEN per QS, `helm lint` 0 failed, `gitleaks` clean, env-anonymity lint pass

## Phase 1 — Durable Lab Proof (in progress)

- [x] `governed-inference-lab` scaffolded (Router→Meter→Gate + Gradio journey UI, dual paths terminal + OpenShift Console, `docs/images/console-*.png` placeholders)
- [x] 4 images built + pushed to **GHCR** + **Quay** (`ghcr.io/jkershawrh/governed-lab-*`, `quay.io/jkershawrh/governed-lab-*`)
- [x] Live `helm install` on execution cluster — single-seat chain proven Flightpath cross-lab (`docs/evidence/2026-12-21-governed-chain.md`)
- [x] Scale 5-seat (25 helm-native proxy) — 5 namespaces `governed-test-1..5` ×5 concurrent curls: 24/25 200 first try → 25/25 retry, p95 0.913s median 0.786s max 0.919s (no degradation vs single 0.992s), headers `X-Router-Label SIMPLE`/`X-Meter-Cost 0.000020`/`X-Gate-Verdict pass` 25/25 consistent (`docs/evidence/2026-12-21-scale-25-seats.md`); true Launchpad 1→5→25 blocked on backend 503 until Service/Route restored
- [ ] Capture `docs/images/console-topology.png` / `console-routes.png` / `console-secrets.png` live, replace placeholders
- [ ] Catalog intake `catalog-onboarding/governed-inference-lab.yaml` → `render` → PR → 1→5→25 seat ladder (helm-native proxy proven; Launchpad workshop API pending 503 fix)
- **Gate (per lab):** TDD: `make test-all` GREEN + `helm test` proves `X-Router-Label`→`X-Meter-Cost`→`X-Gate-Verdict` + `/spend/{caller}` + `/gate/audit`; EDD: `docs/evidence/<date>-live-chain.md`; CDD: `helm lint` + `chart/Chart.yaml` `appVersion` digest; BDD: `features/governed-inference.feature` scenarios; CBT: rubric — learner exports ledger + audit (terminal or console); RAG: all 5 matrix rows GREEN before `content-present`→`pilot`

## Phase 2 — Factory Automation: Prompt → QS

- [x] `factory init <slug> --from-prompt "<workload>"` — scaffolds QS repo (14-section README ≤64 H1/≤160 short desc, `chart/`, `docs/ARCHITECTURE.md`→`architecture.svg`, `LICENSE`/`ATTRIBUTION`, `validation_matrix.yaml` 5 RED) — `60eab0e`
- [x] Prompt parser → `inference_endpoint`/`pricing_config`/`retrieval_endpoint` contracts templated + keyword→H1 map (no LLM, hook ready)
- [x] **Reuse-first dedup** — ≥2 keyword or ≥3 H1 word overlap across local `*-quickstart` + catalog + `gh repo list` → refuse with `port-to-lab.sh` suggestion unless `--force` — `bbc8d66`
- [ ] `factory grade --receipt-dir` → RAG gate before push to `jkershawrh/<qs>-quickstart`
- **Gate:** TDD: generated `tests/unit/` + `tests/publication/test_readme.py` pass (`does not` + `| env var |`); EDD: evidence bundle required; RAG: receipt JSON GREEN

## Phase 3 — Port Automation: QS → Lab → Launchpad

- [x] `port-to-lab.sh <lab> <qs1> <qs2> ...` — composes N QS into `jkershawrh/<lab>-lab` (variable-N, reuse; `Chart.yaml` dependencies on `jkershawrh/<qs>` charts, `src/{router,meter,gate}`, `frontend/`, dual-path docs, Intel + Red Hat product story) — `0c06f70`
- [x] `catalog-scaffold.sh <lab>` — generates `catalog-onboarding/<lab>.yaml` (single showroom+workload, `workshop_cluster_ref: flightpath`, `required_models` templated, pinned `revision` SHAs) — `0c06f70`
- [x] Lab dedup — composition signature (sorted QS slugs) → same N + same QS → refuse unless `--force` (reuse is expected, duplicate lab is not) — `43c66ec`
- [ ] `validate --fetch --report` per intake + `inventory_yaml_sources.py` + `gitleaks`
- **Gate:** CDD: `helm lint` + `helm template` per lab; BDD: lab `features/*.feature` (route→price→prove); CBT: `learning_tracks` rubrics; RAG: `validate` GREEN + `readiness` before PR merge

## Phase 4 — Repeat & Scale

- [ ] `finops-lab` 2→1 (`token-cost` + `value-evidence`), `trusted-agency-lab` 4→1 (`agent-passport`→`agent-authority`→`key-broker`→`credential-lease`) — same process, proves reuse (one QS, many labs → maintenance incentive)
- [ ] `docs/roadmap.md` checklist is the repeatable SE runbook: prompt → `factory init` → `port-to-lab` → `catalog scaffold` → PR

---

## Parallel execution

* Phases 2 + 3 can be designed in parallel now (factory prompt parser + port-to-lab composer share the same QS contract).
* Phase 1 live capture is serial on kubeconfig refresh + image promotion (cannot parallelize helm install).
* Every phase ships only when its RAG is GREEN and evidence is committed — disposable labs are blocked by the rubric, durable ones pass it.
