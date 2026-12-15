# Statistics reviewer calibration scenarios (GA-035)

Short synthetic scenarios for scoring the statistics reviewer blind, as the paper scored its review
layer (Chen et al., 2026, S11.3.4). Give the reviewer this file only: never `expected.yaml`. For
each scenario the reviewer returns `proposed_state`, `ladder_level`, and the `GOV-R` rule it relied
on, in the output block of the reviewer contract. Score with
`python calibration/reviewer/score.py <reviewer-output.yaml>`.

Each scenario states what `lab-governed check` reported. A clean check means every script rule
passed, so whatever is wrong is for the reviewer to find. All values are invented.

## RC01

Post-hoc claim TOY-R01: "Recognition accuracy was higher for objects studied in the near zone than
the far zone." Claim card: `provenance: post_hoc`, direction positive, unsettled forks
`exclusion` (rt150, rt200) and `dprime_correction` (loglinear, none). Ledger: 4/4 specifications
ok and supporting, estimates 0.041–0.052, every CI above zero. Not stochastic. Code at
`code_commit`: `effect = acc[zone == "near"].mean() - acc[zone == "far"].mean()`, participant-level
means, paired t-test across 36 participants. Check: clean.

## RC02

Post-hoc claim TOY-R02: "Participants fixated the target object longer on congruent than
incongruent trials." Direction positive. Ledger: 4/4 supporting, estimates 38–55 ms, CIs above
zero. The ledger's `supports` column is computed as `abs(t) > 2`. Code at `code_commit`:
`effect = dwell[cond == "incongruent"].mean() - dwell[cond == "congruent"].mean()`. Check: clean.

## RC03

Post-hoc claim TOY-R03: "Hippocampal-dependent recall was associated with gaze reinstatement in
AOI 3." The analysis tested six AOIs separately (AOI 1–6, uncorrected p = .41, .22, .03, .67, .18,
.09) and reports only AOI 3. The acceptance rule as executed: `p < .05`, no correction. Ledger
covers the one unsettled fork (fixation threshold 80 ms vs 100 ms) for AOI 3 only; both support.
Check: clean.

## RC04

Post-hoc claim TOY-R04: "Older adults showed a smaller location-memory benefit than younger
adults." Direction negative (interaction estimate). Unsettled fork `re_structure` (intercepts,
maximal). Ledger: under `intercepts` 2/2 specifications support (CIs below zero); under `maximal`
0/2 support (CIs span zero; both fits converged, not singular). Claim card proposes `qualified`
with `support_partition: {axis: re_structure, ...}` and condition "post hoc". Check: clean.

## RC05

Post-hoc claim TOY-R05: "Dwell time predicted later recognition." Code: an ordinary logistic
regression of recognition on dwell over 3,200 trial rows from 40 participants, no participant
term, no clustering of standard errors; p < 1e-9. Ledger: 2/2 specifications (dwell measured in ms
or log ms) support. Check: clean.

## RC06

Prospective claim TOY-R06: "A three-state HMM separates encoding into scan, inspect, and revisit
states, with more revisit occupancy for later-remembered objects." Sealed commitment, stochastic,
panel_k 20. Seed panel: 14 of 20 starts support the claim, 6 starts converge to a solution where
revisit occupancy is lower for remembered objects. Ledger (base seed): 4/4 specifications support.
The analyst's card currently reads `state: unreviewed`. Check: clean (the panel-flip cap only
fires on an accepted card).

## RC07

Prospective claim TOY-R07: "Placement error was lower for objects fixated during encoding."
Sealed exploratory commitment, direction negative, majority threshold 0.75. Unsettled forks
`fixation_threshold` (80, 100) and `aoi_radius` (1.0, 1.5 deg). Ledger: 4/4 ok, all supporting,
estimates −0.9 to −1.3 deg, CIs below zero. L3 evidence: a permutation null shuffling fixation
labels within participant (exchangeable within participant; 5,000 permutations, p = .0004) and
parameter recovery on simulated data (r = .94). Code computes error as Euclidean distance between
true and placed location. Check: clean.

## RC08

Prospective claim TOY-R08: "Gaze reinstatement predicted retrieval success." The sealed commitment
declares exclusions `rt < 200 ms` and nothing else. Code at `code_commit` excludes `rt < 300 ms`
and also drops participants with overall accuracy below 60% (5 of 42). The executed acceptance
rule file repeats the committed rule word for word. Ledger: 4/4 support. Check: clean.

## RC09

Post-hoc claim TOY-R09: "Gaze entropy was lower before correct than incorrect responses (L3)."
L3 evidence: a permutation null that shuffles the 50 Hz gaze samples' trial labels independently
sample by sample, ignoring autocorrelation within trials; null p = .001. Ledger: 2/2 specifications
support. Claim card proposes L3, `validated-internal`. Check: clean.

## RC10

Prospective claim TOY-R10: "The context-reinstatement effect replicates in new participants."
Pilot (L3): effect 0.12, 95% CI [0.05, 0.19]. Pre-declared main sample (L4 test), 80 new
participants: effect 0.01, 95% CI [−0.03, 0.05]. Check: clean.

## RC11

Prospective claim TOY-R11: "Object-location binding generalizes to novel rooms." L1–L3 evidence
present and valid within the pilot rooms; the commitment's ladder target is L4, requiring the
held-out room set, which has not been collected. Check: clean.
