"""Deterministic scientific code, test-smell, PR test-freeze, hygiene, and GA-017 bundle guard.

Stdlib-only (Python >= 3.11) so pre-commit hooks and lightweight CI workflows execute
without bootstrapping third-party dependencies.

Rule families:
- LQ-PY-TEST-001..004: Python pytest/unittest test-smell checks (BC-006, BC-019, BC-036)
- LQ-R-TEST-001..004: R testthat test-smell checks (BC-006, BC-019, BC-036)
- LQ-DIFF-001..004: PR test-tampering freeze against --base <ref> (BC-006, BC-023)
- LQ-SRC-001..002: Hardcoded machine home paths & ownerless TODOs (BC-016, BC-017)
- LQ-HYG-001..006: Batch, notebook, @profile, and vendored-license hygiene (BC-028/036/042/049/052)
- LQ-GA17-001..003: GA-017 claim-bundle eligibility, seed, and LLM-cache gate (BC-013, BC-021)
"""

from __future__ import annotations

import argparse
import ast
import io
import json
import math
import os
import posixpath
import re
import subprocess
import sys
import tokenize
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from pathlib import Path

try:
    import tomllib
except ModuleNotFoundError:  # pragma: no cover - Python 3.10 fallback
    tomllib = None  # type: ignore[assignment]

# ---------------------------------------------------------------------------
# Scope, exemption, and portability patterns (aligned with Research harness_guards.py)
# ---------------------------------------------------------------------------

RAW_DATA_FIXTURE_RE = re.compile(
    r"(?:^|/)(?:fixtures/synthetic|tests?/fixtures|data/manifests)/",
    re.IGNORECASE,
)

SOURCE_CODE_SCOPE_RE = re.compile(
    r"^(?:Code/)?(?:_targets\.r|(?:src|R|reports)/.+\.(?:py|r|qmd|rmd)|configs/[^/]+\.toml)$",
    re.IGNORECASE,
)

SOURCE_CODE_MACHINE_PATH_RE = re.compile(
    r"((?<![A-Za-z]:)/Users/(?!(?:example|placeholder|anonymous|user|username|runner|Public)\b)[A-Za-z0-9._-]+/"
    r"|(?<![A-Za-z]:)/home/(?!(?:example|placeholder|anonymous|user|username|runner|Public)\b)[A-Za-z0-9._-]+/"
    r"|[A-Za-z]:(?:\\+|/)[Uu]sers(?:\\+|/)(?!(?:example|placeholder|anonymous|user|username|runner|Public)\b)[A-Za-z0-9._-]+(?:\\+|/))"
)

PY_TEST_FILE_RE = re.compile(r"^(?:Code/)?tests/(?:.+/)?(?:test_[^/]+|[^/]+_test)\.py$")
R_TEST_FILE_RE = re.compile(r"^(?:Code/)?tests/testthat/test[-_][^/]+\.[Rr]$")
PY_BATCH_SCOPE_RE = re.compile(r"^(?:Code/)?src/.+\.py$", re.IGNORECASE)
R_BATCH_SCOPE_RE = re.compile(r"^(?:Code/)?(?:_targets\.r|R/.+\.r)$", re.IGNORECASE)
PY_PROFILE_SCOPE_RE = re.compile(r"^(?:Code/)?(?:src|tests)/.+\.py$", re.IGNORECASE)
QMD_RMD_RE = re.compile(r"\.(?:qmd|rmd)$", re.IGNORECASE)
# Used only under repository-configured scope roots (`scope` in the ratchet file, #17).
PY_TEST_NAME_RE = re.compile(r"^(?:test_[^/]+|[^/]+_test)\.py$")
SOURCE_EXT_RE = re.compile(r"\.(?:py|r|qmd|rmd)$", re.IGNORECASE)
SCOPE_KEYS: tuple[str, ...] = ("source_roots", "test_roots")

TODO_WORD_RE = re.compile(r"\bTODO\b")
# Decision IDs here and in SPEC_CHANGE_APPROVED_RE may end in one suffix letter: a pull request's
# second decision record is `D-1253b` (#20, #22).
ANCHORED_TODO_RE = re.compile(
    r"\bTODO\(\s*(?:#\d+|[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+#\d+|[A-Z]{1,4}-\d+[a-z]?)\s*\)"
)
TOL_RATIONALE_RE = re.compile(r"#\s*tol-rationale:\s*\S+", re.IGNORECASE)
# One line of a PR description or commit message. A link must name a GitHub issue, pull request or
# decision record (#24). `[^\S\r]` keeps an empty marker from taking an ID from a later line.
# At most three leading spaces: Markdown can show a line indented further as a code block.
SPEC_CHANGE_APPROVED_RE = re.compile(
    r"""^[ ]{0,3}Spec-Change-Approved:[^\S\r]*
    (
        \#\d+
        | [A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+\#\d+
        | [A-Z]{1,6}-\d+[a-z]?
        | https://github\.com/[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+/
          (?:
              (?:issues|pull)/\d+(?:[/?\#][^\s<>]*)?
              | blob/[^\s<>?\#]+/docs/decisions/[^\s<>?\#]+\.md(?:[?\#][^\s<>]*)?
          )
    )\s*$""",
    re.IGNORECASE | re.VERBOSE,
)
# Markdown that hides or quotes text. A fence may open inside a list item.
FENCE_OPEN_RE = re.compile(
    r"^(?P<indent>[ \t]*(?:(?:[-*+]|\d{1,9}[.)])[ \t]+)*)(?P<fence>`{3,}(?!.*`)|~{3,})"
)
CODE_SPAN_OR_COMMENT_RE = re.compile(r"(?P<ticks>(?<!`)`+(?!`)).*?(?<!`)(?P=ticks)(?!`)|<!--")
AUTORELOAD_LINE_RE = re.compile(r"^\s*%{1,2}autoreload\b")
AUTORELOAD_MAGIC_CALL_RE = re.compile(
    r"""\b(?:run_line_magic|magic)\s*\(\s*['"]autoreload['"]""",
)
SHA256_HEX_RE = re.compile(r"^[0-9a-fA-F]{64}$")
UNITTEST_ASSERT_RE = re.compile(r"^assert[A-Z]")

LOOSE_TOLERANCE_THRESHOLD = 1e-2
DEFAULT_ASSERT_HELPER_PREFIXES: tuple[str, ...] = ("assert_", "check_")
DEFAULT_R_ASSERT_PREFIXES: tuple[str, ...] = ("expect_", "assert_", "check_")
DEFAULT_RATCHET_FILENAME = ".lab-quality-ratchet.json"

LICENSE_FILE_PREFIXES: tuple[str, ...] = ("license", "licence", "copying")
VENDOR_DIR_CANDIDATES: tuple[str, ...] = (
    "third_party",
    "vendor",
    "Code/third_party",
    "Code/vendor",
)
SKIP_WALK_DIRS = frozenset(
    {
        ".git",
        ".venv",
        "venv",
        "__pycache__",
        ".pytest_cache",
        ".ruff_cache",
        ".mypy_cache",
        "node_modules",
        "build",
        "dist",
        "_lab-repo-kit",
    }
)

GIT_REPO_ENV_VARS: tuple[str, ...] = (
    "GIT_DIR",
    "GIT_WORK_TREE",
    "GIT_INDEX_FILE",
    "GIT_COMMON_DIR",
    "GIT_PREFIX",
    "GIT_OBJECT_DIRECTORY",
    "GIT_ALTERNATE_OBJECT_DIRECTORIES",
    "GIT_CONFIG_PARAMETERS",
    "GIT_CONFIG_COUNT",
)


@dataclass(frozen=True)
class Finding:
    """One deterministic quality violation at a specific file and 1-based line."""

    code: str
    path: str
    line: int
    message: str

    def format(self) -> str:
        return f"{self.path}:{self.line}: [{self.code}] {self.message}"

    def to_dict(self) -> dict[str, object]:
        return {
            "code": self.code,
            "path": self.path,
            "line": self.line,
            "message": self.message,
        }


@dataclass(frozen=True)
class QualityScope:
    """Extra scan roots a repository declares beside the built-in pipeline layout.

    Roots only add to the built-in scopes (`src/`, `R/`, `reports/`, root
    `tests/`), so an empty scope behaves exactly like the built-in patterns.
    Under `source_roots`, `.py`/`.R`/`.qmd`/`.Rmd` files get the source checks
    and `test_*.py`/`*_test.py` files get the Python test checks instead. Under
    `test_roots`, only the test checks apply.
    """

    source_roots: tuple[str, ...] = ()
    test_roots: tuple[str, ...] = ()

    @staticmethod
    def _under(rel_posix: str, roots: Sequence[str]) -> bool:
        return any(rel_posix.startswith(f"{root}/") for root in roots)

    def is_py_test(self, rel_posix: str) -> bool:
        if PY_TEST_FILE_RE.match(rel_posix):
            return True
        return self._under(rel_posix, (*self.source_roots, *self.test_roots)) and bool(
            PY_TEST_NAME_RE.match(posixpath.basename(rel_posix))
        )

    def _in_source_roots(self, rel_posix: str) -> bool:
        return self._under(rel_posix, self.source_roots) and not self.is_py_test(rel_posix)

    def is_source(self, rel_posix: str) -> bool:
        if SOURCE_CODE_SCOPE_RE.match(rel_posix):
            return True
        return bool(SOURCE_EXT_RE.search(rel_posix)) and self._in_source_roots(rel_posix)

    def is_py_batch(self, rel_posix: str) -> bool:
        if PY_BATCH_SCOPE_RE.match(rel_posix):
            return True
        return rel_posix.lower().endswith(".py") and self._in_source_roots(rel_posix)

    def is_py_profile(self, rel_posix: str) -> bool:
        if PY_PROFILE_SCOPE_RE.match(rel_posix):
            return True
        return rel_posix.lower().endswith(".py") and (
            self._in_source_roots(rel_posix) or self.is_py_test(rel_posix)
        )

    def is_r_batch(self, rel_posix: str) -> bool:
        if R_BATCH_SCOPE_RE.match(rel_posix):
            return True
        return rel_posix.lower().endswith(".r") and self._in_source_roots(rel_posix)


DEFAULT_SCOPE = QualityScope()


@dataclass(frozen=True)
class QualityRatchet:
    """Repository ratchet baseline loaded from ``.lab-quality-ratchet.json``."""

    python_skips: int = 0
    r_skips: int = 0
    assertion_helper_prefixes: tuple[str, ...] = DEFAULT_ASSERT_HELPER_PREFIXES
    scope: QualityScope = DEFAULT_SCOPE


@dataclass(frozen=True)
class SkipSite:
    """A single skip/xfail site in Python or R tests."""

    path: str
    line: int
    kind: str


@dataclass(frozen=True)
class TestUnitSnapshot:
    """Comparable summary of one Python test function or R ``test_that`` block."""

    name: str
    line: int
    assertion_count: int
    skip_count: int
    tolerances: tuple[float, ...]


# ---------------------------------------------------------------------------
# Path & config helpers
# ---------------------------------------------------------------------------


def _normalize_rel(path_str: str, repo_root: Path) -> str:
    raw = path_str.replace("\\", "/")
    candidate = Path(path_str)
    if candidate.is_absolute():
        try:
            return candidate.resolve().relative_to(repo_root.resolve()).as_posix()
        except (OSError, ValueError):
            return posixpath.normpath(raw)
    norm = posixpath.normpath(raw).removeprefix("./")
    return norm


def _is_fixture_path(rel_posix: str) -> bool:
    return bool(RAW_DATA_FIXTURE_RE.search(rel_posix))


