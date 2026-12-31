# Changelog

## Unreleased

- New `lab-code-standards` (`lab_repo_kit.code_standards:main`) checks what a change adds against
  its base commit. It fails on:
  - a C# or Python function that is new, or newly made long, at more than 60 code lines, and one
    already over 60 that grew by more than 3 (`CS-LEN-001`);
  - 20 or more added code lines that repeat another place word for word (`CS-COPY-001`);
  - 40 or more lines, over the whole change, of added functions of at least 8 code lines that
    reword existing ones (`CS-COPY-002`); shorter ones are only hints.

  Long test functions and long R or JavaScript functions are only reported. Contract:
  `docs/code-standards.md`.
- `lab-install-githooks --with-code-standards` runs the check on each staged change. **It is off by
  default: without the option the generated hooks are the same as under v0.7.2.**
- `lab-check-vendored` also compares `.githooks/code_standards.py`, where installed, with the kit.
- New runtime dependency: `lizard>=1.26.2`, which measures function length.

## v0.7.2 — 2026-12-23

- `lab-raw-data-guard` flags the records that the lab's tasks write beside their trial CSVs:
  `*_session.json`, `*_trials.jsonl` and `battery_<32 hex digits>_manifest.json` (PR #30). It used
  to pass them anywhere outside a folder it already blocks. Files under `fixtures/synthetic/` are
  still allowed. **A repository that tracks a file with one of these names must move it there or
  rename it.**
- `Spec-Change-Approved:` no longer counts on a line indented by a tab or by four or more spaces,
  which Markdown can show as a code block (#27, PR #28). **A repository that indents the line that
  far, for example under a list item, must use at most three spaces.**
- The generated `commit-msg` hook looks for `check_orientation.py` in the vault under its new name,
  Hippocampus (PR #29).
- `raw_data_guard.py` and, where installed, `commit-msg` and `quality_guard.py` changed in
  `.githooks/`. A repository that tracks `.githooks/` must run `lab-install-githooks` again when it
  updates its pin, **with the same options as before**. The installer does not remember them:
  - Without `--test-cmd`, `--exclude-prefix`, `--exclude-glob`, `--ruff-format`, `--ruff-select` or
    `--with-quality-guard`, it rewrites `pre-commit` with the defaults. The current values are near
    the top of `pre-commit`.
  - Without `--no-commit-msg`, it writes `commit-msg`, replacing any the repository has. No file
    records this option: use it if `.githooks/commit-msg` is missing or is not the generated one.
- `lab-governed` and the reusable workflows are unchanged apart from their version pins.

## v0.7.1 — 2026-12-16

- `Spec-Change-Approved:` lifts the `--base` test freeze only for a real approval (#24, PR #25).
  These no longer count:
  - a link that is not a GitHub issue, a GitHub pull request or a Markdown file under
    `docs/decisions/`. **A repository that approves test changes with any other `https://` link must
    switch to an ID or one of these links.**
  - a line inside an HTML comment or a code fence;
  - an empty marker followed by a later line that holds only an ID.
- Decision IDs may end in one suffix letter, such as `D-1253b`, in `Spec-Change-Approved:` (#20,
  PR #21) and in `TODO(...)` anchors (#22, PR #23).
- No other check changes. `lab-raw-data-guard` and the reusable workflows are unchanged apart from
  their version pins.

## v0.7.0 — 2026-12-16

- `lab-quality-guard` scope roots are configurable (#17, PR #18). An optional `scope` object in
  `.lab-quality-ratchet.json` adds `source_roots` and `test_roots` beside the built-in pipeline
  scopes (`src/`, `R/`, `reports/`, root `tests/`), so a non-pipeline layout such as
  object-location's `tools/` and `curation/` can be scanned. Under a source root, `.py`, `.R`,
  `.qmd` and `.Rmd` files get the source checks (LQ-SRC-001/002, autoreload, batch calls,
  `@profile`), and `test_*.py` / `*_test.py` files get the Python test checks and the `--base` test
  freeze instead. Unknown keys and malformed roots exit 2. The configuration lives in the ratchet
  file because the pre-commit hook and `quality-check.yml` both already load it.
- A repository with no `scope` is scanned exactly as under v0.6.1. `lab-raw-data-guard` and the
  reusable workflows are unchanged apart from their version pins.

## v0.6.1 — 2026-12-16

- `lab-governed` patch release closing three minor items from the PR #12 review (PR #15):
  - `Finding.__post_init__` enforces `overridable=False` for `NOT_OVERRIDABLE` rules (`GOV-001`,
    `GOV-010`, `GOV-012`), so `check --json` and `state --json` accurately serialize
    `"overridable": false`.
  - `MARKER_RE` now matches claim markers whose ID starts with any ASCII letter or digit
    (`[A-Za-z0-9]`), flagging lowercase or nonstandard typos (for example
    `<!-- claim: toy-c01 -->`) as `GOV-012` no-card findings while preserving capitalized Markdown
    `# Claim: ...` headings.
  - `render_index()` escapes `|` (and preceding backslashes before `|`) and flattens line breaks
    across all seven GFM table columns.
- No change to `policy/lab-policy.md`. Consumers bump their pins and `.lab-repo-kit/VERSION`
  together, as before.

## v0.6.0 — 2026-12-15

- New `lab-governed` (`lab_repo_kit.governed:main`), the deterministic checker for the Governed
  Analysis Workflow (`GA-015`, `GA-030`–`GA-037`): commitment cards sealed by their adding commit
  plus a normalized SHA-256, claim cards with the six claim states, and run bundles. BLOCK rules
  `GOV-001`–`GOV-011` (schema, links, seal, post-hoc cap, ladder ceiling, multiverse coverage,
  Table 2 state rule and support partition, seed panel, bundle completeness and hashes reusing
  `LQ-GA17-001..003`, approval and reviewer independence, post-release demotion) and report-only
  claim parity `GOV-012`. Subcommands: `check`, `state`, `parity`, `seal`, `hash`, `index`.
- Rule registry `src/lab_repo_kit/governance/registry.yaml` (implemented and LLM-judged rules) and
  contract `docs/governed-analysis.md`.
- Calibration library `calibration/` (`GA-027`): 144 planted pass/fail cases, run by
  `tests/test_governed_calibration.py`; every implemented rule has at least one pass and one fail
  case. 108 were written from the contract independently of the implementation. 15 more plant the
  defects an independent code review found (non-numeric or unknown ledger cells, overrides that
  switched off other rules, git checks skipped in a subdirectory of a work tree, directories
  counted as evidence); each fails against the pre-review checker. `tests/test_governed_cli.py`
  covers the crash and parity regressions from the same review. A second, steward review of the
  pull request added 5 more cases (same-family review by case, a GOV-004 override skipping GOV-007,
  duplicate YAML keys) and behavioural tests for `index`, `seal`, and `state`. A third review
  added 6 more (repeated specifications or undeclared fork levels inflating the majority, repeated
  seed-panel seeds, duplicate spec_ids, duplicate manifest JSON keys, a marker before its wording).
  A fourth review added 4 (padded rows with no unsettled forks, repeated CSV header columns in a
  ledger or seed panel, and an override that must not waive repeated rows). A cross-family (Gemini) review added 5
  (a marker ID that extends a real one, a declared ledger with no rows, a trailing newline in
  `code_commit`, a NUL byte in a config path, an oversized seed) and CLI tests for re-added
  commitments, mis-named card copies, stacked markers, and `parity` outside a governed repository.
  `calibration/reviewer/` holds 11 blind reviewer scenarios, their expected states, a scorer, and
  two blind baselines (`Claude Opus 5.5` high: 8/11 exact, 10/11 acceptable; `Gemini 4 Neon` high
  with the `GA-037` `deferred`/`blocked` clarification: 9/11 exact, 11/11 acceptable; 0/5 false
  accepts and 0/5 false blocks on both).
- First runtime dependency: `pyyaml>=6`, used only by `lab-governed`; the hook-copied guards stay
  stdlib-only.
- No change to `policy/lab-policy.md`. Consumers bump their pins and `.lab-repo-kit/VERSION`
  together, as before.

## v0.5.0 — 2026-12-15

- New `lab-quality-guard` (`lab_repo_kit.quality_guard:main`): stdlib-only (`Python >= 3.11`)
  deterministic checker for Python & R scientific repositories:
  - Python AST & R `testthat` test-smell checks (`LQ-PY-TEST-001..004`, `LQ-R-TEST-001..004`):
    zero-assertion paper tests (allowing `pytest.raises`/`warns`/`fail`, `assert_*`/`check_*`,
    unittest `assert*`, configurable `--assert-helper-prefix`, and R `expect_*`/`fail`/`succeed`),
    conditional-only `if`/`for`/`while`/`try-except`/short-circuit assertions, loose floating-point
    tolerances (`>= 1e-2`) lacking `# tol-rationale: <text>`, and skip/xfail ratcheting against
    `.lab-quality-ratchet.json` (default `0`).
  - PR test-tampering freeze (`--base <ref>`, `LQ-DIFF-001..004`): merge-base diff across
    pre-existing Python/R test files rejecting test deletion, renames out of test discovery, lost
    assertions, added skips/xfails, and tolerance widenings unless a structured
    `Spec-Change-Approved: <id>` marker is present.
  - Source portability, batch, notebook, `@profile`, and vendored-license hygiene
    (`LQ-SRC-001..002`, `LQ-HYG-001..006`): hardcoded local home paths across `_targets.R`, `src/`,
    `R/`, `reports/`, `configs/*.toml`, and `.ipynb` code cells; ownerless `TODO` comments lacking
    `TODO(#N)` / `TODO(D-NNN)` anchors; `%autoreload` magic; unstripped `.ipynb` outputs/execution
    counts; blocking interactive/debugger calls (`plt.show`, `breakpoint`, `pdb.set_trace`, R `View`,
    `browser`, `readline`); leftover `@profile` decorators; and `third_party/`/`vendor/` upstream
    license + root `THIRD_PARTY_NOTICES.md` checks.
  - `GA-017` claim-bundle gate (`--check-bundles <dir>`, `LQ-GA17-001..003`): rejects
    `ci_smoke_only = true`, `ci_fast_mode = true`, `claim_bundle_eligible = false`, or
    `scoring_ci_fast.toml` in `bundle_manifest.json` or config snapshots, verifies pre-declared
    random seed metadata, and validates 64-hex SHA-256 frozen response cache hashes plus
    validation-subset references whenever an LLM-as-instrument step is declared.
- New shared Ruff preset `presets/ruff-scientific.toml` aligned with `init-project` `v0.7.5`
  (`S101`, `F403`, `E722`, `BLE001`, `S110`, `B006`, `S105`–`S107`, `S301`, `T201`, `PT`;
  `force-exclude = true` over `.githooks`, `_lab-repo-kit`, `third_party`, `vendor`; per-file
  exemptions for `**/tests/**`, `**/reports/**`, and `**/tools/**`).
- New reusable workflow `.github/workflows/quality-check.yml` (`workflow_call`, `kit-ref` input)
  and `.pre-commit-hooks.yaml` entry `lab-quality-guard`.
- `lab-install-githooks` adds opt-in `--with-quality-guard` to install `.githooks/quality_guard.py`
  and run it in `pre-commit`; `lab-check-vendored` now also checks `.githooks/quality_guard.py`
  when present.
- No change to `policy/lab-policy.md`. Consumers bump their pins and `.lab-repo-kit/VERSION`
  together, as before.

## v0.4.0 — 2026-11-28

- New `lab-install-githooks` (`lab_repo_kit.install_githooks:main`): installs tracked executable
  `.githooks/` (`raw_data_guard.py`, `pre-commit`, `commit-msg`, and optional Git LFS forwarding
  hooks via `--with-lfs` or automatic `.gitattributes` `filter=lfs` detection) and configures local
  `core.hooksPath = .githooks` (unless `--no-git-config` is passed). Supports `--test-cmd`,
  `--ruff-format`, `--ruff-select`, `--exclude-prefix` (for Unity `Assets/` and `Packages/`),
  `--exclude-glob`, and `--no-commit-msg`.
- `lab-raw-data-guard` now also blocks `.psydat` (PsychoPy data files) and alphanumeric BIDS-style
  subject paths such as `sub-YA001_trials.csv` (`sub-[a-z0-9]*[0-9]+`).
- `lab-check-vendored` now also checks `.githooks/raw_data_guard.py` (when present) against the
  pinned kit's `src/lab_repo_kit/raw_data_guard.py`.
- Added `.python-version` (`3.12`), `[dependency-groups] dev`, `uv.lock`, and tracked `.githooks/`
  on `lab-repo-kit` itself.
- `lab-install-githooks`: the generated pre-commit hook runs a simple `TEST_CMD` with
  `shell=False`, reads leading `KEY=VAL` assignments as environment, and quotes Windows `cmd.exe`
  paths safely; `shell=True` remains only for compound commands (#7).

## v0.3.0 — 2026-10-27

- New `lab-init-repo`: creates a Tran-Memory-Lab repository with its taxonomy custom properties
  and topics set.
- New `lab-check-taxonomy`: audits every organization repository for custom-property and topic
  compliance. `taxonomy-audit.yml` runs it weekly (Mondays 12:00 UTC), on demand, and as a
  reusable workflow with an optional `kit-ref` input (default `main`, for the kit's own schedule).
  Its token comes from `ORG_TAXONOMY_TOKEN`, then `GH_PAT`, then `GITHUB_TOKEN`.
- New reusable workflow `python-syntax-check.yml` (`workflow_call`, inputs `python-version` and
  `paths`): byte-compiles the tree and runs `ruff check --select E9,F63,F7,F82`. Call it at a tag;
  its usage comment pointed at `@main` before this release.
- No change to `lab-raw-data-guard`, `lab-check-vendored`, or `policy/lab-policy.md`. Consumers
  bump their pins and `.lab-repo-kit/VERSION` together, as before.

## v0.2.0 — 2026-10-18

- Fix: a tracked file named `--help`, `-h`, or an argparse abbreviation such as `--he` made
  `lab-raw-data-guard` print help and exit 0. The hook entry, `raw-data-check.yml`, and `ci.yml`
  now pass `--` before filenames, and the parser sets `allow_abbrev=False`. **Callers that invoke
  `lab-raw-data-guard` themselves must pass `--` before filenames.**
- Fix: a UTF-8 BOM no longer hides a leading `participant_id` column in a CSV or TSV header.
- `lab-check-vendored` is stricter. It now reports vendored `.lab-repo-kit/*.md` files absent from
  the kit's `policy/` as `surplus`, and checks that every kit pin equals `v` + `.lab-repo-kit/VERSION`:
  the `.pre-commit-config.yaml` `rev`, `uses: ...@tag`, pip-install `@tag`, `kit-ref`, and `KIT_REF`
  in `.github/workflows/*.yml|yaml`. Consumers must bump all pins together. It prints which
  identities it checked; a missing pre-commit config is a note, not drift.

## v0.1.0 — 2026-09-21

- `lab-raw-data-guard`: path, extension, size, and CSV/TSV header checks; pre-commit hook.
- `lab-check-vendored`: report-only drift check for `.lab-repo-kit/`.
- Reusable workflows `raw-data-check.yml` and `kit-drift.yml` (`workflow_call`, `kit-ref` input).
- Agent-policy fragment `policy/lab-policy.md` for vendoring.
