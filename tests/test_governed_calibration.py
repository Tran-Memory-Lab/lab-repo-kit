"""GA-027 calibration library: every governance rule meets its planted cases.

Each case under `calibration/cases/` is built into a temporary repository (with git history when
the case declares commits) and checked with `lab-governed`. Fail cases must exit 1 with only the
target rule's code; pass cases must exit 0 with no findings. The contract is in
`calibration/README.md`.
"""

from __future__ import annotations

import hashlib
import os
import re
import shutil
import subprocess
from pathlib import Path

import pytest
import yaml

from lab_repo_kit import governed

REPO_ROOT = Path(__file__).resolve().parent.parent
CAL_ROOT = REPO_ROOT / "calibration"
CASES = sorted(p for p in (CAL_ROOT / "cases").iterdir() if (p / "case.yaml").is_file())
BASES = sorted(p for p in (CAL_ROOT / "bases").iterdir() if p.is_dir())
PLACEHOLDER_RE = re.compile(r"\{\{(commit|sha256|seal_sha256):([^}]+)\}\}")

GIT_ENV = {
    "GIT_AUTHOR_NAME": "Calibration",
    "GIT_AUTHOR_EMAIL": "calibration@example.invalid",
    "GIT_COMMITTER_NAME": "Calibration",
    "GIT_COMMITTER_EMAIL": "calibration@example.invalid",
    "GIT_AUTHOR_DATE": "2026-01-01T00:00:00Z",
    "GIT_COMMITTER_DATE": "2026-01-01T00:00:00Z",
    "GIT_CONFIG_GLOBAL": os.devnull,
    "GIT_CONFIG_NOSYSTEM": "1",
}


def _git_env() -> dict[str, str]:
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    env.update(GIT_ENV)
    return env


def _git(repo: Path, *args: str) -> str:
    result = subprocess.run(
        ["git", *args], cwd=repo, env=_git_env(), capture_output=True, text=True, check=True
    )
    return result.stdout.strip()


def _collect(tree: Path) -> dict[str, bytes]:
    if not tree.is_dir():
        return {}
    return {
        p.relative_to(tree).as_posix(): p.read_bytes()
        for p in sorted(tree.rglob("*"))
        if p.is_file() and p.name != ".DS_Store"
    }


class _Renderer:
    def __init__(self, sources: dict[str, bytes]) -> None:
        self.sources = sources
        self.commits: list[str] = []
        self._stack: list[str] = []

    def render(self, rel: str) -> bytes:
        raw = self.sources[rel]
        try:
            text = raw.decode("utf-8")
        except UnicodeDecodeError:
            return raw
        if rel in self._stack:
            raise ValueError(f"placeholder cycle through {rel}")
        self._stack.append(rel)
        try:
            return PLACEHOLDER_RE.sub(self._replace, text).encode("utf-8")
        finally:
            self._stack.pop()

    def _replace(self, match: re.Match[str]) -> str:
        kind, arg = match.group(1), match.group(2).strip()
        if kind == "commit":
            index = int(arg)
            if not 1 <= index <= len(self.commits):
                raise ValueError(f"{{{{commit:{arg}}}}} names a commit not yet made")
            return self.commits[index - 1]
        data = self.render(arg)
        if kind == "seal_sha256":
            data = data.replace(b"\r\n", b"\n")
        return hashlib.sha256(data).hexdigest()


def _in_paths(rel: str, paths: list[str]) -> bool:
    for p in paths:
        p = p.rstrip("/")
        if p == "." or rel == p or rel.startswith(p + "/"):
            return True
    return False


