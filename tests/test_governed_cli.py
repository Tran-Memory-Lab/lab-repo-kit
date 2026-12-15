"""Regression tests for `lab-governed` inputs that once crashed it or slipped past parity."""

from __future__ import annotations

from pathlib import Path

import pytest
from test_governed_calibration import CAL_ROOT, build_case

from lab_repo_kit import governed

CASES = CAL_ROOT / "cases"


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    build_case(CASES / "gov003-pass-analysis-in-subdirectory-of-git-repo", tmp_path / "mono")
    return tmp_path / "mono" / "analysis"


def _edit(path: Path, old: str, new: str) -> None:
    text = path.read_text(encoding="utf-8")
    assert text.count(old) == 1
    path.write_text(text.replace(old, new), encoding="utf-8")


@pytest.mark.parametrize(
    ("old", "new"),
    [
        ("conditions: []", "conditions: [1]"),
        ("support_partition: null", "support_partition: window"),
    ],
)
def test_state_reports_invalid_card_without_crashing(repo: Path, old: str, new: str) -> None:
    _edit(repo / "governance/claims/TOY-C01.md", old, new)
    assert governed.main(["state", str(repo)]) == 1
    assert governed.main(["check", "--json", str(repo)]) == 1


def test_hash_of_missing_file_is_a_usage_error(tmp_path: Path) -> None:
    assert governed.main(["hash", str(tmp_path / "absent.txt")]) == 2


def test_nul_in_evidence_path_is_a_finding(repo: Path) -> None:
    manifest = repo / "governance/bundles/run-01/bundle_manifest.json"
    _edit(manifest, '"evidence/l1.txt"', '"evidence/l1\\u0000.txt"')
    codes = {f.code for f in governed.check_repo(repo).findings}
    assert codes == {"GOV-005"}


def test_parity_reads_wording_past_stacked_markers(repo: Path) -> None:
    talk = repo / "talk.md"
    talk.write_text(
        "This effect proves the mechanism.\n<!-- claim: TOY-C01 -->\n<!-- claim: TOY-C01 -->\n",
        encoding="utf-8",
    )
    lines = {f.path for f in governed.check_parity(repo, [talk])}
    assert lines == {"talk.md:2", "talk.md:3"}
