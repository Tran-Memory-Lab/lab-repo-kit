# lab-repo-kit

Versioned shared tooling for Tran Memory Lab repositories: the raw-data hook, tracked `.githooks/`
installer, validators, reusable CI workflows, and agent-policy text for vendoring. Consuming
repositories pin a release tag (`v0.7.2`) and update only through an explicit pull request; nothing
here updates a repository on its own.

This is a **Reusable Package & Tooling** repository. Consumers depend on tagged semantic versions — never point a downstream repository at a floating branch or untagged commit.

## Installation

Consuming repositories pin the release tag (`v0.7.2`) across their pre-commit configuration, reusable CI workflows, and vendored `.lab-repo-kit/VERSION` stamp. For local development or direct CLI invocation:

```bash
# Install a pinned release tag
pip install "git+https://github.com/Tran-Memory-Lab/lab-repo-kit.git@v0.7.2"

# Local development with uv
uv sync --locked
uv run pytest -q
```

## Quick start & usage

### Pinned consumption (`v0.7.2`)

Keep these four pins equal across every consuming repository:

**1. Pre-commit hook** — `.pre-commit-config.yaml`:

```yaml
repos:
  - repo: https://github.com/Tran-Memory-Lab/lab-repo-kit
    rev: v0.7.2
    hooks:
      - id: lab-raw-data-guard
```

The hook entry is `lab-raw-data-guard --`; pre-commit appends filenames after the `--`
separator, so a tracked file named like an option (`--help`) is scanned, not interpreted.

**2. Tracked `.githooks/`** — install zero-setup repository hooks and activate `core.hooksPath`:

```bash
lab-install-githooks --repo . --test-cmd ".venv/bin/pytest -q"

# Unity / Git LFS repositories
lab-install-githooks --repo . --with-lfs --exclude-prefix Assets/ --exclude-prefix Packages/ --no-commit-msg
```

Contributors cloning a repository that tracks `.githooks/` activate it once per clone with
`git config core.hooksPath .githooks`.

**3. Reusable workflows** — `.github/workflows/lab-checks.yml`:

```yaml
name: lab-checks
on: [pull_request, push]
jobs:
  raw-data:
    uses: Tran-Memory-Lab/lab-repo-kit/.github/workflows/raw-data-check.yml@v0.7.2
    with: { kit-ref: v0.7.2 }
  kit-drift:
    uses: Tran-Memory-Lab/lab-repo-kit/.github/workflows/kit-drift.yml@v0.7.2
    with: { kit-ref: v0.7.2 }
```

**4. Vendored policy** — copy `policy/*.md` into `.lab-repo-kit/` and write `0.7.2` to
`.lab-repo-kit/VERSION`. Reference `.lab-repo-kit/lab-policy.md` from the repository's
`AGENTS.md`; do not edit the vendored copy.

### Updating a consuming repository to a new release

Open one pull request that bumps the hook `rev`, both workflow `@tag`s and `kit-ref`s, re-copies
`policy/*.md`, and updates `.lab-repo-kit/VERSION`. `kit-drift` fails until all agree. It also fails on a vendored `.lab-repo-kit/*.md` file the kit
no longer ships (`surplus`) and on any pin (hook `rev`, `uses:` tag, pip-install tag, `kit-ref`,
`KIT_REF`) that differs from `v` + `.lab-repo-kit/VERSION`; it prints what it checked.

Releases are immutable: a mistake gets a new version, never a re-tag.

Callers that run the guard directly must put `--` before filenames, for example
`git ls-files -z | xargs -0 --no-run-if-empty lab-raw-data-guard --`; the reusable
`raw-data-check.yml` workflow does this already.

## Public API & CLI reference

