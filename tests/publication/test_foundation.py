import importlib.util
import json
import subprocess
import sys
import tarfile
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]


def load_collector():
    spec = importlib.util.spec_from_file_location(
        "collect_evidence", ROOT / "tools/collect_evidence.py"
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_required_foundation_artifacts_exist():
    required = [
        "DESIGN.md",
        "docs/capability-matrix.md",
        "docs/ui-observability.md",
        "docs/decisions/0005-publication-shape.md",
        "tests/validation_matrix.yaml",
        "tests/competency_rubric.yaml",
        "tests/claim_registry.yaml",
        "tests/benchmark_rubric.yaml",
    ]

    missing = [path for path in required if not (ROOT / path).is_file()]
    assert not missing, f"Missing foundation artifacts: {missing}"


def test_every_feature_has_a_scenario():
    features = sorted((ROOT / "features").glob("*.feature"))

    assert features
    for feature in features:
        content = feature.read_text()
        assert "Feature:" in content, feature
        assert "Scenario" in content, feature


def test_learner_evidence_bundle_is_sanitized_by_design(tmp_path, monkeypatch):
    module = load_collector()

    # The allowlist is the sanitization boundary: only known-safe resources
    # are ever collected, and no secret-type resource appears in it.
    assert module.SAFE_RESOURCES == (
        "deployment/praxis-ai",
        "service/praxis-ai",
        "configmap/praxis-ai-config",
        "networkpolicy",
    ), "SAFE_RESOURCES must remain a closed allowlist of non-secret resources"
    assert not any("secret" in resource for resource in module.SAFE_RESOURCES)

    def fake_run(*command):
        resource = command[command.index("get") + 1] if "get" in command else "whoami"
        return subprocess.CompletedProcess(command, 0, stdout=f"yaml-for-{resource}", stderr="")

    monkeypatch.setattr(module, "run", fake_run)
    monkeypatch.setattr(
        sys,
        "argv",
        ["collect_evidence.py", "--project", "praxis-ai-gateway", "--output", str(tmp_path)],
    )

    exit_code = module.main()

    assert exit_code == 0
    root = next(path for path in tmp_path.iterdir() if path.is_dir())
    summary = json.loads((root / "summary.json").read_text())
    assert summary["excluded"] == [
        "Secret values",
        "prompt content",
        "model responses",
        "access tokens",
    ]
    collected = {check["resource"] for check in summary["checks"]}
    assert collected == set(module.SAFE_RESOURCES)
    assert (root / "deployment-praxis-ai.yaml").read_text() == "yaml-for-deployment/praxis-ai"
    assessment = (root / "assessment.md").read_text()
    assert "Not demonstrated" in assessment, "assessment must state the limits of the evidence"
    archive = root.with_suffix(".tar.gz")
    assert archive.is_file() and tarfile.is_tarfile(archive)


def test_learner_toolchain_bootstrap_is_version_pinned():
    # Intentionally a presence-check on a shell script: bootstrap_learner.sh
    # installs toolchains into the learner's environment, so we verify the
    # pinned versions are present rather than executing it.
    bootstrap = (ROOT / "tools/bootstrap_learner.sh").read_text()

    assert "NODE_VERSION=" in bootstrap, "presence-check: Node version must be pinned"
    assert "RIPGREP_VERSION=" in bootstrap, "presence-check: ripgrep version must be pinned"
    assert "latest" not in bootstrap, "presence-check: no tool may float to 'latest'"
    assert "python3 -m pip install --user -e '.[dev]'" in bootstrap, (
        "presence-check: dev install command must be present"
    )
