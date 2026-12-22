# Product alignment — conditional, not blanket

Labs use **Red Hat approved products when the learning objective requires that product's capability** — not in every lab by default.

## Always (platform)

* **Red Hat OpenShift** 4.17+ — execution platform (`workshop_cluster_ref: flightpath`)
* **Red Hat OpenShift AI** 2.23+ (KServe `LLMInferenceService`) — when the lab serves a model (our 3 live labs do: `inference_endpoint` is an OpenShift AI Route or Praxis Route backed by OpenShift AI)
* **RHEL UBI** `registry.access.redhat.com/ubi9/python-312:9.6` — all container builds (we do)

## Conditional (when the lab's objective needs it)

* **MLflow** — tracking/model lifecycle lab only, not every pipeline. TrustyAI not currently used — no lab teaches explainability as primary objective.

* **Raw OSS (vLLM, LiteLLM, MLflow standalone)** — not a product dependency; okay as *workload app* inside a lab, not as platform. Praxis is the product path for routing/governance.

## Audit outcome (2026-12-22)

All 3 live labs passed conditional check:
* `governed-inference-lab` `b28e79c` — UBI yes, OpenShift AI yes (Praxis Route), TrustyAI opt-in `false` (eligible, not forced)
* `finops-lab` `1c40694` — same, TrustyAI `false`
* `trusted-agency-lab` `4f31757` — same, TrustyAI `false` (not needed for identity)

No forced product in every lab — "when it matters" as requested.
