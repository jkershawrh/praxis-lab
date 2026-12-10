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


class RpcWithDetails(grpc.RpcError):
    def code(self):
        return "UNAVAILABLE"

    def details(self):
        return "connection refused"


class Stub:
    """Switchable classifier stand-in."""

    def __init__(self):
        self.mode = "ok"

    def Classify(self, request, timeout=None):  # noqa: N802 - gRPC naming
        if self.mode == "ok":
            return OkResponse()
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


if __name__ == "__main__":
    unittest.main(verbosity=2)
