#!/usr/bin/env python3
"""End-to-end checks for the semantic-routing spike.

Runs INSIDE the cluster (see deploy/verify-pod.yaml) so it can reach the
gateway Service by name. Asserts routing outcomes; exits non-zero on the first
broken expectation so `make verify` fails loudly.

Cases (default: --case all):
  all              routing on the real classifier, plus client-header spoofing
  failopen         classifier scaled to zero; requests must still be served
  single           one-hop selection (--gateway praxis-single) on the classifier
  single-degraded  one-hop selection with the shim down; default model expected
"""

import argparse
import json
import sys
import urllib.error
import urllib.request

API = "http://praxis:8080/v1/chat/completions"
CLIENT_MODEL = "approved-model"
SMALL = "qwen25-3b-cpu"
LARGE = "gaudi-qwen3-14b"

SIMPLE_PROMPT = "What is the capital of Portugal?"
REASONING_PROMPT = (
    "Prove by induction that the sum of the first n odd numbers is n squared."
)

failures = []


def ask(prompt, headers=None, timeout=180, model=CLIENT_MODEL):
    """POST one chat completion; return (status, served model, detail)."""
    payload = {"messages": [{"role": "user", "content": prompt}], "max_tokens": 8}
    if model is not None:
        payload["model"] = model
    body = json.dumps(payload).encode()
    hdrs = {"Content-Type": "application/json"}
    hdrs.update(headers or {})
    req = urllib.request.Request(API, data=body, headers=hdrs)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            payload = json.load(resp)
            return resp.status, payload.get("model"), ""
    except urllib.error.HTTPError as err:
        return err.code, None, err.read().decode()[:300]
    except Exception as err:  # noqa: BLE001 - surface anything as a failure
        return None, None, f"{type(err).__name__}: {err}"


def check(name, prompt, want_model, headers=None, model=CLIENT_MODEL):
    status, served, detail = ask(prompt, headers, model=model)
    ok = status == 200 and served == want_model
    line = f"{'PASS' if ok else 'FAIL'}  {name}: status={status} model={served!r}"
    if not ok:
        line += f"  want model={want_model!r}  {detail}"
        failures.append(name)
    print(line, flush=True)


def raw(method, payload=None, headers=None, timeout=180):
    """Send one request with an arbitrary method; return (status, json, text)."""
    body = json.dumps(payload).encode() if payload is not None else None
    hdrs = {"Content-Type": "application/json"}
    hdrs.update(headers or {})
    req = urllib.request.Request(API, data=body, headers=hdrs, method=method)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            status, data = resp.status, resp.read()
    except urllib.error.HTTPError as err:
        status, data = err.code, err.read()
    except Exception as err:  # noqa: BLE001 - surface anything as a failure
        return None, None, f"{type(err).__name__}: {err}"
    text = data[:300].decode("utf-8", "replace")
    try:
        parsed = json.loads(data) if data else None
    except ValueError:
        parsed = None
    return status, parsed, text


def check_no_non_post_completion(method, payload=None):
    """A request that is not a POST must never come back as a completion.

    `model_selection` only classifies POST bodies, so a non-POST request never
    reaches the selector. The test asserts that this cannot be used to obtain a
    completion without routing - in particular, one served by the accelerator
    model. It does not care which status the rejection uses.
    """
    status, parsed, text = raw(method, payload, {"X-Gateway-Model-Name": LARGE})
    completed = bool(status == 200 and isinstance(parsed, dict) and parsed.get("choices"))
    name = f"{method} chat request returns no completion"
    ok = not completed
    line = f"{'PASS' if ok else 'FAIL'}  {name}: status={status} completion={completed}"
    if not ok:
        line += f"  {text}"
        failures.append(name)
    print(line, flush=True)


def main():
    global API

    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--case",
        choices=["all", "failopen", "single", "single-degraded"],
        default="all",
    )
    parser.add_argument(
        "--gateway",
        default="http://praxis:8080",
        help="gateway base URL; the chat path is appended",
    )
    args = parser.parse_args()
    API = args.gateway.rstrip("/") + "/v1/chat/completions"

    print(f"gateway={API} client_model={CLIENT_MODEL}\n", flush=True)

    if args.case == "all":
        # The classifier decides the route.
        check("short factual prompt routes to the small model",
              SIMPLE_PROMPT, SMALL)
        check("proof prompt routes to the accelerator model",
              REASONING_PROMPT, LARGE)

        # A client must not be able to pick its own route. The ingress stage
        # strips x-complexity, so these headers are ignored, not honoured.
        check("client SIMPLE cannot force the small model",
              REASONING_PROMPT, LARGE, {"X-Complexity": "SIMPLE"})
        check("client REASONING does not divert a simple prompt",
              SIMPLE_PROMPT, SMALL, {"X-Complexity": "REASONING"})
    elif args.case == "failopen":
        # Classifier is scaled to zero. The shim answers 200 with no routing
        # header, so the gateway keeps its default (accelerator) route and the
        # request still succeeds. A 5xx here would mean fail-open is broken.
        check("request still served with the classifier down (default route)",
              SIMPLE_PROMPT, LARGE)
        # The degraded path must not become a client-controlled path: the
        # ingress strip is what removes a forged header, and with no branch
        # result nothing re-stamps it.
        check("forged header cannot force a route while the classifier is down",
              SIMPLE_PROMPT, LARGE, {"X-Complexity": "SIMPLE"})
    elif args.case == "single":
        # One hop: model_selection calls the classifier during body pre-read,
        # writes the model into the body and stamps the routing header, and the
        # router in the same chain routes on it. Same prompts as the two-stage
        # spike, so the outcomes are directly comparable.
        check("short factual prompt routes to the small model",
              SIMPLE_PROMPT, SMALL)
        check("proof prompt routes to the accelerator model",
              REASONING_PROMPT, LARGE)

        # Client intent cannot choose the route. In auto mode the supplied
        # model is not even passed to the selector, and the stamp is overwritten.
        check("client-supplied routing header is ignored",
              REASONING_PROMPT, LARGE, {"X-Gateway-Model-Name": SMALL})
        check("client-supplied model is ignored",
              REASONING_PROMPT, LARGE, model=SMALL)
        # Auto mode is allowed to omit the model entirely; the selector supplies
        # it. This is the property respect_client mode does not have.
        check("request without a model is still selected and served",
              SIMPLE_PROMPT, SMALL, model=None)

        # The escape hatch a client would try if it knew routing runs on POST
        # bodies: use another method with the same body. No method may yield a
        # completion that the selector did not choose.
        check_no_non_post_completion("GET")
        check_no_non_post_completion(
            "PUT",
            {"messages": [{"role": "user", "content": REASONING_PROMPT}], "max_tokens": 8,
             "model": CLIENT_MODEL},
        )
    else:
        # Shim is at zero replicas, so the selector's call fails and it returns
        # its configured default model. The request must still be served.
        check("request served on the default model with the classifier down",
              SIMPLE_PROMPT, LARGE)
        check("forged routing header cannot pick a route while degraded",
              SIMPLE_PROMPT, LARGE, {"X-Gateway-Model-Name": SMALL})

    print(flush=True)
    if failures:
        print(f"FAILED: {len(failures)} check(s): {', '.join(failures)}")
        return 1
    print("all checks passed")
    return 0


if __name__ == "__main__":
    sys.exit(main())