def build_case(case_dir: Path, dest: Path) -> dict:
    spec = yaml.safe_load((case_dir / "case.yaml").read_text(encoding="utf-8"))
    tree: dict[str, bytes] = {}
    if spec.get("base"):
        tree.update(_collect(CAL_ROOT / "bases" / spec["base"]))
    for rel in spec.get("delete", []) or []:
        rel = rel.rstrip("/")
        tree = {k: v for k, v in tree.items() if not (k == rel or k.startswith(rel + "/"))}
    tree.update(_collect(case_dir / "files"))
    renderer = _Renderer(tree)
    dest.mkdir(parents=True)
    written: set[str] = set()
    prefix = spec.get("subdir") or ""  # the analysis repo inside a larger git work tree

    def write(rel: str, data: bytes) -> None:
        target = dest / prefix / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)

    commits = spec.get("commits") or []
    if commits:
        _git(dest, "init", "-q", "-b", "main")
        for step in commits:
            batch = [r for r in tree if r not in written and _in_paths(r, step["paths"])]
            for rel in batch:
                write(rel, renderer.render(rel))
                written.add(rel)
            if batch:
                _git(dest, "add", "--", *(f"{prefix}/{r}" if prefix else r for r in batch))
            _git(dest, "commit", "-q", "--allow-empty", "-m", step["message"])
            renderer.commits.append(_git(dest, "rev-parse", "HEAD"))
    for rel in tree:
        if rel not in written:
            write(rel, renderer.render(rel))
    after = _collect(case_dir / "after")
    if after:
        renderer.sources = {**tree, **after}
        for rel in after:
            write(rel, renderer.render(rel))
    return spec


def _run(spec: dict, repo: Path) -> tuple[int, list[str]]:
    repo = repo / (spec.get("subdir") or "")
    if spec.get("command", "check") == "parity":
        sources = [repo / s for s in spec.get("sources", [])]
        findings = governed.check_parity(repo, sources)
        rc = governed.main(["parity", str(repo), *map(str, sources)])
    else:
        findings = governed.check_repo(repo).findings
        rc = governed.main(["check", str(repo)])
    return rc, [f.code for f in findings]


@pytest.mark.parametrize("case_dir", CASES, ids=[c.name for c in CASES])
def test_calibration_case(case_dir: Path, tmp_path: Path, capsys: pytest.CaptureFixture) -> None:
    spec = build_case(case_dir, tmp_path / "repo")
    rc, codes = _run(spec, tmp_path / "repo")
    output = capsys.readouterr().out
    if spec["expect"] == "pass":
        assert rc == 0 and codes == [], f"{case_dir.name}: expected clean pass, got {output}"
    else:
        assert rc == 1, f"{case_dir.name}: expected exit 1, got {rc}\n{output}"
        assert codes, f"{case_dir.name}: no findings"
        assert set(codes) == {spec["rule"]}, (
            f"{case_dir.name}: expected only {spec['rule']}, got {sorted(set(codes))}\n{output}"
        )


GIT_FREE_BASES = [b for b in BASES if not any(b"{{commit:" in d for d in _collect(b).values())]


@pytest.mark.parametrize("base_dir", GIT_FREE_BASES, ids=[b.name for b in GIT_FREE_BASES])
def test_base_is_clean_without_git(base_dir: Path, tmp_path: Path) -> None:
    """A base without commit placeholders is a valid repository on its own (hash-only seals).

    Bases that need git history are covered by the pass cases that build them with commits.
    """
    dest = tmp_path / "repo"
    shutil.copytree(base_dir, dest)
    renderer = _Renderer(_collect(dest))
    for rel in renderer.sources:
        (dest / rel).write_bytes(renderer.render(rel))
    assert governed.check_repo(dest).findings == []


def test_every_implemented_rule_has_pass_and_fail_cases() -> None:
    registry = governed.load_registry()
    seen: dict[str, set[str]] = {}
    for case_dir in CASES:
        spec = yaml.safe_load((case_dir / "case.yaml").read_text(encoding="utf-8"))
        seen.setdefault(spec["rule"], set()).add(spec["expect"])
    implemented = [r["id"] for r in registry["rules"] if r["lifecycle"] == "implemented"]
    missing = [rid for rid in implemented if not seen.get(rid, set()) >= {"pass", "fail"}]
    assert implemented
    assert missing == []
