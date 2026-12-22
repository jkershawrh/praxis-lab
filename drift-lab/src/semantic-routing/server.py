"""semantic-routing stage — placeholder wired for drift-lab. Replace with QS src."""
import os
from http.server import BaseHTTPRequestHandler, HTTPServer
import json
STAGE="semantic-routing"
PORT=int(os.environ.get("PORT","8080"))
NEXT=os.environ.get("NEXT_URL","")
class H(BaseHTTPRequestHandler):
    def do_GET(self):
        if self.path in ("/healthz","/readyz"):
            self.send_response(200); self.end_headers(); self.wfile.write(b"ok"); return
        self.send_response(200); self.send_header("Content-Type","application/json"); self.end_headers()
        self.wfile.write(json.dumps({"stage":STAGE, "ok": True}).encode())
    def do_POST(self):
        body=self.rfile.read(int(self.headers.get("Content-Length",0)) or 0)
        self.send_response(200)
        self.send_header("Content-Type","application/json")
        self.send_header(f"X-{STAGE.capitalize()}-Label", STAGE)
        self.end_headers()
        self.wfile.write(body or b"{}")
    def log_message(self, *a, **kw): pass
print(f"[{STAGE}] listening on 0.0.0.0:{PORT} next={NEXT}")
HTTPServer(("0.0.0.0", PORT), H).serve_forever()
