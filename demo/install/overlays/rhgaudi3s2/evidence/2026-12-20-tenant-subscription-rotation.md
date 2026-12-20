# Per-tenant MaaS subscription and key rotation, 2026-12-20

The factory tenant (`qs-factory`) no longer shares a budget with the demo
canary. This closes the last actionable piece of the review's H1 finding.

## What changed

| Object | Change |
|---|---|
| `MaaSSubscription/maas-quickstart-tenant` | new: 10M tokens/hour per model, priority 30, owner `maas-users` group + `kube:admin` — separate from `maas-unlimited` (100M/h, shared with the demo canary) |
| `qs-factory/secret/maas-api-key` | rotated to a key minted against the new subscription |
| key registry | **recorded this time**: id `c46ae7d9-aec5-40cf-8b2b-f857a4b698b5`, `expiresAt 2027-03-20T04:58:03Z` |

The consumers (semantic-router, token-cost-meter, key-broker) were rolled
and verified: inference through the tenant returns `200` on the new key.

## What this establishes

- The tenant's product work, the cross-lab endpoints, and any Flightpath
  seat traffic through them draw a **dedicated, bounded budget** — a
  workshop burst on the tenant no longer spends the demo's canary budget
  (STAGING's shared-quota caveat, now split).
- The key registry lesson is applied: the expiry is written down before
  the key can be forgotten. Renew before 2027-03-20.
- The demo (`agma-spike`) intentionally stays on `maas-unlimited` — the
  canary's budget behavior is documented in STAGING and unchanged.

## Operational debt, stated

Two keys minted during the rotation attempts (`qs-factory-tenant-key`,
`qs-factory-tenant-key-v2`) were lost to parser failures before their
values were captured. Their ids were not fully recorded, MaaS has no list
endpoint, so they cannot be deleted by id. Both are bound to the
`maas-quickstart-tenant` subscription (10M/h ceiling), `kube:admin`
identity, and expire **2027-03-20**. Risk: bounded and low; recorded so
the next key-hygiene pass knows they exist. The lesson for the mint
procedure: capture id and key in one parse, or don't mint.
