"""Tests for lab_repo_kit.code_standards on small synthetic repositories.

Every failing rule has a control that must fail and a near twin that must pass, so a check that
stopped looking would break a test here. All fixture code is invented.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
from pathlib import Path

import pytest

from lab_repo_kit import code_standards, install_githooks
from lab_repo_kit.code_standards import CONFIG_FILENAME, GIT_REPO_ENV_VARS, main

REPO_ROOT = Path(__file__).resolve().parent.parent
LONG, EXACT, REWORDED = "CS-LEN-001", "CS-COPY-001", "CS-COPY-002"
CONFIG = "CS-CONF-001"


@pytest.fixture(autouse=True)
def _no_inherited_git_repository(monkeypatch):
    for name in GIT_REPO_ENV_VARS:
        monkeypatch.delenv(name, raising=False)


class Repo:
    """A throwaway git repository whose files are given as path -> text."""

    def __init__(self, root: Path) -> None:
        self.root = root
        root.mkdir()
        self.git("init", "-q", "-b", "main")
        self.git("config", "user.name", "Synthetic Test")
        self.git("config", "user.email", "synthetic@example.com")
        self.git("config", "commit.gpgsign", "false")

    def git(self, *args: str, **env: str) -> str:
        proc = subprocess.run(
            ["git", "-C", str(self.root), *args],
            capture_output=True,
            text=True,
            env={**os.environ, **env},
            check=False,
        )
        assert proc.returncode == 0, proc.stdout + proc.stderr
        return proc.stdout.strip()

    def stage(self, files: dict[str, str | None]) -> None:
        for rel, text in files.items():
            path = self.root / rel
            if text is None:
                path.unlink()
            else:
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(text, encoding="utf-8")
            self.git("add", "-A", "--", rel)

    def commit(self, files: dict[str, str | None]) -> str:
        self.stage(files)
        self.git("commit", "-q", "--allow-empty", "-m", "synthetic")
        return self.git("rev-parse", "HEAD")


@pytest.fixture
def repo(tmp_path):
    made = Repo(tmp_path / "repo")
    made.commit({"README.md": "synthetic\n"})
    return made


@pytest.fixture
def check(repo, capsys):
    """Commit ``base`` then ``head`` and check the difference: returns (exit code, output)."""

    def run(base: dict, head: dict, *options: str) -> tuple[int, str]:
        base_commit = repo.commit(base)
        repo.commit(head)
        capsys.readouterr()
        code = main(["--repo", str(repo.root), "--base", base_commit, *options])
        return code, capsys.readouterr().out

    return run


def levels(output: str) -> list[tuple[str, str]]:
    """Return the (level, rule) of every finding printed."""
    return re.findall(r"^(fail|report|hint): .*?\[(CS-[A-Z]+-\d+)\]", output, re.MULTILINE)


# ---------------------------------------------------------------------------
# Synthetic code
# ---------------------------------------------------------------------------


def py_function(name: str, code_lines: int, *, seed: int = 0) -> str:
    """A Python function with exactly this many code lines, unlike one made from another seed."""
    ops = "+-*/%"
    body = [
        f"    value_{i} = {ops[(i * 7 + seed) % 5].join(['x', str(i + seed)])}"
        for i in range(code_lines - 2)
    ]
    return "\n".join([f"def {name}(x):", *body, "    return x", ""])


def cs_class(name: str, *members: str) -> str:
    return f"namespace Synthetic\n{{\npublic class {name}\n{{\n" + "\n".join(members) + "\n}\n}\n"


def cs_function(name: str, code_lines: int) -> str:
    body = [f"    total += step * {i};" for i in range(code_lines - 3)]
    return "\n".join([f"public void {name}(int step)", "{", *body, "}"])


# Three jobs a kiosk does for one lamp, each 15 lines. No tail of one meets the head of the next
# word for word once the names differ, so no 20-line run ever matches.
LAMP_JOBS = """
private void Warm{0}({0}Unit {1}, float {2})
{{
    if ({1} == null || {2} <= {3}f)
    {{
        Journal.Write("{4} skipped");
        return;
    }}
    float {5} = Clock.Now + {2};
    while (Clock.Now < {5})
    {{
        {1}.Heat(Math.Min({2}, Limits.Peak));
        Pump.Tick({1}.Id);
    }}
    {1}.MarkReady();
}}

private void Dim{0}({0}Unit {1}, int {2})
{{
    for (int {5} = {2}; {5} > 0; {5}--)
    {{
        float level = {1}.Level * {5} / {2};
        if (level < {3}f)
        {{
            break;
        }}
        {1}.SetLevel(level);
        Journal.Write("{4} at " + level);
        Pump.Tick({1}.Id);
    }}
    {1}.SetLevel(0);
}}

