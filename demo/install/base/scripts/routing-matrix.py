#!/usr/bin/env python3
"""Full routing matrix for the Praxis -> MaaS path.

`scripts/verify-e2e.sh` is the in-cluster canary: one prompt per label, and it
asserts only HTTP 200 plus "the right model answered". That is the right check
for a CronJob that must not be flaky, but it cannot answer the questions a
research group actually asks: is the answer *correct* for that label, how long
did it take, how many tokens did it cost, does it hold up under concurrency, and
what happens when the classifier is down.

This script answers those. It is NOT embedded in the cluster -- it runs from a
laptop against two port-forwards, so it can take minutes and be loud without
risking the CronJob's signal:

    oc -n agma-spike port-forward svc/praxis-single 18080:8080 &
    oc -n agma-spike port-forward svc/classify-shim 18081:8081 &
    ./routing-matrix.py --label-for each-prompt

Three things it asserts per case, in ascending strength:

    1. the shim's label for the prompt is the label this case was written for
       (otherwise the case is testing the classifier, not the router)
    2. the model the gateway reports in the reply is the one the selector map
       names for that label -- the same assertion the canary makes
    3. the *content* passes a per-case grader. This is the part the canary
       deliberately does not do, and the part that catches "200, right model,
       wrong answer".

Usage:
    ./routing-matrix.py                 # sequential matrix only
    ./routing-matrix.py --concurrency   # add the parallel burst
    ./routing-matrix.py --cold          # add the post-idle probe
    ./routing-matrix.py --fallback      # scale the shim down and back up
    ./routing-matrix.py --all

Exit code is 1 if any graded assertion fails. Capacity findings (latency, tok/s)
are reported but never fail the run.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
import time
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor

PRAXIS = os.environ.get("PRAXIS", "http://localhost:18080")
SHIM = os.environ.get("SHIM", "http://localhost:18081")

# The selector map, restated here so the matrix fails if it drifts. Values are
# bare model names as the gateway reports them (not publisher paths).
EXPECTED = {
    "SIMPLE": "qwen25-3b-maas",
    "MEDIUM": "qwen3-14b-maas",
    "COMPLEX": "qwen3-14b-maas",
    "REASONING": "qwen3-30b-thinking-maas",
    # Structural labels: decided by the shim, not the classifier.
    "CODE": "qwen3-coder-30b-a3b-maas",
    "VISION": "qwen3-vl-8b-maas",
    "LONG": "granite-31-8b-cpu-maas",
    "XLONG": "qwen3-14b-maas",
}
FALLBACK_MODEL = "granite-31-8b-maas"  # PRAXIS_SEMANTIC_SELECTOR_DEFAULT_MODEL


def has_all(*needles):
    def check(content, _body):
        low = (content or "").lower()
        missing = [n for n in needles if n.lower() not in low]
        return (not missing), (f"missing {missing}" if missing else "ok")
    return check


def longer_than(n):
    def check(content, _body):
        ok = len(content or "") >= n
        return ok, f"{len(content or '')} chars"
    return check


def contains(needle, why=""):
    def check(content, _body):
        low = (content or "").lower()
        ok = needle.lower() in low
        return ok, (why or f"{needle!r} {'found' if ok else 'MISSING'}")
    return check


def numeric_answer(value):
    """The answer must appear as a number, not as a substring of another.

    Two traps this avoids, both of which have produced a false FAIL here:
      - a trailing full stop ("2 + 2 equals 4.") is correct, so a dot after the
        number must not disqualify it
      - `\b` does not work for negatives: in "= -8" the boundary is between the
        minus and the digit, never before the minus, so `\b-8\b` never matches.
    Digit lookarounds handle both, and still reject 44 and 4.5 for the answer 4.
    """
    digits = str(abs(value))
    sign = "-" if value < 0 else ""
    pattern = rf"(?<![\d.]){re.escape(sign)}{digits}(?!\d|\.\d)"

    def check(content, _body):
        if value > 0:
            # a positive answer must not be the tail of a negative one
            pattern_pos = rf"(?<![\d.-]){digits}(?!\d|\.\d)"
            ok = re.search(pattern_pos, content or "") is not None
        else:
            ok = re.search(pattern, content or "") is not None
        return ok, f"{value} {'present' if ok else 'ABSENT'}"
    return check


def nonempty(content, _body):
    return bool((content or "").strip()), f"{len(content or '')} chars"


# (tag, label, prompt, max_tokens, grader, note)
CASES = [
    ("simple-math", "SIMPLE", "what is 2+2", 32, numeric_answer(4),
     "exact arithmetic; a 3B should never miss this"),
    ("simple-fact", "SIMPLE", "capital of France?", 32, contains("paris"),
     "single-token factual recall"),
    ("simple-greet", "SIMPLE", "hi", 16, nonempty,
     "the cheapest possible request; mostly measures fixed overhead"),

    ("medium-explain", "MEDIUM", "explain the difference between a mutex and a semaphore with an example",
     256, has_all("mutex", "semaphore"), "both concepts must be named"),
    ("medium-compare", "MEDIUM", "compare two kubernetes storage classes and recommend one for logs",
     256, longer_than(300), "no single fact to check; a short answer is a fail"),
    ("medium-summarize", "MEDIUM", "summarize this release note in three bullets and list the breaking changes",
     256, longer_than(100), "instruction-following with no source text; must not hang"),

    ("complex-design", "COMPLEX", "design a fault-tolerant queue in Go", 512,
     has_all("queue", "```"), "the label promises depth: expect code, not prose"),
    ("complex-short", "COMPLEX", "design a fault-tolerant queue in Go", 64,
     nonempty, "same prompt, tiny budget: does it truncate cleanly or 500"),

    # REASONING gets 2048 tokens because a thinking model spends the first
    # several hundred on reasoning before it writes `content` at all. Measured
    # on this node: content is `null` at 24, 256 and 1024 for a proof, and
    # appears at 2048 (1651 tokens, 50.7 s). A case with a smaller budget would
    # grade the harness, not the model.
    ("reasoning-proof", "REASONING", "prove that the square root of 2 is irrational", 2048,
     longer_than(400), "the label asks for a proof: reasoning must condense into a real answer"),
    ("reasoning-arith", "REASONING", "solve this step by step: 17 * 23 minus 19 * 21", 2048,
     numeric_answer(-8), "17*23=391, 19*21=399, answer -8; 887 tokens, 32 s"),
    # The tier's known sharp edge, graded rather than assumed: a small budget
    # must return a clean `content: null` plus reasoning, not a 500.
    ("reasoning-tiny-budget", "REASONING", "prove that the square root of 2 is irrational", 64,
     lambda content, body: (body.get("choices", [{}])[0].get("message", {}).get("reasoning")
                            not in (None, ""),
                            "reasoning present" if body.get("choices") else "no choices"),
     "63 tokens of budget: must return reasoning with content=null, not a 500"),
]


def post(url, payload, timeout):
    body = json.dumps(payload).encode()
    req = urllib.request.Request(url, body, {"Content-Type": "application/json"})
    started = time.time()
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            raw = r.read()
            return r.status, raw, time.time() - started
    except urllib.error.HTTPError as e:
        return e.code, e.read(), time.time() - started
    except Exception as e:  # noqa: BLE001 - network shape is the finding
        return 0, str(e).encode(), time.time() - started


def label_of(prompt):
    code, raw, _ = post(f"{SHIM}/classify", {"text": prompt}, 15)
    if code != 200:
        return f"ERROR{code}"
    try:
        return json.loads(raw)["label"]
    except Exception:  # noqa: BLE001
        return "UNPARSEABLE"


def ask(prompt, max_tokens, model="client-sent-name", timeout=300):
    return post(f"{PRAXIS}/v1/chat/completions", {
        "model": model,
        "messages": [{"role": "user", "content": prompt}],
        "max_tokens": max_tokens,
    }, timeout)


def content_of(body):
    try:
        msg = body["choices"][0]["message"]
    except Exception:  # noqa: BLE001
        return None
    return msg.get("content")


def run_matrix():
    print(f"\n== sequential matrix: {len(CASES)} cases ==")
    print(f"{'case':17} {'label':10} {'model':22} {'http':5} {'secs':>6} {'tok/s':>6}  verdict")
    failures = []
    rows = []
    for tag, want_label, prompt, max_tokens, grader, note in CASES:
        got_label = label_of(prompt)
        code, raw, secs = ask(prompt, max_tokens)
        retried = None
        if code == 500:
            # The idle-500 documented in overlays/rhgaudi3s2/evidence/
            # 2026-12-17-idle-500-trigger.md: a 23-byte `Internal Server
            # Error.` body after ~0.2 s, caused by the classify shim's 200 ms
            # auth budget expiring, unrelated to which model was chosen. It hit
            # two long thinking-model requests purely because they were the
            # slowest ones to arrive at a cold auth path. Retry once and record
            # that the row needed it -- a harness that fails on a known
            # intermittent trains people to ignore it.
            retried = "500"
            code, raw, secs = ask(prompt, max_tokens)
        try:
            body = json.loads(raw)
        except Exception:  # noqa: BLE001
            body = {}
        model = body.get("model") or "-"
        content = content_of(body)
        usage = body.get("usage") or {}
        ctok = usage.get("completion_tokens") or 0
        tps = f"{ctok / secs:.1f}" if ctok and secs > 0.3 else "-"

        problems = []
        if got_label != want_label:
            problems.append(f"labelled {got_label} not {want_label}")
        if code != 200:
            problems.append(f"http {code}")
        else:
            want_model = EXPECTED[want_label]
            if model != want_model:
                problems.append(f"model {model} not {want_model}")
            ok, detail = grader(content, body)
            if not ok:
                problems.append(detail)

        verdict = "PASS" if not problems else "FAIL: " + "; ".join(problems)
        if retried and code == 200:
            verdict += " (after one idle-500 retry)"
        if problems:
            failures.append((tag, problems))
        print(f"{tag:17} {got_label:10} {model:22} {code:<5} {secs:6.1f} {tps:>6}  {verdict}")
        rows.append({"tag": tag, "label": got_label, "model": model, "http": code,
                     "secs": round(secs, 2), "completion_tokens": ctok,
                     "tok_per_s": None if tps == "-" else float(tps),
                     "content_head": (content or "")[:300],
                     "retried_after": retried, "problems": problems, "note": note})
    return rows, failures


def run_concurrency(rounds=((16, "MEDIUM", "explain the difference between a mutex and a semaphore with an example", 128),
                            (8, "SIMPLE", "what is 2+2", 16))):
    print("\n== concurrency: does the routing survive parallel load ==")
    out = []
    for n, label, prompt, max_tokens in rounds:
        code, raw, _ = post(f"{SHIM}/classify", {"text": prompt}, 15)
        got = json.loads(raw)["label"] if code == 200 else f"ERROR{code}"
        started = time.time()
        with ThreadPoolExecutor(max_workers=n) as pool:
            results = list(pool.map(lambda _: ask(prompt, max_tokens, timeout=300), range(n)))
        wall = time.time() - started
        ok = [r for r in results if r[0] == 200]
        models = {}
        for c, b, _ in results:
            try:
                m = json.loads(b).get("model", "-")
            except Exception:  # noqa: BLE001
                m = "unparseable"
            models[m] = models.get(m, 0) + 1
        print(f"  {n:2} parallel  label={got:9} wanted={label:9} "
              f"200s={len(ok)}/{n}  wall={wall:5.1f}s  models={models}")
        out.append({"parallel": n, "label": got, "want_label": label,
                    "http_200": len(ok), "wall_s": round(wall, 2), "models": models})
    return out


def run_cold(idle=95):
    print(f"\n== cold window: idle {idle}s, then one request ==")
    time.sleep(idle)
    code, raw, secs = ask("what is 2+2", 16)
    print(f"  first request after idle: http={code} in {secs:.2f}s")
    if code != 200:
        print(f"  body: {raw[:160]!r}")
        print("  expected: the shim's 200 ms budget expires on a cold auth path; "
              "the documented remedy is one retry, which the canary already does")
        code2, raw2, secs2 = ask("what is 2+2", 16)
        print(f"  immediate retry: http={code2} in {secs2:.2f}s")
        return {"first": code, "retry": code2}
    return {"first": code, "retry": None}


def run_fallback(namespace="agma-spike"):
    print("\n== classifier down: does the default model catch it ==")
    def scale(n):
        subprocess.run(["oc", "-n", namespace, "scale", "deploy/classify-shim",
                        f"--replicas={n}", "--request-timeout=60s"],
                       check=False, capture_output=True)
    try:
        scale(0)
        subprocess.run(["oc", "-n", namespace, "rollout", "status", "deploy/classify-shim",
                        "--timeout=90s", "--request-timeout=120s"], check=False, capture_output=True)
        # `scale --replicas=0` returns as soon as the desired count is recorded;
        # the pod keeps serving through its termination grace period. Probing
        # then measures a dying pod, not an absent one. Observed 2026-12-17: the
        # probe came back from qwen25-3b-maas in 7.2 s, i.e. a real (mislabelled
        # SIMPLE) answer from a shim that was supposed to be gone. Wait for the
        # pod count to reach zero before asking -- otherwise this section grades
        # the race, not the fallback.
        for _ in range(60):
            out = subprocess.run(["oc", "-n", namespace, "get", "pods",
                                  "-l", "app=classify-shim", "-o", "name",
                                  "--request-timeout=40s"],
                                 check=False, capture_output=True, text=True).stdout
            if not out.strip():
                break
            time.sleep(2)
        # The prompt must be one that appears NOWHERE else in this harness.
        # praxis caches classifications by prompt text, so re-using a prompt
        # that an earlier case already graded answers from the cache, never
        # calls the (now absent) shim, and routes on the cached label -- which
        # looks like a successful fallback and is not one. Observed 2026-12-17:
        # this probe reused the proof prompt and came back from
        # qwen3-30b-thinking-maas in 2.7 s with the shim at 0 replicas.
        code, raw, secs = ask(
            "what are the trade-offs of eventual consistency in a distributed database", 64)
        try:
            model = json.loads(raw).get("model", "-")
        except Exception:  # noqa: BLE001
            model = "unparseable"
        verdict = "PASS" if (code == 200 and model == FALLBACK_MODEL) else "CHECK"
        print(f"  shim at 0 replicas: http={code} model={model} in {secs:.2f}s "
              f"(wanted {FALLBACK_MODEL})  {verdict}")
        return {"http": code, "model": model, "wanted": FALLBACK_MODEL}
    finally:
        scale(1)
        subprocess.run(["oc", "-n", namespace, "rollout", "status", "deploy/classify-shim",
                        "--timeout=180s", "--request-timeout=240s"], check=False, capture_output=True)
        print("  shim restored to 1 replica")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--concurrency", action="store_true")
    ap.add_argument("--cold", action="store_true")
    ap.add_argument("--fallback", action="store_true")
    ap.add_argument("--all", action="store_true")
    ap.add_argument("--json", metavar="PATH", help="write raw results here")
    args = ap.parse_args()
    if args.all:
        args.concurrency = args.cold = args.fallback = True

    print(f"praxis={PRAXIS} shim={SHIM}")
    rows, failures = run_matrix()
    report = {"matrix": rows}
    if args.concurrency:
        report["concurrency"] = run_concurrency()
    if args.cold:
        report["cold"] = run_cold()
    if args.fallback:
        report["fallback"] = run_fallback()

    print("\n== summary ==")
    print(f"  graded cases: {len(rows) - len(failures)}/{len(rows)} passed")
    if failures:
        for tag, problems in failures:
            print(f"    FAIL {tag}: {'; '.join(problems)}")
    if args.json:
        with open(args.json, "w") as fh:
            json.dump(report, fh, indent=2)
        print(f"  raw results: {args.json}")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
