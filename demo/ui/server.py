"""Loopback-only recording console for the Praxis routing demo."""
import json
import os
import time
from concurrent.futures import ThreadPoolExecutor
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

CLASSIFIER = os.getenv("PRAXIS_DEMO_CLASSIFIER", "http://127.0.0.1:18081")
PRAXIS = os.getenv("PRAXIS_DEMO_GATEWAY", "http://127.0.0.1:18080")
CLIENT_MODEL = "spike-client"
# Mirrors PRAXIS_SEMANTIC_SELECTOR_MAP on praxis-single (nine entries since
# 2026-12-18). A label missing here falls back to the accelerator default,
# which is what the selector itself does with `else`.
LABELLED = {
    "SIMPLE": "qwen25-3b-maas",
    "MEDIUM": "qwen3-14b-maas",
    "COMPLEX": "qwen3-14b-maas",
    "REASONING": "qwen3-30b-thinking-maas",
    "CODE": "qwen3-coder-30b-a3b-maas",
    "VISION": "qwen3-vl-8b-maas",
    "LONG": "granite-31-8b-cpu-maas",
    "XLONG": "qwen3-14b-maas",
}
ACCELERATOR_MODEL = "granite-31-8b-maas"
POOLS = {
    "qwen25-3b-maas": "CPU",
    "granite-31-8b-cpu-maas": "CPU",
    "granite-31-8b-maas": "Intel accelerator",
    "qwen3-14b-maas": "Intel accelerator",
    "qwen3-30b-thinking-maas": "Intel accelerator",
    "qwen3-coder-30b-a3b-maas": "Intel accelerator",
    "qwen3-vl-8b-maas": "Intel accelerator",
}


def post(base, path, payload):
    request = Request(base + path, json.dumps(payload).encode(),
                      {"Content-Type": "application/json"})
    start = time.monotonic()
    try:
        with urlopen(request, timeout=25) as response:
            return response.status, response.headers, json.load(response), round((time.monotonic() - start) * 1000)
    except HTTPError as exc:
        return exc.code, exc.headers, {}, None
    except (URLError, TimeoutError, ValueError):
        return None, {}, {}, None


def run(prompt):
    completion = {"model": CLIENT_MODEL, "max_tokens": 120, "stream": False,
                  "messages": [{"role": "user", "content": prompt}]}
    with ThreadPoolExecutor(max_workers=2) as executor:
        classifier = executor.submit(post, CLASSIFIER, "/classify", {"model": "probe", "messages": completion["messages"]})
        status, headers, body, elapsed = post(PRAXIS, "/v1/chat/completions", completion)
        _, _, classification, _ = classifier.result()
    label = classification.get("label")
    selected = headers.get("x-gateway-model-name")
    answered = body.get("model")
    short = selected.rsplit("/", 1)[-1] if selected else None
    expected = LABELLED.get(label, ACCELERATOR_MODEL)
    choices = body.get("choices") or []
    return {
        "label": label, "ranked": classification.get("ranked") or [],
        "selected": selected, "answered": answered, "status": status,
        "pool": POOLS.get(answered) if answered == short else None,
        "consistent": short == expected and answered == short if selected and label else None,
        "elapsed": elapsed,
        "answer": choices[0].get("message", {}).get("content") if choices else None,
    }


class Handler(BaseHTTPRequestHandler):
    def reply(self, status, content_type, body):
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        if self.path == "/":
            self.reply(200, "text/html; charset=utf-8",
                       Path(__file__).with_name("index.html").read_bytes())
        else:
            self.send_error(404)

    def do_POST(self):
        if self.path != "/api/run":
            self.send_error(404)
            return
        try:
            size = int(self.headers.get("Content-Length", 0))
            if not 0 < size <= 8192:
                raise ValueError
            prompt = json.loads(self.rfile.read(size))["prompt"]
            if not isinstance(prompt, str) or not prompt.strip() or len(prompt) > 2000:
                raise ValueError
        except (ValueError, KeyError, TypeError):
            self.send_error(400, "Enter a prompt of up to 2000 characters")
            return
        self.reply(200, "application/json", json.dumps(run(prompt)).encode())


if __name__ == "__main__":
    port = int(os.getenv("PRAXIS_DEMO_PORT", "8765"))
    ThreadingHTTPServer(("127.0.0.1", port), Handler).serve_forever()
