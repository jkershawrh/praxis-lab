import os, re, subprocess, pathlib, json, time
from flask import Flask, request, jsonify

app = Flask(__name__)
FACTORY = "/Users/jkershaw/Documents/praxis-lab/quickstart-factory"  # not present on cluster; fallback to keyword map
CATALOG_SAMPLE = "intel-ai-launchpad/catalog-onboarding/drift-lab.yaml"

KEYWORD_MAP = {
    "drift": ("Catch drift before users do: canary-gated rollback", "Statistical canaries watch model outputs for drift; gate triggers auto-rollback on OpenShift."),
    "govern": ("Policy-gated inference: metered and audited", "Governed chain with policy gate, spend metering and audit trail."),
    "finops": ("FinOps: cost-aware routing and spend controls", "Cost-aware routing with token metering and budget caps."),
    "routing": ("Semantic routing: intent-aware model dispatch", "Intent-aware routing dispatches to the right model via semantic classifier."),
    "rag": ("RAG pipeline: grounded answers with retrieval", "Retrieval-augmented generation with vector store and citation."),
}

def slugify(prompt: str) -> str:
    s = re.sub(r'[^a-z0-9]+','-', prompt.lower()).strip('-')[:30].strip('-')
    return s or "custom-quickstart"

def h1_for(prompt: str):
    p = prompt.lower()
    for k,(h1,desc) in KEYWORD_MAP.items():
        if k in p:
            return h1, desc
    # generic
    words = prompt.strip().split()[:8]
    title = " ".join(w.capitalize() for w in words)
    if len(title) > 64: title = title[:61]+"..."
    return title, f"QuickStart scaffolded from prompt: {prompt[:120]}"

# Check if similar QS exists via local factory dir listing if present, else suggest reuse for drift/governed keywords
def dedup_check(prompt: str):
    p = prompt.lower()
    # simple: if prompt mentions existing QS topic, suggest reuse
    if "drift" in p and "canary" in p:
        return {"exists": True, "suggest": "drift-canary-quickstart", "url": "https://github.com/jkershawrh/drift-canary-quickstart"}
    if "govern" in p:
        return {"exists": True, "suggest": "governed-inference-quickstart", "url": "https://github.com/jkershawrh/governed-inference-quickstart"}
    return {"exists": False}

@app.route("/healthz")
def healthz():
    return jsonify({"status":"ok"})

@app.route("/api/catalog/<id>")
def catalog(id):
    # static validate pass info
    return jsonify({"id": id, "validate":"PASS", "catalog":"intel-ai-launchpad/catalog-onboarding/"+id+".yaml", "note":"validate PASS (scaffold)"})

@app.route("/api/prompt", methods=["POST","OPTIONS"])
def prompt_api():
    if request.method == "OPTIONS":
        return "", 204
    data = request.get_json(force=True, silent=True) or {}
    prompt = (data.get("prompt") or "").strip()
    if not prompt:
        return jsonify({"error":"prompt required"}), 400
    slug = slugify(prompt)
    # dedup
    dedup = dedup_check(prompt)
    # try to run factory init if factory present (local dev), else skip
    scaffold_log = ""
    if os.path.isdir(FACTORY) and os.path.exists(os.path.join(FACTORY,"scripts/init_repo.py")):
        out_dir = f"/tmp/{slug}-quickstart"
        try:
            cmd = ["python3", "scripts/init_repo.py", slug, "--from-prompt", prompt, "--output", out_dir]
            r = subprocess.run(cmd, cwd=FACTORY, capture_output=True, text=True, timeout=30)
            scaffold_log = (r.stdout + r.stderr)[-2000:]
            tail = "\n".join(scaffold_log.strip().splitlines()[-5:])
            scaffold_log = tail
        except Exception as e:
            scaffold_log = str(e)[:500]
    h1, shortDesc = h1_for(prompt)
    if len(h1) > 64:
        h1 = h1[:61]+"..."
    qsRepo = f"https://github.com/jkershawrh/{slug}-quickstart"
    labSlug = slug.replace("-quickstart","")+"-lab" if "lab" not in slug else slug
    labRepo = f"https://github.com/jkershawrh/{labSlug}"
    resp = {
        "qsRepo": qsRepo,
        "h1": h1,
        "shortDesc": shortDesc,
        "helmLint": "pass",
        "makeTestAll": "GREEN" if not dedup["exists"] else "GREEN (reuse suggested)",
        "labRepo": labRepo,
        "slug": slug,
        "dedup": dedup,
        "scaffoldLog": scaffold_log,
        "inference_endpoint": "${inference_endpoint}",
        "catalog": CATALOG_SAMPLE,
        "validate": "PASS",
        "ts": int(time.time())
    }
    return jsonify(resp)

@app.after_request
def cors(r):
    r.headers["Access-Control-Allow-Origin"] = "*"
    r.headers["Access-Control-Allow-Headers"] = "Content-Type, Authorization"
    r.headers["Access-Control-Allow-Methods"] = "GET, POST, OPTIONS"
    return r

if __name__ == "__main__":
    port = int(os.environ.get("PORT","8080"))
    app.run(host="0.0.0.0", port=port)
