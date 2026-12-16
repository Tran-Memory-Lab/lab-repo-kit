# Governed analysis: cards, run bundles, and rules

Contract for `lab-governed`, the deterministic checker behind the Tran Memory Lab Governed Analysis
Workflow (adapted from Chen, Lu, …, & Poldrack, 2026, arXiv:2608.19902). Decision references
(`GA-0NN`, `BC-0NN`) point to the lab's decision logs. Rules and their lifecycle are listed in
`src/lab_repo_kit/governance/registry.yaml`; the calibration cases that prove each rule fails closed
are in `calibration/` (see `calibration/README.md`).

## Repository layout (GA-014, GA-031)

```
governance/
  commitments/<ID>.md        # one per analysis; immutable once sealed (prospective only)
  claims/<ID>.md             # one per claim; state changes over time
  bundles/<run_id>/          # one per run; bundle_manifest.json plus the files it lists
```

IDs match `^[A-Z][A-Z0-9]*-[A-Z0-9]+$` (for example `TOY-A1`, `SPAN-C03`), and a card's file stem
equals its `id`. Cards are Markdown with YAML frontmatter between `---` lines (GA-018); the body
is free prose.

## Commitment card (`schema: commitment-card/v1`)

| Field | Type | Meaning |
|---|---|---|
| `schema` | `commitment-card/v1` | |
| `id` | ID | |
| `tier` | `exploratory` \| `confirmatory` | |
| `question` | string | |
| `estimand` | string | |
| `direction` | `positive` \| `negative` \| `nonzero` | predicted sign of the estimate |
| `acceptance_rule` | string | the rule as committed |
| `majority_threshold` | number, 0.5 < x <= 1 | share of admissible specifications that must support the claim for `accepted` (Table 2) |
| `forks.settled` | mapping name -> value | fixed analysis choices |
| `forks.unsettled` | mapping non-empty string name -> list of >= 2 distinct string levels | choices with no settled default; a multiverse runs over them (GA-009) |
| `stochastic` | bool | estimates depend on seeds, starts, or resampling |
| `seeds.base_seed` | int | pre-declared base seed (BC-013) |
| `seeds.panel_k` | int | seed/start panel size; >= 20 when `stochastic` (BC-013/039) |
| `seeds.resampling_draws` | int, optional | >= 1000 when present |
| `ladder_target` | `L0`..`L5` | |
| `approved_by`, `approved_on` | string, ISO date | the human who approved the commitment (GA-004) |

`forks.settled` and `forks.unsettled` may be empty mappings. `seeds` is required when `stochastic`
is true. Fork levels are written as strings.

## Claim card (`schema: claim-card/v1`)

| Field | Type | Meaning |
|---|---|---|
| `schema` | `claim-card/v1` | |
| `id` | ID | |
| `claim_text` | string | |
| `provenance` | `prospective` \| `post_hoc` | GA-005 |
| `commitment` | ID or null | required when prospective; null when post hoc |
| `seal` | `{commit: <40-hex>, sha256: <64-hex>}` | required when `commitment` is set (GA-032) |
| `bundles` | non-empty list of run_ids | |
| `analyst` | `{agent: str, family: str}` | the agent or person who ran the analysis |
| `reviewer` | `{agent: str, family: str, same_family_reason?: str}` or null | required unless `state: unreviewed` |
| `state` | `unreviewed` \| `accepted` \| `qualified` \| `revised` \| `blocked` \| `rejected` \| `deferred` | GA-005; `unreviewed` until the reviewer assigns one |
| `ladder_level` | `L0`..`L5` | highest level the claim states it passed (GA-006) |
| `allowed_language` | `executable` \| `exploratory` \| `condition-qualified` \| `validated-internal` \| `generalization` | wording ceiling |
| `conditions` | list of strings | named conditions for `qualified` |
| `support_partition` | `{axis: str, levels: {level: str}}` or null | GA-005 partition note |
| `approval` | `{by: str, on: ISO date}` or null | required for `accepted`/`qualified` (GA-004) |
| `overrides` | list of `{rule, by, on, reason}` | human overrides of BLOCK rules (GA-008) |
| `post_release_errors` | list of `{id, status: open\|resolved, note}` | BC-058 |
| `history` | non-empty list of `{state, by, on, note?}` | append-only; `by` is `analyst`, `reviewer`, or `human` |

