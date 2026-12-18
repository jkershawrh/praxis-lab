#!/usr/bin/env python3
"""gRPC to HTTP bridge for llm-d-sc.

llm-d-sc serves `classify.Classify` over gRPC only. Praxis `http_callout` is
HTTP only. This process is the entire seam between them: it accepts the chat
request body that Praxis forwards, extracts the prompt, asks llm-d-sc for ranked
semantic signals, and returns the top label as JSON.

It deliberately does nothing else. It holds no routing policy, no model
mapping, and no credential: the gateway decides what a label means.
"""

import json
import logging
import os
import sys
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import grpc

import classify_pb2
import classify_pb2_grpc

LISTEN = os.environ.get("SHIM_LISTEN", "0.0.0.0:8081")
TARGET = os.environ.get(
    "LLM_D_SC_TARGET",
    "bakeoff-llm-d-sc.cost-aware-inference-demo.svc.cluster.local:50051",
)
TIMEOUT_SECONDS = float(os.environ.get("LLM_D_SC_TIMEOUT", "2"))
SIGNALS = [s for s in os.environ.get("LLM_D_SC_SIGNALS", "complexity").split(",") if s]

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(message)s",
    stream=sys.stdout,
)
log = logging.getLogger("shim")

channel = grpc.insecure_channel(TARGET)
stub = classify_pb2_grpc.ClassifyStub(channel)


def prompt_text(body):
    """Return the text to classify: the last user message of a chat request."""
    messages = body.get("messages")
    if isinstance(messages, list):
        for message in reversed(messages):
            if not isinstance(message, dict):
                continue
            if message.get("role") != "user":
                continue
            content = message.get("content")
            if isinstance(content, str):
                return content
            if isinstance(content, list):
                parts = [
                    part.get("text", "")
                    for part in content
                    if isinstance(part, dict) and isinstance(part.get("text"), str)
                ]
                return " ".join(part for part in parts if part)
    for key in ("prompt", "input", "text"):
        value = body.get(key)
        if isinstance(value, str):
            return value
    return ""


def _rpc_detail(error, attribute, default):
    """Read `code`/`details` off a gRPC error without assuming they exist."""
    value = getattr(error, attribute, None)
    if callable(value):
        try:
            return value()
        except Exception:  # noqa: BLE001 - diagnostics must never raise
            return default
    return value if value is not None else default


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def _respond(self, status, payload, headers=None):
        raw = json.dumps(payload).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(raw)))
        for name, value in (headers or {}).items():
            self.send_header(name, value)
        self.end_headers()
        self.wfile.write(raw)

    def _degraded(self, reason, **detail):
        """Answer 200 with no routing hint, so the gateway keeps its default."""
        self._respond(200, {"label": "UNKNOWN", "degraded": True, "reason": reason, **detail})

    def do_GET(self):  # noqa: N802 - http.server naming
        if self.path.rstrip("/") in ("/healthz", "/readyz"):
            self._respond(200, {"status": "ok", "target": TARGET, "signals": SIGNALS})
            return
        self._respond(404, {"error": "not found"})

    def _read_body(self):
        """Return the request body, honouring Content-Length or chunked encoding."""
        if (self.headers.get("Transfer-Encoding") or "").lower() == "chunked":
            chunks = []
            while True:
                size = int(self.rfile.readline().strip() or b"0", 16)
                if size == 0:
                    self.rfile.readline()  # trailing CRLF after the last chunk
                    break
                chunks.append(self.rfile.read(size))
                self.rfile.read(2)  # CRLF after each chunk
            return b"".join(chunks)
        length = int(self.headers.get("Content-Length") or 0)
        return self.rfile.read(length) if length else b""

    def do_POST(self):  # noqa: N802 - http.server naming
        raw = self._read_body()
        # Anything this shim cannot interpret is a degradation, never a
        # rejection: the callout turns a non-2xx answer into a failed request,
        # and the gateway must stay transparent for every path it serves. The
        # real backend still validates the request for itself.
        try:
            body = json.loads(raw or b"{}")
        except json.JSONDecodeError:
            log.warning("request body is not JSON; passing through unclassified")
            self._degraded("request body is not JSON")
            return
        if not isinstance(body, dict):
            log.warning("request body is not a JSON object; passing through unclassified")
            self._degraded("request body is not a JSON object")
            return

        text = prompt_text(body)
        if not text.strip():
            log.info("no prompt text in request; passing through unclassified")
            self._degraded("no prompt text in request")
            return

        request_id = str(uuid.uuid4())
        request = classify_pb2.ClassifyRequest(
            request_id=request_id,
            context=text,
            signals=SIGNALS,
            context_completeness=classify_pb2.FULL,
        )
        # Degradation is a 200 with a neutral label and NO X-Complexity header.
        # The gateway treats a missing header as "no semantic evidence" and
        # applies its default route. Returning 5xx here would be wrong: the
        # callout rejects non-2xx responses outright and never applies its
        # fail-open policy, which covers transport errors only.
        try:
            response = stub.Classify(request, timeout=TIMEOUT_SECONDS)
        except grpc.RpcError as error:
            code = _rpc_detail(error, "code", "UNKNOWN")
            log.warning(
                "classify failed: %s %s",
                code,
                _rpc_detail(error, "details", str(error)),
            )
            self._degraded("classifier unavailable", code=str(code))
            return
        except Exception as error:  # noqa: BLE001 - degradation must not raise
            log.exception("classify raised unexpectedly")
            self._degraded("classify raised unexpectedly", error=type(error).__name__)
            return

        if response.status != classify_pb2.OK:
            self._degraded(
                "classifier returned no usable signal",
                status=classify_pb2.ClassificationStatus.Name(response.status),
            )
            return

        ranked = [
            {"label": signal.label, "score": round(signal.score, 6)}
            for signal in response.ranked
        ]
        if not ranked:
            self._degraded("classifier returned no ranked signals")
            return

        top = ranked[0]
        log.info(
            "classified chars=%d label=%s score=%.3f classifier=%s",
            len(text),
            top["label"],
            top["score"],
            response.classifier_id,
        )
        self._respond(
            200,
            {
                "label": top["label"],
                "score": top["score"],
                "ranked": ranked,
                "classifier_id": response.classifier_id,
                "classifier_request_id": response.request_id,
            },
            headers={"X-Complexity": top["label"]},
        )

    def log_message(self, fmt, *args):  # silence default per-request noise
        return


class Server(ThreadingHTTPServer):
    """ThreadingHTTPServer with a listen backlog sized for a burst.

    The inherited `request_queue_size` is 5 (`socketserver.TCPServer`), which is
    objectively wrong for this traffic: at 128 concurrent the kernel drops
    connections before the handler sees them. Measured 2026-12-17 as `LISTEN 0 5`
    and 25 requests the shim never logged. 512 lets the kernel hold the burst and
    the per-connection threads drain it. Override with `SHIM_BACKLOG`.
    """

    request_queue_size = int(os.environ.get("SHIM_BACKLOG", "512"))


def main():
    host, _, port = LISTEN.rpartition(":")
    server = Server((host or "0.0.0.0", int(port)), Handler)
    log.info("listening on %s -> llm-d-sc %s", LISTEN, TARGET)
    server.serve_forever()


if __name__ == "__main__":
    main()
