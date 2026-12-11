# Semantic HTTP Selector — Test Run

Date: 2026-12-11
Host: macOS, `/dev/disk3s1` mounted at `/System/Volumes/Data`, APFS 460 GiB

## Outcome

**All 12 tests passed.**

```
test result: ok. 12 passed; 0 failed; 0 ignored; 0 measured; 1898 filtered out; finished in 0.02s
```

## 1. Free-space remediation

The host had **3.0 GiB** free at start (100% capacity). The previous test run had
failed with `No space left on device` while creating a rmeta temp dir under
`/src/target/debug/deps/`, which is a disk-space failure, not a code failure.

### Free space before/after

| Point | `/System/Volumes/Data` avail |
|---|---|
| Before anything | **3.0 GiB** (100% capacity) |
| After `podman system prune -af --volumes` | 4.0 GiB |
| After cache deletion (step b) | 21 GiB |
| After removing stale `target/` | 26 GiB |
| **After the test run** | **23 GiB** |

Podman VM (`/var` inside the machine) before: `100G total, 72G used, 29G avail (72%)`
Podman VM after prune: `100G total, 23G used, 77G avail (24%)`
Podman VM after test run: `100G total, 24G used, 76G avail (24%)`

### a) Podman prune

```
/opt/podman/bin/podman system prune -af --volumes
```

Output tail:

```
Deleted Networks
are-ledger-quickstart_default
praxis-audit_default
Total reclaimed space: 1.409TB
```

The 1.409 TB was reclaimed **inside the podman VM** (VM /var went 72G used → 23G used).
Only ~1.0 GiB reached the host, because the VM disk is a sparse 100 GiB `.raw` image and
macOS/APFS returns the freed blocks lazily. No attempt was made to compact or delete the
`.raw` file (hard-forbidden).

### b) Regenerable caches deleted

Each size measured with `du -sh` **before** deletion.

| Target | Size freed |
|---|---|
| `~/Library/Caches/*` (ShipIt updaters, Google, python, claude/anthropic, ms-playwright, pip, Codex, orca-updater, Firefox, pnpm, ollama, YoWASP, go-build, node-gyp, …) | 7.1 GiB |
| `~/.cache/*` (huggingface 5.5G, codex-runtimes 1.2G, uv 1.1G, puppeteer 582M, pre-commit 480M, opencode-enmaas 223M, …) | 9.3 GiB |
| `~/.npm/_cacache` | 689 MiB |
| `~/.cargo/registry/cache` | 292 MiB |
| `~/.m2/repository` | 290 MiB |
| `~/Library/Developer/Xcode/DerivedData` | 217 MiB |
| `~/go/pkg/mod/cache` | 9.2 MiB |
| `~/Library/Developer/CoreSimulator/Caches` | 0 B (already empty) |
| `~/.gradle/caches` | absent (not installed) |

Subtotal ≈ **17.5 GiB**. Deletion used explicit absolute paths
(`find "$DIR" -mindepth 1 -maxdepth 1 -exec rm -rf {} +`); no bare wildcard was ever
expanded against `$HOME`.

Old opencode shell logs: `~/.local/share/opencode/shell` is only 3.8 MiB and contained
**zero** `.out` files, so nothing was deleted there.

### c) Stale build output

`/private/var/folders/.../opencode/praxis-test/target` was **8.9 GiB** of leftover build
artifacts from the failed run. Pure regenerable output — removed, freeing 8.9 GiB
(21 GiB → 26 GiB). This, not the caches, is what pushed the host past the ~25 GiB goal.

### Deliberately NOT deleted (reported, not removed)

- `~/Documents` — **143 GiB**, user data (contains this lab repo). Forbidden.
- `~/Pictures` 7.8 GiB, `~/Downloads` 4.6 GiB — user data.
- `~/Library/Containers`, `~/Library/Application Support` — forbidden by instruction.
- `~/Library/Developer/CoreSimulator` — **2.7 GiB** of iOS Simulator *device* state
  (not a cache; holds live simulator app data). Skipped as probable user data.
- `~/.rustup` — **4.3 GiB** of Rust toolchains. Not a cache; deleting would break host
  Rust builds.
- `~/.local/share/containers/podman/machine/applehv/podman-machine-default-arm64.raw` —
  100 GiB sparse VM disk. `*.raw` is hard-forbidden. VM compaction was not attempted.
- `~/.kube`, `~/.ssh`, `~/.config`, any git repo, `/Applications` — untouched.

## 2. Pre-run verification

```
$ grep -c '#\[test\]' filters/src/inference/semantic_http_selector.rs
12

$ grep -n NEITHER filters/src/inference/semantic_http_selector.rs
387:            resolve_model(&mapping, "fallback", Some("NEITHER")),
```

