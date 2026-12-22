# Drift Lab

> **Work in progress** — This lab is under active development.

Compose drift-canary semantic-routing into a governed drift pipeline on OpenShift.

Composing drift-canary semantic-routing into one governed pipeline on Red Hat OpenShift. Each building block is independently reusable (N=2 variable).

## Table of Contents
- [Overview](#overview)
- [Detailed description](#detailed-description)
- [Architecture diagrams](#architecture-diagrams)
- [Requirements](#requirements)
- [Minimum hardware requirements](#minimum-hardware-requirements)
- [Minimum software requirements](#minimum-software-requirements)
- [Required user permissions](#required-user-permissions)
- [Deploy](#deploy)
- [Prerequisites](#prerequisites)
- [Installation](#installation)
- [Validating the deployment](#validating-the-deployment)
- [Delete](#delete)
- [Repository structure](#repository-structure)
- [References](#references)
- [Technical details](#technical-details)
- [What this does not claim](#what-this-does-not-claim)
- [The contract](#the-contract)
- [Tags](#tags)
- [Attribution & maintenance plan](#attribution--maintenance-plan)

## Overview
Platform teams need 2 guarantees on every inference request: drift-canary semantic-routing. This lab wires them in series behind one OpenAI-compatible endpoint on Red Hat OpenShift — Intel Xeon + Intel accelerator + OpenShift AI product story. Caller changes only base URL (${inference_endpoint} templated, no hard-coded hosts).

## Detailed description
Each stage is a reusable quickstart building block. Compose the same charts in other labs or vary N to add/remove stages. Router/meter/gate pattern proven in governed-inference-lab — same multi-stage Containerfile, Helm dependencies, and Gradio journey UI.

## Architecture diagrams
![Drift Lab pipeline](docs/images/architecture.svg)
```mermaid
flowchart LR
  Caller --> S1["drift-canary"] --> S2["semantic-routing"] --> Backend["Approved Model Service"]
```

## Requirements

### Minimum hardware requirements
- CPU: 200m request / 1000m limit per stage
- Memory: 128Mi request / 256Mi limit per stage
- Model backend on Intel Xeon + Intel accelerator nodes via OpenShift AI (or external ${inference_endpoint})

### Minimum software requirements
- Red Hat OpenShift 4.14+ (tested 4.16+)
- Red Hat OpenShift AI 2.22+ or reachable OpenAI-compatible endpoint on Intel accelerator nodes
- oc CLI 4.14+, helm 3.12+, Python 3.11+

### Required user permissions
Regular project users with standard permissions — no cluster-admin. Create Deployments/Services/Routes/Secrets/ConfigMaps in namespace.

## Deploy

### Prerequisites
- OpenShift cluster, oc logged in, reachable model endpoint

### Installation
```bash
oc new-project drift-lab
helm install drift ./chart --namespace drift-lab --set inference_endpoint="https://${inference_endpoint}"
```
> ${inference_endpoint} is templated — never hard-code hosts.

### Validating the deployment
**Terminal (oc + curl):**
```bash
oc get pods -n drift-lab
curl -sf -H 'X-Lab-Caller: alice' -H 'Content-Type: application/json' -d '{"model":"lab-model","messages":[{"role":"user","content":"hello"}]}' "${LAB_URL}/v1/chat/completions" | jq .
curl -sf "${LAB_URL}/spend/alice" | jq .
curl -sf "${LAB_URL}/gate/audit?caller=alice" | jq .
```
**OpenShift Console:**
1. Developer → Topology → drift-lab — 2+1 pods Running (dark-blue)
2. Networking → Routes → drift-lab / frontend — Location URLs
3. Secrets → backend credential mounted (value masked)
4. Observe → Metrics — stage counters increment via Gradio UI

Screenshots: docs/images/console-*.png (placeholders until live capture on execution cluster, OpenShift 4.16 + OpenShift AI).

### Delete
```bash
helm uninstall drift -n drift-lab
oc delete project drift-lab
```

## Repository structure
```
chart/  Helm chart (dependencies on drift-canary semantic-routing)
src/<stage>/  One dir per QS stage
frontend/  Gradio journey UI (all N stages)
docs/images/  architecture.svg + console screenshots
tests/features/  BDD route→price→prove
```

## References
- Praxis Lab: https://github.com/jkershawrh/praxis-lab
- Red Hat OpenShift: https://docs.redhat.com/en/documentation/openshift_container_platform
- Red Hat OpenShift AI: https://docs.redhat.com/en/documentation/red_hat_openshift_ai_self-managed
- Intel Xeon + Intel Gaudi: https://www.intel.com/content/www/us/en/products/details/processors/xeon.html

## Technical details
Multi-stage Containerfile (one target per QS stage + frontend final). Helm dependencies via file://../<qs>-quickstart. Product story: Intel Xeon + Intel accelerator + Red Hat OpenShift/OpenShift AI.

## What this does not claim
Not a production security design. No compliance certification. No hard-coded hosts — ${inference_endpoint} supplied at install.

## The contract
chart/values.yaml templates inference_endpoint/retrieval_endpoint. helm lint + helm template must pass. H1 ≤64 chars, short desc ≤160 chars, architecture.svg required.

## Tags
drift, quickstart, openshift-ai, intel-xeon, intel-accelerator

## Attribution & maintenance plan
Maintained by praxis-lab factory. Source quickstarts: drift-canary semantic-routing. See LICENSE and MAINTAINERS.
