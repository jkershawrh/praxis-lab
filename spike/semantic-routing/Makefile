# Semantic routing spike: build, deploy, and prove on a live cluster.
#
#   make build            build both in-cluster images (slow: Praxis compiles)
#   make deploy           create configs from praxis/*.yaml and roll out
#   make verify           assert routing + client-header spoofing resistance
#   make verify-failopen  assert requests survive with the classifier down
#   make undeploy         remove everything this spike created
#   make validate         validate the policy stage on the STOCK image locally
#
# Single-hop experiment (upstream main + a SemanticModelSelector):
#   make build-semantic   patch upstream main, build it in-cluster
#   make deploy-single    roll out the one-stage gateway
#   make verify-single    same prompts, one hop
#   make verify-single-degraded  same, with the classifier down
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
# Upstream `model_selection` is on main and in no tag yet, so the single-hop
# experiment builds a patched checkout instead of a release. The ref is pinned
# to a commit SHA: `main` moves, and an unpinned build makes the recorded
# results irreproducible.
PRAXIS_UPSTREAM ?= https://github.com/praxis-proxy/ai.git
PRAXIS_REF      ?= 9c9ffd6d3bcec95599d89df8f847a7bb7c2cf2eb
SEMANTIC_SRC    ?= .work/praxis
SEMANTIC_TAG    ?= main
# Same base image as the upstream Containerfile's builder stage.
RUST_TEST_IMAGE ?= docker.io/library/rust:1.100-alpine3.24

.PHONY: build build-praxis build-shim build-semantic deploy deploy-single \
        verify verify-failopen verify-single verify-single-degraded \
        undeploy validate test-shim test-selector patch-praxis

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

# --- single-hop experiment -------------------------------------------------

# Upstream, plus the selector seam in patch/. A fresh checkout each time keeps
# the patch honest: if it stops applying, this target fails loudly. The ref is a
# commit SHA, which `git clone --branch` rejects, so fetch that one commit.
patch-praxis:
	rm -rf $(SEMANTIC_SRC)
	git init --quiet $(SEMANTIC_SRC)
	git -C $(SEMANTIC_SRC) remote add origin $(PRAXIS_UPSTREAM)
	git -C $(SEMANTIC_SRC) fetch --quiet --depth 1 origin $(PRAXIS_REF)
	git -C $(SEMANTIC_SRC) checkout --quiet FETCH_HEAD
	git -C $(SEMANTIC_SRC) apply $(CURDIR)/patch/semantic-http-selector.patch

build-semantic: patch-praxis
	$(OC) apply -f deploy/builds.yaml -n $(NAMESPACE)
	@echo "Compiling upstream $(PRAXIS_REF) with semantic-http-selector; expect ~15-25 minutes."
	$(OC) start-build praxis-ai-semantic -n $(NAMESPACE) --from-dir=$(SEMANTIC_SRC) --follow

deploy-single:
	$(OC) create configmap praxis-single-config -n $(NAMESPACE) \
		--from-file=single.yaml=praxis/single.yaml \
		--dry-run=client -o yaml | $(OC) apply -f - -n $(NAMESPACE)
	$(OC) apply -f deploy/single.yaml -n $(NAMESPACE)
	$(OC) apply -f deploy/netpol.yaml
	# Same reason as the two-stage rollout: ConfigMaps are mounted, so the pod
	# spec does not change when the config does.
	$(OC) rollout restart deploy/praxis-single -n $(NAMESPACE)
	$(OC) rollout status deploy/classify-shim -n $(NAMESPACE) --timeout=180s
	$(OC) rollout status deploy/praxis-single -n $(NAMESPACE) --timeout=180s

verify-single:
	$(call run_verify,sed -e 's#"all"#"single"#' -e 's#http://praxis:8080#http://praxis-single:8080#' deploy/verify-pod.yaml)

verify-single-degraded:
	$(OC) scale deploy/classify-shim -n $(NAMESPACE) --replicas=0
	$(OC) wait pod -n $(NAMESPACE) -l app=classify-shim --for=delete --timeout=120s || true
	$(call run_verify,sed -e 's#"all"#"single-degraded"#' -e 's#http://praxis:8080#http://praxis-single:8080#' deploy/verify-pod.yaml)
	$(OC) scale deploy/classify-shim -n $(NAMESPACE) --replicas=1
	$(OC) rollout status deploy/classify-shim -n $(NAMESPACE) --timeout=180s

# Offline: the selector's pure rules (mapping, timeout, address policy, and the
# result of every label outcome). No cluster, no classifier. Runs in the same
# Alpine base as the Containerfile because a macOS cargo cannot link OpenSSL;
# RUSTFLAGS mirrors the image build, which links OpenSSL dynamically on musl.
test-selector: patch-praxis
	podman run --rm -v "$(CURDIR)/$(SEMANTIC_SRC):/src:z" -w /src \
		-e RUSTFLAGS="-C target-feature=-crt-static" \
		$(RUST_TEST_IMAGE) sh -c \
		'apk add --no-cache musl-dev openssl-dev pkgconf cmake make g++ >/dev/null && cargo test -p praxis-ai-filters --features semantic-http-selector --lib -- semantic_http_selector'

undeploy:
	-$(OC) delete -f deploy/spike.yaml -n $(NAMESPACE) --ignore-not-found
	-$(OC) delete -f deploy/single.yaml -n $(NAMESPACE) --ignore-not-found
	-$(OC) delete -f deploy/netpol.yaml --ignore-not-found
	-$(OC) delete configmap praxis-ingress-config praxis-policy-config praxis-single-config spike-verify -n $(NAMESPACE) --ignore-not-found
	-$(OC) delete pod spike-verify -n $(NAMESPACE) --ignore-not-found
	-$(OC) delete -f deploy/builds.yaml -n $(NAMESPACE) --ignore-not-found

# The policy stage uses only stock filters, so it must validate on the
# published image. The ingress stage cannot: it needs http_callout, which no
# published image carries.
validate:
	podman run --rm -v "$(CURDIR)/praxis:/cfg:ro" --platform linux/amd64 \
		$(STOCK_PRAXIS) --validate --config /cfg/policy.yaml