private bool Rest{0}({0}Unit {1}, Queue<string> {2})
{{
    string {5} = {1}.Id + "{4}";
    if ({2}.Contains({5}) || {2}.Count > {3})
    {{
        return false;
    }}
    {2}.Enqueue({5});
    {1}.SetLevel(0);
    {1}.Cool(Limits.Rest);
    Journal.Write({5});
    Pump.Tick({1}.Id);
    return {1}.IsCool;
}}
"""
LAMP = LAMP_JOBS.format("Lamp", "lamp", "seconds", 2, "lamp", "until")
HEATER = LAMP_JOBS.format("Heater", "coil", "span", 7, "heater", "stop")
FAN = LAMP_JOBS.format("Fan", "blade", "spin", 9, "fan", "edge")


def lamp_job(jobs: str, number: int) -> str:
    return jobs.strip().split("\n\n")[number]


# ---------------------------------------------------------------------------
# Length
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(("size", "code"), [(60, 0), (61, 1)])
@pytest.mark.parametrize("language", ["py", "cs"])
def test_new_function_may_have_60_code_lines_and_not_61(check, language, size, code):
    text = py_function("f", size) if language == "py" else cs_class("C", cs_function("F", size))
    exit_code, output = check({}, {f"src/new.{language}": text})
    assert exit_code == code
    assert levels(output) == [("fail", LONG)] * code


def test_comments_docstrings_and_blank_lines_do_not_count(check):
    lines = py_function("f", 60).split("\n")
    padded = [lines[0], '    """Say what it does.', "", '    In full."""']
    for line in lines[1:]:
        padded += ["", "    # why this step is here", line]
    code, output = check({}, {"src/new.py": "\n".join(padded)})
    assert (code, levels(output)) == (0, [])


@pytest.mark.parametrize(
    ("before", "after", "code"),
    [(70, 73, 0), (70, 74, 1), (70, 65, 0), (60, 61, 1), (59, 60, 0)],
)
def test_old_function_is_compared_with_its_own_length(check, before, after, code):
    old, new = py_function("f", before), py_function("f", after)
    exit_code, output = check({"src/a.py": old}, {"src/a.py": new})
    assert exit_code == code, output


def test_untouched_long_function_in_a_changed_file_passes(check):
    old = py_function("old", 90)
    code, output = check({"src/a.py": old}, {"src/a.py": old + py_function("added", 10, seed=3)})
    assert (code, levels(output)) == (0, [])


def test_piece_split_out_of_a_long_function_is_new(check):
    old = py_function("run", 100)
    wrapper = "def run(x):\n    return run_body(x)\n"
    code, output = check(
        {"src/a.py": old}, {"src/a.py": wrapper + old.replace("def run(", "def run_body(")}
    )
    assert code == 1
    assert "`run_body` is new and 100 code lines long" in output


def test_renamed_or_moved_long_function_keeps_its_allowance(check, repo):
    old = py_function("run", 100)
    moved = {"src/a.py": "VALUE = 1\n", "src/b.py": old.replace("def run(", "def play(")}
    assert check({"src/a.py": old}, moved)[0] == 0
    grown = {"src/b.py": "VALUE = 2\n", "src/c.py": py_function("play", 104)}
    code, output = check({}, grown)
    assert code == 1
    assert "grew from 100 to 104" in output


@pytest.mark.parametrize(("size", "code"), [(100, 0), (203, 0), (204, 1)])
@pytest.mark.parametrize("name", ["run", "play"])
def test_moved_or_renamed_function_is_compared_with_its_earlier_length(check, name, size, code):
    base = {"src/a.py": "VALUE = 1\n" + py_function("run", 200)}
    head = {"src/a.py": "VALUE = 1\n", "src/b.py": "OTHER = 2\n" + py_function(name, size)}
    exit_code, output = check(base, head)
    assert exit_code == code, output
    assert ("grew from 200 to 204" in output) == bool(code)


def test_overload_that_shrinks_is_not_compared_with_a_short_one(check):
    def overloads(short: int, long: int) -> str:
        first = cs_function("Run", short).replace("int step", "float step")
        return cs_class("C", first.replace("total", "sum"), cs_function("Run", long))

    code, output = check({"src/a.cs": overloads(8, 200)}, {"src/a.cs": overloads(9, 100)})
    assert (code, levels(output)) == (0, [])


@pytest.mark.parametrize("language", ["py", "cs"])
def test_unrelated_function_does_not_inherit_a_deleted_name(check, language):
    steps = [f"queue_{i}.go({i})" for i in range(90)]
    if language == "py":
        old = "class Lamp:\n    " + py_function("run", 90).replace("\n", "\n    ")
        new = "class Fan:\n    def run(self):\n        " + "\n        ".join(steps) + "\n"
    else:
        old = cs_class("Lamp", cs_function("run", 90))
        new = cs_class("Fan", "void run()\n{\n" + ";\n".join(steps) + ";\n}")
    code, output = check({f"src/a.{language}": old}, {f"src/a.{language}": new})
    assert (code, levels(output)) == (1, [("fail", LONG)])
    assert re.search(r"`Fan(\.|::)run` is new", output)


def test_new_overload_does_not_hide_behind_an_old_long_one(check):
    old = "class A:\n" + py_function("__init__", 90).replace("\n", "\n    ").replace(
        "def", "    def"
    )
    added = old.replace("class A", "class B").replace("x+", "y+")
    code, output = check({"src/a.py": old}, {"src/a.py": added + "\n" + old})
    assert levels(output).count(("fail", LONG)) == 1
    assert code == 1


def test_long_test_function_is_reported_and_passes(check):
    code, output = check({}, {"tests/test_a.py": py_function("test_all", 80)})
    assert (code, levels(output)) == (0, [("report", LONG)])


@pytest.mark.parametrize(
    ("path", "text"),
    [
        ("src/a.js", "function f(x) {\n" + "  x = x + 1;\n" * 70 + "}\n"),
        ("R/a.R", "f <- function(x) {\n" + "  x <- x + 1\n" * 70 + "}\n"),
    ],
)
def test_long_r_and_javascript_functions_are_reported_and_pass(check, path, text):
    code, output = check({}, {path: text})
    assert (code, levels(output)) == (0, [("report", LONG)])


@pytest.mark.parametrize(
    ("line", "code"),
    [
        ("# code-standards: allow-long - one table row per line, read top to bottom", 0),
        ("# code-standards: allow-long", 1),
        ("# code-standards: allow-long -", 1),
        ("# code-standards: allow-long - <reason>", 1),
        ("# this one is allowed to be long", 1),
        ("# lizard forgives", 1),
        ("# GENERATED CODE", 1),
    ],
)
def test_only_an_exception_with_a_reason_lets_a_long_function_pass(check, line, code):
    exit_code, output = check({}, {"src/a.py": f"{line}\n{py_function('f', 70)}"})
    assert exit_code == code
    assert levels(output) == [("fail" if code else "report", LONG)]
    if code == 0:
        assert "exception: one table row per line" in output


def test_exception_may_stand_at_the_end_of_the_first_line(check):
    first = "def f(x):  # code-standards: allow-long - one row per item"
    code, output = check({}, {"src/a.py": py_function("f", 70).replace("def f(x):", first)})
    assert (code, levels(output)) == (0, [("report", LONG)])


def test_exception_covers_its_own_function_only(check):
    marker = "// code-standards: allow-long - a fixed list of steps\n[Synthetic]\n"
    second = cs_function("Second", 70).replace("total +=", "count -=")
    text = cs_class("C", marker + cs_function("First", 70), "", second)
    code, output = check({}, {"src/a.cs": text})
    assert code == 1
    assert sorted(levels(output)) == [("fail", LONG), ("report", LONG)]
    assert re.search(r"^fail: .*Second", output, re.MULTILINE)


def test_message_teaches_how_to_split(check):
    _, output = check({}, {"src/a.py": py_function("f", 61)})
    assert "split it where a step has a name of its own" in output
    assert 'Never split into "part 1" and "part 2"' in output


# ---------------------------------------------------------------------------
# Word-for-word copies
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(("size", "code"), [(20, 1), (19, 0)])
def test_word_for_word_copy_fails_at_20_lines(check, size, code):
    # Module-level lines, so the run is exactly `size` long and no function rule applies.
    block = "".join(f"SETTING_{i} = compute({i}, {i * 3})\n" for i in range(size))
    exit_code, output = check(
        {"src/a.py": f"FIRST = 1\n{block}"}, {"src/b.py": f"OTHER = 2\n{block}LAST = 3\n"}
    )
    assert exit_code == code
    assert levels(output) == [("fail", EXACT)] * code


@pytest.mark.parametrize(
    "broken", ["print 'old style'\n", 'text = """never closed\n', "    odd = (1\n"]
)
def test_word_for_word_copy_in_a_file_that_does_not_parse_fails(check, broken):
    lines = [f'NAME_{i} = compute(f"{{base}} no {i}", {i})  # note' for i in range(10)]
    lines += ["def load(path):", '    """Read it.', "", '    In full."""', "    import json"]
    lines += [f"    step_{i} = path.read('a # b', {i})" for i in range(10)]
    block = "\n".join(lines) + "\n"
    code, output = check({"src/a.py": block}, {"src/b.py": block + broken})
    assert (code, levels(output)) == (1, [("fail", EXACT), ("report", REWORDED)])
    assert "21 added code lines" in output


