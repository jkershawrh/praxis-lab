#!/usr/bin/env python3
"""Model-quality suite for the rhgaudi3s2 AI gateway.

Asks each model to do the thing its name claims, and asserts the answer.
Read-only: it sends inference requests and nothing else. Safe to run against the
shared lab, though it does spend tokens and Gaudi cycles (a few minutes).

    ./quality-suite.sh                    # everything
    ./quality-suite.sh --only granite     # substring match on case name
    ./quality-suite.sh --list             # show cases, run nothing
    ./quality-suite.sh --save results/    # keep every raw response

Exit code 0 only if every case passes. A FAIL is a finding, not a flake: re-run
that one case with --only before you believe it, because the gateway can return a
bare 500 on a cold auth connection (the suite retries those internally).
"""

import argparse
import base64
import json
import os
import re
import ssl
import subprocess
import sys
import time
import urllib.error
import urllib.request

HOST = "maas-default-gateway-data-science-gateway-class.openshift-ingress.svc"
NAMESPACE = "openshift-ingress"
SVC = "maas-default-gateway-data-science-gateway-class"
SECRET_NS, SECRET, SECRET_KEY = "agma-spike", "maas-api-key", "MAAS_API_KEY"
PFX = "publishers/ai-models/models/"

# A 1x1 red PNG, for the multimodal path test only.
TINY_PNG = (
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg=="
)

# A short document with a planted fact, for the faithfulness case.
DOC = """\
The Halvorsen Array is a radio telescope in the Atacama desert. It has 41 dishes
and operates between 3 and 12 gigahertz. Its primary survey is called QUIET-7 and
was completed in 2019. The array is maintained by the Pell Institute, which
reports a yearly operating cost of 4.2 million dollars. The dishes are mounted on
railway tracks so they can be repositioned, and the smallest baseline is 38
metres. In 2022 the array was upgraded with a new correlator built by Ferrant
Systems.
"""


def long_doc(reps):
    """DOC repeated, with the question at the end.

    36 reps is about 6,000 prompt tokens: above granite-on-Gaudi's 4,096 limit
    and below granite-on-CPU's 8,192. That window is what makes the two context
    cases falsifiable — the same prompt must fail on one and pass on the other.
    """
    return (
        "Read the document and answer with the survey name only.\n\n"
        + DOC * reps
        + "\nQuestion: what is the name of the primary survey?"
    )