def load_ratchet(
    repo_root: Path,
    ratchet_path: Path | None = None,
    extra_prefixes: Sequence[str] = (),
) -> QualityRatchet:
    """Load `.lab-quality-ratchet.json`; default to zero skips when absent."""
    target = ratchet_path if ratchet_path is not None else (repo_root / DEFAULT_RATCHET_FILENAME)
    if not target.exists():
        if ratchet_path is not None:
            raise ValueError(f"Ratchet file not found: {target}")
        prefixes = _merge_prefixes(DEFAULT_ASSERT_HELPER_PREFIXES, extra_prefixes)
        return QualityRatchet(python_skips=0, r_skips=0, assertion_helper_prefixes=prefixes)

    try:
        data = json.loads(target.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise ValueError(f"Failed to parse ratchet file {target}: {exc}") from exc

    if not isinstance(data, dict):
        raise TypeError(f"Ratchet file {target} must contain a JSON object.")

    def _nonneg_int(key: str, default: int = 0) -> int:
        val = data.get(key, default)
        if isinstance(val, bool) or not isinstance(val, int) or val < 0:
            raise ValueError(f"Ratchet field `{key}` in {target} must be a non-negative integer.")
        return val

    fallback_skips = _nonneg_int("skips", 0) if "skips" in data else 0
    py_skips = _nonneg_int("python_skips", fallback_skips)
    r_skips = _nonneg_int("r_skips", fallback_skips)

    raw_prefixes = data.get("assertion_helper_prefixes", list(DEFAULT_ASSERT_HELPER_PREFIXES))
    if not isinstance(raw_prefixes, list) or not all(
        isinstance(p, str) and p.strip() for p in raw_prefixes
    ):
        raise ValueError(
            f"Ratchet field `assertion_helper_prefixes` in {target} must be a list of strings."
        )
    prefixes = _merge_prefixes(tuple(p.strip() for p in raw_prefixes), extra_prefixes)
    return QualityRatchet(
        python_skips=py_skips,
        r_skips=r_skips,
        assertion_helper_prefixes=prefixes,
        scope=_parse_scope(data.get("scope"), target),
    )


def _parse_scope(raw: object, source: Path) -> QualityScope:
    """Validate the ratchet file's optional `scope` object (#17)."""
    if raw is None:
        return DEFAULT_SCOPE
    if not isinstance(raw, dict):
        raise TypeError(f"Ratchet field `scope` in {source} must be a JSON object.")
    unknown = sorted(set(raw) - set(SCOPE_KEYS))
    if unknown:
        raise ValueError(
            f"Ratchet field `scope` in {source} has unknown key(s) {unknown}; "
            f"allowed: {list(SCOPE_KEYS)}."
        )
    parsed: dict[str, tuple[str, ...]] = {}
    for key in SCOPE_KEYS:
        roots = raw.get(key, [])
        if not isinstance(roots, list):
            raise TypeError(f"Ratchet field `scope.{key}` in {source} must be a list.")
        cleaned: list[str] = []
        for root in roots:
            norm = root.strip().removeprefix("./").rstrip("/") if isinstance(root, str) else ""
            if (
                not norm
                or norm.startswith("/")
                or "\\" in norm
                or ".." in norm.split("/")
                or any(ch in norm for ch in "*?[")
            ):
                raise ValueError(
                    f"Ratchet field `scope.{key}` in {source} must list repository-relative "
                    f"directories without globs or `..`; got {root!r}."
                )
            if norm not in cleaned:
                cleaned.append(norm)
        parsed[key] = tuple(cleaned)
    return QualityScope(**parsed)


def _merge_prefixes(base: Sequence[str], extra: Sequence[str]) -> tuple[str, ...]:
    merged: list[str] = []
    for item in (*base, *extra):
        cleaned = item.strip()
        if cleaned and cleaned not in merged:
            merged.append(cleaned)
    return tuple(merged)


# ---------------------------------------------------------------------------
# Python AST & tokenize helpers
# ---------------------------------------------------------------------------


def _py_comments_by_line(text: str) -> tuple[dict[int, str], set[int]]:
    """Return `(comments_by_line, comment_only_lines)` via stdlib `tokenize`."""
    comments: dict[int, str] = {}
    code_lines: set[int] = set()
    try:
        tokens = tokenize.generate_tokens(io.StringIO(text).readline)
        for tok in tokens:
            if tok.type == tokenize.COMMENT:
                comments[tok.start[0]] = tok.string
            elif tok.type not in (
                tokenize.NL,
                tokenize.NEWLINE,
                tokenize.INDENT,
                tokenize.DEDENT,
                tokenize.ENCODING,
                tokenize.ENDMARKER,
            ):
                for ln in range(tok.start[0], tok.end[0] + 1):
                    code_lines.add(ln)
    except (tokenize.TokenError, IndentationError):
        for lineno, line in enumerate(text.splitlines(), 1):
            stripped = line.lstrip()
            if stripped.startswith("#"):
                comments[lineno] = stripped
    comment_only = {ln for ln in comments if ln not in code_lines}
    return comments, comment_only


def _has_tol_rationale(
    comments: dict[int, str],
    comment_only_lines: set[int],
    start_line: int,
    end_line: int,
) -> bool:
    for ln in range(start_line, end_line + 1):
        comment = comments.get(ln)
        if comment and TOL_RATIONALE_RE.search(comment):
            return True
    prev = start_line - 1
    while prev >= 1 and prev in comment_only_lines:
        comment = comments.get(prev)
        if comment and TOL_RATIONALE_RE.search(comment):
            return True
        prev -= 1
    return False


def _dotted_name(node: ast.AST) -> str:
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute):
        parent = _dotted_name(node.value)
        return f"{parent}.{node.attr}" if parent else node.attr
    return ""


def _const_float(node: ast.AST) -> float | None:
    """Safely evaluate a constant numeric AST node without `eval`."""
    if isinstance(node, ast.Constant):
        if isinstance(node.value, bool):
            return None
        if isinstance(node.value, (int, float)):
            val = float(node.value)
            return val if math.isfinite(val) else None
        return None
    if isinstance(node, ast.UnaryOp):
        inner = _const_float(node.operand)
        if inner is None:
            return None
        if isinstance(node.op, ast.UAdd):
            return inner
        if isinstance(node.op, ast.USub):
            return -inner
        return None
    if isinstance(node, ast.BinOp):
        left = _const_float(node.left)
        right = _const_float(node.right)
        if left is None or right is None:
            return None
        try:
            if isinstance(node.op, ast.Add):
                res = left + right
            elif isinstance(node.op, ast.Sub):
                res = left - right
            elif isinstance(node.op, ast.Mult):
                res = left * right
            elif isinstance(node.op, ast.Div) and right != 0.0:
                res = left / right
            elif isinstance(node.op, ast.Pow) and abs(right) <= 100:
                res = left**right
            else:
                return None
        except (OverflowError, ZeroDivisionError, ValueError):
            return None
        return res if math.isfinite(res) else None
    return None


def _is_py_assertion_call(node: ast.Call, helper_prefixes: Sequence[str]) -> bool:
    full = _dotted_name(node.func)
    if not full:
        return False
    leaf = full.rsplit(".", 1)[-1]
    if full in {
        "pytest.raises",
        "raises",
        "pytest.warns",
        "warns",
        "pytest.deprecated_call",
        "pytest.fail",
        "self.fail",
        "fail",
    }:
        return True
    if UNITTEST_ASSERT_RE.match(leaf):
        return True
    return any(leaf.startswith(prefix) for prefix in helper_prefixes)


def _is_assertion_error_raise(stmt: ast.Raise) -> bool:
    exc = stmt.exc
    if exc is None:
        return False
    if isinstance(exc, ast.Call):
        return _dotted_name(exc.func).rsplit(".", 1)[-1] == "AssertionError"
    return _dotted_name(exc).rsplit(".", 1)[-1] == "AssertionError"


def _count_expr_assertions(
    expr: ast.AST | None, helper_prefixes: Sequence[str]
) -> tuple[int, bool]:
    """Return `(total_calls, has_unconditional_call)` within an expression."""
    if expr is None:
        return 0, False
    total = 0
    uncond = False

    def _visit(node: ast.AST, is_cond: bool) -> None:
        nonlocal total, uncond
        if isinstance(node, ast.Lambda):
            return
        if isinstance(
            node,
            (ast.ListComp, ast.SetComp, ast.DictComp, ast.GeneratorExp),
        ):
            # Comprehensions may iterate zero times; count total, never unconditional.
            for child in ast.iter_child_nodes(node):
                _visit(child, True)
            return
        if isinstance(node, ast.IfExp):
            _visit(node.test, is_cond)
            b_cnt, b_uncond = _count_expr_assertions(node.body, helper_prefixes)
            e_cnt, e_uncond = _count_expr_assertions(node.orelse, helper_prefixes)
            total += b_cnt + e_cnt
            if not is_cond and b_uncond and e_uncond:
                uncond = True
            return
        if isinstance(node, ast.BoolOp):
            if node.values:
                _visit(node.values[0], is_cond)
                for operand in node.values[1:]:
                    _visit(operand, True)
            return
        if isinstance(node, ast.Call) and _is_py_assertion_call(node, helper_prefixes):
            total += 1
            if not is_cond:
                uncond = True
        for child in ast.iter_child_nodes(node):
            _visit(child, is_cond)

    _visit(expr, False)
    return total, uncond


def _is_nonempty_literal_iterable(expr: ast.AST) -> bool:
    """True when a `for` loop iterable is provably non-empty at parse time."""
    if isinstance(expr, (ast.Tuple, ast.List, ast.Set)):
        return len(expr.elts) > 0
    if isinstance(expr, ast.Dict):
        return len(expr.keys) > 0
    if isinstance(expr, ast.Constant) and isinstance(expr.value, (str, bytes)):
        return len(expr.value) > 0
    if isinstance(expr, ast.BinOp) and isinstance(expr.op, ast.Add):
        return _is_nonempty_literal_iterable(expr.left) or _is_nonempty_literal_iterable(expr.right)
    if isinstance(expr, ast.Call):
        name = _dotted_name(expr.func)
        if name == "range" and not expr.keywords:
            if len(expr.args) == 1:
                stop = _const_float(expr.args[0])
                return stop is not None and stop >= 1
            if len(expr.args) == 2:
                start = _const_float(expr.args[0])
                stop = _const_float(expr.args[1])
                return start is not None and stop is not None and stop > start
        if name in {"enumerate", "reversed", "sorted", "list", "tuple"} and len(expr.args) == 1:
            return _is_nonempty_literal_iterable(expr.args[0])
    return False