def test_changed_comments_and_spacing_do_not_hide_a_copy(check):
    lines = [f"SETTING_{i} = compute({i}, {i * 3})" for i in range(25)]
    spaced = [f"\n# note {i}\n{line.replace(', ', ',')}  # new" for i, line in enumerate(lines)]
    code, output = check({"src/a.py": "\n".join(lines)}, {"src/b.py": "\n".join(spaced)})
    assert (code, levels(output)) == (1, [("fail", EXACT)])


def test_both_copies_added_at_once_are_one_failure(check):
    block = "".join(f"SETTING_{i} = compute({i}, {i * 3})\n" for i in range(25))
    code, output = check({}, {"src/a.py": block, "src/b.py": block})
    assert (code, levels(output)) == (1, [("fail", EXACT)])


def test_moved_code_shared_imports_and_repeated_data_are_not_copies(check):
    block = "".join(f"SETTING_{i} = compute({i}, {i * 3})\n" for i in range(25))
    imports = "".join(f"import module_{i}\n" for i in range(30))
    usings = "".join(f"using Module{i};\n" for i in range(30))
    zeros = "TABLE = [\n" + "    0.0,\n" * 90 + "]\n"
    base = {"src/old.py": block, "src/i.py": imports, "src/a.cs": usings}
    head = {"src/old.py": None, "src/new.py": block + "NEW = 1\n", "src/j.py": imports}
    head |= {"src/b.cs": usings, "src/zeros.py": zeros}
    code, output = check(base, head)
    assert (code, levels(output)) == (0, [])


def test_editing_an_old_copy_does_not_fail(check):
    block = "".join(f"SETTING_{i} = compute({i}, {i * 3})\n" for i in range(40))
    edited = block.replace("compute(30, 90)", "compute(30, 91)")
    code, output = check({"src/a.py": block, "src/b.py": block}, {"src/a.py": edited})
    assert (code, levels(output)) == (0, [])
    # The same small edit to both copies makes new matching text, but adds only one line of it.
    code, output = check(
        {"src/a.py": block, "src/b.py": block}, {"src/a.py": edited, "src/b.py": edited}
    )
    assert (code, levels(output)) == (0, [])


