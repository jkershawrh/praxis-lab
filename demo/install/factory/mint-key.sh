#!/usr/bin/env bash
# Mint a MaaS API key for whoever is running this, from inside their own
# namespace.
#
#   read -rs T && printf '%s\n' "$T" | demo/install/factory/mint-key.sh
#
# The token arrives on stdin on purpose: it is not an argument, so it does not
# land in shell history, and it is not in the pod spec, so `oc get pod -o yaml`
# does not show it either. Use `oc whoami -t` to get one.
#
# Why a pod instead of a laptop: the MaaS gateway is only reachable inside the
# cluster, and its certificate is signed by the cluster's service CA, which a
# laptop does not trust. The pod mounts `openshift-service-ca.crt` (every
# namespace gets one) and calls the gateway on 443.
#
# Why the gateway and not `maas-api`: the minting endpoint needs the
# `X-MaaS-Username` header, and only Authorino adds it. Calling the Service
# directly returns 500 "Missing or empty username header".
set -euo pipefail

PROJECT_NAME="${PROJECT_NAME:-qs-factory}"
SUBSCRIPTION="${MAAS_SUBSCRIPTION:-maas-unlimited}"
KEY_NAME="${MAAS_KEY_NAME:-qs-factory-$(oc whoami 2>/dev/null || echo unknown)}"
GATEWAY="${MAAS_GATEWAY:-maas-default-gateway-data-science-gateway-class.openshift-ingress.svc}"
# Carries curl and runs as non-root; the same image the MaaS install uses.
IMAGE="${MAAS_MINT_IMAGE:-registry.redhat.io/rhoai/odh-maas-api-rhel9@sha256:3e8a33c4d4bf440241b6a217952a56fa27b09d903866b7250125eb338ff7bd35}"

TOKEN="$(cat)"
if [ -z "$TOKEN" ]; then
  echo "no token on stdin; try: read -rs T && printf '%s\n' \"\$T\" | $0" >&2
  exit 2
fi

cleanup() { oc -n "$PROJECT_NAME" delete pod maas-mint --ignore-not-found --wait=false >/dev/null 2>&1 || true; }
trap cleanup EXIT

cleanup
oc -n "$PROJECT_NAME" apply -f - >/dev/null <<YAML
apiVersion: v1
kind: Pod
metadata:
  name: maas-mint
  labels:
    app.kubernetes.io/part-of: praxis-quickstart-factory
spec:
  restartPolicy: Never
  securityContext:
    runAsNonRoot: true
    seccompProfile: {type: RuntimeDefault}
  containers:
    - name: mint
      image: $IMAGE
      command: ["/bin/sh", "-c", "sleep 300"]
      resources:
        requests: {cpu: 20m, memory: 32Mi}
        limits: {cpu: 100m, memory: 128Mi}
      securityContext:
        allowPrivilegeEscalation: false
        readOnlyRootFilesystem: true
        capabilities: {drop: ["ALL"]}
      volumeMounts:
        - {name: tmp, mountPath: /tmp}
        - {name: ca, mountPath: /etc/pki/svc-ca, readOnly: true}
  volumes:
    - name: tmp
      emptyDir: {}
    - name: ca
      configMap: {name: openshift-service-ca.crt}
YAML

oc -n "$PROJECT_NAME" wait --for=condition=Ready pod/maas-mint --timeout=120s >/dev/null

# `name` is required by the API. 201 means the body holds the key, once.
printf '%s\n' "$TOKEN" | oc -n "$PROJECT_NAME" exec -i pod/maas-mint -- /bin/sh -c "
read -r T
curl -sS -w '\nHTTP %{http_code}\n' --max-time 20 --cacert /etc/pki/svc-ca/service-ca.crt \
  -X POST https://$GATEWAY/maas-api/v1/api-keys \
  -H \"Authorization: Bearer \$T\" -H 'Content-Type: application/json' \
  -d '{\"name\":\"$KEY_NAME\",\"subscription\":\"$SUBSCRIPTION\"}'
"