| Entry point / Artifact | Purpose | Stability |
|---|---|---|
| `lab-raw-data-guard` (`lab_repo_kit.raw_data_guard:main`) | Pre-commit hook and CLI validator checking paths, extensions, file size, and CSV/TSV headers | Experimental (`0.x`) |
| `lab-quality-guard` (`lab_repo_kit.quality_guard:main`) | Stdlib-only CLI validator checking Python/R test smells, PR test-freeze (`--base`), source portability & `TODO(#N)`, batch/notebook/`@profile`/vendored-license hygiene, and `GA-017` claim bundles (`--check-bundles`) | Experimental (`0.x`) |
| `lab-code-standards` (`lab_repo_kit.code_standards:main`) | Checks the functions a change adds or grows (60 code lines) and the code it copies, against a base commit (`--base`, `--head`) or for the staged index (`--staged`); contract in `docs/code-standards.md`. Needs Lizard | Experimental (`0.x`) |
| `lab-install-githooks` (`lab_repo_kit.install_githooks:main`) | Installs tracked `.githooks/` (`raw_data_guard.py`, optional `quality_guard.py` via `--with-quality-guard`, optional `code_standards.py` via `--with-code-standards`, `pre-commit`, `commit-msg`, optional Git LFS hooks) and sets `core.hooksPath` | Experimental (`0.x`) |
| `lab-check-vendored` (`lab_repo_kit.check_vendored:main`) | Report-only drift check verifying `.lab-repo-kit/`, `.lab-repo-kit/VERSION`, and optional `.githooks/{raw_data_guard,quality_guard,code_standards}.py` match the pinned release | Experimental (`0.x`) |
| `lab-governed` (`lab_repo_kit.governed:main`) | Governed Analysis Workflow checker: commitment and claim cards, seals, run bundles, and claim states (`check`, `state`, `seal`, `hash`, `index`), plus report-only claim parity on manuscripts and slides (`parity`); rules `GOV-001`–`GOV-012` in `src/lab_repo_kit/governance/registry.yaml`, contract in `docs/governed-analysis.md`. Needs PyYAML | Experimental (`0.x`) |
| `lab-init-repo` (`lab_repo_kit.init_repo:main`) | Provisions a new repository in Tran-Memory-Lab with taxonomy metadata and topics | Experimental (`0.x`) |
| `lab-check-taxonomy` (`lab_repo_kit.check_taxonomy:main`) | Audits all organization repositories for custom property and topic compliance | Experimental (`0.x`) |
| `.github/workflows/raw-data-check.yml` | Reusable workflow (`workflow_call`, `kit-ref` input) running `lab-raw-data-guard` in CI | Experimental (`0.x`) |
| `.github/workflows/quality-check.yml` | Reusable workflow (`workflow_call`, `kit-ref` input) running `lab-quality-guard` (with PR `--base` freeze & optional `--check-bundles`) and `presets/ruff-scientific.toml` | Experimental (`0.x`) |
| `.github/workflows/kit-drift.yml` | Reusable workflow (`workflow_call`, `kit-ref` input) checking vendored `.lab-repo-kit/` drift | Experimental (`0.x`) |
| `.github/workflows/python-syntax-check.yml` | Reusable workflow (`workflow_call`) validating Python source files compile without fatal syntax errors | Experimental (`0.x`) |
| `.github/workflows/taxonomy-audit.yml` | Reusable & scheduled workflow running weekly organization taxonomy audit | Experimental (`0.x`) |
| `presets/ruff-scientific.toml` | Shared scientific Python Ruff preset (`S101`, `F403`, `E722`, `BLE001`, `S110`, `B006`, `S105`–`S107`, `S301`, `T201`, `PT`) | Experimental (`0.x`) |
| `policy/lab-policy.md` | Agent-policy fragment copied into `.lab-repo-kit/lab-policy.md` in consuming repositories | Experimental (`0.x`) |

### What the raw-data guard does and does not catch

It flags blocked extensions (video, audio, eye-tracking and PsychoPy recordings, archives, spreadsheets),
participant-data paths (`raw/`, `participants/`, `sub-01`, `sub-YA001`, `P001_`, `uxf_data/`), the
session files the lab's tasks write (`*_session.json`, `*_trials.jsonl`,
`battery_<32 hex digits>_manifest.json`), files over 5 MB, and CSV/TSV headers with
participant-identifier or raw-gaze columns. Files under `fixtures/synthetic/` skip the path and
header checks but not the extension and size checks.

**Known false negatives:** renamed files with harmless extensions, data inside archives or
unopened binary formats, identifiers in free text or unlisted column names, and anything
committed with `--no-verify`. On GitHub Free, CI on private repositories reports failures but
cannot block a merge. These are guardrails; reviewers still have to look.

### Quality-guard scope and ratchet file

`lab-quality-guard` reads `<repo>/.lab-quality-ratchet.json` (or `--ratchet PATH`) in both the
pre-commit hook and `quality-check.yml`. Out of the box it scans the pipeline layout: source
checks under `src/`, `R/`, `reports/`, `_targets.R` and `configs/*.toml`, and Python test checks
under a root `tests/`. A repository with another layout adds roots under `scope`:

```json
{
  "python_skips": 0,
  "scope": {
    "source_roots": ["tools", "curation/scripts"],
    "test_roots": ["curation/tests"]
  }
}
```

- Roots are repository-relative directories, with no globs or `..`. They add to the built-in
  scopes and never replace them, so a repository without `scope` is scanned exactly as before.
- Under `source_roots`, `.py`, `.R`, `.qmd` and `.Rmd` files get the source checks (home paths,
  `TODO(#N)`, autoreload, batch calls and `@profile`). Files named `test_*.py` or `*_test.py`
  there get the Python test checks instead, and the PR test freeze (`--base`) covers them.
- Under `test_roots`, only the Python test checks apply.
- An unknown key or a malformed root makes the guard exit 2.

### Code standards: function length and copied code

`lab-code-standards` compares a change with the commit it started from, so there is no list of old
faults to keep. It exits 1 when a C# or Python function is new, or newly made long, at more than 60
code lines, or when the change copies code that is already there.

```bash
lab-code-standards --repo . --base origin/main              # before a merge
lab-code-standards --repo . --base origin/main --report-only
lab-install-githooks --repo . --with-code-standards         # opt in: check each staged change
```

No repository gets this check by updating its pin; it has to add `--with-code-standards`.
[`docs/code-standards.md`](docs/code-standards.md) has the rules, the written exception, accepted
copies and what the check misses.

## Repository layout

| Path | Role |
|---|---|
| `src/lab_repo_kit/` | Package source (`raw_data_guard.py`, `quality_guard.py`, `code_standards.py`, `install_githooks.py`, `check_vendored.py`, `init_repo.py`, `check_taxonomy.py`) |
| `docs/governed-analysis.md` | Card, run-bundle, seal, and rule contract for `lab-governed` |
| `docs/code-standards.md` | Rules, exceptions and limits of `lab-code-standards` |
| `calibration/` | Planted pass/fail cases every `lab-governed` rule must meet (`cases/`, `bases/`), and blind reviewer-calibration scenarios (`reviewer/`) |
| `.githooks/` | Tracked local git hooks (`raw_data_guard.py`, `pre-commit`, `commit-msg`) |
| `presets/` | Shared tool presets (`presets/ruff-scientific.toml`) |
| `policy/` | Vendored agent-policy fragments (`policy/lab-policy.md`) |
| `.github/workflows/` | Package CI (`ci.yml`), reusable workflows (`raw-data-check.yml`, `quality-check.yml`, `kit-drift.yml`, `python-syntax-check.yml`), and the scheduled `taxonomy-audit.yml` |
| `.pre-commit-hooks.yaml` | Pre-commit hook definitions (`lab-raw-data-guard`, `lab-quality-guard`) |
| `tests/` | Unit and contract test suite (`fixtures/synthetic/` contains synthetic-only test data) |
| `pyproject.toml` | Package metadata, console script entry points, dev dependency groups, and Ruff configuration |
| `uv.lock` | Locked environment (runtime `lizard`, `pyyaml`; dev `pytest`, `ruff`) |
| `VERSION` | Canonical version string (`0.7.2`) |
| `CHANGELOG.md` | Release history and semantic-versioning notes |

## Development, tests & release policy

```bash
uv sync --locked
uv run pytest -q
uv run ruff check .
uv run ruff format --check .
```

Test data is synthetic only.

- **Semantic versioning:** Breaking changes to CLI flags, reusable workflow inputs, or vendored policy filenames bump the major version (minor while `0.x`) and are recorded in `CHANGELOG.md`.
- **Releases:** Every release updates `VERSION` and `CHANGELOG.md` and is published as an annotated git tag (`vX.Y.Z`).

## Contributing

Open an issue or pull request against `main`, ensure `uv run pytest -q` and Ruff checks pass with synthetic-only fixtures, and keep `VERSION` and `CHANGELOG.md` synchronized when preparing a tagged release.

<!-- Public/Archival Release Checklist (uncomment and populate when publishing publicly):
## Public release, license & citation
- [ ] Add `LICENSE` (e.g., MIT or Apache-2.0) and verify dependency license compatibility.
- [ ] Add `CITATION.cff` and Zenodo DOI badge if the package is cited in academic work.
- [ ] Add CI status and release version badges at the top of `README.md`.
-->