def test_old_copy_that_moves_to_another_file_word_for_word_is_skipped(check):
    block = "".join(f"SETTING_{i} = compute({i}, {i * 3})\n" for i in range(25))
    rest = "".join(f"KEPT_{i} = {i}\n" for i in range(40))
    base = {"src/a.py": block, "src/b.py": rest + block, "src/c.py": rest.lower()}
    code, output = check(base, {"src/b.py": rest, "src/c.py": rest.lower() + block})
    assert (code, levels(output)) == (0, [])


# ---------------------------------------------------------------------------
# Reworded copies
# ---------------------------------------------------------------------------


def test_reworded_copy_spread_over_functions_in_two_files_fails(check):
    base = {"src/Lamp.cs": cs_class("Lamp", LAMP)}
    code, output = check(base, {"src/Heater.cs": cs_class("Heater", HEATER)})
    # Only the reworded rule sees it: no run of 20 lines matches word for word.
    assert (code, levels(output)) == (1, [("fail", REWORDED)])
    for job in ("Warm", "Dim", "Rest"):
        assert f"{job}Heater" in output
        assert f"{job}Lamp" in output


def test_total_is_over_the_whole_change(check):
    jobs = range(3)
    lamps = {f"src/Lamp{i}.cs": cs_class(f"Lamp{i}", lamp_job(LAMP, i)) for i in jobs}
    # Three functions of 14 or 15 lines: from three files into one, then from one file into three.
    code, output = check(lamps, {"src/Heater.cs": cs_class("Heater", HEATER)})
    assert (code, levels(output)) == (1, [("fail", REWORDED)] * 3)
    assert "44 such lines in the whole change" in output
    fans = {f"src/Fan{i}.cs": cs_class(f"Fan{i}", lamp_job(FAN, i)) for i in jobs}
    code, output = check(dict.fromkeys(lamps), fans)
    assert (code, levels(output)) == (1, [("fail", REWORDED)] * 3)


def renamed_function(name: str, code_lines: int, *, unlike: int = 0) -> str:
    """``py_function`` with other names, and this many of its lines doing something else."""
    lines = py_function(name, code_lines).replace("value_", "other_").split("\n")
    for i in range(1, unlike + 1):
        lines[i] = f"    assert not x[{i}:]"
    return "\n".join(lines)


@pytest.mark.parametrize(("size", "found"), [(39, ("hint", REWORDED)), (40, ("fail", REWORDED))])
def test_reworded_copy_fails_at_40_lines(check, size, found):
    code, output = check(
        {"src/a.py": py_function("f", size)}, {"src/b.py": renamed_function("g", size)}
    )
    assert (code, levels(output)) == (int(size == 40), [found])


@pytest.mark.parametrize(
    ("unlike", "low", "high", "code"), [(9, 0.75, 0.78, 1), (10, 0.73, 0.75, 0)]
)
def test_functions_count_as_alike_from_three_quarters(check, unlike, low, high, code):
    old, new = py_function("f", 50), renamed_function("g", 50, unlike=unlike)
    pair = [code_standards.read_python(text).members[0] for text in (old, new)]
    assert low <= code_standards.alike(*pair) < high
    exit_code, output = check({"src/a.py": old}, {"src/b.py": new})
    assert (exit_code, levels(output)) == (code, [("fail", REWORDED)] * code)


def test_functions_that_call_different_things_are_not_alike(check):
    def calls(name: str, verb: str) -> str:
        steps = [f"    {name}_{i} = pump.{verb}_{i}(x)" for i in range(45)]
        return "\n".join([f"def {name}(x, pump):", *steps, "    return x", ""])

    code, output = check({"src/a.py": calls("f", "open")}, {"src/b.py": calls("g", "close")})
    assert (code, levels(output)) == (0, [])
    code, output = check({}, {"src/c.py": calls("h", "open")})
    assert (code, levels(output)) == (1, [("fail", REWORDED)])


def test_different_functions_of_the_same_size_pass(check):
    base = {"src/a.py": py_function("first", 50)}
    other = "def second(rows):\n    found = {}\n    for row in rows:\n" + "".join(
        f"        if row.kind == 'k{i}':\n            found.setdefault(row.key, []).append({i})\n"
        for i in range(22)
    )
    code, output = check(base, {"src/b.py": other + "    return found\n"})
    assert (code, levels(output)) == (0, [])


def test_near_match_of_20_to_39_lines_is_a_hint(check):
    base = {"src/Lamp.cs": cs_class("Lamp", LAMP)}
    two_jobs = cs_class("Heater", lamp_job(HEATER, 0), "", lamp_job(HEATER, 1))
    code, output = check(base, {"src/Heater.cs": two_jobs})
    assert (code, levels(output)) == (0, [("hint", REWORDED)])
    one_job = cs_class("Fan", lamp_job(FAN, 2))
    code, output = check({}, {"src/Fan.cs": one_job})
    assert (code, levels(output)) == (0, [])


def short_helpers(prefix: str, count: int) -> str:
    """Helpers of 5 code lines, each alike only to the one with its number under another prefix."""
    return "\n".join(
        f"def {prefix}_{i}({prefix}, x):\n"
        f"    if {prefix}.read_{i}(x) is None:\n"
        f"        return {prefix}.open_{i}(x + 1)\n"
        f"    {prefix}_rest = {prefix}.close_{i}(x * 2)\n"
        f"    return max({prefix}_rest, {prefix}.limit_{i})\n"
        for i in range(count)
    )


