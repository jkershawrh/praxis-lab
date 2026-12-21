# Governed Inference Lab — Route, Price, and Prove Every Request

> **Composition:** 3 quickstarts → 1 lab (variable-N, reusable). See `docs/composed-labs/README.md`.
> **Lab repo:** `jkershawrh/governed-inference-lab` (its own repo, catalog points at its revision).
> **Execution:** Flightpath workshop (`workshop_cluster_ref: flightpath`), shared model service via `${inference_endpoint}/v1`.

## Why this lab justifies a seat

A single quickstart teaches a capability in ~15 min. This lab teaches a **scenario** in ~75 min that requires all three: route → price → prove. Reuse: `token-cost` also powers FinOps, `evidence-gate` appears in many labs — one QS, many labs.

See the lab repo's README for the runnable chain (Router→Meter→Gate + Gradio UI, terminal + OpenShift Console paths, Intel Xeon + Intel accelerator + Red Hat OpenShift story).

## Cohesion note

This guide lives in `praxis-lab/docs/composed-labs/` (the lab), not in `intel-ai-launchpad`. Launchpad holds only the catalog intake pointer to the lab repo's pinned revision.