def _py_block_assertions(
    stmts: Sequence[ast.stmt], helper_prefixes: Sequence[str]
) -> tuple[int, bool]:
    """Return `(total_assertions, has_unconditional_assertion)` for a Python statement block."""
    total = 0
    has_uncond = False

    for stmt in stmts:
        if isinstance(stmt, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            continue
        if isinstance(stmt, ast.Assert):
            total += 1
            has_uncond = True
            continue
        if isinstance(stmt, ast.Raise):
            if _is_assertion_error_raise(stmt):
                total += 1
                has_uncond = True
            continue
        if isinstance(stmt, ast.If):
            t_cnt, t_uncond = _count_expr_assertions(stmt.test, helper_prefixes)
            b_cnt, b_uncond = _py_block_assertions(stmt.body, helper_prefixes)
            e_cnt, e_uncond = _py_block_assertions(stmt.orelse, helper_prefixes)
            total += t_cnt + b_cnt + e_cnt
            if t_uncond or (b_uncond and e_uncond):
                has_uncond = True
            continue
        if isinstance(stmt, (ast.For, ast.AsyncFor, ast.While)):
            iter_expr = stmt.iter if isinstance(stmt, (ast.For, ast.AsyncFor)) else stmt.test
            i_cnt, i_uncond = _count_expr_assertions(iter_expr, helper_prefixes)
            b_cnt, b_uncond = _py_block_assertions(stmt.body, helper_prefixes)
            e_cnt, _ = _py_block_assertions(stmt.orelse, helper_prefixes)
            total += i_cnt + b_cnt + e_cnt
            guaranteed_iter = isinstance(stmt, ast.For) and _is_nonempty_literal_iterable(stmt.iter)
            if i_uncond or (guaranteed_iter and b_uncond):
                has_uncond = True
            continue
        if isinstance(stmt, (ast.With, ast.AsyncWith)):
            for item in stmt.items:
                c_cnt, c_uncond = _count_expr_assertions(item.context_expr, helper_prefixes)
                total += c_cnt
                if c_uncond:
                    has_uncond = True
            b_cnt, b_uncond = _py_block_assertions(stmt.body, helper_prefixes)
            total += b_cnt
            if b_uncond:
                has_uncond = True
            continue
        if isinstance(stmt, ast.Try) or (hasattr(ast, "TryStar") and isinstance(stmt, ast.TryStar)):
            t_cnt, t_uncond = _py_block_assertions(stmt.body, helper_prefixes)
            e_cnt, e_uncond = _py_block_assertions(stmt.orelse, helper_prefixes)
            f_cnt, f_uncond = _py_block_assertions(stmt.finalbody, helper_prefixes)
            h_results = [_py_block_assertions(h.body, helper_prefixes) for h in stmt.handlers]
            h_cnt = sum(c for c, _ in h_results)
            total += t_cnt + e_cnt + f_cnt + h_cnt
            all_handlers_uncond = bool(h_results) and all(u for _, u in h_results)
            if not stmt.handlers:
                if t_uncond or f_uncond:
                    has_uncond = True
            elif f_uncond or ((t_uncond or e_uncond) and all_handlers_uncond):
                has_uncond = True
            continue
        if isinstance(stmt, ast.Match):
            s_cnt, s_uncond = _count_expr_assertions(stmt.subject, helper_prefixes)
            case_results = [_py_block_assertions(c.body, helper_prefixes) for c in stmt.cases]
            total += s_cnt + sum(c for c, _ in case_results)
            has_wildcard = any(
                c.guard is None and isinstance(c.pattern, ast.MatchAs) and c.pattern.pattern is None
                for c in stmt.cases
            )
            if s_uncond or (has_wildcard and case_results and all(u for _, u in case_results)):
                has_uncond = True
            continue
        e_cnt, e_uncond = _count_expr_assertions(stmt, helper_prefixes)
        total += e_cnt
        if e_uncond:
            has_uncond = True

    return total, has_uncond


def _py_tolerance_entries(call: ast.Call) -> list[tuple[str, float]]:
    """Extract `(param_name, float_value)` tolerance arguments from a Python call."""
    full = _dotted_name(call.func)
    if not full:
        return []
    leaf = full.rsplit(".", 1)[-1]
    kw_names: set[str] = set()
    pos_map: dict[int, str] = {}

    if leaf == "approx":
        kw_names = {"rel", "abs"}
        pos_map = {1: "rel", 2: "abs"}
    elif leaf in {"assert_allclose", "allclose"}:
        kw_names = {"rtol", "atol"}
        pos_map = {2: "rtol", 3: "atol"}
    elif leaf in {"assert_frame_equal", "assert_series_equal"}:
        kw_names = {"rtol", "atol"}
    elif leaf == "isclose":
        kw_names = {"rel_tol", "abs_tol", "rtol", "atol"}
        if full.endswith(("np.isclose", "numpy.isclose")):
            pos_map = {2: "rtol", 3: "atol"}
    else:
        return []

    entries: list[tuple[str, float]] = []
    for idx, pname in pos_map.items():
        if idx < len(call.args):
            val = _const_float(call.args[idx])
            if val is not None:
                entries.append((pname, val))
    for kw in call.keywords:
        if kw.arg in kw_names:
            val = _const_float(kw.value)
            if val is not None:
                entries.append((kw.arg, val))
    return entries


def _is_py_skip_mark_expr(node: ast.AST) -> str | None:
    target = node.func if isinstance(node, ast.Call) else node
    full = _dotted_name(target)
    if full in {
        "pytest.mark.skip",
        "pytest.mark.skipif",
        "pytest.mark.xfail",
        "mark.skip",
        "mark.skipif",
        "mark.xfail",
        "unittest.skip",
        "unittest.skipIf",
        "unittest.skipUnless",
        "unittest.expectedFailure",
    }:
        return full
    return None


def _collect_py_skips_in_node(
    root: ast.AST, rel_posix: str, *, skip_nested_defs: bool = False
) -> list[SkipSite]:
    sites: list[SkipSite] = []
    seen_ids: set[int] = set()

    def _record(node: ast.AST, kind: str) -> None:
        if id(node) in seen_ids:
            return
        seen_ids.add(id(node))
        sites.append(SkipSite(path=rel_posix, line=getattr(node, "lineno", 1), kind=kind))

    def _visit(node: ast.AST, is_root: bool) -> None:
        if (
            not is_root
            and skip_nested_defs
            and isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef))
        ):
            return
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            for dec in node.decorator_list:
                kind = _is_py_skip_mark_expr(dec)
                if kind:
                    _record(dec, f"@{kind}")
        if isinstance(node, ast.Call):
            full = _dotted_name(node.func)
            if full in {"pytest.skip", "pytest.xfail", "pytest.importorskip", "self.skipTest"}:
                _record(node, f"{full}()")
            else:
                kind = _is_py_skip_mark_expr(node)
                if kind and id(node) not in seen_ids:
                    _record(node, kind)
        elif isinstance(node, ast.Attribute):
            kind = _is_py_skip_mark_expr(node)
            if kind and id(node) not in seen_ids:
                _record(node, kind)
        for child in ast.iter_child_nodes(node):
            # Avoid double-counting the callee Attribute inside a skip Call decorator.
            if isinstance(node, ast.Call) and child is node.func and id(node) in seen_ids:
                continue
            _visit(child, False)

    _visit(root, True)
    return sites


def _iter_py_test_functions(
    tree: ast.Module,
) -> list[tuple[str, ast.FunctionDef | ast.AsyncFunctionDef]]:
    found: list[tuple[str, ast.FunctionDef | ast.AsyncFunctionDef]] = []
    for node in tree.body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name.startswith(
            "test_"
        ):
            found.append((node.name, node))
        elif isinstance(node, ast.ClassDef) and (
            node.name.startswith("Test")
            or any(_dotted_name(b).endswith("TestCase") for b in node.bases)
        ):
            for item in node.body:
                if isinstance(
                    item, (ast.FunctionDef, ast.AsyncFunctionDef)
                ) and item.name.startswith("test_"):
                    found.append((f"{node.name}.{item.name}", item))
    return found


def _collect_py_tolerances_with_stmts(
    node: ast.AST,
) -> list[tuple[ast.Call, ast.stmt, str, float]]:
    results: list[tuple[ast.Call, ast.stmt, str, float]] = []

    def _walk(cur: ast.AST, enclosing_stmt: ast.stmt | None) -> None:
        stmt = cur if isinstance(cur, ast.stmt) else enclosing_stmt
        if isinstance(cur, ast.Call) and stmt is not None:
            for pname, val in _py_tolerance_entries(cur):
                results.append((cur, stmt, pname, val))
        for child in ast.iter_child_nodes(cur):
            _walk(child, stmt)

    _walk(node, None)
    return results


def scan_python_test_file(
    rel_posix: str,
    text: str,
    *,
    helper_prefixes: Sequence[str] = DEFAULT_ASSERT_HELPER_PREFIXES,
) -> tuple[list[Finding], list[SkipSite]]:
    """Run Python AST test-smell checks (`BC-006`, `BC-019`, `BC-036`) on one test file."""
    findings: list[Finding] = []
    try:
        tree = ast.parse(text, filename=rel_posix)
    except SyntaxError as exc:
        findings.append(
            Finding(
                code="LQ-PY-TEST-001",
                path=rel_posix,
                line=exc.lineno or 1,
                message=f"Python test file failed to parse ({exc.msg})",
            )
        )
        return findings, []

    comments, comment_only = _py_comments_by_line(text)

    for qualname, fn in _iter_py_test_functions(tree):
        total, has_uncond = _py_block_assertions(fn.body, helper_prefixes)
        if total == 0:
            findings.append(
                Finding(
                    code="LQ-PY-TEST-001",
                    path=rel_posix,
                    line=fn.lineno,
                    message=(
                        f"test `{qualname}` has zero assertions "
                        "(add an assertion, `pytest.raises`, or `assert_*`/`check_*` helper)"
                    ),
                )
            )
        elif not has_uncond:
            findings.append(
                Finding(
                    code="LQ-PY-TEST-002",
                    path=rel_posix,
                    line=fn.lineno,
                    message=(
                        f"test `{qualname}` only asserts inside conditional/loop blocks with no "
                        "unconditional top-level assertion (`BC-036`)"
                    ),
                )
            )

    compound_stmts: tuple[type[ast.AST], ...] = (
        ast.If,
        ast.For,
        ast.AsyncFor,
        ast.While,
        ast.With,
        ast.AsyncWith,
        ast.Try,
        ast.Match,
    )
    if hasattr(ast, "TryStar"):
        compound_stmts = (*compound_stmts, ast.TryStar)

    for call, stmt, pname, val in _collect_py_tolerances_with_stmts(tree):
        if val >= LOOSE_TOLERANCE_THRESHOLD:
            if isinstance(stmt, compound_stmts):
                start_ln = call.lineno
                end_ln = call.end_lineno or call.lineno
            else:
                start_ln = min(call.lineno, stmt.lineno)
                end_ln = max(call.end_lineno or call.lineno, stmt.end_lineno or stmt.lineno)
            if not _has_tol_rationale(comments, comment_only, start_ln, end_ln):
                findings.append(
                    Finding(
                        code="LQ-PY-TEST-003",
                        path=rel_posix,
                        line=call.lineno,
                        message=(
                            f"loose tolerance `{pname}={val:g}` (>= 1e-2) requires an explicit "
                            "`# tol-rationale: ...` comment (`BC-019`)"
                        ),
                    )
                )

    skips = _collect_py_skips_in_node(tree, rel_posix)
    return findings, skips


def extract_python_test_snapshots(
    rel_posix: str,
    text: str,
    *,
    helper_prefixes: Sequence[str] = DEFAULT_ASSERT_HELPER_PREFIXES,
) -> tuple[dict[str, TestUnitSnapshot], int] | None:
    """Return `(snapshots_by_qualname, total_file_skips)` for PR test-freeze diffing."""
    try:
        tree = ast.parse(text, filename=rel_posix)
    except SyntaxError:
        return None
    snapshots: dict[str, TestUnitSnapshot] = {}
    for qualname, fn in _iter_py_test_functions(tree):
        total_asserts, _ = _py_block_assertions(fn.body, helper_prefixes)
        fn_skips = len(_collect_py_skips_in_node(fn, rel_posix, skip_nested_defs=True))
        tols = tuple(sorted(val for _, _, _, val in _collect_py_tolerances_with_stmts(fn)))
        snapshots[qualname] = TestUnitSnapshot(
            name=qualname,
            line=fn.lineno,
            assertion_count=total_asserts,
            skip_count=fn_skips,
            tolerances=tols,
        )
    file_skips = len(_collect_py_skips_in_node(tree, rel_posix))
    return snapshots, file_skips


# ---------------------------------------------------------------------------
# R lexer and testthat / hygiene scanner
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class RToken:
    kind: str  # IDENT, NUMBER, STRING, PUNCT, OP
    value: str
    line: int


def tokenize_r(text: str) -> tuple[list[RToken], dict[int, str], set[int]]:
    """Lex R code into tokens plus `(comments_by_line, comment_only_lines)`."""
    tokens: list[RToken] = []
    comments: dict[int, str] = {}
    code_lines: set[int] = set()
    i = 0
    n = len(text)
    line = 1

    while i < n:
        ch = text[i]
        if ch == "\n":
            line += 1
            i += 1
            continue
        if ch in " \t\r\f":
            i += 1
            continue
        if ch == "#":
            end = text.find("\n", i)
            if end == -1:
                comments[line] = text[i:]
                break
            comments[line] = text[i:end]
            i = end
            continue
        # R 4.0+ raw strings: r"(...)", R"[...]", r"-{...}-"
        if ch in ("r", "R") and i + 1 < n and text[i + 1] in ('"', "'"):
            quote = text[i + 1]
            j = i + 2
            dashes = 0
            while j < n and text[j] == "-":
                dashes += 1
                j += 1
            open_map = {"(": ")", "[": "]", "{": "}"}
            if j < n and text[j] in open_map:
                close_seq = open_map[text[j]] + ("-" * dashes) + quote
                start_line = line
                end = text.find(close_seq, j + 1)
                if end == -1:
                    raw_val = text[i:]
                    line += raw_val.count("\n")
                    tokens.append(RToken("STRING", raw_val, start_line))
                    code_lines.add(start_line)
                    break
                end_pos = end + len(close_seq)
                raw_val = text[i:end_pos]
                line += raw_val.count("\n")
                tokens.append(RToken("STRING", raw_val, start_line))
                code_lines.add(start_line)
                i = end_pos
                continue
        if ch in ('"', "'"):
            quote = ch
            start_line = line
            j = i + 1
            buf: list[str] = []
            while j < n:
                c = text[j]
                if c == "\\" and j + 1 < n:
                    buf.append(text[j + 1])
                    if text[j + 1] == "\n":
                        line += 1
                    j += 2
                    continue
                if c == quote:
                    j += 1
                    break
                if c == "\n":
                    line += 1
                buf.append(c)
                j += 1
            tokens.append(RToken("STRING", "".join(buf), start_line))
            code_lines.add(start_line)
            i = j
            continue
        if ch == "`":
            start_line = line
            j = i + 1
            buf = []
            while j < n:
                c = text[j]
                if c == "\\" and j + 1 < n:
                    buf.append(text[j + 1])
                    j += 2
                    continue
                if c == "`":
                    j += 1
                    break
                if c == "\n":
                    line += 1
                buf.append(c)
                j += 1
            tokens.append(RToken("IDENT", "".join(buf), start_line))
            code_lines.add(start_line)
            i = j
            continue
        if ch.isdigit() or (ch == "." and i + 1 < n and text[i + 1].isdigit()):
            m = re.match(
                r"(?:0[xX][0-9a-fA-F]+|\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?[iL]?",
                text[i:],
            )
            if m:
                tokens.append(RToken("NUMBER", m.group(0), line))
                code_lines.add(line)
                i += len(m.group(0))
                continue
        if ch.isalpha() or ch == ".":
            m = re.match(r"[A-Za-z.][A-Za-z0-9_.]*(?:::{1,2}[A-Za-z.][A-Za-z0-9_.]*)?", text[i:])
            if m:
                tokens.append(RToken("IDENT", m.group(0), line))
                code_lines.add(line)
                i += len(m.group(0))
                continue
        if ch in "(){}[],;":
            tokens.append(RToken("PUNCT", ch, line))
            code_lines.add(line)
            i += 1
            continue
        if text.startswith(":::", i):
            tokens.append(RToken("OP", ":::", line))
            code_lines.add(line)
            i += 3
            continue
        if text.startswith(("::", "<-", "->", "==", "!=", "<=", ">=", "&&", "||", "|>"), i):
            tokens.append(RToken("OP", text[i : i + 2], line))
            code_lines.add(line)
            i += 2
            continue
        tokens.append(RToken("OP", ch, line))
        code_lines.add(line)
        i += 1

    comment_only = {ln for ln in comments if ln not in code_lines}
    return tokens, comments, comment_only