def test_reworded_helpers_under_8_lines_are_hints_however_many(check):
    code, output = check(
        {"src/a.py": short_helpers("pump", 9)}, {"src/b.py": short_helpers("v", 9)}
    )
    assert (code, levels(output)) == (0, [("hint", REWORDED)])
    assert "45 lines of added functions" in output
    assert output.count("(under 8 code lines: a hint only)") == 9


def test_reworded_long_functions_fail_and_short_ones_beside_them_stay_hints(check):
    def turns(name: str) -> str:
        steps = [f"    {name}_{i} = x.turn_{i}({i})" for i in range(22)]
        return "\n".join([f"def {name}(x):", *steps, "    return x", ""])

    # One short helper shares a file with the long functions; two are in a file of their own.
    pumps = short_helpers("pump", 3).split("\n\n")
    valves = short_helpers("v", 3).split("\n\n")
    old = "\n".join([py_function("f", 24), turns("dial"), pumps[0], ""])
    new = "\n".join([valves[0], renamed_function("g", 24), turns("knob"), ""])
    base = {"src/a.py": old, "src/pump.py": "\n\n".join(pumps[1:])}
    code, output = check(base, {"src/b.py": new, "src/valve.py": "\n\n".join(valves[1:])})
    assert (code, levels(output)) == (1, [("fail", REWORDED), ("hint", REWORDED)])
    assert "48 lines of added functions reword functions in src/a.py" in output
    assert "fail: src/b.py:6:" in output  # the first long function, not the helper on line 1
    assert len(accepted_entries(output)) == 2
    assert all("src/b.py" in entry["copy"] for entry in accepted_entries(output))


@pytest.mark.parametrize(
    ("size", "padding", "found"),
    [
        (8, "", ("fail", REWORDED)),
        (7, "", ("hint", REWORDED)),
        (7, '    """Say what it does."""\n\n    # a note\n', ("hint", REWORDED)),
    ],
)
def test_reworded_function_counts_from_8_code_lines(check, size, padding, found):
    # 33 lines and 7 make 40, so only the floor keeps the 7-line function from failing the change.
    small = renamed_function("small", size).replace("(x):\n", f"(x):\n{padding}")
    base = {"src/a.py": py_function("f", 33) + py_function("tiny", size)}
    code, output = check(base, {"src/b.py": renamed_function("g", 33) + small})
    assert (code, levels(output)) == (int(found[0] == "fail"), [found])


def test_text_lines_of_a_multi_line_f_string_count_as_code_lines(check):
    def query(name: str, pump: str) -> str:
        columns = "".join(f"        column_{i},\n" for i in range(6))
        return (
            f"def {name}({pump}, day):\n"
            f'    {pump}_text = f"""SELECT\n{columns}    FROM readings WHERE day = {{day}}"""\n'
            f"    return [row.name.strip() for row in {pump}.run({pump}_text) if row.size > 3]\n"
        )

    base = {"src/a.py": py_function("f", 33) + query("load", "pump")}
    code, output = check(base, {"src/b.py": renamed_function("g", 33) + query("fetch", "valve")})
    assert (code, levels(output)) == (1, [("fail", REWORDED)])
    assert "43 lines of added functions" in output


@pytest.mark.parametrize(
    ("added", "existing", "found"), [(9, 7, ("fail", REWORDED)), (7, 9, ("hint", REWORDED))]
)
def test_the_8_lines_are_asked_of_the_added_function(check, added, existing, found):
    base = {"src/a.py": py_function("f", 33) + py_function("old", existing)}
    head = {"src/b.py": renamed_function("g", 33) + renamed_function("new", added)}
    code, output = check(base, head)
    assert (code, levels(output)) == (int(found[0] == "fail"), [found])
    assert "new 34-" in output


CS_PROPERTY = """public float {0}Level
{{
    get
    {{
        float {1} = Meter.Read(Limits.Low);
        return Math.Min({1}, Limits.Peak);
    }}
}}"""
CS_EXPRESSION = """public bool {0}Ready =>
    Meter.Read(Limits.Low) > {1}
    && Meter.Read(Limits.Peak) > {1}
    && Clock.Now > {1}
    && Pump.Rate > {1}
    && Pump.Heat > {1}
    && Journal.Size > {1}
    && Limits.Rest > {1};"""


@pytest.mark.parametrize("member", [CS_PROPERTY, CS_EXPRESSION])
def test_csharp_property_of_8_code_lines_counts(check, member):
    base = {
        "src/a.py": py_function("f", 33),
        "src/Lamp.cs": cs_class("Lamp", member.format("Lamp", "lamp")),
    }
    head = {
        "src/b.py": renamed_function("g", 33),
        "src/Heater.cs": cs_class("Heater", member.format("Heater", "coil")),
    }
    code, output = check(base, head)
    assert (code, levels(output)) == (1, [("fail", REWORDED)] * 2)
    assert "8 lines of added functions reword functions in src/Lamp.cs; 41 such" in output


def test_short_reworded_functions_do_not_lift_a_long_one_over_40_lines(check):
    base = {"src/a.py": py_function("f", 24) + short_helpers("pump", 4)}
    code, output = check(base, {"src/b.py": renamed_function("g", 24) + short_helpers("v", 4)})
    assert (code, levels(output)) == (0, [("hint", REWORDED)])
    assert "44 lines of added functions" in output


