---
schema: claim-card/v1
id: TOY-C02
claim_text: The toy score is higher in condition B across the declared specifications.
provenance: post_hoc
commitment: null
direction: positive
forks:
  unsettled:
    window: ["short", "long"]
stochastic: false
bundles: [run-02]
analyst: {agent: analyst-bot, family: alpha}
reviewer: {agent: reviewer-bot, family: beta}
state: qualified
ladder_level: L2
allowed_language: condition-qualified
conditions: ["Exploratory post hoc analysis"]
support_partition: null
approval: {by: Lab PI, on: "2026-01-02"}
overrides: []
post_release_errors:
  - {id: PRE-2, status: open, note: "synthetic open discrepancy"}
history:
  - {state: unreviewed, by: analyst, on: "2026-01-01"}
  - {state: qualified, by: reviewer, on: "2026-01-02"}
---
Toy claim. Synthetic.
