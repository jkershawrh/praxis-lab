# NetworkPolicy hardening for both tenants, 2026-12-20

The full review's M1 finding — "every pod here can reach every pod anywhere;
this namespace is not a security boundary" (STAGING's own words) — is closed
for both tenants. Default-deny plus an explicit allow matrix is live in
`agma-spike` and `qs-factory`, committed to both overlays, and `oc diff -k`
is empty for each.

## The allow matrix (measured talk paths, not guesses)

| Direction | Allowed |
|---|---|
| ingress | same namespace; openshift-ingress (Routes incl. the cross-lab endpoints); openshift-user-workload-monitoring (PodMonitor scrape + Alertmanager webhook); redhat-ai-gateway-infra (the maas-api evidence probes) |
| egress | same namespace; openshift-ingress:443 (MaaS gateway); ai-models:50051 (shim → llm-d-sc); openshift-image-registry:443; openshift-dns:53+5353; the Kubernetes API service IP |
| excluded from deny | build and deployer pods (external base-image pulls, internal registry push) |

## The gotcha that cost the first apply: DNS is 5353

The first apply broke the keepalive (`code=000 t=20s`) and the canary hung.
Root cause: the `dns-default` backend pods listen on **5353**, not 53 — the
ClusterIP service rewrites `:53 → :5353`, and OVN-K evaluates egress policy
**post-DNAT**, so a "port 53" allow rule never matches the real traffic.
The matrix now allows both ports. Diagnosis took one debug pod in the
policed namespace: DNS_FAIL with `nameserver 172.30.0.10` in resolv.conf
pointed straight at the rewrite.

## Verification, after the fix

| Check | Result |
|---|---|
| keepalive | first-attempt 200s, ~0.2 s (auth path warm) |
| agma-spike canary | **OK: 6 of 6 routed as configured** |
| Prometheus | `up` = 1 for praxis-single (agma-spike) and semantic-router (qs-factory) |
| cross-lab from a Flightpath pod | open route inference `200`; broker health `200` |

Rollback remains one delete per namespace.

## What this establishes

- The praxis metrics listener, alert-sink, and all six product endpoints are
  no longer reachable by arbitrary pods on the node — only by the namespaces
  that have a stated reason.
- Route-based access (UI, cross-lab endpoints) is unaffected: router pods
  in openshift-ingress are allowed ingress.
- The GitOps boundary holds: the policies are kustomize resources in both
  overlays and the rendered state matches live.

## What this does not establish

- Ingress from `redhat-ai-gateway-infra` is a documented lab convenience
  (evidence probes via maas-api). A production shape would run probes from
  a dedicated namespace or in-tenant.
- The matrix is namespace-scoped, not pod-pair-scoped; the fine-grained
  version (`deploy/kustomize/base/network-policy.yaml` style) is the next
  iteration if the tenant count grows.
