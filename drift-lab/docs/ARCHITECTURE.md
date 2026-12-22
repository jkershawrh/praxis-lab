# Architecture — Drift Lab

```mermaid
flowchart LR
  Caller --> "drift-canary" --> "semantic-routing" --> Backend
```

Re-export: npx @mermaid-js/mermaid-cli -i docs/ARCHITECTURE.md -o docs/images/architecture.svg