def test_pair_already_alike_in_the_base_is_skipped(check):
    base = {
        "src/Lamp.cs": cs_class("Lamp", LAMP),
        "src/Heater.cs": cs_class("Heater", HEATER),
    }
    # Rewrite most lines of the old copy: every function counts as written by this change.
    renamed = re.sub(r"\bcoil\b", "element", HEATER).replace("heater", "warmer")
    code, output = check(base, {"src/Heater.cs": cs_class("Heater", renamed)})
    assert (code, levels(output)) == (0, [])
    # The same text beside a base without the old copy fails, so it is the base that excuses it.
    code, output = check(
        {"src/Heater.cs": cs_class("Heater")}, {"src/Heater.cs": cs_class("Heater", renamed)}
    )
    assert (code, levels(output)) == (1, [("fail", REWORDED)])


def test_old_copy_that_moves_to_another_file_is_skipped(check):
    base = {
        "src/Lamp.cs": cs_class("Lamp", LAMP),
        "src/Heater.cs": cs_class("Heater", HEATER, "public int Kept;"),
    }
    moved = re.sub(r"\bcoil\b", "element", HEATER)
    head = {"src/Heater.cs": cs_class("Heater", "public int Kept;")}
    head["src/Climate.cs"] = cs_class("Climate", "public string Zone;", moved)
    code, output = check(base, head)
    assert (code, levels(output)) == (0, [])


def test_new_overload_beside_an_old_copy_is_not_excused_by_it(check):
    overloads = re.sub(r"\b(Warm|Dim|Rest)Fan\b", r"\1Heater", FAN)
    base = {
        "src/Lamp.cs": cs_class("Lamp", LAMP),
        "src/Heater.cs": cs_class("Heater", HEATER),
    }
    code, output = check(base, {"src/Heater.cs": cs_class("Heater", HEATER, overloads)})
    assert (code, levels(output)) == (1, [("fail", REWORDED)] * 2)
    assert "functions in the same file" in output
    assert "functions in src/Lamp.cs" in output


def test_reworded_python_methods_fail(check):
    template = '''
class {0}:
    def load(self, {1}):
        """{4}"""
        {2} = []
        for {3} in {1}.items():
            if {3}.kind != self.kind or {3}.size > {5}:
                self.log.warning(f"{4} {{{3}.name}}")
                continue
            {2}.append({3}.name.strip().lower())
        self.names = sorted(set({2}))
        return len(self.names)

    def merge(self, {1}, *, strict=False):
        {2} = dict(self.table)
        for {3}, value in {1}.table.items():
            if strict and {3} in {2} and {2}[{3}] != value:
                raise KeyError(f"{4} {{{3}}}")
            {2}.setdefault({3}, value)
        self.table = {2}
        self.log.info("{4}", len({2}))
        return self

    def report(self, {1}):
        {2} = max((len(n) for n in self.names), default={5})
        for {3} in self.names:
            {1}.write({3}.ljust({2}) + str(self.table.get({3}, "")))
            {1}.write("{4}")
        if not self.names:
            {1}.write("nothing")
            return False
        {1}.flush()
        return True
'''
    shelf = template.format("Shelf", "source", "kept", "item", "shelf", 40)
    drawer = template.format("Drawer", "origin", "chosen", "entry", "drawer", 12)
    code, output = check({"src/shelf.py": shelf}, {"src/drawer.py": drawer})
    assert (code, levels(output)) == (0, [("hint", REWORDED)])  # 10 + 9 + 10 lines
    crates = template.format("Crate", "feed", "picked", "thing", "crate", 3)
    code, output = check({"src/drawer.py": "VALUE = 1\n"}, {"src/drawer.py": drawer + crates})
    assert (code, levels(output)) == (1, [("fail", REWORDED)] * 2)
    assert "58 lines of added functions reword functions in src/shelf.py" in output


# ---------------------------------------------------------------------------
# Accepted copies, exclusions and unusable configuration
# ---------------------------------------------------------------------------


def accepted_entries(output: str) -> list[dict[str, str]]:
    return [json.loads(entry) for entry in re.findall(r"to accept: (\{.*\})", output)]


@pytest.mark.parametrize("kind", ["exact", "reworded"])
def test_accepted_copy_needs_a_reason_and_is_still_reported(check, repo, capsys, kind):
    copy = HEATER if kind == "reworded" else LAMP
    base = {"src/Lamp.cs": cs_class("Lamp", LAMP)}
    code, output = check(base, {"src/Heater.cs": cs_class("Heater", copy)})
    entries = accepted_entries(output)
    assert code == 1
    assert entries

    def run_with(reason: str) -> tuple[int, str]:
        config = {"accepted_copies": [{**entry, "reason": reason} for entry in entries]}
        repo.commit({CONFIG_FILENAME: json.dumps(config)})
        exit_code = main(["--repo", str(repo.root), "--base", "HEAD~2"])
        captured = capsys.readouterr()
        return exit_code, captured.out + captured.err

    for no_reason in ("", " \n", "<reason>"):
        code, output = run_with(no_reason)
        assert code == 2
        assert "non-empty `id`, `copy` and `reason`" in output
        repo.git("reset", "-q", "--hard", "HEAD~1")
    code, output = run_with("the two devices are certified separately")
    assert code == 0
    assert {level for level, _ in levels(output)} == {"report"}
    assert "accepted: the two devices are certified separately" in output


