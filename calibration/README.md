# Governed-analysis calibration library (GA-027)

Planted cases that every `lab-governed` rule must meet: a `fail` case must make the rule fire, and a
`pass` case must come through clean. The cases, not the rule's author, decide whether a rule
works. Add a case for every real miss, and for every `BC-058` post-release error postmortem.
`tests/test_governed_calibration.py` runs them all.

All content is synthetic: toy IDs (`TOY-*`), invented numbers, no participant data.

## Layout

```
calibration/
  bases/<base>/            # a complete, valid analysis repository tree
  cases/<case_id>/
    case.yaml
    files/                 # overlay copied onto the base before any commit (optional)
    after/                 # overlay written after all commits, left uncommitted (optional)
```

## `case.yaml`

```yaml
rule: GOV-003              # target rule ID from the registry
expect: fail               # fail | pass
description: One line saying what is planted.
base: prospective          # optional: a directory under bases/
command: check             # check (default) | parity
sources: [paper/main.tex]  # parity only: source files, relative to the repo root
delete: [governance/claims/TOY-C02.md]   # optional: paths removed from the base tree
subdir: analysis           # optional: put the repo in this subdirectory of the git work tree
commits:                   # optional: omit for a repository without git
  - message: seal commitment
    paths: [governance/commitments/TOY-A1.md]
  - message: analysis code
    paths: [src]
  - message: everything else
    paths: ["."]           # "." stages every file not yet committed
```

The tree is the base, minus `delete`, plus `files/`. With `commits`, the harness creates a git
repository and makes each commit in order, staging the listed files or directories; files in no
commit are written after the last commit and left uncommitted. Then `after/` is written over the
tree, uncommitted (use it to tamper with a sealed file). Without `commits`, there is no `.git`
directory.

## Placeholders

Text files in `bases/`, `files/`, and `after/` may contain:

| Placeholder | Replaced by |
|---|---|
| `{{commit:N}}` | the SHA of the N-th commit in `commits` (1-based) |
| `{{sha256:PATH}}` | SHA-256 of the rendered file at `PATH` (repository-relative) |
| `{{seal_sha256:PATH}}` | SHA-256 of that file after converting CRLF to LF (the seal hash) |

A file is rendered when it is written, so it can name only commits made before it. Hash
placeholders render their target first.

## Expectations

- `expect: pass`: exit code 0 and no findings.
- `expect: fail`: exit code 1, and every finding carries the target rule's code. A planted case
  breaks one rule only, so another rule's finding cannot make it fail for the wrong reason.

Every `implemented` rule in the registry needs at least one `pass` and one `fail` case.