Post-hoc claims have no commitment card, so they declare their own analysis facts: `direction`,
`forks.unsettled` (mapping, may be empty), and `stochastic` (bool), with the same meanings as on a
commitment card, plus `seeds` when stochastic. For prospective claims these fields are read from
the commitment card and must not appear on the claim card.

Ladder-to-language ceiling (GA-006, paper S10.4): `L0` -> `executable`, `L1` -> `exploratory`,
`L2` -> `condition-qualified`, `L3` -> `validated-internal`, `L4` and `L5` -> `generalization`.
Ranks: executable 0, exploratory 1, condition-qualified 2, validated-internal 3, generalization 4.

## Run bundle (`governance/bundles/<run_id>/bundle_manifest.json`, GA-017)

JSON object. Paths are relative to the bundle directory.

| Key | Type | Meaning |
|---|---|---|
| `schema` | `run-bundle/v1` | |
| `run_id` | string | equals the directory name |
| `commitment` | ID or null | equals the claim's `commitment` |
| `seal` | `{commit, sha256}` or null | equals the claim's `seal` when set |
| `code_commit` | 40-hex | commit the analysis ran from |
| `seed` | int | base seed actually used (must equal `seeds.base_seed` when declared) |
| `lockfile` | `{path, sha256}` | `uv.lock` or `renv.lock` snapshot |
| `session_info` | path | |
| `logs` | non-empty list of paths | |
| `acceptance_rule_executed` | path | the acceptance rule as it actually ran |
| `outputs` | non-empty list of `{path, sha256}` | |
| `failed_branches` | list of `{spec_id, error}` | present even when empty |
| `specification_ledger` | path or null | the multiverse ledger; required as GOV-006 states |
| `seed_panel` | `{k: int, file: path}` or null | required when stochastic |
| `ladder_evidence` | mapping `L1`..`L5` -> list of paths | evidence for each level passed |

SHA-256 values are lowercase 64-hex digests of the file bytes. The `lab-quality-guard` bundle
checks (`LQ-GA17-001..003`: no fast-CI or smoke bundles, seed metadata, LLM-instrument cache
hashes) also apply.

**Specification ledger** (CSV, header row): `spec_id`, one column per unsettled fork, `estimate`,
`ci_low`, `ci_high`, `supports` (`true`/`false`), `status` (`ok`/`failed`). Admissible rows are
`status == ok`, and their `estimate`, `ci_low`, and `ci_high` are finite numbers with
`ci_low <= ci_high`. No header column repeats. Each `spec_id` appears once, and there is one
admissible row per specification (GOV-006); with no unsettled forks there is one specification, so
at most one admissible row. Every row with `status == failed` has a matching `failed_branches` entry. No
row has more fields than the header.

**Seed panel** (CSV, header row, no repeated column): `seed` (an integer of at most 19 digits, each one distinct), `estimate` (a finite
number), `supports` (`true`/`false`); one row per seed or start.

## Seal (GA-007, GA-032)

The seal of commitment card `C` is `{commit, sha256}`: `commit` is the commit that first added
`governance/commitments/C.md`, and `sha256` is the SHA-256 of that file's bytes after converting
CRLF to LF. `lab-governed seal <path>` prints both, hashing the card as first committed, and warns
when the working copy differs. A commitment deleted and re-added under the same ID keeps its first
seal, so the rewrite fails GOV-003; a changed commitment is a successor with a new ID.

## Rules

A BLOCK rule fails closed: any finding makes `lab-governed check` exit 1. A finding is suppressed
only by a matching `overrides` entry on the claim card with non-empty `by`, `on`, and `reason`,
where `by` is neither the analyst's nor the reviewer's agent (agent names compare without regard to
case or surrounding spaces); an incomplete override suppresses nothing and is not itself a finding.
`GOV-001`, `GOV-010`, and `GOV-012` cannot be overridden. Nor can a finding that other rules depend
on: a prospective claim's missing or unknown commitment and a missing bundle (`GOV-002`), and a
missing, unreadable, or malformed specification ledger or seed panel, a failed ledger row without
a `failed_branches` entry, a malformed `code_commit`, or a bundle the `LQ-GA17` checks cannot
read (`GOV-009`). An override of one rule never
switches off another. A bundle finding is suppressed only when every claim citing that bundle
overrides the rule.

