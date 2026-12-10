# Semantic routing spike: build, deploy, and prove on a live cluster.
#
#   make build            build both in-cluster images (slow: Praxis compiles)
#   make deploy           create configs from praxis/*.yaml and roll out
#   make verify           assert routing + client-header spoofing resistance
#   make verify-failopen  assert requests survive with the classifier down
#   make undeploy         remove everything this spike created
#   make validate         validate the policy stage on the STOCK image locally
#
# Namespace and backend names are variables so this can be re-pointed at
# another lab without editing the manifests.

NAMESPACE      ?= agma-spike
OC             ?= oc
PRAXIS_BUILD   ?= praxis-ai-http-callout
PRAXIS_TAG     ?= 0.14.0
SHIM_BUILD     ?= classify-shim
SHIM_TAG       ?= spike
STOCK_PRAXIS   ?= ghcr.io/praxis-proxy/ai:0.14.0

.PHONY: build build-praxis build-shim deploy verify verify-failopen undeploy validate test-shim

build: build-shim build-praxis

# Offline: no cluster, no classifier. Proves the shim's http_callout contract,
# including that every failure shape degrades to 200-with-no-header.
test-shim:
	python3 shim/test_shim.py

build-shim:
	$(OC) apply -f deploy/builds.yaml -n $(NAMESPACE)
	$(OC) start-build $(SHIM_BUILD) -n $(NAMESPACE) --from-dir=shim --follow

build-praxis:
	$(OC) apply -f deploy/builds.yaml -n $(NAMESPACE)
	@@echo "Compiling Praxis with the http-callout-filter feature; expect ~15 minutes."
	$(OC) start-build $(PRAXIS_BUILD) -n $(NAMESPACE) --follow

# ConfigMaps are generated from the files on disk, never hand-copied, so what
# is deployed cannot drift from what is reviewed in git.
deploy:
	$(OC) create configmap praxis-ingress-config -n $(NAMESPACE) \
		--from-file=ingress.yaml=praxis/ingress.yaml \
		--dry-run=client -o yaml | $(OC) apply -f - -n $(NAMESPACE)
	$(OC) create configmap praxis-policy-config -n $(NAMESPACE) \
		--from-file=policy.yaml=praxis/policy.yaml \
		--dry-run=client -o yaml | $(OC) apply -f - -n $(NAMESPACE)
	$(OC) apply -f deploy/spike.yaml -n $(NAMESPACE)
	# The classifier is network-isolated by its owning namespace (see
	# deploy/netpol.yaml); semantic routing needs that grant to work at all.
	$(OC) apply -f deploy/netpol.yaml
	# ConfigMaps are mounted, not templated into the pod spec, so a config-only
	# change does not change the Deployment. Restart explicitly or the old
	# config keeps serving.
	$(OC) rollout restart deploy/praxis deploy/praxis-policy -n $(NAMESPACE)
	$(OC) rollout status deploy/classify-shim -n $(NAMESPACE) --timeout=180s
	$(OC) rollout status deploy/praxis-policy -n $(NAMESPACE) --timeout=180s
	$(OC) rollout status deploy/praxis -n $(NAMESPACE) --timeout=180s

# Verification pods exit non-zero on failure. `oc wait --for=jsonpath` keeps
# waiting on a Failed pod until its own timeout, so poll the phase instead and
# inspect the exit code explicitly. A failed assertion fails the make target.
define run_verify
	$(OC) create configmap spike-verify -n $(NAMESPACE) \
		--from-file=verify.py=deploy/verify.py \
		--dry-run=client -o yaml | $(OC) apply -f - -n $(NAMESPACE)
	$(OC) delete pod spike-verify -n $(NAMESPACE) --ignore-not-found
	$(1) | $(OC) apply -f - -n $(NAMESPACE)
	@for i in $$(seq 1 180); do \
		phase=$$($(OC) get pod spike-verify -n $(NAMESPACE) -o jsonpath='{.status.phase}' 2>/dev/null); \
		case "$$phase" in Succeeded|Failed) break;; esac; \
		sleep 5; \
	done
	-$(OC) logs -n $(NAMESPACE) spike-verify
	@code=$$($(OC) get pod spike-verify -n $(NAMESPACE) -o jsonpath='{.status.containerStatuses[0].state.terminated.exitCode}'); \
	echo "verify exit code: $$code"; test "$$code" = "0"
	$(OC) delete pod spike-verify -n $(NAMESPACE) --ignore-not-found
endef

verify:
	$(call run_verify,cat deploy/verify-pod.yaml)

# With the classifier at zero replicas, the shim degrades to 200-with-no-header
# and the gateway keeps its default route. The pod manifest is the same file
# with the single --case argument swapped.
verify-failopen:
	$(OC) scale deploy/classify-shim -n $(NAMESPACE) --replicas=0
	$(OC) wait pod -n $(NAMESPACE) -l app=classify-shim --for=delete --timeout=120s || true
	$(call run_verify,sed 's/"all"/"failopen"/' deploy/verify-pod.yaml)
	$(OC) scale deploy/classify-shim -n $(NAMESPACE) --replicas=1
	$(OC) rollout status deploy/classify-shim -n $(NAMESPACE) --timeout=180s

undeploy:
	-$(OC) delete -f deploy/spike.yaml -n $(NAMESPACE) --ignore-not-found
	-$(OC) delete -f deploy/netpol.yaml --ignore-not-found
	-$(OC) delete configmap praxis-ingress-config praxis-policy-config spike-verify -n $(NAMESPACE) --ignore-not-found
	-$(OC) delete pod spike-verify -n $(NAMESPACE) --ignore-not-found
	-$(OC) delete -f deploy/builds.yaml -n $(NAMESPACE) --ignore-not-found

# The policy stage uses only stock filters, so it must validate on the
# published image. The ingress stage cannot: it needs http_callout, which no
# published image carries.
validate:
	podman run --rm -v "$(CURDIR)/praxis:/cfg:ro" --platform linux/amd64 \
		$(STOCK_PRAXIS) --validate --config /cfg/policy.yaml