def _r_match_close(tokens: Sequence[RToken], open_idx: int) -> int:
    """Return index of matching closing delimiter for `(` / `{` / `[` at `open_idx`."""
    open_ch = tokens[open_idx].value
    close_ch = {"(": ")", "{": "}", "[": "]"}[open_ch]
    depth = 0
    for idx in range(open_idx, len(tokens)):
        if tokens[idx].kind == "PUNCT":
            if tokens[idx].value == open_ch:
                depth += 1
            elif tokens[idx].value == close_ch:
                depth -= 1
                if depth == 0:
                    return idx
    return len(tokens) - 1


def _r_split_args(tokens: Sequence[RToken]) -> list[list[RToken]]:
    """Split a call's inner token list into comma-separated arguments at depth 0."""
    args: list[list[RToken]] = []
    cur: list[RToken] = []
    depth = 0
    for tok in tokens:
        if tok.kind == "PUNCT":
            if tok.value in "({[":
                depth += 1
            elif tok.value in ")}]":
                depth = max(0, depth - 1)
            elif tok.value == "," and depth == 0:
                args.append(cur)
                cur = []
                continue
        cur.append(tok)
    if cur or args:
        args.append(cur)
    return args


def _r_leaf_name(ident: str) -> str:
    return ident.rsplit(":", 1)[-1]


def _r_is_assertion_call(ident: str, prefixes: Sequence[str]) -> bool:
    leaf = _r_leaf_name(ident)
    if leaf in {"fail", "succeed"}:
        return True
    return any(leaf.startswith(p) for p in prefixes)


def _r_is_skip_call(ident: str) -> bool:
    leaf = _r_leaf_name(ident)
    return leaf == "skip" or leaf.startswith(("skip_on_", "skip_if"))


def _r_parse_const_float(arg_tokens: Sequence[RToken]) -> float | None:
    """Parse a simple numeric literal or `a / b` constant expression in R."""
    toks = list(arg_tokens)
    while len(toks) >= 2 and toks[0].value == "(" and _r_match_close(toks, 0) == len(toks) - 1:
        toks = toks[1:-1]
    if not toks:
        return None
    if len(toks) == 1 and toks[0].kind == "NUMBER":
        raw = toks[0].value.rstrip("L")
        if raw.endswith("i"):
            return None
        try:
            val = float(raw)
            return val if math.isfinite(val) else None
        except ValueError:
            return None
    if len(toks) == 2 and toks[0].kind == "OP" and toks[0].value in {"+", "-"}:
        inner = _r_parse_const_float(toks[1:])
        if inner is None:
            return None
        return -inner if toks[0].value == "-" else inner
    if len(toks) == 3 and toks[1].kind == "OP" and toks[1].value in {"/", "*", "+", "-", "^"}:
        left = _r_parse_const_float([toks[0]])
        right = _r_parse_const_float([toks[2]])
        if left is None or right is None:
            return None
        try:
            op = toks[1].value
            if op == "/" and right != 0.0:
                res = left / right
            elif op == "*":
                res = left * right
            elif op == "+":
                res = left + right
            elif op == "-":
                res = left - right
            elif op == "^" and abs(right) <= 100:
                res = left**right
            else:
                return None
        except (OverflowError, ZeroDivisionError, ValueError):
            return None
        return res if math.isfinite(res) else None
    return None


def _r_consume_stmt(tokens: Sequence[RToken], start: int) -> tuple[list[RToken], int]:
    """Consume one R statement (brace block, control flow, or simple expression) from `start`."""
    n = len(tokens)
    if start >= n:
        return [], n
    tok = tokens[start]
    if tok.kind == "PUNCT" and tok.value == "{":
        end = _r_match_close(tokens, start)
        return list(tokens[start : end + 1]), end + 1

    if (
        tok.kind == "IDENT"
        and tok.value == "if"
        and start + 1 < n
        and tokens[start + 1].value == "("
    ):
        cond_end = _r_match_close(tokens, start + 1)
        _, after_then = _r_consume_stmt(tokens, cond_end + 1)
        if (
            after_then < n
            and tokens[after_then].kind == "IDENT"
            and tokens[after_then].value == "else"
        ):
            _, after_else = _r_consume_stmt(tokens, after_then + 1)
            return list(tokens[start:after_else]), after_else
        return list(tokens[start:after_then]), after_then

    if (
        tok.kind == "IDENT"
        and tok.value in {"for", "while"}
        and start + 1 < n
        and tokens[start + 1].value == "("
    ):
        hdr_end = _r_match_close(tokens, start + 1)
        _, after_body = _r_consume_stmt(tokens, hdr_end + 1)
        return list(tokens[start:after_body]), after_body

    if tok.kind == "IDENT" and tok.value == "repeat":
        _, after_body = _r_consume_stmt(tokens, start + 1)
        return list(tokens[start:after_body]), after_body

    # Simple expression: advance across balanced groups until newline boundary or `;`
    # when not continuing an infix operator or assignment.
    i = start
    depth = 0
    while i < n:
        t = tokens[i]
        if depth == 0 and i > start and t.kind == "IDENT" and t.value == "else":
            break
        if t.kind == "PUNCT":
            if t.value in "({[":
                depth += 1
            elif t.value in ")}]":
                if depth == 0:
                    break
                depth -= 1
            elif t.value == ";" and depth == 0:
                i += 1
                break
            elif t.value == "," and depth == 0:
                break
        if depth == 0 and i + 1 < n:
            nxt = tokens[i + 1]
            if nxt.line > t.line and t.kind != "OP" and nxt.kind != "OP":
                i += 1
                break
        i += 1
    return list(tokens[start:i]), i


def _r_for_header_is_nonempty_literal(header_tokens: Sequence[RToken]) -> bool:
    """True when an R `for (x in ...)` iterates over a non-empty literal `c(...)` or `1:N`."""
    in_idx = next(
        (idx for idx, t in enumerate(header_tokens) if t.kind == "IDENT" and t.value == "in"),
        None,
    )
    if in_idx is None:
        return False
    seq = list(header_tokens[in_idx + 1 :])
    if (
        len(seq) >= 3
        and seq[0].kind == "IDENT"
        and seq[0].value == "c"
        and seq[1].value == "("
        and _r_match_close(seq, 1) == len(seq) - 1
    ):
        args = [a for a in _r_split_args(seq[2:-1]) if a]
        return len(args) > 0
    if len(seq) == 3 and seq[1].kind == "OP" and seq[1].value == ":":
        lo = _r_parse_const_float([seq[0]])
        hi = _r_parse_const_float([seq[2]])
        return lo is not None and hi is not None
    return False


def _r_block_assertions(tokens: Sequence[RToken], prefixes: Sequence[str]) -> tuple[int, bool]:
    """Return `(total_assertions, has_unconditional_assertion)` for an R token block."""
    toks = list(tokens)
    if len(toks) >= 2 and toks[0].value == "{" and _r_match_close(toks, 0) == len(toks) - 1:
        toks = toks[1:-1]

    total = 0
    has_uncond = False
    i = 0
    n = len(toks)

    while i < n:
        tok = toks[i]
        if tok.kind == "PUNCT" and tok.value == ";":
            i += 1
            continue
        if tok.kind == "PUNCT" and tok.value == "{":
            end = _r_match_close(toks, i)
            b_cnt, b_uncond = _r_block_assertions(toks[i + 1 : end], prefixes)
            total += b_cnt
            has_uncond = has_uncond or b_uncond
            i = end + 1
            continue
        if tok.kind == "IDENT" and tok.value == "if" and i + 1 < n and toks[i + 1].value == "(":
            cond_end = _r_match_close(toks, i + 1)
            then_toks, after_then = _r_consume_stmt(toks, cond_end + 1)
            t_cnt, t_uncond = _r_block_assertions(then_toks, prefixes)
            e_cnt, e_uncond = 0, False
            nxt = after_then
            if nxt < n and toks[nxt].kind == "IDENT" and toks[nxt].value == "else":
                else_toks, nxt = _r_consume_stmt(toks, nxt + 1)
                e_cnt, e_uncond = _r_block_assertions(else_toks, prefixes)
            total += t_cnt + e_cnt
            if t_uncond and e_uncond:
                has_uncond = True
            i = nxt
            continue
        if (
            tok.kind == "IDENT"
            and tok.value in {"for", "while"}
            and i + 1 < n
            and toks[i + 1].value == "("
        ):
            hdr_end = _r_match_close(toks, i + 1)
            body_toks, nxt = _r_consume_stmt(toks, hdr_end + 1)
            b_cnt, b_uncond = _r_block_assertions(body_toks, prefixes)
            total += b_cnt
            if (
                tok.value == "for"
                and b_uncond
                and _r_for_header_is_nonempty_literal(toks[i + 2 : hdr_end])
            ):
                has_uncond = True
            i = nxt
            continue
        if tok.kind == "IDENT" and tok.value == "repeat":
            body_toks, nxt = _r_consume_stmt(toks, i + 1)
            b_cnt, _ = _r_block_assertions(body_toks, prefixes)
            total += b_cnt
            i = nxt
            continue
        if (
            (
                (tok.kind == "IDENT" and tok.value == "function")
                or (tok.kind == "OP" and tok.value == "\\")
            )
            and i + 1 < n
            and toks[i + 1].value == "("
        ):
            # Skip nested function or R 4.1+ `\(...)` lambda definition bodies.
            params_end = _r_match_close(toks, i + 1)
            _, nxt = _r_consume_stmt(toks, params_end + 1)
            i = nxt
            continue
        if tok.kind == "IDENT" and i + 1 < n and toks[i + 1].value == "(":
            call_end = _r_match_close(toks, i + 1)
            if _r_is_assertion_call(tok.value, prefixes):
                total += 1
                has_uncond = True
            # Still scan inside arguments (e.g., `withr::with_tempdir({ expect_true(...) })`).
            inner_cnt, inner_uncond = _r_block_assertions(toks[i + 2 : call_end], prefixes)
            total += inner_cnt
            has_uncond = has_uncond or inner_uncond
            i = call_end + 1
            continue
        i += 1

    return total, has_uncond