Confirmed: 12 tests, and the patch's `NEITHER` sentinel is present at line 387.

## 3. Exact test command

Run from `/private/var/folders/qh/kgyp2lln3nb8t1rt2yc1rr4w0000gn/T/opencode/praxis-test`:

```sh
podman run --rm -v "$PWD:/src:z" -w /src -e RUSTFLAGS="-C target-feature=-crt-static" \
  docker.io/library/rust:1.100-alpine3.24 sh -c \
  'apk add --no-cache musl-dev openssl-dev pkgconf cmake make g++ libssl3 libcrypto3 >/dev/null && \
   cargo test -p praxis-ai-filters --features semantic-http-selector --lib -- semantic_http_selector 2>&1 | tail -40'
```

(`podman` at `/opt/podman/bin/podman`.) Build finished in **28m 39s**.

## 4. Literal cargo output tail

```
   Compiling hyper-util v0.1.21
   Compiling rand v0.9.5
   Compiling praxis-ai-store v0.14.0 (/src/store)
   Compiling aws-smithy-http v0.64.3
   Compiling aws-credential-types v1.3.1
   Compiling rand_xoshiro v0.7.0
   Compiling yasna v0.6.0
   Compiling assert-json-diff v2.0.2
   Compiling ordered-float v5.5.0
   Compiling hashbrown v0.16.1
   Compiling sketches-ddsketch v0.3.1
   Compiling hex v0.4.3
   Compiling ryu-js v1.0.3
   Compiling serde_json_canonicalizer v0.4.1
   Compiling aws-sigv4 v1.6.6
   Compiling metrics-util v0.20.4
   Compiling praxis-ai-apis v0.14.0 (/src/apis)
   Compiling wiremock v0.6.5
   Compiling rcgen v0.14.12
   Compiling tempfile v3.27.0
   Compiling praxis-ai-filters v0.14.0 (/src/filters)
    Finished `test` profile [unoptimized + debuginfo] target(s) in 28m 39s
     Running unittests src/lib.rs (target/debug/deps/praxis_ai_filters-fbeec9521217f63f)

running 12 tests
test inference::semantic_http_selector::tests::empty_mapping_sends_every_label_to_default ... ok
test inference::semantic_http_selector::tests::mapping_of_unset_is_empty ... ok
test inference::semantic_http_selector::tests::label_matches_are_case_insensitive ... ok
test inference::semantic_http_selector::tests::allow_private_requires_an_explicit_affirmative ... ok
test inference::semantic_http_selector::tests::missing_label_uses_default ... ok
test inference::semantic_http_selector::tests::timeout_accepts_milliseconds_and_seconds ... ok
test inference::semantic_http_selector::tests::timeout_defaults_when_absent_zero_or_invalid ... ok
test inference::semantic_http_selector::tests::mapping_parses_pairs_and_trims ... ok
test inference::semantic_http_selector::tests::unrecognised_label_uses_else_entry ... ok
test inference::semantic_http_selector::tests::mapping_later_entry_wins_case_insensitively ... ok
test inference::semantic_http_selector::tests::mapping_skips_malformed_and_empty_entries ... ok
test inference::semantic_http_selector::tests::unrecognised_label_without_else_uses_default ... ok

test result: ok. 12 passed; 0 failed; 0 ignored; 0 measured; 1898 filtered out; finished in 0.02s
```

## 5. Per-test results

| # | Test | Result |
|---|---|---|
| 1 | `empty_mapping_sends_every_label_to_default` | ok |
| 2 | `mapping_of_unset_is_empty` | ok |
| 3 | `label_matches_are_case_insensitive` | ok |
| 4 | `allow_private_requires_an_explicit_affirmative` | ok |
| 5 | `missing_label_uses_default` | ok |
| 6 | `timeout_accepts_milliseconds_and_seconds` | ok |
| 7 | `timeout_defaults_when_absent_zero_or_invalid` | ok |
| 8 | `mapping_parses_pairs_and_trims` | ok |
| 9 | `unrecognised_label_uses_else_entry` | ok |
| 10 | `mapping_later_entry_wins_case_insensitively` | ok |
| 11 | `mapping_skips_malformed_and_empty_entries` | ok |
| 12 | `unrecognised_label_without_else_uses_default` | ok |

No failures, no ignores. 1898 other tests in the crate were filtered out by the
`semantic_http_selector` filter, as expected.

## Notes

- No retry was needed: the first containerized run succeeded after space was freed.
- No overlay `input/output error` occurred, so `podman machine stop/start` was not needed.
- The successful build wrote 5.1 GiB into `target/`, leaving the host at **23 GiB** free.
  That `target/` can be deleted again with `rm -rf target` at any time.
