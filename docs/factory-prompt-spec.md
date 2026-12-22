# Factory `init --from-prompt` Spec (Phase 2)

## Goal
`factory init <slug> --from-prompt "<workload>"` scaffolds a QS repo that would pass `factory grade` after implementation.

## 1. Prompt → QS field mapping

| Prompt signal | Scaffold field | Constraint |
|---|---|---|
| workload noun + verb | `README.md` H1 | ≤64 chars, action-verb, e.g. "Cut AI inference costs: …" |
| one-sentence value | short description (README first paragraph / `Chart.yaml` description) | ≤160 chars |
| business problem | `## Overview` | who hurts, what costs, no tech |
| how it works + proxy/operator story | `## Detailed description` | OpenAI-compatible contract, operator vs consumer roles |
| upstream model | `values.yaml:inference_endpoint` | templated `${inference_endpoint}` — never a host |
| per-model rates / budgets | `values.yaml:pricing_config` | `pricing.yaml` ConfigMap, `${pricing_config}` |
| retrieval / vector store (if prompt mentions RAG) | `values.yaml:retrieval_endpoint` | templated `${retrieval_endpoint}` |
| everything else | `src/`, `chart/templates/`, `contracts/openapi/` | generated stubs, not secrets |

Heuristic: LLM (or keyword fallback) extracts `{title, short_desc, problem, mechanism, endpoints[]}`; anything ambiguous stays as `TODO(prompt):` comment — never hallucinate a host.

## 2. Scaffold template (14-section README + layout)

README sections (as in `token-cost-accounting-quickstart`): Title, one-liner, TOC, Overview, Detailed description (See it in action + Architecture diagrams), Requirements (hardware/software/permissions), Deploy (Prerequisites/Installation/Validating/Delete), Repository structure, References, Technical details, Tags. `make test-all` publication gate checks H1 length + short-desc length + presence of Overview/Detailed description.

Layout:
```
<slug>/ { README.md, LICENSE, ATTRIBUTION.md, Makefile, chart/{Chart.yaml,values.yaml,templates/}, 
  docs/{ARCHITECTURE.md,images/architecture.svg}, contracts/openapi/<slug>.yaml,
  tests/{validation_matrix.yaml,claim_registry.yaml,benchmark_rubric.yaml,publication/test_readme.py,unit/},
  src/, evidence/ }
```
`docs/ARCHITECTURE.md` contains a `mermaid` `flowchart LR`; `architecture.svg` is rendered via `npx @mermaid-js/mermaid-cli`. `validation_matrix.yaml` has 5 stages all `state: red`.

## 3. Gates carried by scaffold

- **TDD**: `tests/unit/test_placeholder.py` + `tests/publication/test_readme.py` must assert: H1 ≤64, desc ≤160, `| env var |` table present, `does not` limits section present, no `http` in `chart/`/`src/`.
- **EDD**: `claim_registry.yaml` (empty, `unverified` by default) + `evidence/` dir + `benchmark_rubric.yaml`.
- **CDD**: `chart/Chart.yaml` + `values.yaml` with `${inference_endpoint}` contract; `helm lint` + `helm template` must pass.
- **BDD**: `tests/integration/` stub with one Given/When/Then derived from prompt verb.
- **CBT**: `learning_tracks` stub in `Chart.yaml` annotations (learner proves route→price→prove via `curl`).

## 4. CLI spec

```
factory init <slug> [--from-prompt "<prompt>"] [--interactive] [--title "..."] [--output DIR]

--from-prompt  Natural-language workload; when present, drives §1 mapping.
--interactive  Prompt for each field if LLM extraction confidence < threshold; otherwise non-interactive.
--title/--output  Override H1 / output dir; --from-prompt fills defaults.
```

Implementation: `scripts/init_repo.py` gains `parse_prompt(prompt: str) -> PromptIR` (LLM call if `OPENAI_API_KEY` set, else keyword fallback). `init_repo()` renders `templates/skeleton` with `PromptIR` substitutions, then runs `helm lint` sanity check. Exit 0 prints next steps (`make test-all` RED → implement → `factory grade`).

## 5. Env-anonymity invariant

All endpoints templated (`${inference_endpoint}`, `${pricing_config}`, `${retrieval_endpoint}`); no `https://` literals in `chart/` or `src/`; `tests/publication/test_readme.py:test_no_backend_url_in_source` enforces it. Secrets via `Secret`/`envFrom` only.
