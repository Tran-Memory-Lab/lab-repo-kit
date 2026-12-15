---
schema: claim-card/v1
id: TOY-C01
claim_text: The toy score is higher in condition B across the declared specifications.
provenance: prospective
commitment: TOY-A1
seal:
  commit: "{{commit:1}}"
  sha256: "{{seal_sha256:governance/commitments/TOY-A1.md}}"
bundles: [run-01]
analyst: {agent: analyst-bot, family: alpha}
reviewer: {agent: reviewer-bot, family: beta}
state: qualified
ladder_level: L3
allowed_language: condition-qualified
conditions: ["Supported only in the short window"]
support_partition:
  axis: filter
  levels: {strict: supported, loose: unsupported}
approval: {by: Lab PI, on: "2026-01-02"}
overrides: []
post_release_errors: []
history:
  - {state: unreviewed, by: analyst, on: "2026-01-01"}
  - {state: qualified, by: reviewer, on: "2026-01-02"}
---
Toy claim. Synthetic.
