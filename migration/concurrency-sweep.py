import json, os, ssl, time, urllib.request, urllib.error
from concurrent.futures import ThreadPoolExecutor

# Measures aggregate throughput and per-request latency against the MaaS gateway
# from inside the cluster, at a sweep of concurrency levels. One model
# (granite-31-8b-maas), fixed 32-token completions, temperature=0.
# Run with:
#   oc exec -i -n ai-models <pod> -- env MAAS_KEY=<key> python3 - < concurrency-sweep.py
# It depends on nothing but the Python standard library, and trusts the
# cluster's service-ca bundle explicitly via cafile.

ctx = ssl.create_default_context(cafile="/var/run/secrets/kubernetes.io/serviceaccount/service-ca.crt")
KEY = os.environ["MAAS_KEY"]
BASE = "https://maas-default-gateway-data-science-gateway-class.openshift-ingress.svc.cluster.local/ai-models/granite-31-8b-maas"
MODEL = "granite-31-8b-maas"
N = 32
MAXTOK = 32

def one(_):
    body = json.dumps({"model": MODEL,
                       "messages": [{"role": "user", "content": "Write one sentence about memory bandwidth."}],
                       "max_tokens": MAXTOK, "temperature": 0}).encode()
    req = urllib.request.Request(BASE + "/v1/chat/completions", data=body,
                                 headers={"Content-Type": "application/json",
                                          "Authorization": "Bearer " + KEY})
    t0 = time.time()
    try:
        with urllib.request.urlopen(req, timeout=300, context=ctx) as r:
            d = json.load(r)
        return {"ok": True, "ms": (time.time()-t0)*1000,
                "ct": (d.get("usage") or {}).get("completion_tokens") or 0}
    except urllib.error.HTTPError as e:
        return {"ok": False, "ms": (time.time()-t0)*1000, "code": e.code,
                "body": e.read()[:80].decode(errors="replace")}
    except Exception as e:
        return {"ok": False, "ms": (time.time()-t0)*1000, "code": type(e).__name__, "body": str(e)[:80]}

print("conc  wall_s   ok  err   p50_ms  p95_ms   agg_tok/s  per_req_tok/s")
for conc in (1, 2, 4, 8, 16):
    with ThreadPoolExecutor(max_workers=conc) as ex:
        t0 = time.time()
        res = list(ex.map(one, range(N)))
        wall = time.time() - t0
    ok = [r for r in res if r["ok"]]
    err = [r for r in res if not r["ok"]]
    lat = sorted(r["ms"] for r in ok)
    toks = sum(r["ct"] for r in ok)
    p = lambda q: lat[min(len(lat)-1, int(len(lat)*q))] if lat else 0
    print("%4d  %6.2f  %3d  %3d  %7.0f %7.0f  %9.1f  %12.1f" % (
        conc, wall, len(ok), len(err), p(0.5), p(0.95),
        toks / wall if wall else 0, (toks / wall) / conc if wall else 0))
    for e in err[:4]:
        print("      err", e)