CASES = [
    # --- conformance: do they follow a tight instruction at all? ---
    dict(
        name="qwen25-3b.instruction",
        model="qwen25-3b-maas",
        prompt="Reply with exactly the word OK and nothing else.",
        max_tokens=8,
        check=("exact", "OK"),
        proves="a small CPU model can follow a strict output-format instruction",
    ),
    dict(
        name="granite-8b.instruction",
        model="granite-31-8b-maas",
        prompt="Reply with exactly the word OK and nothing else.",
        max_tokens=8,
        check=("exact", "OK"),
        proves="the default Gaudi model follows a strict output-format instruction",
    ),
    dict(
        name="granite-8b.json",
        model="granite-31-8b-maas",
        prompt=(
            "Return ONLY a JSON object, no prose, no code fence, with keys city and "
            "country for the capital of Portugal."
        ),
        max_tokens=64,
        check=("json", {"country": "Portugal"}),
        proves="structured output: usable for tool/function-calling pipelines",
    ),
    # --- competence: does the tier actually buy capability? ---
    dict(
        name="qwen3-14b.arithmetic",
        model="qwen3-14b-maas",
        prompt="What is 17 multiplied by 23? Answer with the number only.",
        max_tokens=16,
        check=("contains", "391"),
        proves="basic arithmetic correctness on the traffic tier",
    ),
    dict(
        name="qwen3-coder.code",
        model="qwen3-coder-30b-a3b-maas",
        prompt=(
            "Write a Python function total_column(path) that reads a CSV file and "
            "returns the sum of the column named 'amount'. Code only."
        ),
        max_tokens=320,
        check=("all", ["def ", "csv", "amount"]),
        proves="the coder model produces runnable-shaped code, not prose about code",
    ),
    dict(
        name="qwen3-thinking.reasoning",
        model="qwen3-30b-thinking-maas",
        prompt=(
            "Prove by induction that the sum of the integers from 1 to n equals "
            "n(n+1)/2."
        ),
        max_tokens=2048,
        timeout=300,
        check=("reasoning", ["n(n+1)", "induction"]),
        proves="the thinking model does multi-step work and exposes it in `reasoning`",
    ),
    # --- grounding: does it use what you gave it, over what it remembers? ---
    dict(
        name="qwen3-14b.faithfulness",
        model="qwen3-14b-maas",
        prompt=(
            "Using ONLY the text below, state how many dishes the Halvorsen Array "
            "has and who built its 2022 correlator. If the text does not say, say "
            "so.\n\n" + DOC
        ),
        max_tokens=200,
        check=("all", ["41", "Ferrant"]),
        proves="retrieval-grounded answering, not confabulation",
    ),
    dict(
        name="qwen3-14b.needle",
        model="qwen3-14b-maas",
        prompt=(
            "Read the document and answer with the survey name only.\n\n"
            + DOC * 18
            + "\nQuestion: what is the name of the primary survey?"
        ),
        max_tokens=32,
        check=("contains", "QUIET-7"),
        proves="the context window is usable past a few pages (~3k tokens)",
    ),
    # --- context limits: the numbers in the handoff, asserted ---
    dict(
        name="granite-gaudi.context.400",
        model="granite-31-8b-maas",
        prompt=long_doc(36),
        max_tokens=16,
        timeout=180,
        check=("code_with", (400, "context length")),
        proves=(
            "granite on Gaudi refuses ~6k tokens at 4,096 with a JSON body, not a "
            "hang or a truncated answer"
        ),
    ),
    dict(
        name="granite-cpu.context.8192",
        model="granite-31-8b-cpu-maas",
        prompt=long_doc(36),
        max_tokens=16,
        timeout=300,
        check=("contains", "QUIET-7"),
        proves=(
            "the CPU copy of the same weights accepts the prompt its Gaudi twin "
            "rejects — the §4.1 paradox, in one assertion"
        ),
    ),
    dict(
        name="qwen3-14b.nocontradict",
        model="qwen3-14b-maas",
        prompt=(
            "According to the document below, in what year did the Halvorsen Array "
            "complete its primary survey? Answer with the year only.\n\n" + DOC
        ),
        max_tokens=32,
        check=("contains", "2019"),
        proves="does not override the source with its own prior",
    ),
    # --- platform path tests, not quality tests ---
    dict(
        name="qwen3-vl.vision-path",
        model="qwen3-vl-8b-maas",
        prompt="Describe this image in one short sentence.",
        image=TINY_PNG,
        max_tokens=64,
        check=("nonempty", None),
        proves="the multimodal request path works end to end (NOT that vision is accurate "
        "— a 1x1 pixel cannot test that; use a real image for accuracy)",
    ),
    dict(
        name="platform.no-key.401",
        model="granite-31-8b-maas",
        prompt="hi",
        max_tokens=4,
        no_auth=True,
        check=("code", 401),
        proves="auth is enforced, and reports 401 when the header is absent",
    ),
    dict(
        name="platform.bad-key.403",
        model="granite-31-8b-maas",
        prompt="hi",
        max_tokens=4,
        bad_key=True,
        check=("code", 403),
        proves="a rejected key is distinguishable from a missing one",
    ),
    dict(
        name="platform.short-id.404",
        model="qwen25-3b-maas",
        prompt="hi",
        max_tokens=4,
        short_id=True,
        check=("code", 404),
        proves="the fully-qualified-id rule still holds (a change here breaks clients)",
    ),
    dict(
        name="platform.no-embeddings.404",
        model="qwen25-3b-maas",
        prompt="hello world",
        embeddings=True,
        path="/v1/embeddings",
        max_tokens=4,
        check=("code_with", (404, "Not Found")),
        proves=(
            "the gateway still exposes no embedding route — if this ever returns "
            "200, someone added the path and RAG through the gateway became possible"
        ),
    ),
]


