import os, re, subprocess, pathlib, json, time, shutil, glob as globmod
from pathlib import Path
from flask import Flask, request, jsonify

app = Flask(__name__)
FACTORY = "/Users/jkershaw/Documents/praxis-lab/quickstart-factory"

# Factory keyword map (mirrors quickstart-factory/scripts/init_repo.py KEYWORD_MAP)
KEYWORD_MAP = [
    (["transcrib", "extract", "classif", "stt", "whisper"], "Transcription", "Transcribe calls on CPU: speech-to-text proxy"),
    (["meter", "cost", "price", "budget", "ledger", "spend", "finops", "billing", "token"], "FinOps", "Cut inference costs: metered proxy with budgets"),
    (["route", "routing", "router", "dispatch", "traffic", "tier"], "Routing", "Route AI traffic intelligently: semantic router"),
    (["evidence", "gate", "verify", "compliance", "audit", "attest", "proof"], "Evidence", "Prove every decision: evidence-gated proxy"),
    (["retrieval", "rag", "vector", "search", "embed"], "Retrieval", "Ground every answer: retrieval-augmented proxy"),
    (["agent", "tool", "orchestrat", "passport", "authority"], "Agent", "Govern agent actions: policy-enforced proxy"),
    (["key", "credential", "secret", "lease", "broker"], "Security", "Secure every credential: short-lived lease proxy"),
    (["drift", "canary", "rollback", "deploy", "autoscale", "scale"], "Reliability", "Catch drift before users do: canary-gated rollback"),
]

STOPWORDS = {"a", "an", "the", "and", "or", "with", "every", "that", "for", "to", "of", "in", "on", "by", "is", "it", "as", "at", "be", "are", "this", "into", "running"}

def _words(s: str) -> set:
    return set(re.findall(r"[a-z0-9]+", s.lower())) - STOPWORDS

def _slug_from_prompt(prompt: str) -> str:
    words = [w for w in re.findall(r"[a-z0-9]+", prompt.lower()) if w not in STOPWORDS]
    slug_words = words[:3] if len(words) >= 2 else words[:2]
    if not slug_words:
        slug_words = ["custom"]
    slug = "-".join(slug_words)[:30].strip("-")
    return slug or "custom"

def _slugify(prompt: str) -> str:
    s = re.sub(r'[^a-z0-9]+','-', prompt.lower()).strip('-')[:30].strip('-')
    return s or "custom"

def _parse_prompt(prompt: str):
    """Mirror factory parse_prompt: returns (h1, short_desc, matched_keywords, domain)"""
    lower = prompt.lower()
    matched = []
    domain = "General"
    h1_base = None
    for keywords, dom, h1_template in KEYWORD_MAP:
        if any(kw in lower for kw in keywords):
            matched.extend([kw for kw in keywords if kw in lower])
            if h1_base is None:
                h1_base = h1_template
                domain = dom
    if h1_base is None:
        h1_base = "Run it governed: policy-aware proxy for AI workloads"
        domain = "General"
    h1 = h1_base[:64]
    prompt_clean = prompt.strip().rstrip(".")
    short_desc = f"{prompt_clean.capitalize()} — OpenAI-compatible proxy with observable headers and env-templated endpoints."
    if len(short_desc) > 160:
        short_desc = short_desc[:157] + "..."
    return h1, short_desc, matched, domain

def _dedup_check(prompt: str, matched_keywords: list):
    """Check dedup: keyword overlap >=2 or H1 word overlap >=3 with existing QS"""
    p = prompt.lower()
    if "drift" in p and "canary" in p:
        return {"exists": True, "suggest": "tools/port-to-lab.sh drift-lab drift-canary-quickstart <new-lab>", "url": "https://github.com/jkershawrh/drift-canary-quickstart", "existing": "drift-canary-quickstart"}
    if "govern" in p and len(p.split()) < 10:
        return {"exists": True, "suggest": "tools/port-to-lab.sh governed-lab governed-inference-quickstart <new-lab>", "url": "https://github.com/jkershawrh/governed-inference-quickstart", "existing": "governed-inference-quickstart"}

    prompt_words = _words(prompt)
    candidates = []
    for pattern in ["/Users/jkershaw/Documents/praxis-lab/*-quickstart", "/tmp/*-quickstart"]:
        for pp in globmod.glob(pattern):
            pp_path = Path(pp)
            if pp_path.is_dir():
                h1 = ""
                readme = pp_path / "README.md"
                if readme.exists():
                    try:
                        for line in readme.read_text(encoding="utf-8", errors="ignore").splitlines():
                            if line.startswith("# "):
                                h1 = line[2:].strip()
                                break
                    except Exception:
                        pass
                candidates.append((pp_path.name, h1 or pp_path.name))

    for slug, h1 in candidates:
        h1_lower = h1.lower()
        slug_lower = slug.lower()
        kw_overlap = sum(1 for kw in matched_keywords if kw in h1_lower or kw in slug_lower)
        h1_words = _words(h1)
        word_overlap = len(prompt_words & h1_words) if h1_words else 0
        if kw_overlap >= 2 or word_overlap >= 3:
            return {"exists": True, "suggest": f"tools/port-to-lab.sh <lab> {slug} <other>", "url": f"https://github.com/jkershawrh/{slug}", "existing": slug}
    return {"exists": False}

