# Code standards: function length and copied code

Contract for `lab-code-standards`. It looks only at what a change adds: the base is the merge base
of `--base` and the head, or `HEAD` for `--staged`.

## What fails

| Rule | Fails when |
|---|---|
| `CS-LEN-001` | A C# or Python function is over 60 code lines and is new, or was at most 60 before the change. A function that was already over 60 may grow by up to 3 code lines in one change, enough to call a new function that holds the new logic |
| `CS-COPY-001` | 20 or more added code lines repeat another place word for word |
| `CS-COPY-002` | Added functions that have at least 8 code lines and are each at least 0.75 alike to an existing one add up to 40 or more lines over the whole change |

- **Code lines** are Lizard's count (NLOC): comments, docstrings and blank lines are free.
- **New** means that no function in the base matches. A match has the same name in the same file,
  classes included (`Lamp.Warm`), or is a long function that is gone from its old place and shares
  three quarters of the lines of the shorter of the two. So a long function that is moved or renamed
  may shrink, and may not grow by more than 3. A piece split out of a long function is new.
- **Word for word** ignores spacing, comments, docstrings and import lines. It covers code outside
  functions too. Twenty lines with fewer than five different ones, such as a table of zeros, do not
  count.
- **Alike** compares runs of five tokens with values and names blanked, except the names of what the
  code calls or creates. Functions under 30 tokens are left out. The line total counts whole
  functions, from signature to closing line, each function once. The output lists them by pair of
  files.
- **At least 8 code lines** is asked of the added function, not of the one it resembles. Comments,
  docstrings and blank lines are free here too. All lines of a multi-line string count, except
  blank ones. The check counts these lines itself, because Lizard does not measure C# properties. A
  function nested in a Python function counts as part of the outer one.
- A pair that was already alike in the base is skipped, also after a move. So is moved code.

## What is only reported

- Test functions over the limit: files under `test/` or `tests/`, `test_*` files and `conftest.py`.
  The copy rules leave test files out.
- R and JavaScript functions over the limit. Lizard cuts R functions short, and JavaScript files are
  often one large function. The copy rules cover C# and Python only.
- Functions with a written exception, and accepted copies, each with its reason.
- Hints, for a reviewer to look at: reworded copies that do not fail and that, functions under 8
  code lines included, add up to 20 or more lines over the change. When longer copies fail, a pair
  of files with only such short functions is still a hint.
- `CS-CONF-001`: each `exclude` folder and accepted copy that the change itself adds to
  `.lab-code-standards.json`, one line each, for a reviewer to agree with or not.

## When a function should stay long

Write one line with the reason directly above the function, or at the end of its first line.
Decorators or attributes of one line each may stand between.

```python
# code-standards: allow-long - one row per questionnaire item, in the order of the form
def build_items():
```

Without a reason, or with the placeholder `<reason>` left in place, the function still fails.
Lizard's own `lizard forgives` and `GENERATED CODE` comments do nothing here.

## Accepted copies and excluded folders

`.lab-code-standards.json` at the repository root, read from the head commit or the index:

```json
{
  "exclude": ["Assets/Samples"],
  "accepted_copies": [
    {
      "id": "8d5f0c2b7a11",
      "copy": "src/Heater.cs Heater.Warm ~ src/Lamp.cs Lamp.Warm",
      "reason": "The two devices are certified separately, so their code must not be shared."
    }
  ]
}
```

- A failing copy prints its entries. Copy each one into `accepted_copies` and write the `reason`. An
  entry whose reason is empty or still `<reason>` stops the check.
- The `id` of a reworded copy covers those two functions as they are: their files, their names with
  the classes around them, and their code with names and values blanked. If either changes in more
  than names and values before the merge, record the new entry instead. After the merge the pair is
  in the base and needs no entry. The `id` of a word-for-word copy covers that exact text.
- `exclude` lists folders, without patterns. Always skipped: folders named `third_party`,
  `ThirdParty`, `vendor`, `vendored`, `node_modules`, `renv` or `.githooks`, and files ending in
  `.g.cs`, `.g.i.cs`, `.Designer.cs` or `.min.js`. The summary counts the changed files it skipped.

## Running it

- `--base REF [--head REF]` before a merge, `--staged` in a hook. `--report-only` prints the same
  findings and exits 0. `--config PATH` reads another configuration file.
- Exit codes: 0 pass, 1 a rule failed, 2 the check could not run (unknown ref, unusable
  configuration, no Lizard).
- `lab-install-githooks --with-code-standards` adds the check to `.githooks/pre-commit`. It is off
  by default, and it does not use the installer's `--exclude-prefix`. If the hook's Python has no
  Lizard, the hook runs the check through `uv`, which may download Lizard once. Without `uv` the
  commit stops and the message says what to install.
- The hook compares with `HEAD`, so the growth allowance applies to each commit there. The check
  before a merge compares the whole branch.
- While a merge is being committed, the hook skips the check, because the staged change then holds
  the other branch's work too.

## What it misses

- The same logic written twice in different words.
- A long function rewritten under the same name in the same class and file: it counts as the old
  one.
- Functions nested in a Python function: Lizard counts each one separately, so the outer one can be
  far over 60 lines.
- C# properties, long getters included: Lizard does not measure them.
- Files in UTF-16, or with CR-only line ends.
- Reworded copies in a Python file that does not parse. The check reports the file and still looks
  for word-for-word copies.
- Production code named `test_*.py` in a source folder: it counts as a test.
- A long function in a file that is moved in whole from a test or vendored folder: it counts as the
  old one and passes without a message.

## What it gets wrong

- A docstring in single quote marks (`"..."` or `'...'`) counts toward the 60 lines; one in triple
  quote marks is free.
- An exception marker inside a string on a function's first line is taken as an exception.
- A C# signature split by `#if`/`#else` with a brace in each branch: Lizard joins the method with
  the next one and reports their combined length.
- Boilerplate with one shape, such as two option parsers with different options, fails as a reworded
  copy. Record it as an accepted copy.
