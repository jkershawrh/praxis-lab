#!/usr/bin/env python3
"""Offline tests for the classifier shim.

No cluster and no classifier required: a fake stub stands in for llm-d-sc. The
point is to prove the shim's contract with `http_callout`, which is unforgiving:

  * a 2xx with the X-Complexity header  -> gateway routes on the label
  * anything else the shim can produce  -> 2xx with NO header, so the gateway
    falls back to its default route instead of rejecting the request

Run: python3 shim/test_shim.py
Requires grpcio and the generated classify_pb2 modules in this directory.
"""

import json
import os
import threading
import unittest
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer

os.environ.setdefault("SHIM_LISTEN", "127.0.0.1:0")

import grpc  # noqa: E402

import app  # noqa: E402


class FakeSignal:
    def __init__(self, label, score):
        self.label = label
        self.score = score


class OkResponse:
    status = app.classify_pb2.OK
    ranked = [FakeSignal("SIMPLE", 0.91), FakeSignal("REASONING", 0.05)]
    classifier_id = "fake"
    request_id = "req-1"


class ReasoningResponse:
    status = app.classify_pb2.OK
    ranked = [FakeSignal("REASONING", 0.93), FakeSignal("SIMPLE", 0.04)]
    classifier_id = "fake"
    request_id = "req-2"


class RpcWithDetails(grpc.RpcError):
    def code(self):
        return "UNAVAILABLE"

    def details(self):
        return "connection refused"


class Stub:
    """Switchable classifier stand-in."""

    def __init__(self):
        self.mode = "ok"
        self.calls = 0

    def Classify(self, request, timeout=None):  # noqa: N802 - gRPC naming
        self.calls += 1
        if self.mode == "ok":
            return OkResponse()
        if self.mode == "reasoning":
            return ReasoningResponse()
        if self.mode == "rpc_with_code":
            raise RpcWithDetails()
        if self.mode == "rpc_without_code":
            raise grpc.RpcError("no code method")
        raise RuntimeError("unexpected failure")


class ShimTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.stub = Stub()
        app.stub = cls.stub
        cls.server = ThreadingHTTPServer(("127.0.0.1", 0), app.Handler)
        cls.port = cls.server.server_address[1]
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()

    def post(self, payload=None, raw=None):
        data = raw if raw is not None else json.dumps(payload).encode()
        req = urllib.request.Request(
            f"http://127.0.0.1:{self.port}/classify",
            data=data,
            headers={"Content-Type": "application/json"},
        )
        try:
            with urllib.request.urlopen(req, timeout=10) as resp:
                return resp.status, resp.headers.get("X-Complexity"), json.load(resp)
        except urllib.error.HTTPError as err:
            return err.code, None, json.loads(err.read() or b"{}")

    def chat(self, text):
        return {"messages": [{"role": "user", "content": text}]}

    def assert_degraded(self, payload=None, raw=None):
        status, header, body = self.post(payload, raw=raw)
        self.assertEqual(status, 200, "callout rejects non-2xx; the shim must not send one")
        self.assertIsNone(header, "a degraded answer must not carry a routing header")
        self.assertEqual(body.get("label"), "UNKNOWN")
        self.assertTrue(body.get("degraded"))

    # --- prompt extraction ---

    def test_extracts_last_user_message(self):
        body = {
            "messages": [
                {"role": "user", "content": "first"},
                {"role": "assistant", "content": "reply"},
                {"role": "user", "content": "second"},
            ]
        }
        self.assertEqual(app.prompt_text(body), "second")

    def test_joins_content_parts(self):
        body = {
            "messages": [
                {"role": "user", "content": [{"type": "text", "text": "a"}, {"type": "text", "text": "b"}]}
            ]
        }
        self.assertEqual(app.prompt_text(body), "a b")

    def test_falls_back_to_input_field(self):
        self.assertEqual(app.prompt_text({"input": "plain"}), "plain")

    # --- success path ---

    def test_success_returns_label_and_header(self):
        self.stub.mode = "ok"
        status, header, body = self.post(self.chat("What is the capital of Portugal?"))
        self.assertEqual(status, 200)
        self.assertEqual(header, "SIMPLE")
        self.assertEqual(body["label"], "SIMPLE")
        self.assertEqual(len(body["ranked"]), 2)

    # --- degradation: every failure shape must be a 200 with no header ---

    def test_classifier_unavailable_with_details(self):
        self.stub.mode = "rpc_with_code"
        self.assert_degraded(self.chat("q"))

    def test_classifier_error_without_details(self):
        self.stub.mode = "rpc_without_code"
        self.assert_degraded(self.chat("q"))

    def test_unexpected_exception(self):
        self.stub.mode = "other"
        self.assert_degraded(self.chat("q"))

    def test_body_is_not_json(self):
        self.assert_degraded(raw=b"not json")

    def test_no_prompt_in_request(self):
        self.assert_degraded({"messages": [{"role": "assistant", "content": "x"}]})

    def test_health_endpoint(self):
        with urllib.request.urlopen(f"http://127.0.0.1:{self.port}/readyz", timeout=5) as resp:
            self.assertEqual(resp.status, 200)

    # --- structural gates: labels that no text classifier can produce ---

    def test_image_routes_to_vision_without_calling_the_classifier(self):
        self.stub.mode = "ok"
        before = self.stub.calls
        body = {
            "messages": [
                {
                    "role": "user",
                    "content": [
                        {"type": "text", "text": "what is this?"},
                        {"type": "image_url", "image_url": {"url": "data:image/png;base64,AA"}},
                    ],
                }
            ]
        }
        status, header, out = self.post(body)
        self.assertEqual(status, 200)
        self.assertEqual(header, "VISION")
        self.assertEqual(out["label"], "VISION")
        self.assertEqual(out["rule"], "image part present")
        self.assertEqual(self.stub.calls, before, "an image is not a complexity question")

    def test_image_with_no_text_still_routes_to_vision(self):
        """The empty-text degradation must not swallow a vision request."""
        body = {
            "messages": [
                {
                    "role": "user",
                    "content": [{"type": "image_url", "image_url": {"url": "data:x"}}],
                }
            ]
        }
        status, header, out = self.post(body)
        self.assertEqual((status, header), (200, "VISION"))
        self.assertFalse(out.get("degraded"))

    def test_code_routes_to_code_without_calling_the_classifier(self):
        self.stub.mode = "ok"
        before = self.stub.calls
        status, header, out = self.post(
            self.chat('Debug this:\nTraceback (most recent call last):\n  File "a.py", line 3')
        )
        self.assertEqual((status, header), (200, "CODE"))
        self.assertEqual(out["rule"], "traceback")
        self.assertEqual(self.stub.calls, before)

    def test_prose_is_not_code(self):
        for prompt in (
            "summarize this document in three bullets",
            "draft an email to the vendor",
            "design a fault-tolerant queue in Go",
            "fix the summary so it is under 100 words",
            "What did the class of 2019 do?",
        ):
            with self.subTest(prompt=prompt):
                self.assertIsNone(app.looks_like_code(prompt))

    def test_code_detection_table(self):
        """The corpus behind the rule. A change here is a routing change."""
        should = (
            "write a python function to retry an http call",
            "fix the failing unit test in the auth module",
            "implement a rate limiter class in Rust",
            "write a regex that matches ISO dates",
            "SELECT id, name FROM users WHERE active = 1",
            "the build fails at auth/handler.go:88",
            "```python\nprint(1)\n```",
        )
        for prompt in should:
            with self.subTest(prompt=prompt):
                self.assertIsNotNone(app.looks_like_code(prompt))

    def test_long_narrow_context_prompt_becomes_long(self):
        self.stub.mode = "ok"  # SIMPLE -> a 4,096-token target
        prompt = "word " * 3000  # ~15,000 chars -> ~3,750 estimated tokens
        status, header, out = self.post(self.chat(prompt))
        self.assertEqual((status, header), (200, "LONG"))
        self.assertEqual(out["classifier_label"], "SIMPLE")
        self.assertGreaterEqual(out["estimated_tokens"], app.LONG_PROMPT_TOKENS)
        self.assertLess(out["estimated_tokens"], app.WIDE_PROMPT_TOKENS)

    def test_longer_prompt_escalates_past_the_cpu_model(self):
        self.stub.mode = "ok"
        prompt = "word " * 8000  # ~40,000 chars -> ~10,000 estimated tokens
        status, header, out = self.post(self.chat(prompt))
        self.assertEqual((status, header), (200, "XLONG"))
        self.assertGreaterEqual(out["estimated_tokens"], app.WIDE_PROMPT_TOKENS)

    def test_long_prompt_does_not_override_reasoning(self):
        """Length disqualifies a small window; it does not make a prompt easy."""
        self.stub.mode = "reasoning"
        status, header, _ = self.post(self.chat("word " * 3000))
        self.assertEqual((status, header), (200, "REASONING"))

    def test_short_prompt_keeps_the_classifier_label(self):
        self.stub.mode = "ok"
        status, header, out = self.post(self.chat("What is the capital of Portugal?"))
        self.assertEqual((status, header), (200, "SIMPLE"))
        self.assertEqual(out["classifier_id"], "fake", "the classifier, not a rule, decided")


if __name__ == "__main__":
    unittest.main(verbosity=2)