# ---------------------------------------------------------------- plumbing


def oc(*args, **kw):
    return subprocess.run(
        ["oc", *args], capture_output=True, text=True, check=False, **kw
    )


def load_key():
    key = os.environ.get("MAAS_API_KEY", "").strip()
    if key:
        return key, "environment"
    r = oc(
        "-n", SECRET_NS, "get", "secret", SECRET,
        "-o", jsonpath := f"jsonpath={{.data.{SECRET_KEY}}}",
    )
    if r.returncode != 0 or not r.stdout.strip():
        sys.exit(
            f"could not read {SECRET_NS}/{SECRET} key {SECRET_KEY}:\n"
            f"{r.stderr.strip()}\n"
            "Set MAAS_API_KEY instead if you already have a key."
        )
    return base64.b64decode(r.stdout.strip()).decode(), f"{SECRET_NS}/{SECRET}"


def start_forward(port):
    p = subprocess.Popen(
        ["oc", "-n", NAMESPACE, "port-forward", f"svc/{SVC}", f"{port}:443"],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.PIPE,
        text=True,
    )
    deadline = time.time() + 20
    while time.time() < deadline:
        if p.poll() is not None:
            sys.exit(f"port-forward died:\n{p.stderr.read()}")
        # The forward is up once the socket accepts; probe cheaply with a TCP connect.
        import socket

        try:
            with socket.create_connection(("127.0.0.1", port), timeout=1):
                return p
        except OSError:
            time.sleep(0.4)
    p.terminate()
    sys.exit("port-forward did not come up in 20s")


CTX = ssl.create_default_context()
CTX.check_hostname = False
CTX.verify_mode = ssl.CERT_NONE


def post(port, path, body, headers, timeout):
    req = urllib.request.Request(
        f"https://127.0.0.1:{port}{path}",
        data=json.dumps(body).encode(),
        headers={"Content-Type": "application/json", **headers},
        method="POST",
    )
    t0 = time.time()
    try:
        with urllib.request.urlopen(req, timeout=timeout, context=CTX) as r:
            return r.status, r.read().decode(), time.time() - t0
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode(), time.time() - t0
    except Exception as e:  # timeouts, resets
        return 0, f"__EXC__{type(e).__name__}: {e}", time.time() - t0


def build_body(case):
    model = case["model"] if case.get("short_id") else PFX + case["model"]
    content = case["prompt"]
    if case.get("image"):
        content = [
            {"type": "text", "text": case["prompt"]},
            {
                "type": "image_url",
                "image_url": {"url": "data:image/png;base64," + case["image"]},
            },
        ]
    if case.get("embeddings"):
        return {"model": model, "input": "hello world"}
    return {
        "model": model,
        "messages": [{"role": "user", "content": content}],
        "max_tokens": case.get("max_tokens", 64),
        "temperature": 0,
    }


def parse(content):
    """Return (text, reasoning, usage) from a chat completion, tolerantly."""
    try:
        d = json.loads(content)
    except Exception:
        return None, None, {}
    ch = (d.get("choices") or [{}])[0]
    msg = ch.get("message") or {}
    return msg.get("content"), msg.get("reasoning"), d.get("usage") or {}


