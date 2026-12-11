import json, time, statistics, urllib.request

# Measures TTFT and decode throughput against the ai-models pool from inside
# the cluster (all predictor Services are headless, so the pod must be in
# town). Run with:  oc exec -i -n ai-models <pod> -c kserve-container -- python3 -u - < latency-baseline.py
# It depends on nothing but the Python standard library.

D = "http://%s-predictor.ai-models.svc.cluster.local:8080"
TARGETS = [
    ("qwen3-14b", "accel"),
    ("granite-31-8b-accel", "accel"),
    ("llama-31-8b-accel", "accel"),
    ("qwen25-3b-cpu", "cpu"),
    ("granite-31-8b-cpu", "cpu"),
]
PROMPT = "Explain in one paragraph how a CPU executes a program."
N = 3
MAXTOK = 64


def once(base, model):
    body = json.dumps({
        "model": model,
        "messages": [{"role": "user", "content": PROMPT}],
        "max_tokens": MAXTOK,
        "temperature": 0,
        "stream": True,
        "stream_options": {"include_usage": True},
    }).encode()
    req = urllib.request.Request(base + "/v1/chat/completions", data=body,
                                 headers={"Content-Type": "application/json"})
    t0 = time.time()
    ttft = None
    chunks = 0
    usage = None
    with urllib.request.urlopen(req, timeout=900) as r:
        for raw in r:
            line = raw.decode().strip()
            if not line.startswith("data: "):
                continue
            payload = line[6:]
            if payload == "[DONE]":
                break
            d = json.loads(payload)
            if d.get("usage"):
                usage = d["usage"]
            for ch in d.get("choices") or []:
                delta = ch.get("delta") or {}
                if delta.get("content"):
                    if ttft is None:
                        ttft = time.time() - t0
                    chunks += 1
    total = time.time() - t0
    ct = (usage or {}).get("completion_tokens") or chunks
    return ttft, total, ct


rows = []
for model, kind in TARGETS:
    base = D % model
    try:
        rs = [once(base, model) for _ in range(N)]
        ttfts = [r[0] for r in rs]
        totals = [r[1] for r in rs]
        cts = [r[2] for r in rs]
        tps = [c / (t - f) if (t - f) > 0 else 0 for f, t, c in rs]
        rows.append({
            "model": model, "pool": kind,
            "ttft_ms_med": round(statistics.median(ttfts) * 1000),
            "ttft_ms_runs": [round(x * 1000) for x in ttfts],
            "total_s_med": round(statistics.median(totals), 2),
            "completion_tokens": cts,
            "decode_tok_s_med": round(statistics.median(tps), 1),
            "decode_tok_s_runs": [round(x, 1) for x in tps],
        })
    except Exception as e:
        rows.append({"model": model, "pool": kind,
                     "error": "%s: %s" % (type(e).__name__, str(e)[:140])})

print("\n=== SUMMARY (64 tokens, streaming, temperature 0, 3 runs, medians) ===")
print("%-22s %-6s %10s %10s %14s" % ("model", "pool", "TTFT ms", "total s", "decode tok/s"))
for r in rows:
    if "error" in r:
        print("%-22s %-6s %s" % (r["model"], r["pool"], "ERROR " + r["error"]))
    else:
        print("%-22s %-6s %10d %10.2f %14.1f" % (
            r["model"], r["pool"], r["ttft_ms_med"], r["total_s_med"], r["decode_tok_s_med"]))
print("\n=== RAW ===")
print(json.dumps(rows, indent=1))
