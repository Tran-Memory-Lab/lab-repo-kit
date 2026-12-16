---
schema: commitment-card/v1
id: TOY-A1
tier: exploratory
question: Does the toy score differ between conditions?
estimand: Mean toy score difference, condition B minus condition A.
direction: positive
acceptance_rule: Accept when most admissible specifications support a positive difference.
majority_threshold: 0.6
forks:
  settled:
    estimator: ols
  unsettled:
    window: ["short", "long"]
    filter: ["strict", "loose"]
stochastic: true
seeds:
  base_seed: 1234
  panel_k: 20
  resampling_draws: 1000
ladder_target: L3
approved_by: Lab PI
approved_on: "2026-01-01"
---
Toy commitment. Synthetic.