- **GOV-001 Card schema (GA-018, GA-031).** Every card has the required fields with the types and
  values above, and its file stem equals `id`; a card that repeats a key fails (a reader and the
  checker must see the same value). Every manifest is a JSON object, with no repeated key, with a known
  `schema` and a `run_id` equal to its directory name, and each key it has carries the type above
  (a missing manifest key is GOV-009). Conditional requirements that a later rule names (the seal,
  the reviewer, the approval, a prospective claim's commitment) belong to that rule. A repository
  without `governance/claims/` fails; an empty `governance/claims/` passes, with nothing to check.
  When a claim, its commitment, or one of its bundles fails
  this rule, the later rules are not run for that claim.
- **GOV-002 Links (GA-014).** Claim IDs are unique (a card's `id` must equal its file name under
  GOV-001, and cards are looked up by file name, so a mis-named copy never displaces a card). A prospective claim names a commitment that
  exists; a post-hoc claim has `commitment: null`. Every listed bundle exists, and each bundle's
  `commitment` equals the claim's.
- **GOV-003 Seal intact (GA-007, GA-032).** For a claim with a commitment: the current commitment
  file's normalized SHA-256 equals `seal.sha256`; when the repository is inside a git work tree
  (at its root or in a subdirectory), `seal.commit` is the commit
  that first added the file, the file's content at that commit hashes to `seal.sha256`, and `seal.commit`
  is an ancestor of (or equal to) each bundle's `code_commit`; each bundle's `seal` equals the
  claim's. Outside any git work tree, only the hash comparisons run, and `check` prints a note.
- **GOV-004 Post-hoc cap (GA-013).** A `post_hoc` claim is never `accepted`, and when `qualified`
  its `conditions` include an entry containing "post hoc" (case-insensitive).
- **GOV-005 Ladder ceiling (GA-006).** For `ladder_level` `Lk` (k >= 1), every level `L1`..`Lk` has
  at least one evidence path in the `ladder_evidence` of the claim's bundles, and every listed
  path is an existing file (a directory is not evidence). This rule runs even when the claim's
  commitment cannot be resolved. `allowed_language` does not rank above the ceiling for `ladder_level`.
- **GOV-006 Multiverse (GA-009).** At any ladder level, each admissible ledger row across the
  claim's bundles uses only declared fork levels, and no two admissible rows share a fork
  combination (with no unsettled forks, at most one admissible row); these findings cannot be overridden, because GOV-007
  counts the rows. When the claim has unsettled forks and `ladder_level` >= `L2`,
  some bundle has a `specification_ledger` whose columns include every unsettled fork and whose
  rows cover every combination of the declared levels.
- **GOV-007 Table 2 state rule (GA-005).** Using the rows of the claim's bundles' specification
  ledgers (a bundle with no ledger counts as one admissible row only if it has no unsettled forks,
  and then `accepted` cannot be checked against a ledger and passes this rule; with unsettled
  forks, or with a declared ledger, and no admissible row in a usable ledger, `accepted` fails):
  `accepted` requires that the share of admissible rows with `supports == true` is at least
  `majority_threshold` (a post-hoc claim, which declares no threshold and is `accepted` only under
  a GOV-004 override, needs a strict majority), and that no admissible row reverses the declared direction (`positive`:
  `ci_high < 0`; `negative`: `ci_low > 0`; `nonzero`: one admissible row has `ci_low > 0` and another has `ci_high < 0`, so the specifications disagree on the sign).
  For any state, when some unsettled fork has one level where every admissible row supports and
  another where none does (levels with no admissible rows count as neither), the claim records
  `support_partition` with one such fork as `axis`. Failed rows count only for `failed_branches`.
- **GOV-008 Seed panel (GA-005, BC-013, BC-039).** Whenever `seeds` is declared (stochastic or
  not), `seeds.resampling_draws`, when present, is >= 1000, and each bundle `seed` equals
  `seeds.base_seed`. When the analysis is stochastic, a bundle has a `seed_panel` with `k >= 20`
  whose file has exactly `k` rows. When the panel's
  rows disagree on `supports` or on the sign of `estimate`, the claim is not `accepted` (it stays
  `qualified`, `blocked`, or another non-accepted state).
- **GOV-009 Bundle completeness and hashes (GA-017).** Every required manifest key is present;
  every path is relative, has no `..` segment, and stays inside the bundle directory (a path that climbs out and back in breaks when the bundle is copied or renamed); `code_commit` is 40-hex; a named
  `specification_ledger` or `seed_panel` file exists, has its required columns, and has valid
  cells (see the ledger and panel formats above); `lockfile`, `session_info`, `logs`, `acceptance_rule_executed`, and
  `outputs` files exist; `lockfile.sha256` and each output `sha256` match the file bytes; each
  failed ledger row has a `failed_branches` entry; the `LQ-GA17-001..003` checks pass (a bundle
  those checks cannot read, such as one naming a path with a NUL byte, is a finding, not a crash).
- **GOV-010 Approval and independence (GA-004, GA-021, GA-034).** Unless `unreviewed`, the claim
  has a `reviewer` whose `agent` differs from the analyst's; when the families match (agent and
  family names compare without regard to case or surrounding spaces),
  `same_family_reason` is non-empty. The last `history` entry's `state` equals `state`, and its
  `by` is `reviewer` or `human` (the analyst never sets a state other than `unreviewed`).
  `accepted` and `qualified` need an `approval` with non-empty `by` (neither the analyst's nor the
  reviewer's agent) and an ISO date in `on`.
- **GOV-011 Post-release demotion (BC-058).** A claim with any `post_release_errors` entry whose
  `status` is `open` is not `accepted` or `qualified`.
- **GOV-012 Claim parity (GA-010, GA-019; report-only).** `lab-governed parity <repo> <source>...`
  reads manuscript, slide, or abstract sources. A claim marker is a comment of the form
  `% claim: ID`, `// claim: ID`, `# claim: ID`, or `<!-- claim: ID -->`; the ID is read whole
(letters, digits, `_`, and inner `-` or `.`), so an ID that extends a real one or uses the wrong
case is reported as having no card. The repository must hold `governance/claims/`. The checked wording is the
  text of the marker's line before the comment, or, if that is empty, the text after it, or, if
  that is empty too, the nearest preceding
  line that holds text other than markers, with any markers removed (so stacked markers all check
the same sentence). Findings: the ID has no claim card; the claim's state is not `accepted` or
  `qualified`; the wording uses a term above the claim's `allowed_language` (lexicon below); a
  `post_hoc` claim's wording uses confirmatory framing. Exit 1 means findings exist; they are
  reported, not enforced.

Claim-parity lexicon (case-insensitive whole words; `*` is a suffix wildcard):

| Terms | Lowest allowed language |
|---|---|
| `proves`, `proven`, `causes`, `causal`, `mechanism*`, `definitively` | never allowed |
| `generaliz*`, `replicat*`, `biomarker*`, `universal*`, `externally valid*` | `generalization` |
| `validated`, `confirms`, `confirmed`, `establishes`, `demonstrates` | `validated-internal` |
| `robust*`, `reliabl*`, `consistent across` | `condition-qualified` |
| post-hoc only: `as predicted`, `as hypothesized`, `as hypothesised`, `preregistered`, `pre-registered`, `confirmatory` | never allowed for `post_hoc` |

The lexicon is a coarse screen. It catches the paper's calibration-table overclaims (S8.5); the
reviewer and the human reading the report catch the rest.

## Commands

- `lab-governed check <repo>`: run GOV-001..011; print findings as `CODE path: message`; exit 0 if
  none, 1 if any, 2 on usage error.
- `lab-governed state <repo>`: print the claim-state table (ID, provenance, state, ladder level,
  allowed language, conditions, partition, open findings). Exit codes as `check`.
- `lab-governed parity <repo> <source>...`: GOV-012.
- `lab-governed seal <commitment.md>`: print the normalized SHA-256 and, inside git, the adding
  commit.
- `lab-governed hash <file>...`: print SHA-256 of each file, for bundle manifests.
- `lab-governed index --repo NAME=PATH ... [--out FILE]`: write the vault claim index (GA-036).
  A path that is not a directory is a usage error (exit 2) and writes nothing. A bundle's findings
  are listed against every claim that cites it; repository-level findings get their own line.