def test_accepted_word_for_word_copy_covers_that_text_only(check, repo, capsys):
    block = "".join(f"SETTING_{i} = compute({i}, {i * 3})\n" for i in range(25))
    _, output = check({"src/a.py": block}, {"src/b.py": block})
    entry = {**accepted_entries(output)[0], "reason": "kept apart on purpose"}
    grown = "".join(f"EXTRA_{i} = compute({i}, {i * 5})\n" for i in range(25))
    config = json.dumps({"accepted_copies": [entry]})
    repo.commit({CONFIG_FILENAME: config, "src/c.py": grown, "src/d.py": grown})
    assert main(["--repo", str(repo.root), "--base", "HEAD~2"]) == 1
    found = levels(capsys.readouterr().out)
    assert found == [("fail", EXACT), ("report", CONFIG), ("report", EXACT)]


def test_accepted_word_for_word_copy_does_not_cover_other_code_of_the_same_name(check, repo):
    first, second = py_function("run", 25), py_function("run", 25, seed=40)
    _, output = check({"src/a.py": first, "src/c.py": second}, {"src/b.py": first})
    entry = {**accepted_entries(output)[0], "reason": "kept apart on purpose"}
    config = {CONFIG_FILENAME: json.dumps({"accepted_copies": [entry]})}
    codes = []
    for text in (first, second):
        repo.commit({"src/b.py": "VALUE = 1\n"})
        repo.commit({**config, "src/b.py": text})
        codes.append(main(["--repo", str(repo.root), "--base", "HEAD~1"]))
    assert codes == [0, 1]


def test_accepted_reworded_copy_does_not_cover_a_later_one_of_the_same_name(check, repo, capsys):
    def python_class(name: str, *, unlike: int = 0) -> str:
        method = renamed_function("run", 50, unlike=unlike)
        return f"class {name}:\n    " + method.replace("\n", "\n    ") + "\n"

    _, output = check({"src/a.py": py_function("run", 50)}, {"src/b.py": python_class("Fan")})
    entry = {**accepted_entries(output)[0], "reason": "kept apart on purpose"}
    config = {CONFIG_FILENAME: json.dumps({"accepted_copies": [entry]})}
    # The accepted one, another class's method of the same name, and another body in its place.
    later = {
        "accepted": python_class("Fan"),
        "class": python_class("Pump"),
        "body": python_class("Fan", unlike=5),
    }
    codes = {}
    for case, text in later.items():
        repo.commit({"src/b.py": "VALUE = 1\n"})
        repo.commit({**config, "src/b.py": text})
        codes[case] = main(["--repo", str(repo.root), "--base", "HEAD~1"])
    assert codes == {"accepted": 0, "class": 1, "body": 1}


def test_entries_the_change_adds_to_the_configuration_are_shown(check):
    long = py_function("f", 90)
    entry = {"id": "0123456789ab", "copy": "src/b.py ~ src/a.py", "reason": "kept apart"}
    old = json.dumps({"exclude": ["old"]})
    new = json.dumps({"exclude": ["old", "src"], "accepted_copies": [entry]})
    code, output = check({CONFIG_FILENAME: old}, {CONFIG_FILENAME: new, "src/a.py": long})
    assert (code, levels(output)) == (0, [("report", CONFIG)] * 2)
    assert "this change excludes `src` from the check" in output
    assert "accepts copy 0123456789ab, src/b.py ~ src/a.py: kept apart" in output
    code, output = check({}, {"src/a.py": py_function("f", 95)})
    assert (code, levels(output)) == (0, [])


def test_excluded_and_vendored_code_is_skipped_and_counted(check):
    config = json.dumps({"exclude": ["Assets/Samples"]})
    long = cs_class("C", cs_function("F", 90))
    head = {
        CONFIG_FILENAME: config,
        "Assets/Samples/A.cs": long,
        "Assets/Third-Party/B.cs": long,
        "third_party/tool.py": py_function("f", 90),
        "src/Form.Designer.cs": long,
        "src/kept.py": "VALUE = 1\n",
    }
    code, output = check({}, head)
    assert (code, levels(output)) == (0, [("report", CONFIG)])
    assert "4 vendored, generated or excluded files skipped" in output
    code, _ = check({}, {"Assets/SamplesOfOurs/A.cs": long})
    assert code == 1


@pytest.mark.parametrize(
    "config",
    [
        "{not json",
        "[]",
        '{"excludes": []}',
        '{"exclude": "src"}',
        '{"exclude": ["../src"]}',
        '{"exclude": ["."]}',
        '{"accepted_copies": [{"id": "abc"}]}',
    ],
)
def test_unusable_configuration_exits_2(check, config):
    assert check({}, {CONFIG_FILENAME: config, "src/a.py": "VALUE = 1\n"})[0] == 2


# ---------------------------------------------------------------------------
# Command line, staged index and hook
# ---------------------------------------------------------------------------


def test_report_only_prints_the_failure_and_exits_0(check):
    code, output = check({}, {"src/a.py": py_function("f", 61)}, "--report-only")
    assert (code, levels(output)) == (0, [("fail", LONG)])
    assert "report only: not failing" in output


def test_unknown_ref_and_missing_repository_exit_2(repo, tmp_path, capsys):
    assert main(["--repo", str(repo.root), "--base", "no-such-ref"]) == 2
    assert main(["--repo", str(tmp_path / "absent"), "--base", "HEAD"]) == 2
    assert "Error:" in capsys.readouterr().err


