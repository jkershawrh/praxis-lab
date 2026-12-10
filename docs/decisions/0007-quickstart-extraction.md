# ADR 0007: Keep the Track 1 quickstart in its own repository

## Status

Accepted

Supersedes ADR 0005, which published the quickstart and the progressive lab
from one source repository.

## Context

Track 1 is the only material a customer evaluation needs. The progressive lab
adds Tracks 2–3, the RHPDS deployment overlay, Showroom narration, and
governance previews. Keeping both in one repository meant every quickstart
reader walked through manifests, tests, and documentation for capabilities they
would never run, and every lab change risked the quickstart's release gates.

ADR 0005 anticipated exactly this cost: it required three quickstarts plus three
labs to be avoided by a shared repository, and it named extraction as the escape
hatch once learner demand and maintenance ownership justified it.

## Decision

The Track 1 quickstart is published from its own repository,
`quickstart-praxis-ai-gateway`. It contains only:

- the base Kustomize overlay with the deterministic UBI mock backend;
- polyglot Java, Python, and TypeScript clients;
- the learner UI;
- Track 1 red/green automation and the sanitized evidence collector;
- Track 1 documentation, features, tests, and its own decision records.

This repository keeps Tracks 1–3 and the RHPDS/demo-platform deployment overlay,
and it retains its own copy of Track 1 so the lab remains independently
executable and instructor-led.

## Consequences

- This repository remains the authority for later-track capability evidence;
  the quickstart must not publish those claims.
- Track 1 material is duplicated deliberately. A Praxis version or
  configuration change must be validated and recorded in both repositories.
- Neither repository depends on the other at build, test, or run time.
- ADR 0003 and ADR 0006 continue to describe this lab's composition and UI
  boundary, not the quickstart's.
