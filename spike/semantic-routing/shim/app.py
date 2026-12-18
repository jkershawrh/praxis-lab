#!/usr/bin/env python3
"""gRPC to HTTP bridge for llm-d-sc.

llm-d-sc serves `classify.Classify` over gRPC only. Praxis `http_callout` is
HTTP only. This process is the entire seam between them: it accepts the chat
request body that Praxis forwards, extracts the prompt, asks llm-d-sc for ranked
semantic signals, and returns the top label as JSON.

It deliberately does nothing else. It holds no routing policy, no model
mapping, and no credential: the gateway decides what a label means.

Three labels are answered without asking llm-d-sc, because the evidence is
structural rather than semantic (see `LONG_PROMPT_TOKENS` and `CODE_PATTERNS`
below, and evidence/2026-12-17-llmd-sc-code-path.md for why the domain
classifier cannot be trusted with the second one):

  VISION  the request carries an image part. No text classifier can see this.
  CODE    the prompt contains code structure. Measured at a median margin of
          0.030 for a learned CODE taxonomy against 0.99-1.14 for complexity.
  LONG    a SIMPLE-or-unclassified prompt too long for the 4k tiers, and
  XLONG   one too long for the 8k tier as well. These are the only labels
          chosen *after* classification, because length does not make a prompt
          complex, it only disqualifies small context windows.

Everything else is still the classifier's call.
"""

import json
import logging
import os
import re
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

# --- structural gates -------------------------------------------------------
# A prompt above this is too long for the 4,096-token tiers (qwen25-3b,
# granite-on-Gaudi) but comfortably inside granite-on-CPU's 8,192. Estimate is
# chars/4, which is the same approximation the rest of the repo uses; it is an
# estimate, so the threshold is deliberately well below the real limit.
LONG_PROMPT_TOKENS = int(os.environ.get("SHIM_LONG_PROMPT_TOKENS", "3500"))

# Above this a prompt no longer fits the 8,192 CPU model either, so it escalates
# one more step to the 16,384 tier. Two thresholds, not one, because a long
# prompt that has outgrown 4k usually has not outgrown 8k -- sending all of them
# to the 14B would leave the CPU model with no traffic at all, and sending none
# of them would turn "summarize this document" into a 400.
WIDE_PROMPT_TOKENS = int(os.environ.get("SHIM_WIDE_PROMPT_TOKENS", "7000"))

# Labels whose target has a 4k context. Only these are reconsidered for length;
# MEDIUM/COMPLEX (16k) and REASONING (32k) are left alone.
NARROW_CONTEXT_LABELS = ("SIMPLE", "UNKNOWN")

IMAGE_PART_TYPES = ("image_url", "input_image", "image")

# Code structure, not code vocabulary. An anchored word list was measured and
# rejected: "summarize this document in three bullets" scored as CODE. These
# match things only a code request carries.
CODE_PATTERNS = (
    ("fenced block", re.compile(r"```")),
    (
        "declaration",
        re.compile(r"(?m)^\s*(?:async\s+)?(?:def|class|func|function)\s+[A-Za-z_]\w*\s*[(:]"),
    ),
    ("import", re.compile(r"(?m)^\s*(?:import|from|package|using|#include)\s+\S")),
    ("traceback", re.compile(r"Traceback \(most recent call last\)")),
    ("sql", re.compile(r"(?mi)^\s*SELECT\s+.+\bFROM\b")),
    (
        "file:line",
        re.compile(
            r"\b[\w./-]+\.(?:py|go|rs|js|ts|tsx|java|c|cc|cpp|h|rb|sh|ya?ml|json):\d+"
        ),
    ),
    (
        "runtime error",
        re.compile(
            r"\b(?:Segmentation fault|NullPointerException|undefined is not a function|"
            r"panic: |IndexError|TypeError: )"
        ),
    ),
    # A *request for* code in prose carries no code structure, so it needs its
    # own rule. Kept narrow on purpose: a verb that asks for an artefact, within
    # one clause of that artefact. "design a fault-tolerant queue in Go" is a
    # design question and must not match; "fix the failing unit test" is code.
    (
        "code request",
        re.compile(
            r"(?i)\b(?:write|implement|refactor|debug|fix|optimi[sz]e|port|generate)\b"
            r"[^.\n]{0,60}?\b(?:function|class|method|module|script|program|"
            r"regular expression|regex|sql|query|unit test|test suite|test case|"
            r"handler|endpoint)\b"
        ),
    ),
)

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


def has_image(body):
    """True when any message part is an image. llm-d-sc cannot see one."""
    for message in body.get("messages") or []:
        if not isinstance(message, dict):
            continue
        content = message.get("content")
        if not isinstance(content, list):
            continue
        for part in content:
            if not isinstance(part, dict):
                continue
            if part.get("type") in IMAGE_PART_TYPES or "image_url" in part:
                return True
    return False


def looks_like_code(text):
    """Return the name of the first code-structure pattern that matches, or None."""
    for name, pattern in CODE_PATTERNS:
        if pattern.search(text):
            return name
    return None


def estimate_tokens(text):
    """chars/4. An estimate on purpose: the threshold has slack on both sides."""
    return len(text) // 4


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

    def _structural(self, label, rule, **detail):
        """Answer 200 with a label decided by structure rather than the classifier.

        The header keeps its `X-Complexity` name: the selector reads the body
        `label`, so renaming it would be cosmetic and would break any reader
        that already parses it.
        """
        log.info("structural label=%s rule=%s", label, rule)
        self._respond(
            200,
            {
                "label": label,
                "score": 1.0,
                "rule": rule,
                "classifier_id": "structural",
                **detail,
            },
            headers={"X-Complexity": label},
        )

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
        if has_image(body):
            # Before the empty-text check: a vision request may carry an image
            # and little or no text, and it still needs the multimodal model.
            self._structural("VISION", "image part present")
            return
        if not text.strip():
            log.info("no prompt text in request; passing through unclassified")
            self._degraded("no prompt text in request")
            return

        code_rule = looks_like_code(text)
        if code_rule:
            self._structural("CODE", code_rule, chars=len(text))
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
        # The one post-classification gate. Length does not make a prompt
        # complex, so it must not override MEDIUM/COMPLEX/REASONING -- it only
        # disqualifies a target with a small context window.
        tokens = estimate_tokens(text)
        if top["label"] in NARROW_CONTEXT_LABELS and tokens >= LONG_PROMPT_TOKENS:
            label = "XLONG" if tokens >= WIDE_PROMPT_TOKENS else "LONG"
            self._structural(
                label,
                "prompt exceeds the narrow-context tiers",
                classifier_label=top["label"],
                classifier_score=top["score"],
                estimated_tokens=tokens,
            )
            return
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