def test_base_is_the_merge_base(repo):
    repo.git("checkout", "-q", "-b", "feature")
    repo.commit({"src/a.py": "VALUE = 1\n"})
    repo.git("checkout", "-q", "main")
    repo.commit({"src/long.py": py_function("f", 90)})
    # Compared with the tip of main, the deleted function would hide this new one as a move.
    repo.git("checkout", "-q", "feature")
    repo.commit({"src/mine.py": py_function("f", 90)})
    assert main(["--repo", str(repo.root), "--base", "main"]) == 1


def test_missing_lizard_exits_2_instead_of_passing(repo, monkeypatch, capsys):
    monkeypatch.setitem(sys.modules, "lizard", None)
    repo.commit({"src/a.py": "def f():\n    return 1\n"})
    assert main(["--repo", str(repo.root), "--base", "HEAD~1"]) == 2
    assert "pip install 'lizard" in capsys.readouterr().err


def test_file_names_with_spaces_and_accents_are_checked(check):
    code, output = check({}, {"src/a b/Größe.py": py_function("f", 61)})
    assert code == 1
    assert "src/a b/Größe.py:1:" in output


def test_staged_checks_the_index_and_not_the_working_tree(repo, capsys):
    repo.stage({"src/a.py": py_function("f", 61)})
    (repo.root / "src/a.py").write_text("VALUE = 1\n", encoding="utf-8")
    assert main(["--repo", str(repo.root), "--staged"]) == 1
    repo.stage({"src/a.py": "VALUE = 1\n"})
    (repo.root / "src/a.py").write_text(py_function("f", 61), encoding="utf-8")
    assert main(["--repo", str(repo.root), "--staged"]) == 0


def test_staged_works_before_the_first_commit(tmp_path):
    fresh = Repo(tmp_path / "fresh")
    fresh.stage({"src/a.py": py_function("f", 61)})
    assert main(["--repo", str(fresh.root), "--staged"]) == 1


def test_staged_skips_a_merge_in_progress(repo, capsys):
    repo.git("checkout", "-q", "-b", "feature")
    repo.commit({"src/a.py": "VALUE = 1\n"})
    repo.git("checkout", "-q", "main")
    repo.commit({"src/long.py": py_function("f", 90)})
    repo.git("checkout", "-q", "feature")
    repo.git("merge", "-q", "--no-commit", "--no-ff", "main")
    assert main(["--repo", str(repo.root), "--staged"]) == 0
    assert "a merge is in progress" in capsys.readouterr().out


def test_lizard_requirement_matches_the_package():
    declared = (REPO_ROOT / "pyproject.toml").read_text(encoding="utf-8")
    assert f'"{code_standards.LIZARD_REQUIREMENT}"' in declared


def test_the_check_passes_its_own_length_rule():
    path = REPO_ROOT / "src" / "lab_repo_kit" / "code_standards.py"
    functions = code_standards.measure_functions(path.name, path.read_text(encoding="utf-8"))
    assert functions
    assert [f.name for f in functions if f.code_lines > code_standards.LENGTH_LIMIT] == []


def test_hook_leaves_the_check_out_by_default(repo):
    assert install_githooks.main(["--repo", str(repo.root), "--with-quality-guard"]) == 0
    assert not (repo.root / ".githooks" / "code_standards.py").exists()
    assert "code_standards" not in (repo.root / ".githooks/pre-commit").read_text(encoding="utf-8")


def _commit_through_hook(repo: Repo, *args: str) -> subprocess.CompletedProcess[str]:
    python_dir = str(Path(sys.executable).parent)
    return subprocess.run(
        ["git", "-C", str(repo.root), "commit", "-m", "synthetic", *args],
        capture_output=True,
        text=True,
        env={**os.environ, "PATH": f"{python_dir}{os.pathsep}{os.environ['PATH']}"},
        check=False,
    )


def test_hook_with_the_switch_blocks_a_long_function(repo):
    # The repository's own environment is the hook's Python; here it is the one running the tests.
    venv_bin = repo.root / ".venv" / "bin"
    venv_bin.mkdir(parents=True)
    launcher = venv_bin / "python"
    launcher.write_text(f'#!/bin/sh\nexec "{sys.executable}" "$@"\n', encoding="utf-8")
    launcher.chmod(0o755)
    options = ["--with-code-standards", "--no-commit-msg", "--exclude-prefix", "Assets/"]
    assert install_githooks.main(["--repo", str(repo.root), *options]) == 0

    # An excluded asset folder can still hold code, so its functions are checked.
    repo.stage({"Assets/Long.cs": cs_class("C", cs_function("F", 61))})
    blocked = _commit_through_hook(repo)
    assert blocked.returncode != 0
    assert LONG in blocked.stdout + blocked.stderr
    repo.stage({"Assets/Long.cs": cs_class("C", cs_function("F", 60))})
    passed = _commit_through_hook(repo)
    assert passed.returncode == 0, passed.stdout + passed.stderr

    # `git commit --only` stages into a temporary index, which the check must read.
    (repo.root / "Assets/Long.cs").write_text(cs_class("C", cs_function("F", 61)), encoding="utf-8")
    blocked = _commit_through_hook(repo, "--only", "Assets/Long.cs")
    assert blocked.returncode != 0
    assert LONG in blocked.stdout + blocked.stderr
