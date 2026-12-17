# Evidence: the idle-500 as seen from `qs-factory`, 2026-12-16

The tenant's runbook used to assert the idle 500 from `agma-spike`'s numbers,
which is an assumption about a different namespace with a different Praxis
Deployment. This is the material for the claim that `qs-factory` shows it too,
and for the two corrections that came out of it: the failure can repeat on the
immediate retry, and the CPU branch here ran slower than the earlier run.

No credential appears in this file. The probe sent no `Authorization` header at
all; the credential is injected by the Praxis pod from `secret/maas-api-key` and
never reached the client.

## What it ran against

| Fact | Value |
|---|---|
| Namespace | `qs-factory` |
| Path | workstation `curl` → `oc port-forward svc/praxis-single 8080` → Praxis → MaaS gateway → vLLM |
| Client request | `{"model":"client-sent-name", …}` — a name that is not a real model, so Praxis has to overwrite it |
| `max_tokens` | 16 |
| Gap | 105 s, one request at a time, no retry, no concurrency |
| Calls | 21: one warm-up, then 20 rounds |
| Window | 2026-12-16T23:52:54Z – 2026-12-17T00:28:27Z (~36 min) |
| Idle before start | ~3.5 h: nothing had called Praxis in this namespace since the 429 measurements earlier that evening |

The gap and the request size match `agma-spike`'s 2026-12-16 capture on purpose.
The difference that matters is that the earlier run had a warm-up and this one
counts its warm-up in the totals.

## Raw client lines

Verbatim from the probe log, with `oc port-forward`'s `Handling connection`
noise removed and nothing else changed. `http/time/bytes` is
`%{http_code} %{time_total} %{size_download}`.

```
ROUND warmup ts=23:52:54Z http/time/bytes=500 0.991327 23 model=NONE
  body(23 bytes): Internal Server Error.
ROUND 1    ts=23:54:40Z http/time/bytes=500 0.721552 23 model=NONE
  body(23 bytes): Internal Server Error.
ROUND 2    ts=23:56:27Z http/time/bytes=200 1.759642 673 model=qwen25-3b-maas
ROUND 3    ts=23:58:14Z http/time/bytes=200 1.701745 673 model=qwen25-3b-maas
ROUND 4    ts=00:00:00Z http/time/bytes=200 1.557913 673 model=qwen25-3b-maas
ROUND 5    ts=00:01:47Z http/time/bytes=200 1.451615 673 model=qwen25-3b-maas
ROUND 6    ts=00:03:33Z http/time/bytes=200 1.228011 673 model=qwen25-3b-maas
ROUND 7    ts=00:05:20Z http/time/bytes=200 1.817819 673 model=qwen25-3b-maas
ROUND 8    ts=00:07:07Z http/time/bytes=200 2.028575 673 model=qwen25-3b-maas
ROUND 9    ts=00:08:54Z http/time/bytes=200 1.927793 673 model=qwen25-3b-maas
ROUND 10   ts=00:10:41Z http/time/bytes=200 1.733644 673 model=qwen25-3b-maas
ROUND 11   ts=00:12:28Z http/time/bytes=200 1.496436 673 model=qwen25-3b-maas
ROUND 12   ts=00:14:14Z http/time/bytes=200 1.393455 673 model=qwen25-3b-maas
ROUND 13   ts=00:16:01Z http/time/bytes=200 1.510803 673 model=qwen25-3b-maas
ROUND 14   ts=00:17:47Z http/time/bytes=200 1.485564 673 model=qwen25-3b-maas
ROUND 15   ts=00:19:34Z http/time/bytes=200 1.392646 673 model=qwen25-3b-maas
ROUND 16   ts=00:21:21Z http/time/bytes=200 1.468081 673 model=qwen25-3b-maas
ROUND 17   ts=00:23:07Z http/time/bytes=200 1.514566 673 model=qwen25-3b-maas
ROUND 18   ts=00:24:54Z http/time/bytes=200 1.313571 673 model=qwen25-3b-maas
ROUND 19   ts=00:26:40Z http/time/bytes=200 1.714749 673 model=qwen25-3b-maas
ROUND 20   ts=00:28:27Z http/time/bytes=200 1.562152 673 model=qwen25-3b-maas
```

The first two calls also carried a 105 s gap between them — every call in the
run did — so "twice in a row" here means two consecutive probes, not two
back-to-back requests.

## What this establishes

- **`qs-factory` shows the idle-500.** 2 of 21 calls, both `500`, both 23 bytes
  `Internal Server Error.`, at 0.72 s and 0.99 s. Same shape as `agma-spike`'s
  capture, and same conclusion about the hop: the model never answered, the
  body came from the gateway, and nothing in the response names the cause.
- **A single retry is not a reliable workaround.** The runbook said "call once,
  ignore the result, then measure". Here the ignored call *and* the next one
  failed. Advice that survives both observations is "retry a couple of times",
  not "retry once".
- **105 s of idleness does not trigger it.** 19 consecutive gaps of 105 s
  produced no further failure, so nothing in this run supports a per-gap rate.
- **Latency on the CPU branch in this namespace is 1.23–2.03 s**, not the
  0.75–0.83 s recorded from the 9-request routing run earlier the same day
  (which also produced one 1.4 s call). The routing was identical — every
  success was `qwen25-3b-maas` and every body was 673 bytes — so this is load
  or scheduling on the shared CPU model, not a routing change. It is a reason to
  quote a range and never a single number.

## What this does not establish

- **The trigger.** Two failures at the head of a run and none in the following
  19 calls is consistent with `agma-spike`'s finding that idleness alone is not
  sufficient, and it says nothing about what breaks the auth call.
- **Any rate.** 2 in 21 is one run in one namespace. The honest statement is
  the range across all the captures: `agma-spike` has 5/20, 1/13, 0/14, 0/20
  and 0/64, and this namespace 2/21.
- **That a non-admin caller sees the same thing.** Every call in this run went
  through a key minted by `kube:admin`. See the warning in
  `../README.md`.
- **Anything about `spec.metrics.deep`.** Authorino's per-request counters are
  still disabled, so the failing RPC is still unobserved — this run adds
  client-side evidence only.
