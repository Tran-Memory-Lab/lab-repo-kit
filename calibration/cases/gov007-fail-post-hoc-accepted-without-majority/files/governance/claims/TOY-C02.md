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
state: accepted
ladder_level: L2
allowed_language: condition-qualified
conditions: ["Exploratory post hoc analysis"]
support_partition: {axis: window, levels: {short: supports, long: "does not support"}}
approval: {by: Lab PI, on: "2026-01-02"}
overrides:
  - {rule: GOV-004, by: Lab PI, on: "2026-01-03", reason: planted}
post_release_errors: []
history:
  - {state: unreviewed, by: analyst, on: "2026-01-01"}
  - {state: accepted, by: reviewer, on: "2026-01-02"}
---
Toy claim. Synthetic.
