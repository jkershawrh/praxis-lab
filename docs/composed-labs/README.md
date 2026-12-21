---
description: Composed labs from quickstarts — why single quickstarts don't justify a seat and how to combine them
globs: catalog-onboarding/**/*.yaml
alwaysApply: false
---

# Composed labs: quickstarts are components, not labs

A single quickstart teaches a capability in ~15 minutes. A lab justifies a seat
by making the learner complete a scenario that **requires multiple capabilities**
in sequence.

## The rule

Do not create a lab that ships one quickstart as its entire curriculum.
A lab is a scenario that composes **N quickstarts (N ≥ 2, no fixed N)**;
the quickstarts become the `learning_tracks` of a single `guided_build`
lab. The scenario decides N — not a template.

Quickstarts are **reusable building blocks**. A single QS is maintained
once and ordered many times: `token-cost` belongs in both an inference
lab and a FinOps lab; `evidence-gate` belongs in every lab that makes a
claim; `agent-passport` belongs in any agentic lab. `6→1` was the example,
not the rule — a lab is `2→1`, `3→1`, or `6→1` as the workflow demands,
and QS reuse across labs is expected.

Real quickstarts in this repo (the 45-graded corpus) already follow this:
`multi-agent-quickstart` wraps A2A + MCP + routing as one scenario, not one
toy. The gap this rule closes is the new governed-AI quickstarts —
`semantic-routing`, `token-cost`, `evidence-gate`, `agent-authority`,
`agent-passport`, `key-broker`, and siblings — which are honest *components*
with green receipts but individually too quick and too easy to justify a lab.
Durability comes from reuse: a singleton QS rots; a QS that 3 labs depend
on gets maintained because workshops depend on it.

## Two reference compositions (first drafts — validate before proposing)

These are documented here, not as committed `catalog-onboarding/`
intakes, because the intake schema currently assumes `one showroom repo + one
workload repo → one lab`. Composing requires either multiple
`learning_tracks[].workload` refs or a new composed-lab showroom — both
need a platform change in `backend/app/services/catalog_onboarding.py`
(the `showroom` source kind, the `workload_source_kind` enum, and the
`showroom_build` check are single-source by design). Until then the
compositions live as `docs/` guides that reference component catalog items.

**Governed Inference — Route, Price, Prove (3 → 1, reusable)**
`semantic-routing` → `token-cost` → `evidence-gate`. 75 min on the
execution cluster's shared model service (templated
`${inference_endpoint}`, never `*.apps.*.fm2aihpcsed.com`). Reuses
`token-cost` and `evidence-gate` — the same QS that appear in FinOps
and Trusted Agency below.

**Trusted Agency — Identity, Authority, Key (4 → 1, reusable)**
`agent-passport` → `agent-authority` → `key-broker` → `credential-lease`.
90 min identity plane; `agent-passport` + `key-broker` also belong in
any future agentic lab.

**FinOps Intelligence (2 → 1, reuse example)**
`token-cost` + `value-evidence` — 60 min, attribute spend then defend
the ROI claim. Proves reuse: `token-cost` ships in two labs, maintained
once.

## How to graduate a composition to a real intake

1. Add composed-lab support to the catalog schema (or document the
   composition as a plain `docs/` guide that *references* component
   catalog items without being a catalog item itself).
2. Keep every component's `docs/images/architecture.svg` and evidence
   bundle — the composed lab's `validation_refs` reuse them (e.g. the
   pod-side 3-tier proof, the `key-surface` 991-finding run) as
   `learning_tracks[].validation_refs`.
3. The durability argument: a single quickstart is disposable; a
   composed lab is *stateful* (a multi-step scenario with a shared
   workload) — which is what justifies paging someone to maintain it
   when the workshop cadence depends on it.