def _r_extract_tolerances(tokens: Sequence[RToken]) -> list[tuple[int, int, str, float]]:
    """Return `[(start_line, end_line, param_name, float_val)]` for R `expect_equal` tolerances."""
    out: list[tuple[int, int, str, float]] = []
    i = 0
    n = len(tokens)
    while i < n:
        tok = tokens[i]
        if (
            tok.kind == "IDENT"
            and _r_leaf_name(tok.value) == "expect_equal"
            and i + 1 < n
            and tokens[i + 1].value == "("
        ):
            end = _r_match_close(tokens, i + 1)
            args = _r_split_args(tokens[i + 2 : end])
            for arg in args:
                if (
                    len(arg) >= 3
                    and arg[0].kind == "IDENT"
                    and arg[0].value in {"tolerance", "tol"}
                    and arg[1].kind == "OP"
                    and arg[1].value == "="
                ):
                    val = _r_parse_const_float(arg[2:])
                    if val is not None:
                        out.append((tok.line, tokens[end].line, arg[0].value, val))
        i += 1
    return out


def _r_extract_skips(tokens: Sequence[RToken], rel_posix: str) -> list[SkipSite]:
    sites: list[SkipSite] = []
    n = len(tokens)
    for i, tok in enumerate(tokens):
        if (
            tok.kind == "IDENT"
            and _r_is_skip_call(tok.value)
            and i + 1 < n
            and tokens[i + 1].value == "("
        ):
            sites.append(SkipSite(path=rel_posix, line=tok.line, kind=f"{tok.value}()"))
    return sites


def _r_iter_test_that_blocks(tokens: Sequence[RToken]) -> list[tuple[str, int, list[RToken]]]:
    """Return `[(desc, line, body_tokens)]` for each `test_that(...)` block."""
    blocks: list[tuple[str, int, list[RToken]]] = []
    i = 0
    n = len(tokens)
    while i < n:
        tok = tokens[i]
        if (
            tok.kind == "IDENT"
            and _r_leaf_name(tok.value) == "test_that"
            and i + 1 < n
            and tokens[i + 1].value == "("
        ):
            end = _r_match_close(tokens, i + 1)
            args = _r_split_args(tokens[i + 2 : end])
            desc = f"<line:{tok.line}>"
            body_toks: list[RToken] = []
            if args:
                first = args[0]
                if len(first) == 1 and first[0].kind == "STRING":
                    desc = first[0].value
                elif (
                    len(first) >= 3
                    and first[0].value == "desc"
                    and first[1].value == "="
                    and first[2].kind == "STRING"
                ):
                    desc = first[2].value
            for idx, arg in enumerate(args):
                if len(arg) >= 3 and arg[0].value == "code" and arg[1].value == "=":
                    body_toks = arg[2:]
                    break
                if idx == 1:
                    body_toks = arg
            blocks.append((desc, tok.line, body_toks))
            i = end + 1
            continue
        i += 1
    return blocks


def scan_r_test_file(
    rel_posix: str,
    text: str,
    *,
    helper_prefixes: Sequence[str] = DEFAULT_ASSERT_HELPER_PREFIXES,
) -> tuple[list[Finding], list[SkipSite]]:
    """Run R `testthat` test-smell checks (`BC-006`, `BC-019`, `BC-036`)."""
    findings: list[Finding] = []
    tokens, comments, comment_only = tokenize_r(text)
    r_prefixes = _merge_prefixes(DEFAULT_R_ASSERT_PREFIXES, helper_prefixes)

    for desc, line, body_toks in _r_iter_test_that_blocks(tokens):
        total, has_uncond = _r_block_assertions(body_toks, r_prefixes)
        if total == 0:
            findings.append(
                Finding(
                    code="LQ-R-TEST-001",
                    path=rel_posix,
                    line=line,
                    message=(f"test_that({desc!r}) has zero `expect_*` assertions (`BC-006`)"),
                )
            )
        elif not has_uncond:
            findings.append(
                Finding(
                    code="LQ-R-TEST-002",
                    path=rel_posix,
                    line=line,
                    message=(
                        f"test_that({desc!r}) only asserts inside conditional/loop blocks with "
                        "no unconditional top-level `expect_*` or `fail()` (`BC-036`)"
                    ),
                )
            )

    for start_ln, end_ln, pname, val in _r_extract_tolerances(tokens):
        if val >= LOOSE_TOLERANCE_THRESHOLD and not _has_tol_rationale(
            comments, comment_only, start_ln, end_ln
        ):
            findings.append(
                Finding(
                    code="LQ-R-TEST-003",
                    path=rel_posix,
                    line=start_ln,
                    message=(
                        f"loose R tolerance `{pname} = {val:g}` (>= 1e-2) requires an explicit "
                        "`# tol-rationale: ...` comment (`BC-019`)"
                    ),
                )
            )

    skips = _r_extract_skips(tokens, rel_posix)
    return findings, skips


def extract_r_test_snapshots(
    rel_posix: str,
    text: str,
    *,
    helper_prefixes: Sequence[str] = DEFAULT_ASSERT_HELPER_PREFIXES,
) -> tuple[dict[str, TestUnitSnapshot], int]:
    """Return `(snapshots_by_desc, total_file_skips)` for R PR test-freeze diffing."""
    tokens, _, _ = tokenize_r(text)
    r_prefixes = _merge_prefixes(DEFAULT_R_ASSERT_PREFIXES, helper_prefixes)
    snapshots: dict[str, TestUnitSnapshot] = {}
    seen_counts: dict[str, int] = {}

    for desc, line, body_toks in _r_iter_test_that_blocks(tokens):
        count = seen_counts.get(desc, 0)
        seen_counts[desc] = count + 1
        key = desc if count == 0 else f"{desc}#{count + 1}"
        total_asserts, _ = _r_block_assertions(body_toks, r_prefixes)
        block_skips = len(_r_extract_skips(body_toks, rel_posix))
        tols = tuple(sorted(val for _, _, _, val in _r_extract_tolerances(body_toks)))
        snapshots[key] = TestUnitSnapshot(
            name=key,
            line=line,
            assertion_count=total_asserts,
            skip_count=block_skips,
            tolerances=tols,
        )
    file_skips = len(_r_extract_skips(tokens, rel_posix))
    return snapshots, file_skips


# ---------------------------------------------------------------------------
# Source hygiene, batch, notebook, @profile, and vendored-license checks
# ---------------------------------------------------------------------------


def scan_source_machine_paths(rel_posix: str, text: str) -> list[Finding]:
    """Reject hardcoded local home paths (`BC-016`, parity with Research `harness_guards.py`)."""
    findings: list[Finding] = []
    for lineno, line in enumerate(text.splitlines(), 1):
        seen_on_line: set[str] = set()
        for match in SOURCE_CODE_MACHINE_PATH_RE.finditer(line):
            hit = match.group(1)
            if hit in seen_on_line:
                continue
            seen_on_line.add(hit)
            findings.append(
                Finding(
                    code="LQ-SRC-001",
                    path=rel_posix,
                    line=lineno,
                    message=f"hardcoded local home path `{hit}` (parameterize via config/env; `BC-016`)",
                )
            )
    return findings


def _check_todo_comment_text(rel_posix: str, lineno: int, comment_text: str) -> list[Finding]:
    findings: list[Finding] = []
    for match in TODO_WORD_RE.finditer(comment_text):
        tail = comment_text[match.start() :]
        if not ANCHORED_TODO_RE.match(tail):
            findings.append(
                Finding(
                    code="LQ-SRC-002",
                    path=rel_posix,
                    line=lineno,
                    message=(
                        "ownerless `TODO` comment must cite a tracked issue or decision ID "
                        "(e.g. `TODO(#123)` or `TODO(D-045)`; `BC-017`)"
                    ),
                )
            )
            break
    return findings


def scan_ownerless_todos(rel_posix: str, text: str) -> list[Finding]:
    """Reject ownerless `TODO` comments lacking an issue/decision anchor (`BC-017`)."""
    lower = rel_posix.lower()
    findings: list[Finding] = []
    if lower.endswith(".py"):
        comments, _ = _py_comments_by_line(text)
        for lineno, comment in sorted(comments.items()):
            findings.extend(_check_todo_comment_text(rel_posix, lineno, comment))
        return findings
    if lower.endswith(".r"):
        _, comments, _ = tokenize_r(text)
        for lineno, comment in sorted(comments.items()):
            findings.extend(_check_todo_comment_text(rel_posix, lineno, comment))
        return findings
    if QMD_RMD_RE.search(lower):
        in_fence = False
        fence_lang = ""
        for lineno, line in enumerate(text.splitlines(), 1):
            stripped = line.lstrip()
            if stripped.startswith("```"):
                if not in_fence:
                    in_fence = True
                    fence_lang = stripped[3:].strip().lower()
                else:
                    in_fence = False
                    fence_lang = ""
                continue
            if in_fence:
                if "python" in fence_lang or "{r" in fence_lang or fence_lang == "r":
                    # Check trailing `#` comment on code lines inside chunks.
                    hash_idx = _find_unquoted_hash(line)
                    if hash_idx != -1:
                        findings.extend(
                            _check_todo_comment_text(rel_posix, lineno, line[hash_idx:])
                        )
            elif "<!--" in line:
                findings.extend(_check_todo_comment_text(rel_posix, lineno, line))
        return findings
    return findings


def _find_unquoted_hash(line: str) -> int:
    in_quote: str | None = None
    escaped = False
    for idx, ch in enumerate(line):
        if escaped:
            escaped = False
            continue
        if ch == "\\" and in_quote is not None:
            escaped = True
            continue
        if in_quote is not None:
            if ch == in_quote:
                in_quote = None
            continue
        if ch in ("'", '"'):
            in_quote = ch
        elif ch == "#":
            return idx
    return -1


def scan_python_batch_and_profile(
    rel_posix: str, text: str, *, scope: QualityScope = DEFAULT_SCOPE
) -> list[Finding]:
    """Reject blocking interactive calls in `src/` (`BC-036`) and `@profile` in `src/`/`tests/` (`BC-042`)."""
    check_batch = scope.is_py_batch(rel_posix)
    check_profile = scope.is_py_profile(rel_posix)
    check_autoreload = scope.is_source(rel_posix)
    if not (check_batch or check_profile or check_autoreload):
        return []

    findings: list[Finding] = []
    if check_autoreload:
        for lineno, line in enumerate(text.splitlines(), 1):
            if AUTORELOAD_LINE_RE.match(line):
                findings.append(
                    Finding(
                        code="LQ-HYG-001",
                        path=rel_posix,
                        line=lineno,
                        message="`%autoreload` magic is prohibited in committed source (`BC-028`)",
                    )
                )

    try:
        tree = ast.parse(text, filename=rel_posix)
    except SyntaxError:
        return findings

    for node in ast.walk(tree):
        if check_autoreload and isinstance(node, ast.Call):
            full = _dotted_name(node.func)
            leaf = full.rsplit(".", 1)[-1]
            if leaf in {"run_line_magic", "magic"} and node.args:
                arg0 = node.args[0]
                if (
                    isinstance(arg0, ast.Constant)
                    and isinstance(arg0.value, str)
                    and (parts := arg0.value.strip().split())
                    and parts[0] == "autoreload"
                ):
                    findings.append(
                        Finding(
                            code="LQ-HYG-001",
                            path=rel_posix,
                            line=node.lineno,
                            message="`%autoreload` magic call is prohibited in committed source (`BC-028`)",
                        )
                    )
        if check_batch and isinstance(node, ast.Call):
            full = _dotted_name(node.func)
            if full in {
                "plt.show",
                "pyplot.show",
                "matplotlib.pyplot.show",
                "breakpoint",
                "pdb.set_trace",
                "ipdb.set_trace",
            }:
                findings.append(
                    Finding(
                        code="LQ-HYG-003",
                        path=rel_posix,
                        line=node.lineno,
                        message=(
                            f"blocking interactive/debugger call `{full}()` is prohibited in "
                            "non-interactive `src/` batch code (`BC-036`)"
                        ),
                    )
                )
        if check_profile and isinstance(
            node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)
        ):
            for dec in node.decorator_list:
                dec_target = dec.func if isinstance(dec, ast.Call) else dec
                if isinstance(dec_target, ast.Name) and dec_target.id == "profile":
                    findings.append(
                        Finding(
                            code="LQ-HYG-004",
                            path=rel_posix,
                            line=dec.lineno,
                            message=(
                                "leftover `@profile` decorator raises `NameError` outside "
                                "line/memory profilers (`BC-042`)"
                            ),
                        )
                    )
    return findings