def evaluate(case, code, body):
    """Return (ok, detail)."""
    kind = case["check"][0]
    want = case["check"][1]

    if kind == "code":
        return code == want, f"HTTP {code}"

    if kind == "code_with":
        # A 400 for the wrong reason is a false pass: require the body to say why.
        status, needle = want
        return (
            code == status and needle.lower() in body.lower(),
            f"HTTP {code}: {body[:70]!r}",
        )

    if code != 200:
        return False, f"HTTP {code}: {body[:70]!r}"

    text, reasoning, usage = parse(body)
    if text is None and reasoning is None:
        return False, f"unparseable body: {body[:70]!r}"

    if kind == "nonempty":
        blob = (text or "") + (reasoning or "")
        return bool(blob.strip()), f"{len(blob.split())} words"

    if kind == "exact":
        return (text or "").strip().strip("`.\"'") == want, f"got {(text or '')[:40]!r}"

    if kind == "contains":
        return want.lower() in (text or "").lower(), f"got {(text or '')[:60]!r}"

    if kind == "all":
        blob = ((text or "") + " " + (reasoning or "")).lower()
        missing = [w for w in want if w.lower() not in blob]
        return not missing, "missing " + repr(missing) if missing else "all present"

    if kind == "json":
        raw = (text or "").strip()
        raw = re.sub(r"^```(?:json)?|```$", "", raw, flags=re.M).strip()
        try:
            got = json.loads(raw)
        except Exception:
            return False, f"not JSON: {raw[:60]!r}"
        for k, v in want.items():
            if str(got.get(k, "")).strip().lower() != v.lower():
                return False, f"{k}={got.get(k)!r} want {v!r}"
        return True, "valid JSON with expected fields"

    if kind == "reasoning":
        blob = ((text or "") + " " + (reasoning or "")).lower()
        # Some builds put the work in content and leave reasoning empty, or the
        # reverse. Accept either as long as the substance is there.
        missing = [w for w in want if w.lower() not in blob]
        noted = "reasoning" if (reasoning or "").strip() else "content"
        return not missing, (
            f"{noted} field carried it" if not missing else f"missing {missing!r}"
        )

    return False, f"unknown check {kind}"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=18443)
    ap.add_argument("--only", default=None)
    ap.add_argument("--list", action="store_true")
    ap.add_argument("--save", default=None)
    args = ap.parse_args()

    cases = CASES
    if args.only:
        cases = [c for c in cases if args.only.lower() in c["name"].lower()]
        if not cases:
            sys.exit(f"no case matches {args.only!r}")

    if args.list:
        for c in cases:
            print(f"{c['name']:<34} {c['model']:<30} {c['proves']}")
        return 0

    if args.save:
        os.makedirs(args.save, exist_ok=True)

    key, key_src = load_key()
    print(f"key:    {key_src} ({len(key)} chars)  — value never printed")
    pf = start_forward(args.port)
    print(f"tunnel: 127.0.0.1:{args.port} -> {SVC}:443\n")

    rows, failed = [], 0
    try:
        for c in cases:
            headers = {"Authorization": f"Bearer {key}"}
            if c.get("no_auth"):
                headers = {}
            elif c.get("bad_key"):
                headers = {"Authorization": "Bearer sk-oai-invalid-on-purpose"}

            # One internal retry: the gateway can 500 on a cold auth connection.
            code, body, dt = post(
                args.port, c.get("path", "/v1/chat/completions"),
                build_body(c), headers, c.get("timeout", 120),
            )
            if code == 500:
                time.sleep(0.5)
                code, body, dt = post(
                    args.port, c.get("path", "/v1/chat/completions"),
                    build_body(c), headers, c.get("timeout", 120),
                )

            ok, detail = evaluate(c, code, body)
            failed += not ok
            _, _, usage = parse(body)
            rows.append((c["name"], ok, code, dt, usage.get("completion_tokens"), detail))

            if args.save:
                safe = c["name"].replace(".", "-")
                with open(os.path.join(args.save, f"{safe}.json"), "w") as f:
                    f.write(json.dumps(
                        {"case": c["name"], "model": c["model"], "http": code,
                         "seconds": round(dt, 2), "proves": c["proves"],
                         "raw": body}, indent=2)[:200000])

            print(f"{'PASS' if ok else 'FAIL'}  {c['name']:<34} "
                  f"HTTP {code:<3} {dt:6.2f}s  {detail}")
    finally:
        pf.terminate()
        try:
            pf.wait(timeout=5)
        except Exception:
            pf.kill()

    print("\n" + "=" * 78)
    print(f"{len(rows) - failed}/{len(rows)} passed")
    if failed:
        print("\nfailed:")
        for name, ok, code, dt, ctok, detail in rows:
            if not ok:
                print(f"  {name}  (HTTP {code}, {dt:.2f}s)  {detail}")
        print("\nRe-run one with --only <name>. A bare 500 is the known idle fault; "
              "anything else is a real finding.")
    return 0 if not failed else 1


if __name__ == "__main__":
    sys.exit(main())
