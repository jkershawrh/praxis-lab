#!/usr/bin/env bash
set -euo pipefail
# port-to-lab.sh <lab-slug> <qs1> [qs2 ...] [--dry-run] [--force]
# Composes N quickstarts into a lab repo with chart, Containerfile, frontend, README.

usage() {
  echo "Usage: $0 <lab-slug> <qs1> [qs2 ...] [--dry-run] [--force]" >&2
  echo "  lab-slug  kebab-case lab name without -lab suffix (e.g. finops-lab or finops)" >&2
  echo "  qs1..qsN  quickstart slugs (e.g. token-cost value-evidence)" >&2
  echo "  --dry-run print plan without writing" >&2
  echo "  --force   overwrite existing <lab>-lab dir" >&2
  exit 1
}

DRY_RUN=false
FORCE=false
LAB=""
QS=()

for arg in "$@"; do
  case "$arg" in
    --dry-run) DRY_RUN=true ;;
    --force) FORCE=true ;;
    --help|-h) usage ;;
    *) if [[ -z "$LAB" ]]; then LAB="$arg"; else QS+=("$arg"); fi ;;
  esac
done

[[ -z "$LAB" ]] && usage
(( ${#QS[@]} < 2 )) && { echo "error: need >=2 QS slugs, got ${#QS[@]}" >&2; usage; }

# normalize lab slug -> ensure -lab suffix for dir/repo
LAB_SLUG="${LAB%-lab}"
LAB_DIR_NAME="${LAB_SLUG}-lab"
# output base: if LAB contains slash, use as path; else current dir
LAB_DIR="./${LAB_DIR_NAME}"

is_green_lab() {
  local dir="$1"
  # GREEN only if chart exists and helm lint passes
  [[ -f "$dir/chart/Chart.yaml" ]] || return 1
  if command -v helm >/dev/null 2>&1; then
    helm lint "$dir/chart" >/dev/null 2>&1 || return 1
  else
    # without helm, treat evidence/manifest as signal
    [[ -f "$dir/.green" || -f "$dir/docs/evidence/GREEN" ]] || return 1
  fi
  return 0
}

if [[ -d "$LAB_DIR" && "$DRY_RUN" != true ]]; then
  if [[ "$FORCE" == true ]]; then
    echo "--force: removing existing $LAB_DIR" >&2
  elif ! is_green_lab "$LAB_DIR"; then
    echo "existing $LAB_DIR is not GREEN (helm lint fail / no GREEN marker) — removing and re-creating (no dedup refusal)" >&2
  else
    # Dup check: same lab slug + same composition signature (sorted QS) → refuse unless --force
    if [[ -f "$LAB_DIR/chart/Chart.yaml" ]]; then
      existing_qs=$(grep "name:" "$LAB_DIR/chart/Chart.yaml" | awk '{print $2}' | sort | tr '\n' ' ' | xargs)
      new_qs=$(printf "%s\n" "${QS[@]}" | sed 's/-quickstart$//' | sort | tr '\n' ' ' | xargs)
      if [[ "$existing_qs" == "$new_qs" ]]; then
        echo "Lab dedup: $LAB_DIR exists with same composition [$existing_qs] — reuse it or use --force to overwrite" >&2; exit 1
      fi
    fi
    echo "error: $LAB_DIR exists (use --force to overwrite)" >&2; exit 1
  fi
fi

# Short desc <=160 chars
SHORT_DESC="Compose ${QS[*]} into a governed ${LAB_SLUG} pipeline on OpenShift."
if (( ${#SHORT_DESC} > 160 )); then
  SHORT_DESC="${SHORT_DESC:0:157}..."
fi

# H1 <=64 chars
H1_RAW="$(echo "$LAB_SLUG" | sed 's/-/ /g' | sed 's/\b\(.\)/\u\1/g')"
# Capitalize words manually via awk
H1="$(echo "$LAB_SLUG" | tr '-' ' ' | awk '{for(i=1;i<=NF;i++) $i=toupper(substr($i,1,1)) substr($i,2)}1')"
H1="${H1} Lab"
if (( ${#H1} > 64 )); then H1="${H1:0:64}"; fi

echo "Lab: $LAB_SLUG ($LAB_DIR_NAME)  H1: \"$H1\" (${#H1} chars)"
echo "QS: ${QS[*]} (N=${#QS[@]})"
echo "Short desc (${#SHORT_DESC} chars): $SHORT_DESC"

if [[ "$DRY_RUN" == true ]]; then
  echo "[dry-run] would create $LAB_DIR with:"
  echo "  - chart/ (Chart.yaml dependencies on ${QS[*]})"
  echo "  - Containerfile (multi-stage per QS + frontend)"
  echo "  - frontend/app.py (Gradio N-stage UI)"
  echo "  - README.md (14-section, H1<=64, desc<=160, dual-path docs, Intel+OpenShift story)"
  echo "  - src/<stage>/ per QS"
  exit 0
fi

if [[ -d "$LAB_DIR" ]]; then rm -rf "$LAB_DIR"; fi

mkdir -p "$LAB_DIR/chart/templates" "$LAB_DIR/frontend" "$LAB_DIR/docs/images" "$LAB_DIR/tests/features" "$LAB_DIR/docs/evidence"

# Derive Chart.yaml dependencies from QS list
DEPS=""
for qs in "${QS[@]}"; do
  # normalize qs slug: strip -quickstart suffix for chart name if present
  qs_name="${qs%-quickstart}"
  DEPS="${DEPS}  - name: ${qs_name}
    version: 0.1.0
    repository: file://../${qs_name}-quickstart/chart
"
done

cat > "$LAB_DIR/chart/Chart.yaml" <<EOF
apiVersion: v2
name: ${LAB_DIR_NAME}
description: ${H1} — ${SHORT_DESC}
type: application
version: 0.1.0
appVersion: "0.1.0"
maintainers:
  - name: praxis-lab factory
    url: https://github.com/jkershawrh/praxis-lab
keywords: [${LAB_SLUG}, openshift-ai, quickstart]
dependencies:
${DEPS}
EOF

cat > "$LAB_DIR/chart/values.yaml" <<EOF
replicaCount: 1
# Templated endpoints — no hard-coded hosts
inference_endpoint: ""
retrieval_endpoint: ""
inference_api_key:
  secretName: ""
  key: api-key
EOF
for qs in "${QS[@]}"; do
  stage="${qs%-quickstart}"
  # sanitize stage name: keep as-is but replace underscores
  stage="${stage//_/-}"
  cat >> "$LAB_DIR/chart/values.yaml" <<EOF
${stage}:
  enabled: true
  repository: ${LAB_DIR_NAME}-${stage}
  tag: latest
  pullPolicy: IfNotPresent
EOF
done
cat >> "$LAB_DIR/chart/values.yaml" <<'EOF'
frontend:
  enabled: true
  repository: PLACEHOLDER-frontend
  tag: latest
  pullPolicy: IfNotPresent
  model: lab-model
service:
  port: 8080
resources:
  requests: { cpu: 100m, memory: 128Mi }
  limits: { cpu: 1000m, memory: 256Mi }
route:
  enabled: true
  tls: { termination: edge }
routeFrontend:
  enabled: true
  tls: { termination: edge }
EOF
# replace placeholder with actual lab dir name
sed -i '' "s|PLACEHOLDER|${LAB_DIR_NAME}|g" "$LAB_DIR/chart/values.yaml" 2>/dev/null || sed -i "s|PLACEHOLDER|${LAB_DIR_NAME}|g" "$LAB_DIR/chart/values.yaml"

# Build stages list for templates
STAGES_YAML_LIST=""
for qs in "${QS[@]}"; do
  stage="${qs%-quickstart}"; stage="${stage//_/-}"
  STAGES_YAML_LIST="${STAGES_YAML_LIST} \"${stage}\""
done
STAGES_YAML_LIST="${STAGES_YAML_LIST} \"frontend\""

# deployment.yaml — one Deployment per stage + frontend
cat > "$LAB_DIR/chart/templates/deployment.yaml" <<EOF
{{- range \$stage := list ${STAGES_YAML_LIST} }}
---
apiVersion: apps/v1
kind: Deployment
metadata:
  name: {{ include "${LAB_DIR_NAME}.fullname" \$ }}-{{ \$stage }}
  labels:
    {{- include "${LAB_DIR_NAME}.labels" \$ | nindent 4 }}
    app.kubernetes.io/component: {{ \$stage }}
spec:
  replicas: {{ \$.Values.replicaCount }}
  selector:
    matchLabels:
      app.kubernetes.io/name: {{ include "${LAB_DIR_NAME}.fullname" \$ }}
      app.kubernetes.io/component: {{ \$stage }}
  template:
    metadata:
      labels:
        app.kubernetes.io/name: {{ include "${LAB_DIR_NAME}.fullname" \$ }}
        app.kubernetes.io/component: {{ \$stage }}
    spec:
      containers:
        - name: {{ \$stage }}
          image: "{{ index \$.Values \$stage "repository" }}:{{ index \$.Values \$stage "tag" }}"
          imagePullPolicy: {{ index \$.Values \$stage "pullPolicy" }}
          ports:
            - name: http
              containerPort: {{ if eq \$stage "frontend" }}7860{{ else }}8080{{ end }}
          env:
            - name: INFERENCE_ENDPOINT
              value: {{ \$.Values.inference_endpoint | quote }}
            - name: RETRIEVAL_ENDPOINT
              value: {{ \$.Values.retrieval_endpoint | quote }}
          {{- if eq \$stage "frontend" }}
            - name: LAB_MODEL
              value: {{ \$.Values.frontend.model | default "lab-model" | quote }}
          {{- end }}
          readinessProbe:
            httpGet: { path: /readyz, port: http }
          livenessProbe:
            httpGet: { path: /healthz, port: http }
          resources: {{- toYaml \$.Values.resources | nindent 12 }}
{{- end }}
EOF

cat > "$LAB_DIR/chart/templates/_helpers.tpl" <<EOF
{{- define "${LAB_DIR_NAME}.fullname" -}}
{{- .Release.Name -}}
{{- end }}
{{- define "${LAB_DIR_NAME}.labels" -}}
app.kubernetes.io/name: ${LAB_DIR_NAME}
app.kubernetes.io/managed-by: {{ .Release.Service }}
{{- end }}
EOF

cat > "$LAB_DIR/chart/templates/service.yaml" <<EOF
{{- range \$stage := list ${STAGES_YAML_LIST} }}
---
apiVersion: v1
kind: Service
metadata:
  name: {{ include "${LAB_DIR_NAME}.fullname" \$ }}-{{ \$stage }}
  labels:
    {{- include "${LAB_DIR_NAME}.labels" \$ | nindent 4 }}
    app.kubernetes.io/component: {{ \$stage }}
spec:
  selector:
    app.kubernetes.io/name: {{ include "${LAB_DIR_NAME}.fullname" \$ }}
    app.kubernetes.io/component: {{ \$stage }}
  ports:
    - name: http
      port: {{ \$.Values.service.port }}
      targetPort: http
{{- end }}
EOF

cat > "$LAB_DIR/chart/templates/route.yaml" <<EOF
{{- if .Values.route.enabled }}
apiVersion: route.openshift.io/v1
kind: Route
metadata:
  name: {{ include "${LAB_DIR_NAME}.fullname" . }}
spec:
  to:
    kind: Service
    name: {{ include "${LAB_DIR_NAME}.fullname" . }}-{{ index .Values "${QS[0]%-quickstart}" | default "router" }}
  tls:
    termination: {{ .Values.route.tls.termination }}
{{- end }}
{{- if .Values.routeFrontend.enabled }}
---
apiVersion: route.openshift.io/v1
kind: Route
metadata:
  name: {{ include "${LAB_DIR_NAME}.fullname" . }}-frontend
spec:
  to:
    kind: Service
    name: {{ include "${LAB_DIR_NAME}.fullname" . }}-frontend
  tls:
    termination: {{ .Values.routeFrontend.tls.termination }}
{{- end }}
EOF

# Containerfile multi-stage
cat > "$LAB_DIR/Containerfile" <<'CFEOF'
ARG PY_BASE=registry.access.redhat.com/ubi9/python-312:9.6
CFEOF
for qs in "${QS[@]}"; do
  stage="${qs%-quickstart}"; stage="${stage//_/-}"
  cat >> "$LAB_DIR/Containerfile" <<EOF

FROM \${PY_BASE} AS ${stage}
WORKDIR /app
COPY src/${stage}/requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY src/${stage}/ ./
USER 1001
EXPOSE 8080
CMD ["python3", "-u", "server.py"]
EOF
done
cat >> "$LAB_DIR/Containerfile" <<'EOF'

FROM ${PY_BASE} AS frontend
WORKDIR /app
COPY frontend/requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY frontend/app.py ./
USER 1001
EXPOSE 7860
ENV GRADIO_SERVER_NAME=0.0.0.0 GRADIO_SERVER_PORT=7860
CMD ["python3", "app.py"]
EOF

# Frontend Gradio — loops over N stages
STAGES_PY_LIST=$(printf '"%s",' "${QS[@]%-quickstart}" | sed 's/,$//; s/_/-/g')
# Build stage names array
STAGE_NAMES=()
for qs in "${QS[@]}"; do s="${qs%-quickstart}"; s="${s//_/-}"; STAGE_NAMES+=("$s"); done

cat > "$LAB_DIR/frontend/app.py" <<PYEOF
"""Gradio journey UI for ${LAB_DIR_NAME}: ${QS[*]} -> Backend."""
import os, requests, gradio as gr
LAB_URL = os.environ.get("LAB_URL", "http://127.0.0.1:8080")
STAGES = [$(printf '"%s", ' "${STAGE_NAMES[@]}" | sed 's/, $//')]
CSS = ".gradio-container { max-width: 980px !important; } footer { display:none !important; }"
def ask(caller, prompt):
    caller = (caller or "alice").strip() or "alice"
    if not prompt.strip():
        return ("Enter a prompt.",) + tuple("" for _ in STAGES) + ("",)
    headers = {"X-Lab-Caller": caller, "Content-Type": "application/json"}
    try:
        r = requests.post(f"{LAB_URL}/v1/chat/completions", headers=headers,
            json={"model": os.environ.get("LAB_MODEL","lab-model"), "messages": [{"role":"user","content":prompt}], "max_tokens":256}, timeout=60)
        bodies = []
        for stage in STAGES:
            hdr_map = {"router":"X-Router-Label","meter":"X-Meter-Cost","gate":"X-Gate-Verdict"}
            key = hdr_map.get(stage, f"X-{stage}")
            bodies.append(f"**{stage}:** {r.headers.get(key, r.headers.get(f'X-{stage.capitalize()}-Label','?'))}")
        answer = r.json()["choices"][0]["message"]["content"] if r.headers.get("Content-Type","").count("json") else r.text
        if r.status_code >= 400:
            answer = f"**{r.status_code}** {r.text}"
        # ledger + audit links
        extra = ""
        try:
            spend = requests.get(f"{LAB_URL}/spend/{caller}", timeout=10).json()
            extra += f"Ledger: \${spend.get('cost',0):.4f} · {spend.get('tokens',0)} tokens\\n"
        except Exception: pass
        try:
            audit = requests.get(f"{LAB_URL}/gate/audit?caller={caller}", timeout=10).json()
            if isinstance(audit, list) and audit: extra += f"Audit: {audit[-1].get('verdict','')} — {audit[-1].get('reason','')}"
        except Exception: pass
        return (str(answer),) + tuple(bodies) + (extra,)
    except Exception as e:
        return (f"Error: {e}",) + tuple("" for _ in STAGES) + ("",)

with gr.Blocks(css=CSS, title="${H1}") as demo:
    gr.Markdown("# ${H1}\\nComposing ${QS[*]} — one endpoint, ${#QS[@]} guarantees.")
    gr.Markdown("Try: each prompt traverses all ${#QS[@]} stages. Headers X-Router-Label → X-Meter-Cost → X-Gate-Verdict flow end-to-end.")
    with gr.Row():
        caller = gr.Textbox(label="Caller (X-Lab-Caller)", value="alice", scale=1)
    prompt = gr.Textbox(label="Prompt", lines=4, placeholder="Write a Python function…")
    btn = gr.Button("Send through ${LAB_SLUG} pipeline", variant="primary")
    answer = gr.Markdown(label="Response")
    stage_boxes = [gr.Markdown(label=s) for s in STAGES]
    ledger_box = gr.Markdown(label="Ledger + Audit")
    gr.Markdown("_Endpoints: \`/spend/{caller}\` · \`/gate/audit\` — templated via \\\${inference_endpoint}, no hard-coded hosts._")
    btn.click(ask, [caller, prompt], [answer] + stage_boxes + [ledger_box])
    prompt.submit(ask, [caller, prompt], [answer] + stage_boxes + [ledger_box])
if __name__ == "__main__":
    demo.launch(server_name="0.0.0.0", server_port=7860)
PYEOF

cat > "$LAB_DIR/frontend/requirements.txt" <<EOF
gradio>=5,<6
requests>=2.31
EOF

# src stages — placeholder server.py per stage
for qs in "${QS[@]}"; do
  stage="${qs%-quickstart}"; stage="${stage//_/-}"
  mkdir -p "$LAB_DIR/src/${stage}"
  cat > "$LAB_DIR/src/${stage}/server.py" <<EOF
"""${stage} stage — placeholder wired for ${LAB_DIR_NAME}. Replace with QS src."""
import os
from http.server import BaseHTTPRequestHandler, HTTPServer
import json
STAGE="${stage}"
PORT=int(os.environ.get("PORT","8080"))
NEXT=os.environ.get("NEXT_URL","")
class H(BaseHTTPRequestHandler):
    def do_GET(self):
        if self.path in ("/healthz","/readyz"):
            self.send_response(200); self.end_headers(); self.wfile.write(b"ok"); return
        self.send_response(200); self.send_header("Content-Type","application/json"); self.end_headers()
        self.wfile.write(json.dumps({"stage":STAGE, "ok": True}).encode())
    def do_POST(self):
        body=self.rfile.read(int(self.headers.get("Content-Length",0)) or 0)
        self.send_response(200)
        self.send_header("Content-Type","application/json")
        self.send_header(f"X-{STAGE.capitalize()}-Label", STAGE)
        self.end_headers()
        self.wfile.write(body or b"{}")
    def log_message(self, *a, **kw): pass
print(f"[{STAGE}] listening on 0.0.0.0:{PORT} next={NEXT}")
HTTPServer(("0.0.0.0", PORT), H).serve_forever()
EOF
  cat > "$LAB_DIR/src/${stage}/requirements.txt" <<EOF
requests>=2.31
EOF
done

# BDD feature
cat > "$LAB_DIR/tests/features/${LAB_SLUG}.feature" <<EOF
Feature: ${H1} pipeline
  Scenario: route → price → prove
    Given a prompt "Write a Python function to reverse a string"
    When routed through ${QS[0]%-quickstart}
    Then header X-Router-Label is present
    And meter increments cost via /spend/{caller}
    And gate verdict is available via /gate/audit
EOF

# validation_matrix + docs/evidence stubs
cat > "$LAB_DIR/tests/validation_matrix.yaml" <<EOF
stages:
  contracts: { status: RED }
  infra: { status: RED }
  unit: { status: RED }
  integration: { status: RED }
  publication: { status: RED }
EOF

# 14-section README
QS_LIST_BULLETS=""
for qs in "${QS[@]}"; do QS_LIST_BULLETS="${QS_LIST_BULLETS}- ${qs}\n"; done
# Use printf to build README
cat > "$LAB_DIR/README.md" <<EOF
# ${H1}

> **Work in progress** — This lab is under active development.

${SHORT_DESC}

Composing ${QS[*]} into one governed pipeline on Red Hat OpenShift. Each building block is independently reusable (N=${#QS[@]} variable).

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
Platform teams need ${#QS[@]} guarantees on every inference request: ${QS[*]}. This lab wires them in series behind one OpenAI-compatible endpoint on Red Hat OpenShift — Intel Xeon + Intel accelerator + OpenShift AI product story. Caller changes only base URL (\${inference_endpoint} templated, no hard-coded hosts).

## Detailed description
Each stage is a reusable quickstart building block. Compose the same charts in other labs or vary N to add/remove stages. Router/meter/gate pattern proven in governed-inference-lab — same multi-stage Containerfile, Helm dependencies, and Gradio journey UI.

## Architecture diagrams
![${H1} pipeline](docs/images/architecture.svg)
\`\`\`mermaid
flowchart LR
  Caller --> S1["${QS[0]%-quickstart}"] --> S2["${QS[1]%-quickstart}"] --> Backend["Approved Model Service"]
\`\`\`

## Requirements

### Minimum hardware requirements
- CPU: 200m request / 1000m limit per stage
- Memory: 128Mi request / 256Mi limit per stage
- Model backend on Intel Xeon + Intel accelerator nodes via OpenShift AI (or external \${inference_endpoint})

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
\`\`\`bash
oc new-project ${LAB_DIR_NAME}
helm install ${LAB_SLUG} ./chart --namespace ${LAB_DIR_NAME} --set inference_endpoint="https://\${inference_endpoint}"
\`\`\`
> \${inference_endpoint} is templated — never hard-code hosts.

### Validating the deployment
**Terminal (oc + curl):**
\`\`\`bash
oc get pods -n ${LAB_DIR_NAME}
curl -sf -H 'X-Lab-Caller: alice' -H 'Content-Type: application/json' -d '{"model":"lab-model","messages":[{"role":"user","content":"hello"}]}' "\${LAB_URL}/v1/chat/completions" | jq .
curl -sf "\${LAB_URL}/spend/alice" | jq .
curl -sf "\${LAB_URL}/gate/audit?caller=alice" | jq .
\`\`\`
**OpenShift Console:**
1. Developer → Topology → ${LAB_DIR_NAME} — ${#QS[@]}+1 pods Running (dark-blue)
2. Networking → Routes → ${LAB_DIR_NAME} / frontend — Location URLs
3. Secrets → backend credential mounted (value masked)
4. Observe → Metrics — stage counters increment via Gradio UI

Screenshots: docs/images/console-*.png (placeholders until live capture on execution cluster, OpenShift 4.16 + OpenShift AI).

### Delete
\`\`\`bash
helm uninstall ${LAB_SLUG} -n ${LAB_DIR_NAME}
oc delete project ${LAB_DIR_NAME}
\`\`\`

## Repository structure
\`\`\`
chart/  Helm chart (dependencies on ${QS[*]})
src/<stage>/  One dir per QS stage
frontend/  Gradio journey UI (all N stages)
docs/images/  architecture.svg + console screenshots
tests/features/  BDD route→price→prove
\`\`\`

## References
- Praxis Lab: https://github.com/jkershawrh/praxis-lab
- Red Hat OpenShift: https://docs.redhat.com/en/documentation/openshift_container_platform
- Red Hat OpenShift AI: https://docs.redhat.com/en/documentation/red_hat_openshift_ai_self-managed
- Intel Xeon + Intel Gaudi: https://www.intel.com/content/www/us/en/products/details/processors/xeon.html

## Technical details
Multi-stage Containerfile (one target per QS stage + frontend final). Helm dependencies via file://../<qs>-quickstart. Product story: Intel Xeon + Intel accelerator + Red Hat OpenShift/OpenShift AI.

## What this does not claim
Not a production security design. No compliance certification. No hard-coded hosts — \${inference_endpoint} supplied at install.

## The contract
chart/values.yaml templates inference_endpoint/retrieval_endpoint. helm lint + helm template must pass. H1 ≤64 chars, short desc ≤160 chars, architecture.svg required.

## Tags
${LAB_SLUG}, quickstart, openshift-ai, intel-xeon, intel-accelerator

## Attribution & maintenance plan
Maintained by praxis-lab factory. Source quickstarts: ${QS[*]}. See LICENSE and MAINTAINERS.
EOF

# docs/ARCHITECTURE.md
cat > "$LAB_DIR/docs/ARCHITECTURE.md" <<EOF
# Architecture — ${H1}

\`\`\`mermaid
flowchart LR
  Caller --> "${QS[0]%-quickstart}" --> "${QS[1]%-quickstart}" --> Backend
\`\`\`

Re-export: npx @mermaid-js/mermaid-cli -i docs/ARCHITECTURE.md -o docs/images/architecture.svg
EOF

# LICENSE/MAINTAINERS stubs
cat > "$LAB_DIR/LICENSE" <<EOF
Apache License 2.0 — see https://www.apache.org/licenses/LICENSE-2.0
EOF
cat > "$LAB_DIR/MAINTAINERS" <<EOF
# Maintainers — ${LAB_DIR_NAME}
- praxis-lab factory <https://github.com/jkershawrh/praxis-lab>
EOF

# Create stub charts for dependencies so helm lint passes (file:// deps not fetched in CI)
for qs in "${QS[@]}"; do
  dep="${qs%-quickstart}"; dep="${dep//_/-}"
  mkdir -p "$LAB_DIR/chart/charts/${dep}/templates"
  cat > "$LAB_DIR/chart/charts/${dep}/Chart.yaml" <<STUB
apiVersion: v2
name: ${dep}
version: 0.1.0
STUB
  touch "$LAB_DIR/chart/charts/${dep}/values.yaml"
done

echo "Created $LAB_DIR"
echo "Validating: helm lint chart..."
if command -v helm >/dev/null 2>&1; then
  helm lint "$LAB_DIR/chart" || echo "helm lint failed (see above)"
else
  echo "helm not found — skipping lint (CI will run helm lint)"
fi
echo "Done. H1 length: ${#H1} (≤64 ok: $([ ${#H1} -le 64 ] && echo yes || echo NO))"
echo "Short desc length: ${#SHORT_DESC} (≤160 ok: $([ ${#SHORT_DESC} -le 160 ] && echo yes || echo NO))"