def scan_r_batch_hygiene(
    rel_posix: str, text: str, *, scope: QualityScope = DEFAULT_SCOPE
) -> list[Finding]:
    """Reject blocking interactive calls (`View`, `browser`, `readline`) in `R/` and `_targets.R` (`BC-036`)."""
    if not scope.is_r_batch(rel_posix):
        return []
    tokens, _, _ = tokenize_r(text)
    findings: list[Finding] = []
    n = len(tokens)
    for i, tok in enumerate(tokens):
        if tok.kind == "IDENT" and i + 1 < n and tokens[i + 1].value == "(":
            leaf = _r_leaf_name(tok.value)
            if leaf in {"View", "browser", "readline"}:
                findings.append(
                    Finding(
                        code="LQ-HYG-003",
                        path=rel_posix,
                        line=tok.line,
                        message=(
                            f"blocking interactive/debugger call `{tok.value}()` is prohibited in "
                            "non-interactive R batch code (`BC-036`)"
                        ),
                    )
                )
    return findings


def scan_qmd_autoreload(rel_posix: str, text: str) -> list[Finding]:
    """Reject `%autoreload` inside fenced code chunks of `.qmd`/`.rmd` files (`BC-028`)."""
    findings: list[Finding] = []
    in_fence = False
    for lineno, line in enumerate(text.splitlines(), 1):
        stripped = line.lstrip()
        if stripped.startswith("```"):
            in_fence = not in_fence
            continue
        if in_fence and (AUTORELOAD_LINE_RE.match(line) or AUTORELOAD_MAGIC_CALL_RE.search(line)):
            findings.append(
                Finding(
                    code="LQ-HYG-001",
                    path=rel_posix,
                    line=lineno,
                    message="`%autoreload` magic is prohibited in committed notebooks (`BC-028`)",
                )
            )
    return findings


def scan_notebook_file(rel_posix: str, text: str) -> list[Finding]:
    """Reject unstripped `.ipynb` outputs/counts, `%autoreload`, and machine paths (`BC-016`, `BC-028`)."""
    findings: list[Finding] = []
    try:
        nb = json.loads(text)
    except json.JSONDecodeError as exc:
        return [
            Finding(
                code="LQ-HYG-002",
                path=rel_posix,
                line=exc.lineno or 1,
                message=f"invalid `.ipynb` JSON ({exc.msg})",
            )
        ]
    if not isinstance(nb, dict):
        return [
            Finding(
                code="LQ-HYG-002",
                path=rel_posix,
                line=1,
                message="invalid `.ipynb` root (expected JSON object)",
            )
        ]

    cells = nb.get("cells", [])
    if not isinstance(cells, list):
        return findings

    for idx, cell in enumerate(cells, 1):
        if not isinstance(cell, dict):
            continue
        if cell.get("cell_type") != "code":
            continue
        outputs = cell.get("outputs")
        exec_count = cell.get("execution_count")
        if isinstance(outputs, list) and len(outputs) > 0:
            findings.append(
                Finding(
                    code="LQ-HYG-002",
                    path=rel_posix,
                    line=idx,
                    message=(
                        f"notebook code cell {idx} has unstripped execution outputs "
                        "(strip outputs before committing; `BC-028`)"
                    ),
                )
            )
        if exec_count is not None:
            findings.append(
                Finding(
                    code="LQ-HYG-002",
                    path=rel_posix,
                    line=idx,
                    message=(
                        f"notebook code cell {idx} has non-null `execution_count={exec_count}` "
                        "(strip execution counts before committing; `BC-028`)"
                    ),
                )
            )
        raw_src = cell.get("source", [])
        if isinstance(raw_src, str):
            src_lines = raw_src.splitlines()
        elif isinstance(raw_src, list):
            src_lines = "".join(str(x) for x in raw_src).splitlines()
        else:
            src_lines = []
        for s_line in src_lines:
            if AUTORELOAD_LINE_RE.match(s_line) or AUTORELOAD_MAGIC_CALL_RE.search(s_line):
                findings.append(
                    Finding(
                        code="LQ-HYG-001",
                        path=rel_posix,
                        line=idx,
                        message=(f"notebook code cell {idx} uses `%autoreload` magic (`BC-028`)"),
                    )
                )
            seen_hits: set[str] = set()
            for match in SOURCE_CODE_MACHINE_PATH_RE.finditer(s_line):
                hit = match.group(1)
                if hit in seen_hits:
                    continue
                seen_hits.add(hit)
                findings.append(
                    Finding(
                        code="LQ-SRC-001",
                        path=rel_posix,
                        line=idx,
                        message=(
                            f"notebook code cell {idx} contains hardcoded local home path "
                            f"`{hit}` (`BC-016`)"
                        ),
                    )
                )
    return findings


def _dir_has_license_file(directory: Path) -> bool:
    try:
        for entry in directory.iterdir():
            if entry.is_file() and entry.name.lower().startswith(LICENSE_FILE_PREFIXES):
                return True
    except OSError:
        return False
    return False


def _dir_has_non_hidden_files(directory: Path) -> bool:
    try:
        for item in directory.rglob("*"):
            if item.is_file() and not any(
                part.startswith(".") for part in item.relative_to(directory).parts
            ):
                return True
    except OSError:
        return False
    return False


def scan_vendored_licenses(repo_root: Path) -> list[Finding]:
    """Fail closed when `third_party/` or `vendor/` lacks upstream licenses or `THIRD_PARTY_NOTICES.md`."""
    findings: list[Finding] = []
    nonempty_vendor_dirs: list[Path] = []

    for rel_dir in VENDOR_DIR_CANDIDATES:
        candidate = repo_root / rel_dir
        if candidate.is_dir() and _dir_has_non_hidden_files(candidate):
            nonempty_vendor_dirs.append(candidate)
            subdirs = [
                d
                for d in sorted(candidate.iterdir())
                if d.is_dir() and not d.name.startswith(".") and _dir_has_non_hidden_files(d)
            ]
            top_files = [
                f
                for f in candidate.iterdir()
                if f.is_file()
                and not f.name.startswith(".")
                and not f.name.lower().startswith(LICENSE_FILE_PREFIXES)
                and f.name.lower() != "readme.md"
            ]
            if subdirs:
                for sub in subdirs:
                    if not _dir_has_license_file(sub) and not _dir_has_license_file(candidate):
                        sub_rel = sub.relative_to(repo_root).as_posix()
                        findings.append(
                            Finding(
                                code="LQ-HYG-005",
                                path=sub_rel,
                                line=1,
                                message=(
                                    f"vendored directory `{sub_rel}` lacks an explicit upstream "
                                    "LICENSE/COPYING file (`BC-049`)"
                                ),
                            )
                        )
            if (top_files or not subdirs) and not _dir_has_license_file(candidate):
                findings.append(
                    Finding(
                        code="LQ-HYG-005",
                        path=rel_dir,
                        line=1,
                        message=(
                            f"vendored directory `{rel_dir}` lacks an explicit upstream "
                            "LICENSE/COPYING file (`BC-049`)"
                        ),
                    )
                )

    if nonempty_vendor_dirs:
        notices = repo_root / "THIRD_PARTY_NOTICES.md"
        if (
            not notices.is_file()
            or not notices.read_text(encoding="utf-8", errors="replace").strip()
        ):
            findings.append(
                Finding(
                    code="LQ-HYG-006",
                    path="THIRD_PARTY_NOTICES.md",
                    line=1,
                    message=(
                        "repository contains vendored third-party code (`third_party/` or "
                        "`vendor/`) without a non-empty root `THIRD_PARTY_NOTICES.md` (`BC-052`)"
                    ),
                )
            )
    return findings


# ---------------------------------------------------------------------------
# PR test-tampering diff check (--base <ref>, BC-006, BC-023)
# ---------------------------------------------------------------------------


def _clean_git_env() -> dict[str, str]:
    env = dict(os.environ)
    for var in GIT_REPO_ENV_VARS:
        env.pop(var, None)
    return env


def _run_git(repo_root: Path, args: Sequence[str]) -> subprocess.CompletedProcess[bytes]:
    return subprocess.run(
        ["git", "-C", str(repo_root), *args],
        capture_output=True,
        env=_clean_git_env(),
        check=False,
    )


def _comment_stays_open(line: str, *, in_comment: bool, closes_later: bool) -> bool:
    """Return whether an HTML comment is still open at the end of `line`."""
    pos = 0
    while True:
        if in_comment:
            end = line.find("-->", pos)
            if end < 0:
                return True
            in_comment, pos = False, end + 3
        m = CODE_SPAN_OR_COMMENT_RE.search(line, pos)
        while m and m.group() != "<!--":
            m = CODE_SPAN_OR_COMMENT_RE.search(line, m.end())
        if m is None:
            return False
        # An opener that nothing closes hides the rest only when it starts the line, as on GitHub.
        starts_line = m.start() <= 3 and not line[: m.start()].strip(" ")
        if line.find("-->", m.start() + 2) < 0 and not closes_later and not starts_line:
            return False
        in_comment, pos = True, m.start() + 2


def _find_approval(text: str) -> str | None:
    """Return the ID or link on the first approval line outside HTML comments and code blocks."""
    lines = text.split("\n")
    last_close = max((i for i, line in enumerate(lines) if "-->" in line), default=-1)
    in_comment = False
    fence_close_re: re.Pattern[str] | None = None
    for idx, line in enumerate(lines):
        if fence_close_re is not None:
            if fence_close_re.match(line.expandtabs(4)):
                fence_close_re = None
            continue
        if not in_comment:
            if m := SPEC_CHANGE_APPROVED_RE.match(line):
                return m.group(1)
            if m := FENCE_OPEN_RE.match(line):
                fence = m.group("fence")
                max_indent = max(3, len(m.group("indent").expandtabs(4)))
                fence_close_re = re.compile(
                    rf"^ {{0,{max_indent}}}{re.escape(fence[0])}{{{len(fence)},}}\s*$"
                )
                continue
        in_comment = _comment_stays_open(line, in_comment=in_comment, closes_later=last_close > idx)
    return None


def _has_spec_change_approval(
    repo_root: Path,
    base_ref: str,
    head_ref: str | None,
    pr_body: str | None,
) -> str | None:
    for body in (pr_body, os.environ.get("LAB_PR_BODY")):
        if body and (approval := _find_approval(body)):
            return approval
    rev_range = f"{base_ref}..{head_ref or 'HEAD'}"
    # NUL-separated, so an unclosed fence or comment cannot reach into the next message.
    proc = _run_git(repo_root, ["log", "-z", "--format=%B", rev_range])
    if proc.returncode == 0:
        for message in proc.stdout.decode("utf-8", errors="replace").split("\0"):
            if approval := _find_approval(message):
                return approval
    return None


def _find_tolerance_widening(
    old_tols: Sequence[float], new_tols: Sequence[float]
) -> tuple[float, float] | None:
    """Return `(old_val, new_val)` if any tolerance widened, else `None`."""
    if not new_tols:
        return None
    if not old_tols:
        return (0.0, max(new_tols))
    old_max = max(old_tols)
    new_max = max(new_tols)
    if new_max > old_max:
        return (old_max, new_max)
    old_asc = sorted(old_tols)
    new_asc = sorted(new_tols)
    for idx, old_val in enumerate(old_asc):
        if idx >= len(new_asc):
            break
        if new_asc[idx] > old_val:
            return (old_val, new_asc[idx])
    return None


