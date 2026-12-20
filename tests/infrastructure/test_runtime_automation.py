import importlib.util
import io
import json
import subprocess
import sys
from contextlib import redirect_stdout
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]


def load_module(path: Path, name: str):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_track1_solve_script_applies_the_base_kustomization():
    # Intentionally a presence-check on a shell script: solve.sh's behavior
    # requires a live OpenShift cluster, so we verify the deploy command is
    # present rather than executing it.
    solver = (ROOT / "runtime-automation/track1/solve.sh").read_text()

    assert "oc apply -k deploy/kustomize/base" in solver, (
        "solve.sh must apply the base kustomization (presence-check on shell script)"
    )


def test_track1_validator_reports_green_and_exits_zero_when_all_checks_pass(monkeypatch):
    validator_path = ROOT / "runtime-automation/track1/validate.py"

    def fake_run(command, **kwargs):
        return subprocess.CompletedProcess(command, 0, stdout="found", stderr="")

    monkeypatch.setattr(subprocess, "run", fake_run)
    stdout = io.StringIO()
    try:
        with redirect_stdout(stdout):
            load_module(validator_path, "track1_validate_green")
    except SystemExit as exit_code:
        assert exit_code.code == 0
    else:
        raise AssertionError("validate.py must exit with a status code")

    report = json.loads(stdout.getvalue())
    assert report["track"] == 1
    assert report["state"] == "green"
    assert len(report["checks"]) == 8
    assert all(check["passed"] for check in report["checks"])
    # the secret-key check must never carry the value as evidence
    key_check = next(c for c in report["checks"] if "api-key key" in c["name"])
    assert key_check["evidence"] == "value omitted by design"


def test_track1_validator_reports_red_and_exits_nonzero_when_a_check_fails(monkeypatch):
    validator_path = ROOT / "runtime-automation/track1/validate.py"

    def fake_run(command, **kwargs):
        returncode = 1 if "rollout" in command else 0
        stdout = "found" if returncode == 0 else ""
        stderr = "" if returncode == 0 else "not found"
        return subprocess.CompletedProcess(command, returncode, stdout=stdout, stderr=stderr)

    monkeypatch.setattr(subprocess, "run", fake_run)
    stdout = io.StringIO()
    try:
        with redirect_stdout(stdout):
            load_module(validator_path, "track1_validate_red")
    except SystemExit as exit_code:
        assert exit_code.code == 1
    else:
        raise AssertionError("validate.py must exit with a status code")

    report = json.loads(stdout.getvalue())
    assert report["state"] == "red"
    failed = [check for check in report["checks"] if not check["passed"]]
    assert failed, "the failing rollout check must be reported as failed"
    assert all("not found" in check["evidence"] for check in failed)


def test_amd64_e2e_proves_gateway_owned_credential_replacement():
    # Intentionally a presence-check on a shell script: amd64-e2e.sh drives a
    # live container runtime and cluster, so we verify the proof steps are
    # present rather than executing them.
    runtime_test = (ROOT / "tests/runtime/amd64-e2e.sh").read_text()

    assert "ghcr.io/praxis-proxy/ai@sha256:" in runtime_test, (
        "presence-check: amd64-e2e.sh must use the pinned image"
    )
    assert "caller-supplied-wrong-secret" in runtime_test, (
        "presence-check: amd64-e2e.sh must exercise the caller-supplied wrong secret"
    )
    assert "gateway-owned-validation-secret" in runtime_test, (
        "presence-check: amd64-e2e.sh must exercise the gateway-owned secret"
    )
    assert "Gateway logs exposed the upstream credential" in runtime_test, (
        "presence-check: amd64-e2e.sh must fail the run on credential leakage"
    )
    assert "Any HTTP response proves the listener is ready" in runtime_test, (
        "presence-check: amd64-e2e.sh must gate on listener readiness"
    )
    assert "docker inspect --format" in runtime_test, (
        "presence-check: amd64-e2e.sh must inspect the container"
    )


def test_learner_config_validator_runs_pinned_nonroot_ephemeral_pod(tmp_path, monkeypatch, capsys):
    module = load_module(
        ROOT / "tools/validate_config_on_openshift.py", "validate_config_on_openshift"
    )
    config = tmp_path / "praxis-ai.yaml"
    config.write_text("model:\n  base_url: http://backend.example\n  name: test-model\n")
    applied = []
    deleted = []

    def fake_oc(project, *args, stdin=None):
        command = ["oc", "-n", project, *args]
        if args[0] == "apply":
            applied.append(stdin)
            return subprocess.CompletedProcess(command, 0, stdout="applied", stderr="")
        if args[0] == "delete":
            deleted.append(args)
            return subprocess.CompletedProcess(command, 0, stdout="deleted", stderr="")
        if args[0] == "get":
            return subprocess.CompletedProcess(command, 0, stdout="Succeeded", stderr="")
        # create configmap --dry-run=client -o json
        return subprocess.CompletedProcess(command, 0, stdout="{}", stderr="")

    monkeypatch.setattr(module, "oc", fake_oc)
    monkeypatch.setattr(module.time, "sleep", lambda *_: None)
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "validate_config_on_openshift.py",
            "--project",
            "praxis-ai-gateway",
            "--config",
            str(config),
        ],
    )

    exit_code = module.main()

    assert exit_code == 0
    pods = [json.loads(doc) for doc in applied if json.loads(doc).get("kind") == "Pod"]
    assert len(pods) == 1, "exactly one validator pod must be applied"
    pod = pods[0]
    container = pod["spec"]["containers"][0]
    assert container["image"] == module.PRAXIS_IMAGE
    assert "@sha256:" in container["image"], "the validator image must be digest-pinned"
    assert container["args"] == ["--validate", "--config", "/config/praxis-ai.yaml"]
    assert pod["spec"]["restartPolicy"] == "Never"
    assert pod["spec"]["securityContext"]["runAsNonRoot"] is True
    assert container["securityContext"]["allowPrivilegeEscalation"] is False
    assert container["volumeMounts"][0]["readOnly"] is True
    assert deleted, "the ephemeral pod and configmap must be cleaned up"
    assert "Succeeded" in capsys.readouterr().out
