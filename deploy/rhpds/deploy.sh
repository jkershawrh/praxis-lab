#!/usr/bin/env bash
set -euo pipefail

: "${MODEL_BASE_URL:?MODEL_BASE_URL is required}"
: "${MODEL_API_KEY:?MODEL_API_KEY is required}"
: "${PRAXIS_MODEL:?PRAXIS_MODEL is required}"

project_name="${PROJECT_NAME:-praxis-ai-gateway}"
rendered_config="$(mktemp /tmp/praxis-ai-config.XXXXXX.yaml)"
overlay_dir="$(mktemp -d /tmp/praxis-overlay.XXXXXX)"
trap 'rm -f "$rendered_config"; rm -rf "$overlay_dir"' EXIT

python3 deploy/rhpds/render_config.py \
  --model-base-url "$MODEL_BASE_URL" \
  --output "$rendered_config"

oc new-project "$project_name" 2>/dev/null || oc project "$project_name"
oc create secret generic model-backend-credentials \
  --from-literal=api-key="$MODEL_API_KEY" \
  --dry-run=client -o yaml | oc apply -f -
oc create secret generic praxis-ui-proxy-cookie \
  --from-literal=session_secret="$(openssl rand -base64 32)" \
  --dry-run=client -o yaml | oc apply -f -
oc create configmap praxis-ai-config \
  --from-file=praxis-ai.yaml="$rendered_config" \
  --dry-run=client -o yaml | oc apply -f -

# Apply through a generated overlay instead of post-apply mutation:
#  1. the namespace is pinned (never "whatever project is selected"),
#  2. PRAXIS_MODEL arrives as a rendered patch, so `oc apply -k` and
#     `oc diff -k` stay reproducible and drift-free — `oc set env` after
#     apply used to make live state permanently disagree with git.
repo_root="$(cd "$(dirname "$0")/../.." && pwd)"
cat > "$overlay_dir/praxis-model-patch.yaml" <<PATCH
apiVersion: apps/v1
kind: Deployment
metadata:
  name: praxis-ui
spec:
  template:
    spec:
      containers:
        - name: praxis-ui
          env:
            - name: PRAXIS_MODEL
              value: "${PRAXIS_MODEL}"
PATCH
cat > "$overlay_dir/kustomization.yaml" <<KUSTOMIZATION
apiVersion: kustomize.config.k8s.io/v1beta1
kind: Kustomization
namespace: ${project_name}
resources:
  - ${repo_root}/deploy/kustomize/overlays/rhpds
patches:
  - path: praxis-model-patch.yaml
KUSTOMIZATION
oc apply -k "$overlay_dir"
oc rollout status deployment/praxis-ai --timeout=180s
oc rollout status deployment/praxis-ui --timeout=180s

printf '%s\n' "Authenticated learner UI: https://$(oc get route praxis-ui -o jsonpath='{.spec.host}')"
printf '%s\n' "Direct Praxis access remains limited to authorized namespace port-forward users."