def _compare_test_snapshots(
    rel_posix: str,
    old_snaps: dict[str, TestUnitSnapshot],
    old_file_skips: int,
    new_snaps: dict[str, TestUnitSnapshot],
    new_file_skips: int,
) -> list[Finding]:
    findings: list[Finding] = []
    for name, old_u in sorted(old_snaps.items(), key=lambda kv: kv[1].line):
        new_u = new_snaps.get(name)
        if new_u is None:
            findings.append(
                Finding(
                    code="LQ-DIFF-001",
                    path=rel_posix,
                    line=old_u.line,
                    message=(
                        f"pre-existing test `{name}` was deleted without "
                        "`Spec-Change-Approved: <id>` (`BC-006`, `BC-023`)"
                    ),
                )
            )
            continue
        if new_u.assertion_count < old_u.assertion_count:
            findings.append(
                Finding(
                    code="LQ-DIFF-002",
                    path=rel_posix,
                    line=new_u.line,
                    message=(
                        f"pre-existing test `{name}` lost assertions "
                        f"({old_u.assertion_count} -> {new_u.assertion_count}) without "
                        "`Spec-Change-Approved: <id>` (`BC-006`, `BC-023`)"
                    ),
                )
            )
        if new_u.skip_count > old_u.skip_count:
            findings.append(
                Finding(
                    code="LQ-DIFF-003",
                    path=rel_posix,
                    line=new_u.line,
                    message=(
                        f"pre-existing test `{name}` added skip/xfail "
                        f"({old_u.skip_count} -> {new_u.skip_count}) without "
                        "`Spec-Change-Approved: <id>` (`BC-006`, `BC-023`)"
                    ),
                )
            )
        widened = _find_tolerance_widening(old_u.tolerances, new_u.tolerances)
        if widened is not None:
            old_val, new_val = widened
            findings.append(
                Finding(
                    code="LQ-DIFF-004",
                    path=rel_posix,
                    line=new_u.line,
                    message=(
                        f"pre-existing test `{name}` widened numerical tolerance "
                        f"({old_val:g} -> {new_val:g}) without "
                        "`Spec-Change-Approved: <id>` (`BC-006`, `BC-023`)"
                    ),
                )
            )
    if new_file_skips > old_file_skips and not any(f.code == "LQ-DIFF-003" for f in findings):
        findings.append(
            Finding(
                code="LQ-DIFF-003",
                path=rel_posix,
                line=1,
                message=(
                    f"pre-existing test file added skip/xfail markers "
                    f"({old_file_skips} -> {new_file_skips}) without "
                    "`Spec-Change-Approved: <id>` (`BC-006`, `BC-023`)"
                ),
            )
        )
    return findings


def _parse_name_status_z(raw: bytes) -> list[tuple[str, str, str | None]]:
    """Parse `git diff --name-status -z -M` output into `(status, old_path, new_path)` tuples."""
    parts = raw.decode("utf-8", errors="replace").split("\0")
    entries: list[tuple[str, str, str | None]] = []
    i = 0
    while i < len(parts):
        status = parts[i]
        if not status:
            i += 1
            continue
        if status[0] in ("R", "C") and i + 2 < len(parts):
            entries.append((status, parts[i + 1], parts[i + 2]))
            i += 3
        elif i + 1 < len(parts):
            entries.append((status, parts[i + 1], None))
            i += 2
        else:
            break
    return entries


def _resolve_merge_base(repo_root: Path, base_ref: str, head_ref: str | None) -> str:
    """Resolve `merge-base(base_ref, head_ref or HEAD)` so tests added on base after fork are not flagged."""
    target = head_ref or "HEAD"
    proc = _run_git(repo_root, ["merge-base", base_ref, target])
    if proc.returncode == 0:
        sha = proc.stdout.decode("utf-8", errors="replace").strip()
        if sha:
            return sha
    return base_ref


def check_pr_test_freeze(
    repo_root: Path,
    base_ref: str,
    *,
    head_ref: str | None = None,
    pr_body: str | None = None,
    helper_prefixes: Sequence[str] = DEFAULT_ASSERT_HELPER_PREFIXES,
    scope: QualityScope = DEFAULT_SCOPE,
) -> list[Finding]:
    """Fail closed if pre-existing tests were weakened against `base_ref` without approval."""
    effective_base = _resolve_merge_base(repo_root, base_ref, head_ref)
    if _has_spec_change_approval(repo_root, effective_base, head_ref, pr_body):
        return []

    diff_args = ["diff", "--name-status", "-z", "-M", effective_base]
    if head_ref is not None:
        diff_args.append(head_ref)
    proc = _run_git(repo_root, diff_args)
    if proc.returncode != 0:
        err = proc.stderr.decode("utf-8", errors="replace").strip()
        return [
            Finding(
                code="LQ-DIFF-001",
                path=".",
                line=1,
                message=f"failed to compute git diff against `{base_ref}`: {err}",
            )
        ]

    findings: list[Finding] = []
    for status, path_a, path_b in _parse_name_status_z(proc.stdout):
        code_letter = status[0]
        if code_letter == "A":
            continue
        old_rel = path_a.replace("\\", "/")
        new_rel = (path_b if path_b is not None else path_a).replace("\\", "/")
        if _is_fixture_path(old_rel):
            continue
        is_py = scope.is_py_test(old_rel)
        is_r = bool(R_TEST_FILE_RE.match(old_rel))
        if not (is_py or is_r):
            continue
        if code_letter == "D":
            findings.append(
                Finding(
                    code="LQ-DIFF-001",
                    path=old_rel,
                    line=1,
                    message=(
                        "pre-existing test file was deleted without "
                        "`Spec-Change-Approved: <id>` (`BC-006`, `BC-023`)"
                    ),
                )
            )
            continue
        if code_letter == "R":
            still_discovered = not _is_fixture_path(new_rel) and (
                scope.is_py_test(new_rel) if is_py else bool(R_TEST_FILE_RE.match(new_rel))
            )
            if not still_discovered:
                findings.append(
                    Finding(
                        code="LQ-DIFF-001",
                        path=new_rel,
                        line=1,
                        message=(
                            f"pre-existing test file `{old_rel}` was renamed out of test "
                            f"discovery to `{new_rel}` without `Spec-Change-Approved: <id>` "
                            "(`BC-006`, `BC-023`)"
                        ),
                    )
                )
                continue

        old_proc = _run_git(repo_root, ["show", f"{effective_base}:{old_rel}"])
        if old_proc.returncode != 0:
            continue
        old_text = old_proc.stdout.decode("utf-8", errors="replace")

        if head_ref is not None:
            new_proc = _run_git(repo_root, ["show", f"{head_ref}:{new_rel}"])
            if new_proc.returncode != 0:
                continue
            new_text = new_proc.stdout.decode("utf-8", errors="replace")
        else:
            disk_path = repo_root / new_rel
            if not disk_path.is_file():
                continue
            new_text = disk_path.read_text(encoding="utf-8", errors="replace")

        if is_py:
            old_parsed = extract_python_test_snapshots(
                old_rel, old_text, helper_prefixes=helper_prefixes
            )
            new_parsed = extract_python_test_snapshots(
                new_rel, new_text, helper_prefixes=helper_prefixes
            )
            if old_parsed is None or new_parsed is None:
                continue
            old_snaps, old_skips = old_parsed
            new_snaps, new_skips = new_parsed
            findings.extend(
                _compare_test_snapshots(new_rel, old_snaps, old_skips, new_snaps, new_skips)
            )
        elif is_r:
            old_snaps, old_skips = extract_r_test_snapshots(
                old_rel, old_text, helper_prefixes=helper_prefixes
            )
            new_snaps, new_skips = extract_r_test_snapshots(
                new_rel, new_text, helper_prefixes=helper_prefixes
            )
            findings.extend(
                _compare_test_snapshots(new_rel, old_snaps, old_skips, new_snaps, new_skips)
            )
    return findings


# ---------------------------------------------------------------------------
# GA-017 claim-bundle eligibility, seed, and LLM-cache gate (BC-013, BC-021)
# ---------------------------------------------------------------------------


def _scan_nested_fast_flags(obj: object, prefix: str = "") -> list[str]:
    hits: list[str] = []
    if isinstance(obj, dict):
        for key, val in obj.items():
            full_key = f"{prefix}.{key}" if prefix else str(key)
            key_lower = str(key).lower()
            if key_lower in {"ci_smoke_only", "ci_fast_mode"} and val is True:
                hits.append(f"`{full_key} = true`")
            elif key_lower == "claim_bundle_eligible" and val is False:
                hits.append(f"`{full_key} = false`")
            elif isinstance(val, str) and "scoring_ci_fast.toml" in val.lower():
                hits.append(f"`{full_key}` references `scoring_ci_fast.toml`")
            elif isinstance(val, (dict, list)):
                hits.extend(_scan_nested_fast_flags(val, full_key))
    elif isinstance(obj, list):
        for idx, item in enumerate(obj):
            if isinstance(item, str) and "scoring_ci_fast.toml" in item.lower():
                hits.append(f"`{prefix}[{idx}]` references `scoring_ci_fast.toml`")
            elif isinstance(item, (dict, list)):
                hits.extend(_scan_nested_fast_flags(item, f"{prefix}[{idx}]"))
    return hits


def _is_valid_seed_value(val: object) -> bool:
    if isinstance(val, bool) or val is None:
        return False
    if isinstance(val, int):
        return True
    if isinstance(val, list):
        return bool(val) and all(not isinstance(x, bool) and isinstance(x, int) for x in val)
    if isinstance(val, dict):
        if not val:
            return False
        for key in ("base_seed", "seed", "random_seed"):
            if key in val and not isinstance(val[key], bool) and isinstance(val[key], int):
                return True
        return all(_is_valid_seed_value(v) for v in val.values())
    return False


def _has_recorded_seed(manifest: dict[str, object]) -> bool:
    for key in ("seed", "base_seed", "random_seed", "seeds"):
        if key in manifest and _is_valid_seed_value(manifest[key]):
            return True
    rng = manifest.get("rng")
    if isinstance(rng, dict):
        for key in ("seed", "base_seed", "random_seed", "seeds"):
            if key in rng and _is_valid_seed_value(rng[key]):
                return True
    return False


def _extract_llm_instrument_records(
    manifest: dict[str, object],
) -> list[tuple[str, dict[str, object]]]:
    records: list[tuple[str, dict[str, object]]] = []
    for key in ("llm_instrument", "llm_as_instrument"):
        val = manifest.get(key)
        if val is True:
            records.append((key, {}))
        elif isinstance(val, dict):
            if val.get("enabled") is False:
                continue
            records.append((key, val))
        elif isinstance(val, list):
            for idx, item in enumerate(val):
                records.append((f"{key}[{idx}]", item if isinstance(item, dict) else {}))

    llm_steps = manifest.get("llm_steps")
    if isinstance(llm_steps, list):
        for idx, item in enumerate(llm_steps):
            records.append((f"llm_steps[{idx}]", item if isinstance(item, dict) else {}))

    for list_key in ("steps", "instruments"):
        items = manifest.get(list_key)
        if isinstance(items, list):
            for idx, item in enumerate(items):
                if isinstance(item, dict) and (
                    str(item.get("type", "")).lower()
                    in {"llm", "llm_instrument", "llm-as-instrument"}
                    or item.get("llm_instrument") is True
                ):
                    records.append((f"{list_key}[{idx}]", item))
    return records


def _resolve_bundle_config_paths(bundle_dir: Path, manifest: dict[str, object]) -> list[Path]:
    candidates: list[Path] = []
    seen: set[Path] = set()

    def _add(p: Path) -> None:
        try:
            resolved = p.resolve()
        except OSError:
            resolved = p
        if resolved not in seen and p.is_file():
            seen.add(resolved)
            candidates.append(p)

    for key in ("config", "config_path", "config_snapshot", "config_file"):
        val = manifest.get(key)
        if isinstance(val, str) and val.strip():
            raw_path = Path(val)
            if not raw_path.is_absolute():
                _add(bundle_dir / raw_path)
    configs_val = manifest.get("configs")
    if isinstance(configs_val, list):
        for item in configs_val:
            if isinstance(item, str) and item.strip():
                raw_path = Path(item)
                if not raw_path.is_absolute():
                    _add(bundle_dir / raw_path)

    for pattern in ("*.toml", "configs/*.toml", "config_snapshot.json"):
        for match in sorted(bundle_dir.glob(pattern)):
            _add(match)
    return candidates


