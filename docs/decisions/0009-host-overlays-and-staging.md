# ADR 0009: One repository, one overlay per host

## Status

Accepted. Extends ADR 0007, which split the Track 1 quickstart into its own
repository.

## Context

ADR 0007 set the test for splitting a repository: a different **audience** with
a different **release gate**, plus no build, test, or run-time dependency in
either direction. Track 1 passed it. It also accepted deliberate duplication and
required changes to be validated in both places.

The demo raised the same question from a different direction. Its most valuable
configuration — the CPU model's OpenMP binding (`0-47`) and raised CPU limit
(48) — was true only of one machine, and for a day it existed **only in cluster
state**. The committed model manifests described the untuned config. A second
environment, staging, forced the question: does environment-specific config get
a repository of its own?

It fails 0007's test on every axis. Same audience, same cadence, same tests, and
the measurements that justify the tuning live in this repository. Splitting would
put the config and its only evidence in different places — the exact condition
that produced the drift.

## Decision

This repository stays the single source of truth for the demo and the lab.

- Host-specific configuration is an **overlay**, not a repository:
  `demo/install/overlays/<host>/`.
- The base layer may not contain a node name, a core range, an accelerator
  count, a registry host, or a mutable image tag.
- An overlay may not change an image digest or a model's arguments. A change
  that crosses that line is a design change, not an environment tweak.
- A new environment is a new overlay. Staging does not fork the repository.
- Host facts (node names, NUMA maps, card counts) are committed **because the
  repository is private**. If it becomes public, those move out — as data, not
  as code.
- Credentials are never committed, private repository or not. The MaaS key is a
  Secret created out of band, per environment.

## Consequences

- Every host's overlay must be re-derived from that host's NUMA layout. Applying
  `rhgaudi3s2`'s overlay elsewhere pins threads to cores that may not exist or
  belong to another NUMA node. `host-facts.md` says so at the point of use.
- Image digests are cluster-local (the gateway and shim are built into the
  cluster's own registry), so a staging cluster changes two lines of the overlay
  rather than inheriting a working one. That is honest: the digest is not
  portable, and pretending otherwise would fail at pull time.
- Drift is detectable: `oc diff -k demo/install/overlays/<host>` empty means the
  cluster and this repository agree.
- `demo/load/cpu-tune.sh` keeps its role for mid-experiment apply/revert; the
  overlay is what a rebuild uses.

## What would change this

Split the overlays out when they stop being 2–3 and become a fleet — that is, when
the environment set has its own owner and its own release cadence. That is 0007's
test again, applied to a different audience. Nothing about the current shape
meets it.
