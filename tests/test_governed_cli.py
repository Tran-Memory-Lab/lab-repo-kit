"""Regression tests for `lab-governed` inputs that once crashed it or slipped past parity."""

from __future__ import annotations

from pathlib import Path

import pytest
from test_governed_calibration import CAL_ROOT, _git, build_case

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


def test_seal_prints_adding_commit_and_normalized_hash(
    repo: Path, capsys: pytest.CaptureFixture
) -> None:
    card = repo / "governance/commitments/TOY-A1.md"
    assert governed.main(["seal", str(card)]) == 0
    out = capsys.readouterr().out
    claim = governed.read_frontmatter(repo / "governance/claims/TOY-C01.md")
    assert claim["seal"]["commit"] in out
    assert claim["seal"]["sha256"] in out


def test_state_and_index_attribute_bundle_findings_to_citing_claim(
    repo: Path, capsys: pytest.CaptureFixture
) -> None:
    (repo / "governance/bundles/run-01/results.csv").write_text("tampered\n", encoding="utf-8")
    rows = {r["claim"]: r for r in governed._state_rows(governed.check_repo(repo))}
    assert rows["TOY-C01"]["findings"] == "GOV-009"
    index = governed.render_index([("TOY", repo)])
    assert "| TOY-C01 | accepted |" in index
    assert index.rstrip().endswith("| GOV-009 |")


def test_index_of_clean_repo_lists_claim_without_findings(repo: Path) -> None:
    index = governed.render_index([("TOY", repo)])
    assert "## TOY" in index
    assert "| TOY-C01 | accepted | prospective | L3 | validated-internal | - | none |" in index


def test_index_rejects_missing_repository(tmp_path: Path) -> None:
    out = tmp_path / "index.md"
    rc = governed.main(["index", "--repo", f"X={tmp_path / 'typo'}", "--out", str(out)])
    assert rc == 2
    assert not out.exists()


def test_index_shows_repository_level_findings(tmp_path: Path) -> None:
    (tmp_path / "empty").mkdir()
    index = governed.render_index([("E", tmp_path / "empty")])
    assert "Repository findings: GOV-001" in index


def test_parity_stacked_marker_ids_are_not_checked_as_wording(repo: Path) -> None:
    card = (repo / "governance/claims/TOY-C01.md").read_text(encoding="utf-8")
    for cid in ("MECHANISM-C01", "MECHANISM-C02"):
        path = repo / f"governance/claims/{cid}.md"
        path.write_text(card.replace("id: TOY-C01", f"id: {cid}"), encoding="utf-8")
    talk = repo / "talk.md"
    talk.write_text(
        "Scores were higher in condition B. <!-- claim: MECHANISM-C01 -->\n"
        "<!-- claim: MECHANISM-C02 -->\n",
        encoding="utf-8",
    )
    assert governed.check_parity(repo, [talk]) == []


def test_parity_needs_a_governed_repository(tmp_path: Path) -> None:
    source = tmp_path / "plain.tex"
    source.write_text("Plain sentence.\n", encoding="utf-8")
    assert governed.main(["parity", str(tmp_path / "absent"), str(source)]) == 2
    assert governed.main(["parity", str(tmp_path), str(source)]) == 1


def test_misnamed_copy_neither_displaces_card_nor_lends_an_override(repo: Path) -> None:
    claims = repo / "governance/claims"
    original = (claims / "TOY-C01.md").read_text(encoding="utf-8")
    (claims / "TOY-C02.md").write_text(original, encoding="utf-8")  # id still TOY-C01
    waiver = 'overrides:\n  - {rule: GOV-009, by: Lab PI, on: "2026-01-02", reason: C03 only}'
    (claims / "TOY-C03.md").write_text(
        original.replace("id: TOY-C01", "id: TOY-C03").replace("overrides: []", waiver),
        encoding="utf-8",
    )
    (repo / "governance/bundles/run-01/results.csv").write_text("tampered\n", encoding="utf-8")
    report = governed.check_repo(repo)
    assert {(f.code, f.path) for f in report.findings} == {
        ("GOV-001", "governance/claims/TOY-C02.md"),
        ("GOV-009", "governance/bundles/run-01/bundle_manifest.json"),
    }
    assert report.overridden == []


def test_readded_commitment_keeps_its_first_seal(repo: Path, capsys: pytest.CaptureFixture) -> None:
    mono = repo.parent
    rel = "analysis/governance/commitments/TOY-A1.md"
    card = mono / rel
    original_commit = governed.read_frontmatter(repo / "governance/claims/TOY-C01.md")["seal"][
        "commit"
    ]
    original_sha = governed.seal_sha256(card)
    relaxed = card.read_text(encoding="utf-8").replace(
        "majority_threshold: 0.6", "majority_threshold: 0.51"
    )
    _git(mono, "rm", "-q", "--", rel)
    _git(mono, "commit", "-q", "-m", "drop the commitment")
    card.parent.mkdir(parents=True, exist_ok=True)  # git rm removed the emptied folder
    card.write_text(relaxed, encoding="utf-8")
    _git(mono, "add", "--", rel)
    _git(mono, "commit", "-q", "-m", "re-add a relaxed commitment")
    readd = _git(mono, "rev-parse", "HEAD")
    new_sha = governed.seal_sha256(card)
    for path in (
        repo / "governance/claims/TOY-C01.md",
        repo / "governance/bundles/run-01/bundle_manifest.json",
    ):
        text = path.read_text(encoding="utf-8").replace(original_sha, new_sha)
        path.write_text(text.replace(original_commit, readd), encoding="utf-8")
    manifest = repo / "governance/bundles/run-01/bundle_manifest.json"
    data = manifest.read_text(encoding="utf-8")
    start = data.index('"code_commit": "') + len('"code_commit": "')
    manifest.write_text(data[:start] + readd + data[start + 40 :], encoding="utf-8")
    findings = governed.check_repo(repo).findings
    assert [(f.code, "first added" in f.message) for f in findings] == [("GOV-003", True)]
    assert governed.main(["seal", str(card)]) == 0
    out, err = capsys.readouterr()
    assert f"commit: {original_commit}" in out
    assert f"sha256: {original_sha}" in out
    assert "working copy differs" in err