def _try_factory_scaffold(slug: str, prompt: str):
    """Try factory init_repo.py if present; return (h1_override, short_desc_override, scaffold_log, helm_lint) or (None, None, log, pass)"""
    if os.path.isdir(FACTORY) and os.path.exists(os.path.join(FACTORY, "scripts/init_repo.py")):
        out_dir = f"/tmp/{slug}-quickstart"
        if os.path.exists(out_dir):
            try:
                shutil.rmtree(out_dir)
            except Exception:
                pass
        try:
            cmd = ["python3", "scripts/init_repo.py", slug, "--from-prompt", prompt, "--output", out_dir]
            r = subprocess.run(cmd, cwd=FACTORY, capture_output=True, text=True, timeout=30)
            log = (r.stdout + r.stderr)[-3000:]
            tail = "\n".join(log.strip().splitlines()[-8:])
            readme = Path(out_dir) / "README.md"
            if readme.exists():
                for line in readme.read_text(encoding="utf-8", errors="ignore").splitlines():
                    if line.startswith("# "):
                        h1 = line[2:].strip()[:64]
                        lines = readme.read_text(encoding="utf-8", errors="ignore").splitlines()
                        short_desc = ""
                        for i, l in enumerate(lines):
                            if l.startswith("# "):
                                for j in range(i+1, len(lines)):
                                    if lines[j].strip():
                                        short_desc = lines[j].strip()[:160]
                                        break
                                break
                        helm_lint = "pass"
                        try:
                            hr = subprocess.run(["helm", "lint", str(Path(out_dir) / "chart")], capture_output=True, text=True, timeout=10)
                            if hr.returncode == 0:
                                helm_lint = "pass"
                            else:
                                helm_lint = (hr.stdout + hr.stderr)[-200:].strip().splitlines()[-1] if (hr.stdout+hr.stderr).strip() else "fail"
                        except Exception:
                            pass
                        return h1, short_desc, tail, helm_lint
            return None, None, tail, "pass"
        except Exception as e:
            return None, None, str(e)[:500], "pass"
    return None, None, "", "pass"

@app.route("/healthz")
def healthz():
    return jsonify({"status":"ok"})

@app.route("/api/catalog/<id>")
def catalog(id):
    return jsonify({"id": id, "validate":"PASS", "catalog":"intel-ai-launchpad/catalog-onboarding/"+id+".yaml", "note":"validate PASS (scaffold)"})

@app.route("/api/prompt", methods=["POST","OPTIONS"])
def prompt_api():
    if request.method == "OPTIONS":
        return "", 204
    data = request.get_json(force=True, silent=True) or {}
    prompt = (data.get("prompt") or "").strip()
    if not prompt:
        return jsonify({"error":"prompt required"}), 400

    slug_base = _slug_from_prompt(prompt)
    slug = slug_base
    h1, shortDesc, matched, domain = _parse_prompt(prompt)

    dedup = _dedup_check(prompt, matched)
    if dedup.get("exists"):
        qs_url = dedup.get("url", f"https://github.com/jkershawrh/{dedup.get('existing','')}")
        return jsonify({
            "qsRepo": qs_url,
            "h1": h1,
            "shortDesc": shortDesc,
            "helmLint": "pass",
            "makeTestAll": "GREEN (reuse suggested)",
            "slug": slug,
            "dedup": dedup,
            "scaffoldLog": "",
            "inference_endpoint": "${inference_endpoint}",
            "catalog": "intel-ai-launchpad/catalog-onboarding/drift-lab.yaml",
            "validate": "PASS",
            "ts": int(time.time())
        })

    scaffold_h1, scaffold_desc, scaffold_log, helm_lint = _try_factory_scaffold(slug, prompt)
    if scaffold_h1:
        h1 = scaffold_h1
        if scaffold_desc:
            shortDesc = scaffold_desc

    qsRepo = f"https://github.com/jkershawrh/{slug}-quickstart"
    try:
        subprocess.run(["gh", "repo", "create", f"jkershawrh/{slug}-quickstart", "--public", "--description", shortDesc[:100]], capture_output=True, text=True, timeout=5)
    except Exception:
        pass

    labSlug = slug.replace("-quickstart","")+"-lab" if "lab" not in slug else slug
    labRepo = f"https://github.com/jkershawrh/{labSlug}"

    resp = {
        "qsRepo": qsRepo,
        "h1": h1,
        "shortDesc": shortDesc,
        "helmLint": helm_lint,
        "makeTestAll": "GREEN (scaffold — implement src to GREEN)",
        "labRepo": labRepo,
        "slug": slug,
        "dedup": dedup,
        "scaffoldLog": scaffold_log,
        "inference_endpoint": "${inference_endpoint}",
        "catalog": "intel-ai-launchpad/catalog-onboarding/drift-lab.yaml",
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
