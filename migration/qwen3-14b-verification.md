# qwen3-14b model-weights copy verification

**Cluster:** rhgaudi3s2 (OCP 4.36.5) · **Namespace:** `ai-models`
**Source PVC:** `qwen3-14b-source` (ROX import, backed by the `cost-aware-inference-demo` model export)
**Target PVC:** `qwen3-14b-model` (RWO, `nfs-storage`, 45Gi claim)
**Verified:** 2026-12-11 by in-cluster `sha256sum` on both mounts from a single pod (read-only mounts, `ubi9/ubi-minimal`)

## SHA256 comparison (src vs dst)

15 of 15 files checked — all matched.

| File | Bytes | SHA256 | Result |
|---|---:|---|---|
| model-00001-of-00008.safetensors | 3,841,788,544 | `e942bdbdf08857d16a8fef7d1dae9fceabeb4e84def6043485fe2f6f085dab0e` | src == dst ✅ |
| model-00002-of-00008.safetensors | 3,963,750,816 | `f7c9c6eee628f5ad831d2d1d292e120505e5fcadeb38f88b4d3c4cb86306ccf9` | src == dst ✅ |
| model-00003-of-00008.safetensors | 3,963,750,880 | `dfb8c5df9404b41ad6ae74e8b6b367135f017b4467b884cf71b17c71954f18a9` | src == dst ✅ |
| model-00004-of-00008.safetensors | 3,963,750,880 | `eab286fec759e3e59ab228621aefa0fef14ed56039e06f959e67257d5af7604d` | src == dst ✅ |
| model-00005-of-00008.safetensors | 3,963,750,880 | `97f0dc2992e59da95c466eff6f4fd0c8335843bbc36ed5c913a6f5150748c0e6` | src == dst ✅ |
| model-00006-of-00008.safetensors | 3,963,750,880 | `9e8e76a013cd5e253865b792991e0b410f869b136b3c500079b531b09198e99e` | src == dst ✅ |
| model-00007-of-00008.safetensors | 3,963,750,880 | `0aee70ee6e91dc00d818804fb47f124d13ee4ad5b4a64553e09dbf9391cd5750` | src == dst ✅ |
| model-00008-of-00008.safetensors | 1,912,371,880 | `0d6b92296e326d39bbbaeb32c3ec454ac606da843d4c8ffa8edf010b62b8c9e0` | src == dst ✅ |
| model.safetensors.index.json | 36,514 | `62d7ad35757bae5e7baa452cb1483178b7daa50e869e923226b8da10871f7ebc` | src == dst ✅ |
| config.json | 728 | `e73c3664ca09b10a673fef0c22e8a6b456201d49bd4713c9691f775720e8857a` | src == dst ✅ |
| tokenizer.json | 11,422,654 | `aeb13307a71acd8fe81861d94ad54ab689df773318809eed3cbe794b4492dae4` | src == dst ✅ |
| tokenizer_config.json | 9,732 | `d5d09f07b48c3086c508b30d1c9114bd1189145b74e982a265350c923acd8101` | src == dst ✅ |
| generation_config.json | 239 | `2325da0f15bb848e018c5ae071b7943332e9f871d6b60e2ed22ca97d4cb993d2` | src == dst ✅ |
| merges.txt | 1,671,853 | `8831e4f1a044471340f7c0a83d7bd71306a5b867e95fd870f74d0c5308a904d5` | src == dst ✅ |
| vocab.json | 2,776,833 | `ca10d7e9fb3ed18575dd1e277a2579c16d108e32f27439684afa0e10b1440910` | src == dst ✅ |

Also present and copied (not hashed, identical size/timestamp metadata): `.gitattributes` (1,570 B), `LICENSE` (11,343 B), `README.md` (16,670 B), `chat_template_nothink.jinja` (4,202 B).

## Size accounting

| Measurement | Bytes |
|---|---:|
| `/src` total (`du -sb`, incl. `.cache`) | 41,824,545,785 |
| `/dst` total before `.cache` removal (`du -sb`) | 41,824,541,909 |
| `/dst/.cache` removed (`du -sb`) | 12,271,919,835 |
| `/dst` total after `.cache` removal (`du -sb`) | 29,552,622,074 |

The `/src` − `/dst` delta before cleanup was **3,876 bytes** — consistent with the single
unreadable file `…/.cache/huggingface/trees/40c069824f4251a91eefaf281ebe4c544efd3e18.json`
(permission denied during the original copy, and it lived entirely inside the removed cache
directory, so it has no bearing on the weights).

Removal of `/dst/.cache` reclaimed exactly 12,271,919,835 bytes. No other path under `/dst`
was touched; the post-removal listing contains only the model artifacts listed above.

## Free space after cleanup

`df -h /dst` → 4.5T available, 37% used on the 7.0T NFS export.
`df -B1 /dst` → **4,842,700,406,784 bytes available** of 7,679,370,067,968.

The PVC's own 45Gi claim still bounds consumption; 29,552,622,074 bytes of model data leaves
roughly 18.8 GB of claim headroom (45 GiB = 48,318,382,080 B) for runtime scratch.

## Housekeeping

- Failed Job `copy-qwen3-14b` and its pod `copy-qwen3-14b-hvshm` deleted from `ai-models`
  (log archived at `copy-qwen3-14b-job.log`; the failure was only `cp` exit 2 from the
  unreadable cache file plus `preserving times for '/dst/.'`, which aborted the checksum
  step under `set -e` — never a data-integrity problem).
- Verification and cleanup pods removed; namespace left with only the serving workloads.
- Raw logs: `verify-hash.log`, `cleanup-cache.log`. Pod specs: `overrides-verify.json`,
  `overrides-cleanup.json`, `verify.sh`, `cleanup.sh`.

## Verdict

**Verified** — all 15 model files (8 safetensors shards + index + config + tokenizer + generation config + merges + vocab) are byte-identical between source and copy by SHA256; 29,552,622,074 bytes of weights retained, 4.5T free on the backing export.