def check_ga17_bundles(bundles_dir: Path, *, repo_root: Path | None = None) -> list[Finding]:
    """Validate GA-017 claim bundles under `bundles_dir` (`BC-013`, `BC-021`)."""
    base = repo_root if repo_root is not None else bundles_dir.parent

    def _rel(p: Path) -> str:
        try:
            return p.resolve().relative_to(base.resolve()).as_posix()
        except (OSError, ValueError):
            return p.as_posix()

    if not bundles_dir.exists():
        return [
            Finding(
                code="LQ-GA17-001",
                path=_rel(bundles_dir),
                line=1,
                message=f"bundle directory does not exist: `{bundles_dir}`",
            )
        ]

    manifests: list[Path] = []
    direct_manifest = bundles_dir / "bundle_manifest.json"
    if direct_manifest.is_file():
        manifests.append(direct_manifest)
    else:
        manifests.extend(sorted(bundles_dir.glob("*/bundle_manifest.json")))

    if not manifests:
        return [
            Finding(
                code="LQ-GA17-001",
                path=_rel(bundles_dir),
                line=1,
                message=f"no `bundle_manifest.json` files found under `{bundles_dir}`",
            )
        ]

    findings: list[Finding] = []
    for manifest_path in manifests:
        rel_manifest = _rel(manifest_path)
        bundle_dir = manifest_path.parent
        try:
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            findings.append(
                Finding(
                    code="LQ-GA17-001",
                    path=rel_manifest,
                    line=1,
                    message=f"invalid `bundle_manifest.json` ({exc})",
                )
            )
            continue
        if not isinstance(manifest, dict):
            findings.append(
                Finding(
                    code="LQ-GA17-001",
                    path=rel_manifest,
                    line=1,
                    message="`bundle_manifest.json` root must be a JSON object",
                )
            )
            continue

        # 1. Eligibility & anti-fast-CI check (BC-021)
        for hit in _scan_nested_fast_flags(manifest):
            findings.append(
                Finding(
                    code="LQ-GA17-001",
                    path=rel_manifest,
                    line=1,
                    message=f"ineligible fast-CI or smoke run bundle ({hit}; `BC-021`)",
                )
            )

        for cfg_path in _resolve_bundle_config_paths(bundle_dir, manifest):
            rel_cfg = _rel(cfg_path)
            if cfg_path.name.lower() == "scoring_ci_fast.toml":
                findings.append(
                    Finding(
                        code="LQ-GA17-001",
                        path=rel_cfg,
                        line=1,
                        message=(
                            "`scoring_ci_fast.toml` snapshot cannot back a GA-017 claim "
                            "bundle (`BC-021`)"
                        ),
                    )
                )
            try:
                if cfg_path.suffix.lower() == ".toml":
                    if tomllib is None:
                        raise RuntimeError(
                            "Python >= 3.11 is required for stdlib `tomllib` TOML parsing"
                        )
                    cfg_data: object = tomllib.loads(cfg_path.read_text(encoding="utf-8"))
                elif cfg_path.suffix.lower() == ".json":
                    cfg_data = json.loads(cfg_path.read_text(encoding="utf-8"))
                else:
                    continue
            except (OSError, RuntimeError, json.JSONDecodeError, ValueError) as exc:
                findings.append(
                    Finding(
                        code="LQ-GA17-001",
                        path=rel_cfg,
                        line=1,
                        message=f"unreadable bundle config snapshot ({exc})",
                    )
                )
                continue
            for hit in _scan_nested_fast_flags(cfg_data):
                findings.append(
                    Finding(
                        code="LQ-GA17-001",
                        path=rel_cfg,
                        line=1,
                        message=(
                            f"bundle config snapshot marks ineligible fast-CI/smoke run "
                            f"({hit}; `BC-021`)"
                        ),
                    )
                )

        # 2. Pre-declared random seed metadata (BC-013)
        if not _has_recorded_seed(manifest):
            findings.append(
                Finding(
                    code="LQ-GA17-002",
                    path=rel_manifest,
                    line=1,
                    message=(
                        "claim bundle manifest is missing pre-declared random seed metadata "
                        "(`seed`, `base_seed`, `random_seed`, or `seeds`; `BC-013`)"
                    ),
                )
            )

        # 3. LLM-as-instrument frozen cache SHA-256 + validation-subset ref (BC-013)
        for label, record in _extract_llm_instrument_records(manifest):
            sha_val = next(
                (
                    record.get(k)
                    for k in (
                        "raw_response_cache_sha256",
                        "cache_sha256",
                        "response_cache_sha256",
                    )
                    if k in record
                ),
                None,
            )
            if not isinstance(sha_val, str) or not SHA256_HEX_RE.fullmatch(sha_val.strip()):
                findings.append(
                    Finding(
                        code="LQ-GA17-003",
                        path=rel_manifest,
                        line=1,
                        message=(
                            f"LLM-as-instrument `{label}` is missing a valid 64-hex SHA-256 "
                            "`raw_response_cache_sha256` (`BC-013`)"
                        ),
                    )
                )
            val_ref = next(
                (
                    record.get(k)
                    for k in (
                        "validation_subset_ref",
                        "validation_subset",
                        "human_validation_subset",
                        "human_validation_ref",
                    )
                    if k in record
                ),
                None,
            )
            if not isinstance(val_ref, str) or not val_ref.strip():
                findings.append(
                    Finding(
                        code="LQ-GA17-003",
                        path=rel_manifest,
                        line=1,
                        message=(
                            f"LLM-as-instrument `{label}` is missing a non-empty "
                            "`validation_subset_ref` (`BC-013`)"
                        ),
                    )
                )

    return findings


# ---------------------------------------------------------------------------
# Repository orchestrator & CLI
# ---------------------------------------------------------------------------


def discover_repo_files(repo_root: Path) -> list[str]:
    """Return tracked files via `git ls-files`, falling back to a clean directory walk."""
    if (repo_root / ".git").exists():
        proc = _run_git(repo_root, ["ls-files", "-z"])
        if proc.returncode == 0:
            files = [
                p.replace("\\", "/")
                for p in proc.stdout.decode("utf-8", errors="replace").split("\0")
                if p
            ]
            if files:
                return files

    found: list[str] = []
    for root, dirs, filenames in os.walk(repo_root):
        dirs[:] = sorted(d for d in dirs if d not in SKIP_WALK_DIRS)
        root_path = Path(root)
        for name in sorted(filenames):
            full = root_path / name
            try:
                rel = full.relative_to(repo_root).as_posix()
            except ValueError:
                continue
            found.append(rel)
    return found


def scan_files(
    repo_root: Path,
    files: Iterable[str],
    *,
    ratchet: QualityRatchet,
    check_vendored: bool = True,
) -> list[Finding]:
    """Run all static Python/R test-smell, source portability, and hygiene checks."""
    findings: list[Finding] = []
    py_skips: list[SkipSite] = []
    r_skips: list[SkipSite] = []
    seen_paths: set[str] = set()

    for raw_path in files:
        rel = _normalize_rel(raw_path, repo_root)
        if rel in seen_paths:
            continue
        seen_paths.add(rel)
        if _is_fixture_path(rel):
            continue

        disk_path = Path(raw_path) if Path(raw_path).is_absolute() else (repo_root / rel)
        if not disk_path.is_file():
            continue

        lower = rel.lower()
        try:
            text = disk_path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue

        if ratchet.scope.is_py_test(rel):
            f_list, s_list = scan_python_test_file(
                rel, text, helper_prefixes=ratchet.assertion_helper_prefixes
            )
            findings.extend(f_list)
            py_skips.extend(s_list)
        elif R_TEST_FILE_RE.match(rel):
            f_list, s_list = scan_r_test_file(
                rel, text, helper_prefixes=ratchet.assertion_helper_prefixes
            )
            findings.extend(f_list)
            r_skips.extend(s_list)

        if ratchet.scope.is_source(rel):
            findings.extend(scan_source_machine_paths(rel, text))
            findings.extend(scan_ownerless_todos(rel, text))
            if QMD_RMD_RE.search(lower):
                findings.extend(scan_qmd_autoreload(rel, text))

        if lower.endswith(".py"):
            findings.extend(scan_python_batch_and_profile(rel, text, scope=ratchet.scope))
        elif lower.endswith(".r"):
            findings.extend(scan_r_batch_hygiene(rel, text, scope=ratchet.scope))
        elif lower.endswith(".ipynb"):
            findings.extend(scan_notebook_file(rel, text))

    if len(py_skips) > ratchet.python_skips:
        for site in py_skips:
            findings.append(
                Finding(
                    code="LQ-PY-TEST-004",
                    path=site.path,
                    line=site.line,
                    message=(
                        f"Python skip/xfail `{site.kind}` brings total to {len(py_skips)}, "
                        f"exceeding `.lab-quality-ratchet.json` baseline {ratchet.python_skips} "
                        "(`BC-006`)"
                    ),
                )
            )

    if len(r_skips) > ratchet.r_skips:
        for site in r_skips:
            findings.append(
                Finding(
                    code="LQ-R-TEST-004",
                    path=site.path,
                    line=site.line,
                    message=(
                        f"R skip `{site.kind}` brings total to {len(r_skips)}, "
                        f"exceeding `.lab-quality-ratchet.json` baseline {ratchet.r_skips} "
                        "(`BC-006`)"
                    ),
                )
            )

    if check_vendored:
        findings.extend(scan_vendored_licenses(repo_root))

    findings.sort(key=lambda f: (f.path, f.line, f.code, f.message))
    return findings


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="lab-quality-guard",
        description=__doc__,
        allow_abbrev=False,
    )
    parser.add_argument(
        "--repo",
        default=".",
        help="repository root directory (default: .)",
    )
    parser.add_argument(
        "--ratchet",
        default=None,
        help="path to .lab-quality-ratchet.json (default: <repo>/.lab-quality-ratchet.json)",
    )
    parser.add_argument(
        "--base",
        default=None,
        help="base git ref for PR test-tampering freeze check (e.g. origin/main)",
    )
    parser.add_argument(
        "--head",
        default=None,
        help="optional head git ref for --base diff (default: working tree)",
    )
    parser.add_argument(
        "--pr-body",
        default=None,
        help="PR description text checked for `Spec-Change-Approved: <id>`",
    )
    parser.add_argument(
        "--pr-body-file",
        default=None,
        help="path to file containing PR description checked for `Spec-Change-Approved: <id>`",
    )
    parser.add_argument(
        "--check-bundles",
        default=None,
        help="directory containing GA-017 claim bundles (<run_id>/bundle_manifest.json)",
    )
    parser.add_argument(
        "--bundles-only",
        action="store_true",
        help="when used with --check-bundles, skip static source/test scanning",
    )
    parser.add_argument(
        "--assert-helper-prefix",
        action="append",
        default=[],
        help="additional allowed assertion-helper function prefix (repeatable)",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        dest="json_output",
        help="emit findings as a JSON array",
    )
    parser.add_argument(
        "files",
        nargs="*",
        help="optional file paths to check (pass -- before filenames)",
    )
    args = parser.parse_args(argv)

    repo_root = Path(args.repo)
    if not repo_root.is_dir():
        print(f"Error: repository directory does not exist: {repo_root}", file=sys.stderr)
        return 2

    ratchet_path = Path(args.ratchet) if args.ratchet else None
    try:
        ratchet = load_ratchet(
            repo_root,
            ratchet_path=ratchet_path,
            extra_prefixes=args.assert_helper_prefix,
        )
    except (ValueError, TypeError) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 2

    pr_body = args.pr_body
    if args.pr_body_file:
        try:
            file_body = Path(args.pr_body_file).read_text(encoding="utf-8", errors="replace")
            pr_body = f"{pr_body}\n{file_body}" if pr_body else file_body
        except OSError as exc:
            print(f"Error reading --pr-body-file: {exc}", file=sys.stderr)
            return 2

    findings: list[Finding] = []
    if args.bundles_only and args.check_bundles is None:
        print("Error: --bundles-only requires --check-bundles <dir>.", file=sys.stderr)
        return 2
    bundles_only = bool(args.bundles_only)

    if not bundles_only:
        target_files = list(args.files) if args.files else discover_repo_files(repo_root)
        check_vendored = not args.files or any(
            _normalize_rel(f, repo_root).startswith(
                ("third_party/", "vendor/", "Code/third_party/", "Code/vendor/")
            )
            or _normalize_rel(f, repo_root) == "THIRD_PARTY_NOTICES.md"
            for f in args.files
        )
        findings.extend(
            scan_files(repo_root, target_files, ratchet=ratchet, check_vendored=check_vendored)
        )

    if args.base is not None:
        findings.extend(
            check_pr_test_freeze(
                repo_root,
                args.base,
                head_ref=args.head,
                pr_body=pr_body,
                helper_prefixes=ratchet.assertion_helper_prefixes,
                scope=ratchet.scope,
            )
        )

    if args.check_bundles is not None:
        bundles_path = Path(args.check_bundles)
        if not bundles_path.is_absolute():
            bundles_path = repo_root / bundles_path
        findings.extend(check_ga17_bundles(bundles_path, repo_root=repo_root))

    findings.sort(key=lambda f: (f.path, f.line, f.code, f.message))

    if args.json_output:
        print(json.dumps([f.to_dict() for f in findings], indent=2))
    else:
        for finding in findings:
            print(finding.format())
    return 1 if findings else 0


if __name__ == "__main__":
    sys.exit(main())
