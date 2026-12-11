# `demo/install`: the demo as something you can rebuild

Before this directory existed, the demo was a set of imperative commands run
against one cluster. The most important configuration in it — the tuned OpenMP
binding and the raised CPU limit — lived **only** in cluster state, while the
only committed model manifests described the *untuned* config. Anyone rebuilding
from git would have silently lost the 2.4× CPU improvement.

`oc diff -k overlays/rhgaudi3s2` now returns empty against the live cluster.
That is the acceptance test: not "the files exist", but "git and the cluster
say the same thing".

## Layout and the rule

```
base/                     host-agnostic; identical on any cluster
  namespace.yaml            agma-spike (ai-models belongs to MaaS)
  llmisvc-qwen25-3b.yaml    SIMPLE branch, stock `auto` binding, limit 32
  llmisvc-granite-31-8b.yaml  `else` branch, Intel accelerator, modelcar
  praxis-single.yaml        gateway Deployment + Service
  classify-shim.yaml        classifier Deployment + Service
  config/single.yaml        the gateway config (mounted as single.yaml)
  kustomization.yaml        resources + ConfigMap generator

overlays/rhgaudi3s2/      facts about this machine, and nothing else
  qwen-bind.yaml            VLLM_CPU_OMP_THREADS_BIND=0-47
  qwen-limit.yaml           CPU limit 32 -> 48
  host-facts.md             NUMA map, accelerator cards, why 48
  kustomization.yaml        image digests + the two patches
```

Two rules, both enforced by review rather than tooling:

- **`base/` may not contain a node name, a core range, an accelerator count, a
  registry host, or a mutable tag.** Those are properties of a machine.
- **An overlay may not change an image digest or a model's arguments.** If a
  change needs to cross that line it is a design change, not an environment
  tweak.

A second environment (staging) is therefore a new `overlays/<name>/`, not a fork.

## Prerequisites (deliberately not in this bundle)

This bundle deploys the demo, not the model platform. It assumes:

| Dependency | Why it is not here |
|---|---|
| `ai-models` namespace | Created by the MaaS/KServe install. The `LLMInferenceService` objects are applied *into* it, so the platform has to exist first. |
| `maas-default-gateway` in `openshift-ingress` | Named by the `LLMIS` router refs; part of the MaaS install. |
| `MaaSModelRef` / subscription policy | `../maas-access.yaml` documents the policy side; the live objects came from the lab. A key must be bound to a subscription listing **both** models or routing works and admission 403s. |
| `bakeoff-llm-d-sc.ai-models.svc:50051` | The classifier the shim calls. Ships with the llm-d install. |
| `openshift-service-ca.crt` ConfigMap | Injected into every namespace by the service CA operator; mounted for the gateway TLS hop. |

## Apply

```sh
# 1. The key. Never in git, never in the UI. One per environment.
oc create secret generic maas-api-key -n agma-spike \
  --from-literal=MAAS_API_KEY="$KEY"

# 2. Everything else.
oc apply -k demo/install/overlays/rhgaudi3s2
```

The model pods take **2–5 minutes** to load, and a rollout **cannot surge** on
this node (each CPU replica requests 8 cores against ~1.85 available). The old
pod has to terminate before the new one schedules. `../load/cpu-tune.sh` encodes
that dance; a plain `apply` that changes the model template will sit `Pending`
until the old ReplicaSet drains. Plan a window, do not watch it.

## Verify

```sh
# Drift: empty output, exit 0.
oc diff -k demo/install/overlays/rhgaudi3s2

# Behaviour: five prompts, one per label, through Praxis.
oc exec -i -n redhat-ai-gateway-infra deploy/maas-api -- sh -s < demo/verify-e2e.sh
```

The second one is the one that matters after a rebuild: it reads the label from
the classifier and the model from the response, so a wrong selector map shows up
as a wrong model rather than a 200.

## Known gaps

These are why this is a staging starting point, not a finished install. The
maintained list, with status and the policies that go with it, is
**[STAGING.md](STAGING.md)**; this is the summary:

1. **The gateway's readiness probe is TCP-only.** A Praxis that is up with a
   broken selector map reports `Ready`. Its admin listener is configured as
   `127.0.0.1:9901`, which the kubelet cannot reach, so a probe cannot simply be
   pointed at it. The e2e script is the real check.
2. **One replica of everything, and no PDBs.** No HA; every model change is a
   short outage.
3. **Images come from the cluster's own registry.** `praxis-ai-semantic` and
   `classify-shim` are built in-cluster (no Dockerfile in this repo for the
   gateway), so the digest in the overlay is only resolvable on a cluster whose
   registry holds those builds. A staging cluster needs a build+push step, and
   the digests change.
4. **`--max-num-seqs=16` is untested.** It is the named next lever for
   accelerator throughput; changing it here would be a guess.
5. **The tuned overlay is opt-in.** `base/` alone runs the stock `auto` binding,
   which is what any other host should get until its own NUMA layout is checked.

## Finding that the config was in the wrong namespace

Worth recording, because it is the failure mode this directory exists to
prevent. The first render of this bundle had a `ConfigMap` with no namespace
(the generator was in `base/`, where nothing else carries one). `oc diff` then
resolved it against the *operator's current* namespace and reported a
difference in an unrelated namespace. Nothing was written — `diff` is read-only —
but `apply` would have put the gateway config in the wrong place and left the
mount empty. The generator now carries `namespace: agma-spike` explicitly.
