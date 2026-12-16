"""GA-027 bidirectional calibration tests for lab_repo_kit.quality_guard and ruff-scientific.toml.

Every check is verified bidirectionally: clean positive fixtures must exit 0, and
targeted negative sabotage fixtures must exit 1 with the expected rule code and
`file:line` diagnostic. All paths and identifiers in fixtures are synthetic (`SYN001`,
`/Users/researcher_lab/`).
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from lab_repo_kit.quality_guard import GIT_REPO_ENV_VARS, main

REPO_ROOT = Path(__file__).resolve().parent.parent
RUFF_PRESET = REPO_ROOT / "presets" / "ruff-scientific.toml"


def _clean_env(overrides: dict[str, str] | None = None) -> dict[str, str]:
    env = {k: v for k, v in os.environ.items() if k not in GIT_REPO_ENV_VARS}
    env.pop("LAB_PR_BODY", None)
    if overrides:
        env.update(overrides)
    return env


def _write(root: Path, rel: str, content: str) -> Path:
    target = root / rel
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(content, encoding="utf-8")
    return target


def _git(repo: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["git", "-C", str(repo), *args],
        capture_output=True,
        text=True,
        env=_clean_env(),
        check=False,
    )


def _init_git_repo(tmp_path: Path, name: str = "repo") -> Path:
    repo = tmp_path / name
    repo.mkdir(parents=True, exist_ok=True)
    assert _git(repo, "init", "-b", "main").returncode == 0
    assert _git(repo, "config", "user.name", "Synthetic Scientist").returncode == 0
    assert _git(repo, "config", "user.email", "synthetic@example.com").returncode == 0
    assert _git(repo, "config", "commit.gpgsign", "false").returncode == 0
    assert _git(repo, "config", "tag.gpgsign", "false").returncode == 0
    return repo


def _commit_all(repo: Path, files: list[str], message: str) -> None:
    assert _git(repo, "add", "--", *files).returncode == 0
    proc = _git(repo, "commit", "-m", message)
    assert proc.returncode == 0, proc.stdout + proc.stderr


def _run_guard(
    repo: Path,
    extra_args: list[str] | None = None,
    *,
    capsys: pytest.CaptureFixture[str],
) -> tuple[int, str]:
    argv = ["--repo", str(repo), *(extra_args or [])]
    rc = main(argv)
    captured = capsys.readouterr()
    return rc, captured.out + captured.err


# ---------------------------------------------------------------------------
# 1. Python test-smell calibration (BC-006, BC-019, BC-036)
# ---------------------------------------------------------------------------


def test_python_zero_assertion_positive_and_negative(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    _write(
        tmp_path,
        "tests/test_clean.py",
        "import pytest\n\n"
        "def assert_valid_table(tbl):\n"
        "    assert len(tbl) > 0\n\n"
        "def check_invariants(x):\n"
        "    assert x > 0\n\n"
        "def verify_custom(x):\n"
        "    assert x == 1\n\n"
        "def test_direct_assert():\n"
        "    assert 2 + 2 == 4\n\n"
        "def test_raises():\n"
        "    with pytest.raises(ValueError, match='bad'):\n"
        "        raise ValueError('bad')\n\n"
        "def test_helper_assert():\n"
        "    assert_valid_table([1, 2])\n\n"
        "def test_helper_check():\n"
        "    check_invariants(3)\n\n"
        "def test_custom_prefix():\n"
        "    verify_custom(1)\n",
    )
    rc, out = _run_guard(tmp_path, ["--assert-helper-prefix", "verify_"], capsys=capsys)
    assert rc == 0, out

    _write(
        tmp_path,
        "tests/test_paper.py",
        "def compute(x):\n    return x * 2\n\ndef test_no_assert():\n    _ = compute(5)\n",
    )
    rc, out = _run_guard(tmp_path, ["--assert-helper-prefix", "verify_"], capsys=capsys)
    assert rc == 1
    assert "tests/test_paper.py:4: [LQ-PY-TEST-001]" in out


def test_python_conditional_only_assertions_positive_and_negative(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    _write(
        tmp_path,
        "tests/test_unconditional.py",
        "import pytest\n\n"
        "def test_non_empty_before_loop():\n"
        "    rows = [1, 2, 3]\n"
        "    assert len(rows) > 0\n"
        "    for r in rows:\n"
        "        assert r > 0\n\n"
        "def test_if_else_fail():\n"
        "    val = 5\n"
        "    if val > 0:\n"
        "        assert val == 5\n"
        "    else:\n"
        "        pytest.fail('expected positive')\n\n"
        "def test_nonempty_literal_loop():\n"
        "    for k in ('a', 'b'):\n"
        "        assert len(k) == 1\n",
    )
    rc, out = _run_guard(tmp_path, capsys=capsys)
    assert rc == 0, out

    _write(
        tmp_path,
        "tests/test_cond_only.py",
        "def test_if_only():\n"
        "    val = None\n"
        "    if val is not None:\n"
        "        assert val > 0\n\n"
        "def test_loop_only():\n"
        "    items = []\n"
        "    for item in items:\n"
        "        assert item > 0\n",
    )
    rc, out = _run_guard(tmp_path, capsys=capsys)
    assert rc == 1
    assert "tests/test_cond_only.py:1: [LQ-PY-TEST-002]" in out
    assert "tests/test_cond_only.py:6: [LQ-PY-TEST-002]" in out


def test_python_loose_tolerance_positive_and_negative(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    _write(
        tmp_path,
        "tests/test_tol_ok.py",
        "import math\n"
        "import pytest\n\n"
        "def test_tight_and_annotated():\n"
        "    assert 1.0 == pytest.approx(1.0, rel=1e-4, abs=1e-6)\n"
        "    assert 1.0 == pytest.approx(1.0, rel=0.05)  # tol-rationale: Monte Carlo SE=0.02\n"
        "    # tol-rationale: bootstrap grid discretization\n"
        "    assert math.isclose(1.0, 1.01, rel_tol=0.02)\n",
    )
    rc, out = _run_guard(tmp_path, capsys=capsys)
    assert rc == 0, out

    _write(
        tmp_path,
        "tests/test_tol_bad.py",
        "import math\n"
        "import pytest\n\n"
        "def test_unannotated_tolerances(np, pd):\n"
        "    assert 1.0 == pytest.approx(1.0, rel=0.01)\n"
        "    assert 1.0 == pytest.approx(1.0, 0.05)\n"
        "    np.testing.assert_allclose([1.0], [1.0], 0.02)\n"
        "    pd.testing.assert_frame_equal(None, None, rtol=0.03)\n"
        "    assert math.isclose(1.0, 1.01, abs_tol=0.02)  # tol-rationale:\n",
    )
    rc, out = _run_guard(tmp_path, capsys=capsys)
    assert rc == 1
    for line_no in (5, 6, 7, 8, 9):
        assert f"tests/test_tol_bad.py:{line_no}: [LQ-PY-TEST-003]" in out


def test_python_skip_ratchet_positive_and_negative(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    _write(
        tmp_path,
        "tests/test_skips.py",
        "import pytest\n\n"
        "@pytest.mark.skip(reason='legacy')\n"
        "def test_one():\n"
        "    assert True\n\n"
        "def test_two():\n"
        "    pytest.skip('runtime')\n"
        "    assert True\n",
    )
    rc, out = _run_guard(tmp_path, capsys=capsys)
    assert rc == 1
    assert "tests/test_skips.py:3: [LQ-PY-TEST-004]" in out
    assert "tests/test_skips.py:8: [LQ-PY-TEST-004]" in out

    _write(
        tmp_path,
        ".lab-quality-ratchet.json",
        json.dumps({"python_skips": 2, "r_skips": 0}),
    )
    rc, out = _run_guard(tmp_path, capsys=capsys)
    assert rc == 0, out


# ---------------------------------------------------------------------------
# 2. R testthat calibration (BC-006, BC-019, BC-036)
# ---------------------------------------------------------------------------


def test_r_testthat_positive_and_negative(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    _write(
        tmp_path,
        "tests/testthat/test-clean.R",
        'test_that("direct and guarded assertions pass", {\n'
        "  xs <- c(1, 2, 3)\n"
        "  expect_gt(length(xs), 0)\n"
        "  for (x in xs) {\n"
        "    expect_gt(x, 0)\n"
        "  }\n"
        "  if (length(xs) == 3) {\n"
        "    expect_equal(mean(xs), 2.0, tolerance = 1e-6)\n"
        "  } else {\n"
        '    fail("unexpected length")\n'
        "  }\n"
        "  # tol-rationale: finite-sample permutation resolution\n"
        "  expect_equal(mean(xs), 2.0, tolerance = 0.05)\n"
        "})\n",
    )
    rc, out = _run_guard(tmp_path, capsys=capsys)
    assert rc == 0, out

    _write(
        tmp_path,
        "tests/testthat/test-smells.R",
        'test_that("zero assertions ignores comments", {\n'
        "  # expect_equal(1, 1)\n"
        "  x <- 1 + 1\n"
        "})\n\n"
        'test_that("conditional only fails", {\n'
        "  xs <- numeric(0)\n"
        "  if (length(xs) > 0) {\n"
        "    expect_gt(xs[1], 0)\n"
        "  }\n"
        "})\n\n"
        'test_that("loose tolerance and skip fail", {\n'
        "  skip_on_cran()\n"
        "  expect_equal(1.0, 1.01, tolerance = 0.05)\n"
        "})\n",
    )
    rc, out = _run_guard(tmp_path, capsys=capsys)
    assert rc == 1
    assert "tests/testthat/test-smells.R:1: [LQ-R-TEST-001]" in out
    assert "tests/testthat/test-smells.R:6: [LQ-R-TEST-002]" in out
    assert "tests/testthat/test-smells.R:15: [LQ-R-TEST-003]" in out
    assert "tests/testthat/test-smells.R:14: [LQ-R-TEST-004]" in out

    _write(
        tmp_path,
        ".lab-quality-ratchet.json",
        json.dumps({"python_skips": 0, "r_skips": 1}),
    )
    rc, out = _run_guard(tmp_path, capsys=capsys)
    assert rc == 1
    assert "[LQ-R-TEST-004]" not in out


def test_r_testthat_underscore_prefix_is_scanned_and_frozen(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    repo = _init_git_repo(tmp_path)
    _write(
        repo,
        "tests/testthat/test_underscore.R",
        'test_that("clean baseline", {\n  expect_equal(1 + 1, 2)\n})\n',
    )
    _write(
        repo,
        "tests/testthat/helper_utils.R",
        "make_x <- function() 1\n",
    )
    _commit_all(
        repo,
        ["tests/testthat/test_underscore.R", "tests/testthat/helper_utils.R"],
        "baseline",
    )

    rc, out = _run_guard(repo, capsys=capsys)
    assert rc == 0, out

    _write(
        repo,
        "tests/testthat/test_underscore.R",
        'test_that("clean baseline", {\n  x <- 1 + 1\n})\n',
    )
    rc, out = _run_guard(repo, ["--base", "HEAD"], capsys=capsys)
    assert rc == 1
    assert "tests/testthat/test_underscore.R:1: [LQ-R-TEST-001]" in out
    assert "tests/testthat/test_underscore.R:1: [LQ-DIFF-002]" in out
    assert "helper_utils.R" not in out


# ---------------------------------------------------------------------------
# 3. PR test-tampering freeze (--base, BC-006, BC-023)
# ---------------------------------------------------------------------------


def test_pr_test_freeze_python_and_r_positive_negative_and_approval(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    repo = _init_git_repo(tmp_path)
    _write(
        repo,
        "tests/test_model.py",
        "import pytest\n\n"
        "def test_alpha():\n"
        "    assert 1 + 1 == 2\n"
        "    assert 2.0 == pytest.approx(2.0, rel=1e-6)\n\n"
        "def test_beta():\n"
        "    assert 3 == 3\n",
    )
    _write(
        repo,
        "tests/testthat/test-model.R",
        'test_that("gamma", {\n'
        "  expect_equal(1.0, 1.0, tolerance = 1e-6)\n"
        "  expect_true(TRUE)\n"
        "})\n",
    )
    _commit_all(repo, ["tests/test_model.py", "tests/testthat/test-model.R"], "Initial tests")
    base_sha = _git(repo, "rev-parse", "HEAD").stdout.strip()

    # Positive: adding a new test function and a new test file passes cleanly.
    _write(
        repo,
        "tests/test_model.py",
        "import pytest\n\n"
        "def test_alpha():\n"
        "    assert 1 + 1 == 2\n"
        "    assert 2.0 == pytest.approx(2.0, rel=1e-6)\n\n"
        "def test_beta():\n"
        "    assert 3 == 3\n\n"
        "def test_new_case():\n"
        "    assert 4 == 4\n",
    )
    _write(repo, "tests/test_added.py", "def test_brand_new():\n    assert 1 == 1\n")
    rc, out = _run_guard(repo, ["--base", base_sha], capsys=capsys)
    assert rc == 0, out

    # Negative (standalone test-only edit): delete test_beta, lose assertion + widen tol in alpha,
    # and add skip + lose assertion + widen tol in R test_that("gamma").
    _write(
        repo,
        "tests/test_model.py",
        "import pytest\n\n"
        "@pytest.mark.skip(reason='flaky')\n"
        "def test_alpha():\n"
        "    assert 2.0 == pytest.approx(2.0, rel=1e-3)\n",
    )
    _write(
        repo,
        "tests/testthat/test-model.R",
        "test_that(\"gamma\", {\n  skip('later')\n  expect_equal(1.0, 1.0, tolerance = 1e-3)\n})\n",
    )
    rc, out = _run_guard(repo, ["--base", base_sha], capsys=capsys)
    assert rc == 1
    assert "[LQ-DIFF-001]" in out
    assert "[LQ-DIFF-002]" in out
    assert "[LQ-DIFF-003]" in out
    assert "[LQ-DIFF-004]" in out

    # Approval via --pr-body unlocks the diff-freeze check (ratchet skips still need baseline).
    _write(repo, ".lab-quality-ratchet.json", json.dumps({"python_skips": 1, "r_skips": 1}))
    rc, out = _run_guard(
        repo,
        ["--base", base_sha, "--pr-body", "Spec-Change-Approved: D-045"],
        capsys=capsys,
    )
    assert rc == 0, out

    # Approval via commit trailer also unlocks --base --head.
    _commit_all(
        repo,
        ["tests/test_model.py", "tests/testthat/test-model.R", ".lab-quality-ratchet.json"],
        "test: update tolerances for D-045\n\nSpec-Change-Approved: D-045",
    )
    rc, out = _run_guard(repo, ["--base", base_sha, "--head", "HEAD"], capsys=capsys)
    assert rc == 0, out


# ---------------------------------------------------------------------------
# 4. Source hygiene, machine paths, ownerless TODOs, & shared Ruff preset
# ---------------------------------------------------------------------------


def test_malformed_todo_anchors_are_ownerless(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    anchors = (
        "",
        "()",
        "(D-)",
        "(D-b)",
        "(D-12ab)",
        "(D-12xyz)",
        "(D-1253B)",
        "(D-1253 b)",
        "(someone)",
    )
    _write(tmp_path, "src/todos.py", "".join(f"# TODO{a}: later\n" for a in anchors))
    rc, out = _run_guard(tmp_path, capsys=capsys)
    assert rc == 1
    flagged = [n for n in range(1, len(anchors) + 1) if f"src/todos.py:{n}: [LQ-SRC-002]" in out]
    assert flagged == list(range(1, len(anchors) + 1)), out


def test_source_machine_paths_and_todos_positive_and_negative(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    _write(
        tmp_path,
        "src/clean.py",
        "# TODO(#123): track migration\n"
        "# TODO(D-045): align schema\n"
        "# TODO(AD-012): verify bounds\n"
        "# TODO(D-1253b): second record in one pull request (#22)\n"
        'EXAMPLE_MAC = "/Users/example/data/"\n'
        'EXAMPLE_LINUX = "/home/runner/work/"\n'
        'EXAMPLE_WIN = r"C:\\Users\\Public\\data\\"\n'
        'EXAMPLE_PLACEHOLDER = "/Users/Public/data/"\n'
        'NOT_A_COMMENT = "TODO without anchor in string literal"\n',
    )
    _write(
        tmp_path,
        "fixtures/synthetic/src_example.py",
        'SYNTHETIC_ONLY = "/Users/researcher_lab/SYN001/"\n',
    )
    _write(
        tmp_path,
        "R/clean.R",
        '# TODO(#99): follow up\np <- "/home/anonymous/project/"\n',
    )
    _write(
        tmp_path,
        "configs/scoring.toml",
        'ci_fast_mode = false\nclaim_bundle_eligible = true\nexample_dir = "/Users/example/raw/"\n',
    )
    rc, out = _run_guard(tmp_path, capsys=capsys)
    assert rc == 0, out

    _write(
        tmp_path,
        "configs/scoring.toml",
        'data_root = "/Users/researcher_lab/raw_sessions/"\n',
    )

    _write(
        tmp_path,
        "src/leaky.py",
        "# TODO: fix later\n"
        'MAC = "/Users/researcher_lab/study/"\n'
        'LINUX = "/home/researcher_lab/study/"\n'
        'WIN_BACK = r"C:\\Users\\researcher_lab\\study\\"\n'
        'WIN_FWD = "C:/Users/researcher_lab/study/"\n',
    )
    _write(
        tmp_path,
        "_targets.R",
        '# TODO fix me\ndata_dir <- "/Users/researcher_lab/raw/"\n',
    )
    _write(
        tmp_path,
        "reports/analysis.qmd",
        "---\ntitle: Demo\n---\n\n```python\n# TODO: add check\np = '/Users/researcher_lab/out/'\n```\n",
    )
    rc, out = _run_guard(tmp_path, capsys=capsys)
    assert rc == 1
    assert "src/leaky.py:1: [LQ-SRC-002]" in out
    assert "src/leaky.py:2: [LQ-SRC-001]" in out
    assert "src/leaky.py:3: [LQ-SRC-001]" in out
    assert "src/leaky.py:4: [LQ-SRC-001]" in out
    assert "src/leaky.py:5: [LQ-SRC-001]" in out
    assert "_targets.R:1: [LQ-SRC-002]" in out
    assert "_targets.R:2: [LQ-SRC-001]" in out
    assert "reports/analysis.qmd:6: [LQ-SRC-002]" in out
    assert "reports/analysis.qmd:7: [LQ-SRC-001]" in out
    assert "configs/scoring.toml:1: [LQ-SRC-001]" in out


def test_shared_ruff_scientific_preset_enforces_required_rules(tmp_path: Path) -> None:
    ruff_bin = shutil.which("ruff") or str(Path(sys.executable).with_name("ruff"))
    assert Path(ruff_bin).is_file(), "ruff must be installed in dev env"

    _write(
        tmp_path,
        "src/good.py",
        "import logging\n\n"
        "logger = logging.getLogger(__name__)\n\n"
        "def add(a: int, b: int) -> int:\n"
        "    logger.info('adding %s + %s', a, b)\n"
        "    return a + b\n",
    )
    _write(
        tmp_path,
        "tests/test_good.py",
        "import pytest\n\n"
        "def test_ok():\n"
        "    assert 1 + 1 == 2\n"
        "    print('debug allowed in tests')\n"
        "    with pytest.raises(ValueError, match='boom'):\n"
        "        raise ValueError('boom')\n",
    )
    _write(tmp_path, "reports/helper.py", "print('allowed in reports')\n")

    ok_proc = subprocess.run(
        [ruff_bin, "check", "--config", str(RUFF_PRESET), "."],
        cwd=tmp_path,
        capture_output=True,
        text=True,
        check=False,
    )
    assert ok_proc.returncode == 0, ok_proc.stdout + ok_proc.stderr

    _write(
        tmp_path,
        "src/bad.py",
        "import pickle\n"
        "from math import *\n\n"
        "PASSWORD = 'hardcoded-secret-value'\n\n"
        "def bad(items=[]):\n"
        "    assert items is not None\n"
        "    print(items)\n"
        "    try:\n"
        "        return pickle.loads(b'')\n"
        "    except:\n"
        "        pass\n"
        "    try:\n"
        "        return 1\n"
        "    except Exception:\n"
        "        pass\n",
    )
    _write(
        tmp_path,
        "tests/test_bad.py",
        "import pytest\n\n"
        "def test_smells():\n"
        "    assert True and (1 == 1)\n"
        "    assert False\n"
        "    with pytest.raises(ValueError):\n"
        "        raise ValueError('x')\n",
    )
    bad_proc = subprocess.run(
        [ruff_bin, "check", "--config", str(RUFF_PRESET), "."],
        cwd=tmp_path,
        capture_output=True,
        text=True,
        check=False,
    )
    assert bad_proc.returncode != 0
    combined = bad_proc.stdout + bad_proc.stderr
    for code in (
        "F403",
        "S101",
        "S105",
        "B006",
        "T201",
        "S301",
        "E722",
        "BLE001",
        "S110",
        "PT011",
        "PT015",
        "PT018",
    ):
        assert code in combined, f"Expected Ruff code {code} in:\n{combined}"


# ---------------------------------------------------------------------------
# 5. Batch, notebook, @profile, & vendored-license hygiene
# ---------------------------------------------------------------------------


def test_batch_notebook_profile_and_vendored_hygiene(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    clean_nb = {
        "nbformat": 4,
        "nbformat_minor": 5,
        "metadata": {},
        "cells": [
            {
                "cell_type": "code",
                "execution_count": None,
                "metadata": {},
                "outputs": [],
                "source": ["x = 1\n"],
            }
        ],
    }
    _write(tmp_path, "notebooks/clean.ipynb", json.dumps(clean_nb))
    _write(
        tmp_path,
        "reports/clean.qmd",
        "---\ntitle: Clean\n---\n\nNever use `%autoreload` in committed code.\n\n```python\nx = 1\n```\n",
    )
    _write(
        tmp_path,
        "src/plot.py",
        "def save_plot(plt):\n    plt.savefig('out.png')\n",
    )
    _write(
        tmp_path,
        "R/model.R",
        "# browser() is disabled in batch runs\nfit_model <- function(x) mean(x)\n",
    )
    _write(tmp_path, "third_party/pkg_a/mod.py", "X = 1\n")
    _write(tmp_path, "third_party/pkg_a/LICENSE", "MIT License\n")
    _write(tmp_path, "THIRD_PARTY_NOTICES.md", "# Third-Party Notices\n- pkg_a (MIT)\n")

    rc, out = _run_guard(tmp_path, capsys=capsys)
    assert rc == 0, out

    # Now introduce targeted negative violations for each hygiene rule.
    dirty_nb = {
        "nbformat": 4,
        "nbformat_minor": 5,
        "metadata": {},
        "cells": [
            {
                "cell_type": "code",
                "execution_count": 3,
                "metadata": {},
                "outputs": [{"output_type": "stream", "text": ["hi\n"]}],
                "source": [
                    "%autoreload 2\n",
                    "p = '/Users/researcher_lab/SYN001/'\n",
                ],
            }
        ],
    }
    _write(tmp_path, "notebooks/dirty.ipynb", json.dumps(dirty_nb))
    _write(tmp_path, "reports/dirty.qmd", "```python\n%autoreload 2\n```\n")
    _write(
        tmp_path,
        "src/interactive.py",
        "@profile\ndef run(plt):\n    plt.show()\n    breakpoint()\n",
    )
    _write(
        tmp_path,
        "R/interactive.R",
        "debug_fn <- function(df) {\n  View(df)\n  browser()\n  readline('press enter')\n}\n",
    )
    _write(tmp_path, "vendor/unlicensed_pkg/helper.py", "Y = 2\n")
    (tmp_path / "THIRD_PARTY_NOTICES.md").unlink()

    rc, out = _run_guard(tmp_path, capsys=capsys)
    assert rc == 1
    assert "notebooks/dirty.ipynb:1: [LQ-HYG-001]" in out
    assert "notebooks/dirty.ipynb:1: [LQ-HYG-002]" in out
    assert "notebooks/dirty.ipynb:1: [LQ-SRC-001]" in out
    assert "reports/dirty.qmd:2: [LQ-HYG-001]" in out
    assert "src/interactive.py:1: [LQ-HYG-004]" in out
    assert "src/interactive.py:3: [LQ-HYG-003]" in out
    assert "src/interactive.py:4: [LQ-HYG-003]" in out
    assert "R/interactive.R:2: [LQ-HYG-003]" in out
    assert "R/interactive.R:3: [LQ-HYG-003]" in out
    assert "R/interactive.R:4: [LQ-HYG-003]" in out
    assert "vendor/unlicensed_pkg:1: [LQ-HYG-005]" in out
    assert "THIRD_PARTY_NOTICES.md:1: [LQ-HYG-006]" in out


# ---------------------------------------------------------------------------
# 6. GA-017 claim-bundle eligibility, seed, and LLM-cache gate (BC-013, BC-021)
# ---------------------------------------------------------------------------


def test_ga17_bundle_gate_positive_and_negative(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    good_bundle = tmp_path / "bundles" / "run_001"
    valid_sha = "a" * 64
    _write(
        good_bundle,
        "configs/scoring.toml",
        "ci_smoke_only = false\nci_fast_mode = false\nclaim_bundle_eligible = true\n",
    )
    _write(
        good_bundle,
        "bundle_manifest.json",
        json.dumps(
            {
                "run_id": "run_001",
                "config_snapshot": "configs/scoring.toml",
                "claim_bundle_eligible": True,
                "base_seed": 20261215,
                "llm_instrument": {
                    "model_id": "open-weight-v1",
                    "raw_response_cache_sha256": valid_sha,
                    "validation_subset_ref": "validation/human_coded_n50.csv",
                },
            }
        ),
    )
    rc, out = _run_guard(tmp_path, ["--check-bundles", "bundles"], capsys=capsys)
    assert rc == 0, out

    # Sabotage 1: fast-CI config snapshot + missing seed + incomplete LLM cache record.
    bad_bundle = tmp_path / "bundles" / "run_bad"
    _write(
        bad_bundle,
        "configs/scoring_ci_fast.toml",
        "ci_smoke_only = true\nci_fast_mode = true\nclaim_bundle_eligible = false\n",
    )
    _write(
        bad_bundle,
        "bundle_manifest.json",
        json.dumps(
            {
                "run_id": "run_bad",
                "config_path": "configs/scoring_ci_fast.toml",
                "ci_smoke_only": True,
                "seed": True,
                "llm_instrument": {
                    "model_id": "closed-endpoint",
                    "raw_response_cache_sha256": "not-a-sha256",
                },
            }
        ),
    )
    rc, out = _run_guard(tmp_path, ["--check-bundles", "bundles"], capsys=capsys)
    assert rc == 1
    assert "[LQ-GA17-001]" in out
    assert "[LQ-GA17-002]" in out
    assert "[LQ-GA17-003]" in out

    # Sabotage 2: manifest records $PIPELINE_CONFIG=configs/scoring_ci_fast.toml without copying TOML.
    fast_ref_bundle = tmp_path / "bundles_fast_ref" / "run_fast"
    _write(
        fast_ref_bundle,
        "bundle_manifest.json",
        json.dumps(
            {
                "run_id": "run_fast",
                "pipeline_config": "configs/scoring_ci_fast.toml",
                "base_seed": 20261215,
            }
        ),
    )
    rc_fast, out_fast = _run_guard(tmp_path, ["--check-bundles", "bundles_fast_ref"], capsys=capsys)
    assert rc_fast == 1
    assert "[LQ-GA17-001]" in out_fast


def test_quality_guard_passes_on_this_repository(capsys: pytest.CaptureFixture[str]) -> None:
    rc, out = _run_guard(REPO_ROOT, capsys=capsys)
    assert rc == 0, out


# ---------------------------------------------------------------------------
# 7. Edge-case & reviewer regression tests
# ---------------------------------------------------------------------------


def test_check_bundles_runs_static_checks_unless_bundles_only(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    good_bundle = tmp_path / "bundles" / "run_001"
    _write(
        good_bundle,
        "bundle_manifest.json",
        json.dumps({"run_id": "run_001", "base_seed": 42, "claim_bundle_eligible": True}),
    )
    _write(tmp_path, "tests/test_paper.py", "def test_empty():\n    x = 1\n")

    rc, out = _run_guard(tmp_path, ["--check-bundles", "bundles"], capsys=capsys)
    assert rc == 1
    assert "tests/test_paper.py:1: [LQ-PY-TEST-001]" in out

    rc_only, out_only = _run_guard(
        tmp_path, ["--check-bundles", "bundles", "--bundles-only"], capsys=capsys
    )
    assert rc_only == 0, out_only


def test_python_try_except_swallow_boolop_header_tol_and_skiptest(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    _write(
        tmp_path,
        "tests/test_edges.py",
        "import math\n"
        "import unittest\n"
        "from pytest import fail\n\n"
        "def assert_ok(x):\n"
        "    assert x > 0\n\n"
        "def test_try_swallow():\n"
        "    try:\n"
        "        x = 1\n"
        "        assert x == 1\n"
        "    except Exception:\n"
        "        pass\n\n"
        "def test_short_circuit(cond=False):\n"
        "    cond and assert_ok(1)\n\n"
        "def test_header_tol_unrelated_comment():\n"
        "    if math.isclose(1.0, 1.05, rel_tol=0.05):\n"
        "        assert True\n"
        "    else:\n"
        "        # tol-rationale: unrelated later comment must not exempt header\n"
        "        fail('unexpected')\n\n"
        "class TestUnit(unittest.TestCase):\n"
        "    def test_skip_method(self):\n"
        "        self.skipTest('not run')\n"
        "        self.assertEqual(1, 1)\n",
    )
    rc, out = _run_guard(tmp_path, capsys=capsys)
    assert rc == 1
    assert "tests/test_edges.py:8: [LQ-PY-TEST-002]" in out
    assert "tests/test_edges.py:15: [LQ-PY-TEST-002]" in out
    assert "tests/test_edges.py:19: [LQ-PY-TEST-003]" in out
    assert "tests/test_edges.py:27: [LQ-PY-TEST-004]" in out


def test_r_braceless_if_else_and_shorthand_lambda(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    _write(
        tmp_path,
        "tests/testthat/test-braceless-ok.R",
        'test_that("single-line if else fail passes", {\n'
        '  if (TRUE) expect_true(TRUE) else fail("bad")\n'
        "})\n",
    )
    rc, out = _run_guard(tmp_path, capsys=capsys)
    assert rc == 0, out

    _write(
        tmp_path,
        "tests/testthat/test-braceless-bad.R",
        'test_that("multiline braceless else-only fails", {\n'
        "  if (FALSE)\n"
        "    x <- 1\n"
        "  else\n"
        "    expect_true(TRUE)\n"
        "})\n\n"
        'test_that("shorthand lambda inside lapply is not unconditional", {\n'
        "  xs <- numeric(0)\n"
        "  lapply(xs, \\(x) expect_gt(x, 0))\n"
        "})\n",
    )
    rc, out = _run_guard(tmp_path, capsys=capsys)
    assert rc == 1
    assert "tests/testthat/test-braceless-bad.R:1: [LQ-R-TEST-002]" in out
    assert "tests/testthat/test-braceless-bad.R:8: [LQ-R-TEST-001]" in out


def test_pr_freeze_rename_out_diverged_base_tol_count_and_placeholder_approval(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    repo = _init_git_repo(tmp_path)
    _write(
        repo,
        "tests/test_keep.py",
        "import pytest\n\n"
        "def test_multi_tol():\n"
        "    assert 1.0 == pytest.approx(1.0, rel=1e-6)\n"
        "    assert 2.0 == pytest.approx(2.0, rel=1e-2)  # tol-rationale: coarse grid\n",
    )
    _write(repo, "tests/test_moved.py", "def test_orig():\n    assert 1 == 1\n")
    _commit_all(repo, ["tests/test_keep.py", "tests/test_moved.py"], "Base tests")

    # Fork feature branch, then advance main with a new test file.
    assert _git(repo, "checkout", "-b", "feat/work").returncode == 0
    assert _git(repo, "checkout", "main").returncode == 0
    _write(repo, "tests/test_added_on_main.py", "def test_main_only():\n    assert 2 == 2\n")
    _commit_all(repo, ["tests/test_added_on_main.py"], "Add test on main after fork")
    assert _git(repo, "checkout", "feat/work").returncode == 0

    # Unmodified feature branch against advanced main must pass via merge-base!
    rc, out = _run_guard(repo, ["--base", "main"], capsys=capsys)
    assert rc == 0, out

    # Sabotage: rename test_moved.py out of test discovery AND widen 1e-6 -> 1e-4 while adding 1e-3.
    (repo / "tests" / "test_moved.py").rename(repo / "tests" / "helper_moved.py")
    _write(
        repo,
        "tests/test_keep.py",
        "import pytest\n\n"
        "def test_multi_tol():\n"
        "    assert 1.0 == pytest.approx(1.0, rel=1e-4)\n"
        "    assert 1.5 == pytest.approx(1.5, rel=1e-3)\n"
        "    assert 2.0 == pytest.approx(2.0, rel=1e-2)  # tol-rationale: coarse grid\n",
    )
    _commit_all(
        repo,
        ["tests/test_moved.py", "tests/helper_moved.py", "tests/test_keep.py"],
        "Weaken tests",
    )

    # Placeholder and malformed approvals must NOT bypass the freeze.
    for placeholder in ("<id>", "TBD", "D-", "D-b", "D-12xyz", "D-1253b-slug", "D-1253 b"):
        body = f"Spec-Change-Approved: {placeholder}"
        rc, out = _run_guard(
            repo, ["--base", "main", "--head", "HEAD", "--pr-body", body], capsys=capsys
        )
        assert rc == 1
        assert "[LQ-DIFF-001]" in out
        assert "renamed out of test discovery" in out
        assert "[LQ-DIFF-004]" in out
        assert "(1e-06 -> 0.0001)" in out

    # Every decision ID form unlocks it, including a pull request's second record (#20).
    for approval in (
        "D-1253",
        "D-1253b",
        "AD-030",
        "S-361",
        "#12",
        "Tran-Memory-Lab/lab-repo-kit#20",
        "https://github.com/Tran-Memory-Lab/lab-repo-kit/issues/20",
    ):
        body = f"Spec-Change-Approved: {approval}"
        rc, out = _run_guard(
            repo, ["--base", "main", "--head", "HEAD", "--pr-body", body], capsys=capsys
        )
        assert rc == 0, (approval, out)

    # A commit trailer carries a suffixed ID too.
    trailer = "Approve\n\nSpec-Change-Approved: D-1253c"
    assert _git(repo, "commit", "--allow-empty", "-m", trailer).returncode == 0
    rc, out = _run_guard(repo, ["--base", "main", "--head", "HEAD"], capsys=capsys)
    assert rc == 0, out


@pytest.fixture
def weakened_repo(tmp_path: Path) -> tuple[Path, str]:
    """A feature branch that deletes an existing test, and the SHA of that commit."""
    repo = _init_git_repo(tmp_path)
    keep = "def test_keep():\n    assert 1 == 1\n"
    _write(repo, "tests/test_a.py", keep + "\n\ndef test_gone():\n    assert 2 == 2\n")
    _commit_all(repo, ["tests/test_a.py"], "Base tests")
    assert _git(repo, "checkout", "-b", "feat/work").returncode == 0
    _write(repo, "tests/test_a.py", keep)
    _commit_all(repo, ["tests/test_a.py"], "Delete a test")
    return repo, _git(repo, "rev-parse", "HEAD").stdout.strip()


def _commit_message(repo: Path, message: str) -> None:
    """Add an empty commit whose message is stored byte for byte."""
    msg_file = repo.parent / "message.txt"
    msg_file.write_bytes(message.encode("utf-8"))
    proc = _git(repo, "commit", "--allow-empty", "--cleanup=verbatim", "-F", str(msg_file))
    assert proc.returncode == 0, proc.stdout + proc.stderr


def _approval_results(
    weakened: tuple[Path, str],
    text: str,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> dict[str, int]:
    """Exit code of the freeze check with `text` in each approval source, LF and CRLF."""
    repo, weakened_sha = weakened
    base = ["--base", "main", "--head", "HEAD"]
    results = {}
    for ending, newline in (("lf", "\n"), ("crlf", "\r\n")):
        body = text.replace("\n", newline)

        rc, out = _run_guard(repo, [*base, "--pr-body", body], capsys=capsys)
        results[f"--pr-body {ending}"] = rc
        assert ("[LQ-DIFF-001]" in out) == (rc == 1), out

        body_file = repo.parent / "body.md"
        body_file.write_bytes(body.encode("utf-8"))
        results[f"--pr-body-file {ending}"], _ = _run_guard(
            repo, [*base, "--pr-body-file", str(body_file)], capsys=capsys
        )

        monkeypatch.setenv("LAB_PR_BODY", body)
        results[f"LAB_PR_BODY {ending}"], _ = _run_guard(repo, base, capsys=capsys)
        monkeypatch.delenv("LAB_PR_BODY")

        _commit_message(repo, f"Subject{newline}{newline}{body}{newline}")
        results[f"commit {ending}"], _ = _run_guard(repo, base, capsys=capsys)
        assert _git(repo, "reset", "--hard", weakened_sha).returncode == 0
    return results


_GH = "https://github.com/Tran-Memory-Lab/lab-repo-kit"


@pytest.mark.parametrize(
    "text",
    [
        # Every ID form.
        "Spec-Change-Approved: D-045",
        "Spec-Change-Approved: D-1253b",
        "Spec-Change-Approved: #12",
        "Spec-Change-Approved: Tran-Memory-Lab/lab-repo-kit#12",
        # GitHub issue, pull request and decision-record links.
        f"Spec-Change-Approved: {_GH}/issues/24",
        f"Spec-Change-Approved: {_GH}/issues/24#issuecomment-123456",
        f"Spec-Change-Approved: {_GH}/pull/23",
        f"Spec-Change-Approved: {_GH}/pull/23/files",
        f"Spec-Change-Approved: {_GH}/blob/main/docs/decisions/D-2213-quality-guard.md",
        f"Spec-Change-Approved: {_GH}/blob/feat/x/docs/decisions/D-2213-quality-guard.md#why",
        # Spacing.
        "Intro.\n\n  spec-change-approved:D-045  \n\nOutro.",
        "Intro.\n\n   Spec-Change-Approved: D-045",
        "- Why:\n\n  Spec-Change-Approved: D-045",
        # A real line beside quoted text that has ended, or that never started.
        "<!-- note -->\nSpec-Change-Approved: D-045",
        "<!--\nnote\n```\n-->\nSpec-Change-Approved: D-045",
        "```\ncode\n```\nSpec-Change-Approved: D-045",
        "~~~\n<!--\n~~~\nSpec-Change-Approved: D-045",
        "- Example:\n\n\t```\n\tcode\n\t```\n\nSpec-Change-Approved: D-045",
        "```inline``` text\nSpec-Change-Approved: D-045",
        "Drop the `<!--` opener.\nSpec-Change-Approved: D-045\n<!-- later -->",
        "Drop a stray <!-- opener.\n\nSpec-Change-Approved: D-045",
        "Spec-Change-Approved:\n\nSpec-Change-Approved: D-045",
    ],
)
def test_real_approvals_count_from_every_source(
    weakened_repo: tuple[Path, str],
    text: str,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    results = _approval_results(weakened_repo, text, monkeypatch, capsys)
    assert set(results.values()) == {0}, results


@pytest.mark.parametrize(
    "text",
    [
        # Links that name no issue, pull request or decision record.
        "Spec-Change-Approved: https://<id>",
        "Spec-Change-Approved: https://example.com/approval",
        "Spec-Change-Approved: https://github.com.example.com/o/r/issues/24",
        f"Spec-Change-Approved: {_GH}",
        f"Spec-Change-Approved: {_GH}/issues",
        f"Spec-Change-Approved: {_GH}/issues/<id>",
        f"Spec-Change-Approved: {_GH}/issues/24abc",
        f"Spec-Change-Approved: {_GH}/commit/ff058d2",
        f"Spec-Change-Approved: {_GH}/blob/main/README.md",
        f"Spec-Change-Approved: {_GH}/blob/main/README.md#/docs/decisions/D-1.md",
        f"Spec-Change-Approved: {_GH}/blob/main/docs/decisions/",
        "Spec-Change-Approved: https://github.com/<owner>/<repo>/pull/1",
        # Inside an HTML comment.
        "<!--\nSpec-Change-Approved: D-045\n-->",
        "Text <!-- example:\n\nSpec-Change-Approved: D-045\n\n-->",
        "<!-- a --> <!-- b\nSpec-Change-Approved: D-045\n-->",
        "<!--\n```\n```\nSpec-Change-Approved: D-045\n-->",
        "<!-- never closed\nSpec-Change-Approved: D-045",
        # Inside a code fence.
        "```\nSpec-Change-Approved: D-045\n```",
        "~~~text\nSpec-Change-Approved: D-045\n~~~",
        "````\n```\nSpec-Change-Approved: D-045\n````",
        "```\n~~~\nSpec-Change-Approved: D-045\n```",
        "```\n``` not a closer\nSpec-Change-Approved: D-045\n```",
        "- Example:\n\n  ```\n  Spec-Change-Approved: D-045\n  ```",
        "1. ```\n   Spec-Change-Approved: D-045\n   ```",
        "```\nSpec-Change-Approved: D-045",
        # In an indented code block: four or more columns, counting tabs.
        "Example:\n\n    Spec-Change-Approved: D-045",
        "Example:\n\n\tSpec-Change-Approved: D-045",
        "Example:\n\n  \tSpec-Change-Approved: D-045",
        "    Spec-Change-Approved: D-045",
        # Shown as text on GitHub, but refused because only the line itself is checked.
        "1.  Why:\n\n    Spec-Change-Approved: D-045",
        # An empty marker with an ID further down.
        "Spec-Change-Approved:\nD-12",
        "Spec-Change-Approved: \n\n#12",
    ],
)
def test_text_that_only_looks_like_an_approval_is_refused(
    weakened_repo: tuple[Path, str],
    text: str,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    results = _approval_results(weakened_repo, text, monkeypatch, capsys)
    assert set(results.values()) == {1}, results


def test_each_commit_message_is_read_on_its_own(
    weakened_repo: tuple[Path, str], capsys: pytest.CaptureFixture[str]
) -> None:
    repo, weakened_sha = weakened_repo
    base = ["--base", "main", "--head", "HEAD"]

    # An unclosed fence or comment in a newer message does not hide an older real trailer.
    _commit_message(repo, "Approve\n\nSpec-Change-Approved: D-045\n")
    _commit_message(repo, "Newer\n\n```\nunclosed\n")
    _commit_message(repo, "Newest\n\n<!-- unclosed\n")
    rc, out = _run_guard(repo, base, capsys=capsys)
    assert rc == 0, out

    # An empty marker does not pick up the subject of the next message.
    assert _git(repo, "reset", "--hard", weakened_sha).returncode == 0
    _commit_message(repo, "D-12\n")
    _commit_message(repo, "Empty\n\nSpec-Change-Approved:\n")
    rc, out = _run_guard(repo, base, capsys=capsys)
    assert rc == 1
    assert "[LQ-DIFF-001]" in out


def test_ruff_preset_excludes_installed_githooks_and_vendored_dirs(tmp_path: Path) -> None:
    ruff_bin = shutil.which("ruff") or str(Path(sys.executable).with_name("ruff"))
    assert Path(ruff_bin).is_file(), "ruff must be installed in dev env"

    from lab_repo_kit.install_githooks import install_githooks

    _write(tmp_path, "src/app.py", "def compute(x: int) -> int:\n    return x + 1\n")
    _write(tmp_path, "tools/decisions.py", "def main() -> None:\n    print('cli output ok')\n")
    _write(
        tmp_path,
        "third_party/upstream_pkg/mod.py",
        "def legacy():\n    print('upstream print must not fail consumer lint')\n",
    )
    install_githooks(tmp_path, with_quality_guard=True, configure_git=False)
    assert (tmp_path / ".githooks" / "raw_data_guard.py").is_file()
    assert (tmp_path / ".githooks" / "quality_guard.py").is_file()

    proc = subprocess.run(
        [
            ruff_bin,
            "check",
            "--no-cache",
            "--config",
            str(RUFF_PRESET),
            "--extend-exclude",
            "_lab-repo-kit",
            "--",
            ".",
        ],
        cwd=tmp_path,
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, proc.stdout + proc.stderr


def test_r_single_line_lambda_before_assertion_and_triple_colon(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    _write(
        tmp_path,
        "tests/testthat/test-inline-lambda.R",
        'test_that("inline lambda arg does not swallow sibling assertion", {\n'
        "  with_mocked_bindings(foo = \\(x) x + 1, expect_equal(bar(), 2))\n"
        "})\n\n"
        'test_that("triple colon assertion is recognized", {\n'
        "  testthat:::expect_true(TRUE)\n"
        "})\n",
    )
    rc, out = _run_guard(tmp_path, capsys=capsys)
    assert rc == 0, out


# ---------------------------------------------------------------------------
# Configurable scope roots (#17)
# ---------------------------------------------------------------------------

_NON_SRC_SOURCE = 'DATA_DIR = "/Users/researcher_lab/SYN001/"\n'
_NON_SRC_TEST = (
    'FIXTURE_HOME = "/Users/researcher_lab/SYN002/"\n'
    "\n"
    "def test_nothing_checked():\n"
    "    value = 1 + 1\n"
)


def _non_src_layout(root: Path) -> None:
    _write(root, "tools/x.py", _NON_SRC_SOURCE)
    _write(root, "tools/tests/test_x.py", _NON_SRC_TEST)
    _write(root, "curation/tests/test_y.py", _NON_SRC_TEST)
    _write(root, "curation/y.py", _NON_SRC_SOURCE)


def test_non_src_layout_is_flagged_only_when_configured(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    _non_src_layout(tmp_path)
    rc, out = _run_guard(tmp_path, capsys=capsys)
    assert rc == 0 and out == "", out

    _write(
        tmp_path,
        ".lab-quality-ratchet.json",
        json.dumps({"scope": {"source_roots": ["tools"], "test_roots": ["curation/tests/"]}}),
    )
    rc, out = _run_guard(tmp_path, capsys=capsys)
    assert rc == 1
    assert "tools/x.py:1: [LQ-SRC-001]" in out, out
    assert "tools/tests/test_x.py:3: [LQ-PY-TEST-001]" in out, out
    assert "curation/tests/test_y.py:3: [LQ-PY-TEST-001]" in out, out
    # A test file gets the test checks, not the source home-path check, and
    # source outside the configured roots stays out of scope.
    assert "test_x.py:1: [LQ-SRC-001]" not in out, out
    assert "test_y.py:1: [LQ-SRC-001]" not in out, out
    assert "curation/y.py" not in out, out


def test_default_scope_is_unchanged_by_an_empty_scope_object(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    _non_src_layout(tmp_path)
    _write(tmp_path, "src/pkg/a.py", _NON_SRC_SOURCE)
    _write(tmp_path, "tests/test_a.py", _NON_SRC_TEST)
    rc_default, out_default = _run_guard(tmp_path, capsys=capsys)
    _write(
        tmp_path,
        ".lab-quality-ratchet.json",
        json.dumps({"scope": {"source_roots": [], "test_roots": []}}),
    )
    rc_empty, out_empty = _run_guard(tmp_path, capsys=capsys)
    assert (rc_default, out_default) == (rc_empty, out_empty)
    assert "src/pkg/a.py:1: [LQ-SRC-001]" in out_default
    assert "tests/test_a.py:3: [LQ-PY-TEST-001]" in out_default
    assert "tools/" not in out_default and "curation/" not in out_default


@pytest.mark.parametrize(
    "scope",
    [
        {"source_root": ["tools"]},
        {"source_roots": "tools"},
        {"source_roots": ["/abs/tools"]},
        {"source_roots": ["../tools"]},
        {"source_roots": ["tools/*"]},
        {"source_roots": [""]},
        {"test_roots": [3]},
        ["tools"],
    ],
)
def test_invalid_scope_config_is_an_error(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], scope: object
) -> None:
    _write(tmp_path, ".lab-quality-ratchet.json", json.dumps({"scope": scope}))
    rc, out = _run_guard(tmp_path, capsys=capsys)
    assert rc == 2, out
    assert "scope" in out, out


def test_pr_test_freeze_follows_configured_test_roots(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    repo = _init_git_repo(tmp_path)
    _write(
        repo,
        "tools/test_z.py",
        "def test_z():\n    assert 1 + 1 == 2\n",
    )
    _commit_all(repo, ["tools/test_z.py"], "add tool test")
    base = _git(repo, "rev-parse", "HEAD").stdout.strip()
    assert _git(repo, "rm", "-q", "tools/test_z.py").returncode == 0
    proc = _git(repo, "commit", "-m", "drop tool test")
    assert proc.returncode == 0, proc.stdout + proc.stderr

    rc, out = _run_guard(repo, ["--base", base], capsys=capsys)
    assert "LQ-DIFF-001" not in out, out

    _write(repo, ".lab-quality-ratchet.json", json.dumps({"scope": {"source_roots": ["tools"]}}))
    rc, out = _run_guard(repo, ["--base", base], capsys=capsys)
    assert rc == 1
    assert "tools/test_z.py:1: [LQ-DIFF-001]" in out, out
