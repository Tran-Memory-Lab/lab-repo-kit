"""Deterministic checker for the Governed Analysis Workflow (GA-015, GA-030).

`lab-governed` checks commitment cards, claim cards, and run bundles in an analysis repository
against rules GOV-001..GOV-011, and claim wording on public surfaces against GOV-012. Rule
semantics live in `docs/governed-analysis.md`; the registry is `governance/registry.yaml`; the
planted cases each rule must meet are under `calibration/`.

Exit codes: 0 no findings, 1 findings, 2 usage error.
"""

from __future__ import annotations

import argparse
import csv
import datetime as dt
import hashlib
import itertools
import json
import math
import os
import re
import subprocess
import sys
from dataclasses import dataclass, field
from importlib import resources
from pathlib import Path
from typing import Any

import yaml

from lab_repo_kit import __version__
from lab_repo_kit.quality_guard import GIT_REPO_ENV_VARS, check_ga17_bundles

ID_RE = re.compile(r"^[A-Z][A-Z0-9]*-[A-Z0-9]+$")
SHA40_RE = re.compile(r"^[0-9a-f]{40}$")
SHA64_RE = re.compile(r"^[0-9a-f]{64}$")

COMMITMENT_SCHEMA = "commitment-card/v1"
CLAIM_SCHEMA = "claim-card/v1"
BUNDLE_SCHEMA = "run-bundle/v1"

STATES = ("unreviewed", "accepted", "qualified", "revised", "blocked", "rejected", "deferred")
PROMOTED = ("accepted", "qualified")
DIRECTIONS = ("positive", "negative", "nonzero")
LADDER = ("L0", "L1", "L2", "L3", "L4", "L5")
LANGUAGE_RANK = {
    "executable": 0,
    "exploratory": 1,
    "condition-qualified": 2,
    "validated-internal": 3,
    "generalization": 4,
}
HISTORY_BY = ("analyst", "reviewer", "human")
NOT_OVERRIDABLE = frozenset({"GOV-001", "GOV-010", "GOV-012"})
POST_HOC_ONLY_FIELDS = ("direction", "forks", "stochastic", "seeds")
BUNDLE_REQUIRED_KEYS = (
    "commitment",
    "seal",
    "code_commit",
    "seed",
    "lockfile",
    "session_info",
    "logs",
    "acceptance_rule_executed",
    "outputs",
    "failed_branches",
    "specification_ledger",
    "seed_panel",
    "ladder_evidence",
)
LEDGER_COLUMNS = ("spec_id", "estimate", "ci_low", "ci_high", "supports", "status")
PANEL_COLUMNS = ("seed", "estimate", "supports")
MIN_PANEL_K = 20
MIN_RESAMPLING_DRAWS = 1000


# ---------------------------------------------------------------------------
# YAML 1.2-style booleans: `on`, `off`, `yes`, `no` stay strings (`on:` is a history key).
# ---------------------------------------------------------------------------


class _CardLoader(yaml.SafeLoader):
    def construct_mapping(self, node: yaml.MappingNode, deep: bool = False) -> dict[Any, Any]:
        seen: set[Any] = set()
        for key_node, _ in node.value:
            key = self.construct_object(key_node, deep=deep)
            if key in seen:
                raise yaml.constructor.ConstructorError(
                    None, None, f"duplicate key `{key}`", key_node.start_mark
                )
            seen.add(key)
        return super().construct_mapping(node, deep=deep)


_CardLoader.yaml_implicit_resolvers = {
    key: [(tag, rx) for tag, rx in resolvers if tag != "tag:yaml.org,2002:bool"]
    for key, resolvers in yaml.SafeLoader.yaml_implicit_resolvers.items()
}
_CardLoader.add_implicit_resolver(
    "tag:yaml.org,2002:bool",
    re.compile(r"^(?:true|True|TRUE|false|False|FALSE)$"),
    list("tTfF"),
)


@dataclass(frozen=True)
class Finding:
    code: str
    path: str
    message: str
    claim: str | None = None
    overridable: bool = True

    def __post_init__(self) -> None:
        if self.code in NOT_OVERRIDABLE:
            object.__setattr__(self, "overridable", False)

    def render(self) -> str:
        return f"{self.code} {self.path}: {self.message}"


@dataclass
class Card:
    path: Path
    rel: str
    data: dict[str, Any]
    valid: bool = True


@dataclass
class Report:
    findings: list[Finding] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)
    overridden: list[Finding] = field(default_factory=list)
    claims: dict[str, Card] = field(default_factory=dict)
    commitments: dict[str, Card] = field(default_factory=dict)
    bundles: dict[str, Card] = field(default_factory=dict)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def seal_sha256(path: Path) -> str:
    """SHA-256 of a file's bytes with CRLF converted to LF (GA-032)."""
    return hashlib.sha256(path.read_bytes().replace(b"\r\n", b"\n")).hexdigest()


def file_sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def load_registry() -> dict[str, Any]:
    text = resources.files("lab_repo_kit").joinpath("governance/registry.yaml").read_text("utf-8")
    return yaml.safe_load(text)


def read_frontmatter(path: Path) -> dict[str, Any]:
    text = path.read_text(encoding="utf-8").replace("\r\n", "\n")
    if not text.startswith("---\n"):
        raise ValueError("no YAML frontmatter (file must start with `---`)")
    end = text.find("\n---", 4)
    if end == -1:
        raise ValueError("unterminated YAML frontmatter")
    data = yaml.load(text[4:end], Loader=_CardLoader)
    if not isinstance(data, dict):
        raise TypeError("frontmatter must be a mapping")
    return data


def _is_date(value: Any) -> bool:
    if isinstance(value, dt.date) and not isinstance(value, dt.datetime):
        return True
    if isinstance(value, str):
        try:
            dt.date.fromisoformat(value)
        except ValueError:
            return False
        return True
    return False


def _nonempty_str(value: Any) -> bool:
    return isinstance(value, str) and bool(value.strip())


def _is_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _is_number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _unique_json_object(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    keys = [k for k, _ in pairs]
    dupes = sorted({k for k in keys if keys.count(k) > 1})
    if dupes:
        raise ValueError(f"duplicate JSON keys {dupes}")
    return dict(pairs)


def _is_sha256(value: Any) -> bool:
    return isinstance(value, str) and re.fullmatch(r"[0-9a-f]{64}", value) is not None


def _rank(level: str) -> int:
    return LADDER.index(level)


def _ceiling(level: str) -> int:
    return min(_rank(level), 4)


def _git_env() -> dict[str, str]:
    return {k: v for k, v in os.environ.items() if k not in GIT_REPO_ENV_VARS}


def _git(root: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["git", "-C", str(root), *args],
        env=_git_env(),
        capture_output=True,
        text=True,
        check=False,
    )


def _git_toplevel(root: Path) -> Path | None:
    """The work tree containing `root` (which may be a subdirectory), or None outside git."""
    proc = _git(root, "rev-parse", "--show-toplevel")
    if proc.returncode != 0 or not proc.stdout.strip():
        return None
    try:
        return Path(proc.stdout.strip()).resolve()
    except OSError:
        return None


def _ident(value: Any) -> str:
    return str(value).strip().casefold()


def _inside(base: Path, rel: Any) -> Path | None:
    """Resolve a bundle-relative path; None unless it is relative, has no `..`, and stays inside."""
    if not _nonempty_str(rel) or "\x00" in rel:
        return None
    if Path(rel).is_absolute() or ".." in Path(rel).parts:
        return None
    try:
        target = (base / rel).resolve()
        target.relative_to(base.resolve())
    except (OSError, ValueError, RuntimeError):
        return None
    return target


def _bool_cell(value: str) -> bool | None:
    v = value.strip().lower()
    if v == "true":
        return True
    if v == "false":
        return False
    return None


def _read_csv(path: Path, required: tuple[str, ...]) -> tuple[list[dict[str, str]], str | None]:
    try:
        with path.open(newline="", encoding="utf-8") as fh:
            reader = csv.DictReader(fh, restkey="\x00extra")
            columns = [c.strip() for c in (reader.fieldnames or [])]
            raw = list(reader)
    except (OSError, UnicodeDecodeError, csv.Error) as exc:
        return [], f"unreadable CSV ({exc})"
    repeated = sorted({c for c in columns if columns.count(c) > 1})
    if repeated:
        return (
            [],
            f"header repeats columns {repeated} (a reader and the checker must see one value)",
        )
    missing = [c for c in required if c not in columns]
    if missing:
        return [], f"missing columns {missing}"
    rows = []
    for i, row in enumerate(raw, start=2):
        if "\x00extra" in row:
            return [], f"line {i} has more fields than the header"
        rows.append({(k or "").strip(): (v or "").strip() for k, v in row.items()})
    return rows, None


def _finite(value: str) -> float | None:
    try:
        x = float(value)
    except ValueError:
        return None
    return x if math.isfinite(x) else None


def _cell_problem(rows: list[dict[str, str]], kind: str) -> str | None:
    """First invalid cell in a ledger or seed panel, or None (GOV-009)."""
    key = "spec_id" if kind == "ledger" else "seed"
    seen: set[str] = set()
    for i, r in enumerate(rows, start=2):
        if kind == "panel" and not re.fullmatch(r"-?[0-9]{1,19}", r["seed"]):
            return (
                f"line {i}: `seed` must be an integer of at most 19 digits, got `{r['seed'][:40]}`"
            )
        ident = r[key] if kind == "ledger" else str(int(r["seed"]))
        if not ident:
            return f"line {i}: `{key}` is empty"
        if ident in seen:
            return f"line {i}: `{key}` `{r[key]}` repeats an earlier row (one row per {key})"
        seen.add(ident)
        if _bool_cell(r["supports"]) is None:
            return f"line {i}: `supports` must be true or false, got `{r['supports']}`"
        if kind == "ledger":
            if r["status"].lower() not in ("ok", "failed"):
                return f"line {i}: `status` must be ok or failed, got `{r['status']}`"
            if r["status"].lower() == "ok":
                for col in ("estimate", "ci_low", "ci_high"):
                    if _finite(r[col]) is None:
                        return f"line {i}: `{col}` must be a finite number, got `{r[col]}`"
                if _finite(r["ci_low"]) > _finite(r["ci_high"]):
                    return f"line {i}: `ci_low` exceeds `ci_high`"
        elif _finite(r["estimate"]) is None:
            return f"line {i}: `estimate` must be a finite number, got `{r['estimate']}`"
    return None


def _read_table(path: Path, kind: str) -> tuple[list[dict[str, str]], str | None]:
    rows, err = _read_csv(path, LEDGER_COLUMNS if kind == "ledger" else PANEL_COLUMNS)
    if err is None:
        err = _cell_problem(rows, kind)
    return ([], err) if err else (rows, None)


# ---------------------------------------------------------------------------
# GOV-001: schema
# ---------------------------------------------------------------------------


def _schema_commitment(card: Card) -> list[str]:
    d, errs = card.data, []
    if d.get("schema") != COMMITMENT_SCHEMA:
        errs.append(f"`schema` must be `{COMMITMENT_SCHEMA}`")
    if not (isinstance(d.get("id"), str) and ID_RE.fullmatch(d["id"])):
        errs.append("`id` must match ^[A-Z][A-Z0-9]*-[A-Z0-9]+$")
    elif d["id"] != card.path.stem:
        errs.append(f"`id` `{d['id']}` does not match the file name `{card.path.stem}`")
    if d.get("tier") not in ("exploratory", "confirmatory"):
        errs.append("`tier` must be exploratory or confirmatory")
    for key in ("question", "estimand", "acceptance_rule", "approved_by"):
        if not _nonempty_str(d.get(key)):
            errs.append(f"`{key}` must be a non-empty string")
    errs += _schema_analysis_facts(d)
    mt = d.get("majority_threshold")
    if not (_is_number(mt) and 0.5 < mt <= 1):
        errs.append("`majority_threshold` must be a number with 0.5 < x <= 1")
    if d.get("ladder_target") not in LADDER:
        errs.append("`ladder_target` must be one of L0..L5")
    if not _is_date(d.get("approved_on")):
        errs.append("`approved_on` must be an ISO date")
    return errs


def _schema_analysis_facts(d: dict[str, Any], *, settled: bool = True) -> list[str]:
    errs = []
    if d.get("direction") not in DIRECTIONS:
        errs.append("`direction` must be positive, negative, or nonzero")
    forks = d.get("forks")
    if not isinstance(forks, dict):
        errs.append(
            "`forks` must be a mapping with `unsettled`" + (" and `settled`" if settled else "")
        )
    else:
        if settled and not isinstance(forks.get("settled"), dict):
            errs.append("`forks.settled` must be a mapping (may be empty)")
        unsettled = forks.get("unsettled")
        if not isinstance(unsettled, dict):
            errs.append("`forks.unsettled` must be a mapping (may be empty)")
        else:
            for name, levels in unsettled.items():
                if not _nonempty_str(name):
                    errs.append("`forks.unsettled` names must be non-empty strings")
                    continue
                if not (
                    isinstance(levels, list)
                    and len(levels) >= 2
                    and all(isinstance(x, str) for x in levels)
                    and len(set(levels)) == len(levels)
                ):
                    errs.append(f"`forks.unsettled.{name}` must list >= 2 distinct string levels")
    seeds = d.get("seeds")
    if not isinstance(d.get("stochastic"), bool):
        errs.append("`stochastic` must be true or false")
    elif d["stochastic"] and not isinstance(seeds, dict):
        errs.append("`seeds` is required when `stochastic` is true")
    if seeds is not None:
        if not isinstance(seeds, dict):
            errs.append("`seeds` must be a mapping")
        else:
            for key in ("base_seed", "panel_k"):
                if not _is_int(seeds.get(key)):
                    errs.append(f"`seeds.{key}` must be an integer")
            if "resampling_draws" in seeds and not _is_int(seeds["resampling_draws"]):
                errs.append("`seeds.resampling_draws` must be an integer")
    return errs


def _schema_claim(card: Card) -> list[str]:
    d, errs = card.data, []
    if d.get("schema") != CLAIM_SCHEMA:
        errs.append(f"`schema` must be `{CLAIM_SCHEMA}`")
    if not (isinstance(d.get("id"), str) and ID_RE.fullmatch(d["id"])):
        errs.append("`id` must match ^[A-Z][A-Z0-9]*-[A-Z0-9]+$")
    elif d["id"] != card.path.stem:
        errs.append(f"`id` `{d['id']}` does not match the file name `{card.path.stem}`")
    if not _nonempty_str(d.get("claim_text")):
        errs.append("`claim_text` must be a non-empty string")
    prov = d.get("provenance")
    if prov not in ("prospective", "post_hoc"):
        errs.append("`provenance` must be prospective or post_hoc")
    commitment = d.get("commitment")
    if commitment is not None and not (isinstance(commitment, str) and ID_RE.fullmatch(commitment)):
        errs.append("`commitment` must be a card ID or null")
    seal = d.get("seal")
    if seal is not None and not _valid_seal(seal):
        errs.append("`seal` must be {commit: <40-hex>, sha256: <64-hex>} or null")
    bundles = d.get("bundles")
    if not (isinstance(bundles, list) and bundles and all(_nonempty_str(b) for b in bundles)):
        errs.append("`bundles` must be a non-empty list of run IDs")
    if not _valid_agent(d.get("analyst")):
        errs.append("`analyst` must be {agent: <str>, family: <str>}")
    reviewer = d.get("reviewer")
    if reviewer is not None and not _valid_agent(reviewer):
        errs.append("`reviewer` must be {agent, family, same_family_reason?} or null")
    if d.get("state") not in STATES:
        errs.append(f"`state` must be one of {', '.join(STATES)}")
    if d.get("ladder_level") not in LADDER:
        errs.append("`ladder_level` must be one of L0..L5")
    if d.get("allowed_language") not in LANGUAGE_RANK:
        errs.append(f"`allowed_language` must be one of {', '.join(LANGUAGE_RANK)}")
    conditions = d.get("conditions", [])
    if not (isinstance(conditions, list) and all(isinstance(c, str) for c in conditions)):
        errs.append("`conditions` must be a list of strings")
    part = d.get("support_partition")
    if part is not None and not (
        isinstance(part, dict)
        and _nonempty_str(part.get("axis"))
        and isinstance(part.get("levels"), dict)
    ):
        errs.append("`support_partition` must be {axis: <str>, levels: <mapping>} or null")
    approval = d.get("approval")
    if approval is not None and not isinstance(approval, dict):
        errs.append("`approval` must be {by, on} or null")
    overrides = d.get("overrides", [])
    if not (
        isinstance(overrides, list)
        and all(isinstance(o, dict) and _nonempty_str(o.get("rule")) for o in overrides)
    ):
        errs.append("`overrides` must be a list of {rule, by, on, reason}")
    errors = d.get("post_release_errors", [])
    if not (
        isinstance(errors, list)
        and all(isinstance(e, dict) and e.get("status") in ("open", "resolved") for e in errors)
    ):
        errs.append("`post_release_errors` entries need `status: open|resolved`")
    history = d.get("history")
    if not (isinstance(history, list) and history):
        errs.append("`history` must be a non-empty list")
    else:
        for i, entry in enumerate(history):
            if not (
                isinstance(entry, dict)
                and entry.get("state") in STATES
                and entry.get("by") in HISTORY_BY
                and _is_date(entry.get("on"))
            ):
                errs.append(
                    f"`history[{i}]` needs a valid `state`, `by` (analyst|reviewer|human), and ISO `on`"
                )
    if prov == "post_hoc":
        errs += _schema_analysis_facts(d, settled=False)
    elif prov == "prospective":
        present = [k for k in POST_HOC_ONLY_FIELDS if k in d]
        if present:
            errs.append(f"prospective claims read {present} from the commitment card; remove them")
    return errs


def _valid_seal(seal: Any) -> bool:
    return (
        isinstance(seal, dict)
        and isinstance(seal.get("commit"), str)
        and bool(SHA40_RE.fullmatch(seal["commit"]))
        and isinstance(seal.get("sha256"), str)
        and bool(SHA64_RE.fullmatch(seal["sha256"]))
    )


def _valid_agent(value: Any) -> bool:
    return (
        isinstance(value, dict)
        and _nonempty_str(value.get("agent"))
        and _nonempty_str(value.get("family"))
    )


def _schema_bundle(card: Card) -> list[str]:
    d, errs = card.data, []
    if d.get("schema") != BUNDLE_SCHEMA:
        errs.append(f"`schema` must be `{BUNDLE_SCHEMA}`")
    if d.get("run_id") != card.path.parent.name:
        errs.append(f"`run_id` must equal the bundle directory name `{card.path.parent.name}`")
    checks: dict[str, tuple[Any, str]] = {
        "commitment": (
            lambda v: v is None or (isinstance(v, str) and ID_RE.fullmatch(v)),
            "a card ID or null",
        ),
        "seal": (lambda v: v is None or _valid_seal(v), "{commit, sha256} or null"),
        "code_commit": (lambda v: isinstance(v, str), "a string"),
        "seed": (_is_int, "an integer"),
        "lockfile": (
            lambda v: (
                isinstance(v, dict) and _nonempty_str(v.get("path")) and _is_sha256(v.get("sha256"))
            ),
            "{path, sha256} with a 64-hex sha256",
        ),
        "session_info": (_nonempty_str, "a path"),
        "logs": (
            lambda v: isinstance(v, list) and all(_nonempty_str(x) for x in v),
            "a list of paths",
        ),
        "acceptance_rule_executed": (_nonempty_str, "a path"),
        "outputs": (
            lambda v: (
                isinstance(v, list)
                and all(
                    isinstance(o, dict)
                    and _nonempty_str(o.get("path"))
                    and _is_sha256(o.get("sha256"))
                    for o in v
                )
            ),
            "a list of {path, sha256} with 64-hex sha256 values",
        ),
        "failed_branches": (
            lambda v: (
                isinstance(v, list)
                and all(
                    isinstance(b, dict) and "spec_id" in b and _nonempty_str(b.get("error"))
                    for b in v
                )
            ),
            "a list of {spec_id, error}",
        ),
        "specification_ledger": (lambda v: v is None or _nonempty_str(v), "a path or null"),
        "seed_panel": (
            lambda v: (
                v is None
                or (isinstance(v, dict) and _is_int(v.get("k")) and _nonempty_str(v.get("file")))
            ),
            "{k, file} or null",
        ),
        "ladder_evidence": (
            lambda v: (
                isinstance(v, dict)
                and all(
                    k in LADDER[1:] and isinstance(p, list) and all(_nonempty_str(x) for x in p)
                    for k, p in v.items()
                )
            ),
            "a mapping L1..L5 -> list of paths",
        ),
    }
    for key, (ok, want) in checks.items():
        if key in d and not ok(d[key]):
            errs.append(f"`{key}` must be {want}")
    return errs


# ---------------------------------------------------------------------------
# Loading
# ---------------------------------------------------------------------------


def _rel(root: Path, path: Path) -> str:
    try:
        return path.resolve().relative_to(root.resolve()).as_posix()
    except (OSError, ValueError):
        return path.as_posix()


def _load(root: Path, report: Report) -> None:
    gov = root / "governance"
    claims_dir = gov / "claims"
    if not claims_dir.is_dir():
        report.findings.append(
            Finding("GOV-001", "governance/claims", "no `governance/claims/` directory")
        )
        return
    for kind, folder, store, validate in (
        ("commitment", gov / "commitments", report.commitments, _schema_commitment),
        ("claim", claims_dir, report.claims, _schema_claim),
    ):
        for path in sorted(folder.glob("*.md")) if folder.is_dir() else []:
            card = Card(path, _rel(root, path), {})
            try:
                card.data = read_frontmatter(path)
                errs = validate(card)
            except (OSError, UnicodeDecodeError, TypeError, ValueError, yaml.YAMLError) as exc:
                errs = [f"unreadable {kind} card ({exc})"]
            card.valid = not errs
            report.findings += [
                Finding("GOV-001", card.rel, e, path.stem if kind == "claim" else None)
                for e in errs
            ]
            # Keyed by file name: a valid card's `id` equals it (GOV-001), so IDs are unique,
            # and a card whose `id` names another file can never displace that file's card.
            store[path.stem] = card
    bundles_dir = gov / "bundles"
    for manifest in (
        sorted(bundles_dir.glob("*/bundle_manifest.json")) if bundles_dir.is_dir() else []
    ):
        card = Card(manifest, _rel(root, manifest), {})
        try:
            data = json.loads(
                manifest.read_text(encoding="utf-8"), object_pairs_hook=_unique_json_object
            )
            if not isinstance(data, dict):
                raise TypeError("root must be a JSON object")
            card.data = data
            errs = _schema_bundle(card)
        except (OSError, UnicodeDecodeError, TypeError, ValueError) as exc:
            errs = [f"invalid bundle manifest ({exc})"]
        card.valid = not errs
        report.findings += [Finding("GOV-001", card.rel, e) for e in errs]
        report.bundles[manifest.parent.name] = card


# ---------------------------------------------------------------------------
# Rules GOV-002..GOV-011 (per claim) and GOV-009 (per bundle)
# ---------------------------------------------------------------------------


@dataclass
class _Ctx:
    root: Path
    claim: Card
    commitment: Card | None
    bundles: list[Card]
    facts: dict[str, Any]
    git: Path | None

    @property
    def cid(self) -> str:
        return self.claim.data["id"]

    def f(
        self, code: str, message: str, path: str | None = None, *, overridable: bool = True
    ) -> Finding:
        return Finding(code, path or self.claim.rel, message, self.cid, overridable)


def _ledger_rows(bundle: Card) -> list[dict[str, str]]:
    rel = bundle.data.get("specification_ledger")
    if not rel:
        return []
    path = _inside(bundle.path.parent, rel)
    if path is None or not path.is_file():
        return []
    rows, err = _read_table(path, "ledger")
    return [] if err else rows


def _panel_rows(bundle: Card) -> list[dict[str, str]] | None:
    panel = bundle.data.get("seed_panel")
    if not isinstance(panel, dict):
        return None
    path = _inside(bundle.path.parent, panel.get("file"))
    if path is None or not path.is_file():
        return None
    rows, err = _read_table(path, "panel")
    return None if err else rows


def _gov002(ctx: _Ctx, report: Report) -> list[Finding]:
    out = []
    d = ctx.claim.data
    if d["provenance"] == "prospective":
        if d.get("commitment") is None:
            out.append(
                ctx.f(
                    "GOV-002",
                    "a prospective claim must name its commitment card",
                    overridable=False,
                )
            )
        elif d["commitment"] not in report.commitments:
            out.append(
                ctx.f(
                    "GOV-002", f"commitment `{d['commitment']}` does not exist", overridable=False
                )
            )
    elif d.get("commitment") is not None:
        out.append(ctx.f("GOV-002", "a post-hoc claim must have `commitment: null`"))
    for run_id in d["bundles"]:
        bundle = report.bundles.get(run_id)
        if bundle is None:
            out.append(ctx.f("GOV-002", f"bundle `{run_id}` does not exist", overridable=False))
        elif bundle.data.get("commitment") != d.get("commitment"):
            out.append(
                ctx.f(
                    "GOV-002",
                    f"bundle `{run_id}` names commitment `{bundle.data.get('commitment')}`, "
                    f"claim names `{d.get('commitment')}`",
                )
            )
    return out


def _gov003(ctx: _Ctx, report: Report) -> list[Finding]:
    if ctx.commitment is None:
        return []
    d = ctx.claim.data
    seal = d.get("seal")
    if seal is None:
        return [ctx.f("GOV-003", "a claim with a commitment must carry its `seal`")]
    out = []
    current = seal_sha256(ctx.commitment.path)
    if current != seal["sha256"]:
        out.append(
            ctx.f(
                "GOV-003",
                f"commitment `{d['commitment']}` changed since sealing (hash {current[:12]}…)",
            )
        )
    for bundle in ctx.bundles:
        if bundle.data.get("seal") != seal:
            out.append(
                ctx.f(
                    "GOV-003", f"bundle `{bundle.path.parent.name}` seal differs from the claim's"
                )
            )
    if ctx.git is None:
        report.notes.append(f"{ctx.cid}: not inside a git work tree; seal checked by hash only")
        return out
    try:
        rel = ctx.commitment.path.resolve().relative_to(ctx.git).as_posix()
    except ValueError:
        out.append(ctx.f("GOV-003", "the commitment card resolves outside the git work tree"))
        return out
    added = _git(ctx.git, "log", "--diff-filter=A", "--format=%H", "--", rel)
    adding = added.stdout.split() if added.returncode == 0 else []
    # The first add is the seal: a commitment deleted and re-added under the same ID is a
    # rewrite, not a successor (a successor gets a new ID and its own seal).
    if not adding or seal["commit"] != adding[-1]:
        out.append(
            ctx.f(
                "GOV-003",
                f"seal commit {seal['commit'][:12]} is not the commit that first added `{rel}`",
            )
        )
    else:
        shown = subprocess.run(
            ["git", "-C", str(ctx.git), "show", f"{seal['commit']}:{rel}"],
            env=_git_env(),
            capture_output=True,
            check=False,
        )
        sealed = hashlib.sha256(shown.stdout.replace(b"\r\n", b"\n")).hexdigest()
        if shown.returncode != 0 or sealed != seal["sha256"]:
            out.append(ctx.f("GOV-003", "seal hash does not match the commitment as committed"))
    for bundle in ctx.bundles:
        code = bundle.data.get("code_commit")
        if not (isinstance(code, str) and SHA40_RE.fullmatch(code)):
            continue  # GOV-009 reports a malformed code_commit
        anc = _git(ctx.git, "merge-base", "--is-ancestor", seal["commit"], code)
        if anc.returncode != 0:
            out.append(
                ctx.f(
                    "GOV-003",
                    f"seal commit is not an ancestor of bundle `{bundle.path.parent.name}` "
                    f"code_commit {code[:12]} (the run predates or bypasses the seal)",
                )
            )
    return out


def _gov004(ctx: _Ctx, report: Report) -> list[Finding]:
    d = ctx.claim.data
    if d["provenance"] != "post_hoc":
        return []
    if d["state"] == "accepted":
        return [ctx.f("GOV-004", "a post-hoc claim cannot be accepted (cap: qualified)")]
    if d["state"] == "qualified" and not any(
        "post hoc" in str(c).lower() for c in d.get("conditions", [])
    ):
        return [
            ctx.f("GOV-004", 'a qualified post-hoc claim must list "post hoc" among its conditions')
        ]
    return []


def _gov005(ctx: _Ctx, report: Report) -> list[Finding]:
    d, out = ctx.claim.data, []
    level = _rank(d["ladder_level"])
    for bundle in ctx.bundles:
        for lvl, paths in (bundle.data.get("ladder_evidence") or {}).items():
            for p in paths:
                target = _inside(bundle.path.parent, p)
                if target is None or not target.is_file():
                    out.append(ctx.f("GOV-005", f"{lvl} evidence `{p}` is missing", bundle.rel))
    for k in range(1, level + 1):
        name = LADDER[k]
        if not any((b.data.get("ladder_evidence") or {}).get(name) for b in ctx.bundles):
            out.append(
                ctx.f("GOV-005", f"claims {d['ladder_level']} but no bundle lists {name} evidence")
            )
    lang = d["allowed_language"]
    if LANGUAGE_RANK[lang] > _ceiling(d["ladder_level"]):
        out.append(
            ctx.f("GOV-005", f"`allowed_language: {lang}` exceeds the {d['ladder_level']} ceiling")
        )
    return out


def _unsettled(ctx: _Ctx) -> dict[str, list[str]]:
    return dict(ctx.facts.get("forks", {}).get("unsettled") or {})


def _broken_ledger(bundle: Card) -> bool:
    rel = bundle.data.get("specification_ledger")
    if not rel:
        return False
    path = _inside(bundle.path.parent, rel)
    return path is None or not path.is_file() or _read_table(path, "ledger")[1] is not None


def _spec_rows_problem(ctx: _Ctx, forks: dict[str, list[str]]) -> Finding | None:
    """An admissible ledger row at an undeclared fork level, or repeating a specification."""
    combos: set[tuple[str, ...]] = set()
    for b in ctx.bundles:
        for r in _ledger_rows(b):
            if r["status"].lower() != "ok":
                continue  # failed rows count only for failed_branches
            if any(f not in r or r[f] not in levels for f, levels in forks.items()):
                bad = {f: r.get(f) for f in forks}
                msg = f"has fork levels {bad} the analysis does not declare"
            elif (combo := tuple(r[f] for f in forks)) in combos:
                spec = dict(zip(forks, combo)) if forks else "(no unsettled forks)"
                msg = f"repeats specification {spec}; one row per specification"
            else:
                combos.add(combo)
                continue
            return ctx.f(
                "GOV-006",
                f"admissible ledger row `{r['spec_id']}` in `{b.path.parent.name}` {msg}",
                overridable=False,
            )
    return None


def _gov006(ctx: _Ctx, report: Report) -> list[Finding]:
    forks = _unsettled(ctx)
    problem = _spec_rows_problem(ctx, forks)  # with no forks, one specification: one row
    if problem is not None:
        return [problem]
    if not forks or _rank(ctx.claim.data["ladder_level"]) < 2:
        return []
    needed = {tuple(combo) for combo in itertools.product(*forks.values())}
    if any(_broken_ledger(b) for b in ctx.bundles):
        return []  # GOV-009 reports it, and that finding cannot be overridden
    for bundle in ctx.bundles:
        rel = bundle.data.get("specification_ledger")
        path = _inside(bundle.path.parent, rel) if rel else None
        if path is None or not path.is_file():
            continue
        rows, err = _read_csv(path, LEDGER_COLUMNS + tuple(forks))
        if err or _cell_problem(rows, "ledger"):
            continue
        seen = {tuple(row[f] for f in forks) for row in rows}
        if needed <= seen:
            return []
    return [
        ctx.f(
            "GOV-006",
            f"{ctx.claim.data['ladder_level']} needs a specification ledger covering every "
            f"combination of unsettled forks {sorted(forks)} ({len(needed)} specifications)",
        )
    ]


def _gov007(ctx: _Ctx, report: Report) -> list[Finding]:
    d, out = ctx.claim.data, []
    rows = [r for b in ctx.bundles for r in _ledger_rows(b)]
    ok = [r for r in rows if r["status"].lower() == "ok"]
    forks = _unsettled(ctx)
    broken = any(_broken_ledger(b) for b in ctx.bundles)  # GOV-009 owns it; not overridable
    declared = any(b.data.get("specification_ledger") for b in ctx.bundles)
    if d["state"] == "accepted" and (forks or declared) and not ok and not broken:
        out.append(
            ctx.f(
                "GOV-007",
                "accepted needs admissible specifications"
                + (" over the unsettled forks" if forks else "")
                + "; no bundle has usable ledger rows",
            )
        )
    elif d["state"] == "accepted" and rows:
        support = [r for r in ok if _bool_cell(r["supports"])]
        share = len(support) / len(ok) if ok else 0.0
        if ctx.commitment is not None:
            threshold = ctx.commitment.data["majority_threshold"]
            short = share < threshold
            need = f">= {threshold:.0%}"
        else:  # a post-hoc claim declares no threshold: a strict majority
            short = share <= 0.5
            need = "a majority"
        if short:
            out.append(
                ctx.f(
                    "GOV-007",
                    f"accepted needs {need} of admissible specifications supporting; "
                    f"{len(support)}/{len(ok)} do",
                )
            )
        direction = ctx.facts["direction"]
        lows = [_finite(r["ci_low"]) for r in ok]
        highs = [_finite(r["ci_high"]) for r in ok]
        lows = [x for x in lows if x is not None]
        highs = [x for x in highs if x is not None]
        reversed_ = (
            any(h < 0 for h in highs)
            if direction == "positive"
            else any(lo > 0 for lo in lows)
            if direction == "negative"
            else (any(lo > 0 for lo in lows) and any(h < 0 for h in highs))
        )
        if reversed_:
            out.append(
                ctx.f("GOV-007", f"an admissible specification reverses the {direction} direction")
            )
    part = d.get("support_partition") or {}
    splitting = [fork for fork in forks if _splits(ok, fork)]
    if splitting and part.get("axis") not in splitting:
        out.append(
            ctx.f(
                "GOV-007",
                f"support splits along {splitting} (all specifications support at one level, "
                "none at another); record `support_partition` with that axis",
            )
        )
    return out


def _splits(rows: list[dict[str, str]], fork: str) -> bool:
    by_level: dict[str, list[bool]] = {}
    for r in rows:
        if fork in r:
            by_level.setdefault(r[fork], []).append(bool(_bool_cell(r["supports"])))
    return any(s and all(s) for s in by_level.values()) and any(
        s and not any(s) for s in by_level.values()
    )


def _sign(value: str) -> int | None:
    try:
        x = float(value)
    except ValueError:
        return None
    return (x > 0) - (x < 0)


def _gov008(ctx: _Ctx, report: Report) -> list[Finding]:
    facts, d, out = ctx.facts, ctx.claim.data, []
    seeds = facts.get("seeds") or {}
    if "resampling_draws" in seeds and seeds["resampling_draws"] < MIN_RESAMPLING_DRAWS:
        out.append(
            ctx.f(
                "GOV-008",
                f"`seeds.resampling_draws` {seeds['resampling_draws']} is below "
                f"{MIN_RESAMPLING_DRAWS}",
            )
        )
    if "base_seed" in seeds:
        for bundle in ctx.bundles:
            if bundle.data.get("seed") != seeds["base_seed"]:
                out.append(
                    ctx.f(
                        "GOV-008",
                        f"bundle seed {bundle.data.get('seed')} differs from the declared base "
                        f"seed {seeds['base_seed']}",
                        bundle.rel,
                    )
                )
    if not facts.get("stochastic"):
        return out
    if seeds.get("panel_k", 0) < MIN_PANEL_K:
        out.append(
            ctx.f(
                "GOV-008", f"declared `seeds.panel_k` {seeds.get('panel_k')} is below {MIN_PANEL_K}"
            )
        )
    panels = []
    for bundle in ctx.bundles:
        panel = bundle.data.get("seed_panel")
        if isinstance(panel, dict):
            rows = _panel_rows(bundle)
            if panel["k"] < MIN_PANEL_K:
                out.append(
                    ctx.f(
                        "GOV-008", f"seed panel k={panel['k']} is below {MIN_PANEL_K}", bundle.rel
                    )
                )
            elif rows is not None and len(rows) != panel["k"]:
                out.append(
                    ctx.f(
                        "GOV-008",
                        f"seed panel declares k={panel['k']} but has {len(rows)} rows",
                        bundle.rel,
                    )
                )
            if rows is not None:
                panels.append(rows)
    if not any(isinstance(b.data.get("seed_panel"), dict) for b in ctx.bundles):
        out.append(ctx.f("GOV-008", "a stochastic analysis needs a seed panel in its bundle"))
    for rows in panels:
        supports = {_bool_cell(r["supports"]) for r in rows}
        signs = {_sign(r["estimate"]) for r in rows}
        if (len(supports) > 1 or len(signs) > 1) and d["state"] == "accepted":
            out.append(
                ctx.f(
                    "GOV-008", "the seed panel flips the conclusion; the claim cannot be accepted"
                )
            )
    return out


def _bundle_gov009(root: Path, bundle: Card) -> list[Finding]:
    d, base, out = bundle.data, bundle.path.parent, []

    def f(msg: str, *, overridable: bool = True) -> None:
        out.append(Finding("GOV-009", bundle.rel, msg, overridable=overridable))

    missing = [k for k in BUNDLE_REQUIRED_KEYS if k not in d]
    if missing:
        f(f"missing required manifest keys {missing}")
    code = d.get("code_commit")
    if "code_commit" in d and not (isinstance(code, str) and SHA40_RE.fullmatch(code)):
        f("`code_commit` must be a 40-hex commit SHA", overridable=False)

    def need(rel: Any, what: str, *, overridable: bool = True) -> Path | None:
        target = _inside(base, rel)
        if target is None:
            f(
                f"{what} path `{rel}` must be relative and stay inside the bundle",
                overridable=overridable,
            )
            return None
        if not target.is_file():
            f(f"{what} `{rel}` is missing", overridable=overridable)
            return None
        return target

    lock = d.get("lockfile")
    if isinstance(lock, dict):
        target = need(lock["path"], "lockfile")
        if target is not None and file_sha256(target) != lock["sha256"]:
            f(f"lockfile `{lock['path']}` hash does not match")
    if "session_info" in d:
        need(d["session_info"], "session_info")
    logs = d.get("logs")
    if isinstance(logs, list):
        if not logs:
            f("`logs` must list at least one log file")
        for rel in logs:
            need(rel, "log")
    if "acceptance_rule_executed" in d:
        need(d["acceptance_rule_executed"], "acceptance_rule_executed")
    outputs = d.get("outputs")
    if isinstance(outputs, list):
        if not outputs:
            f("`outputs` must list at least one output")
        for item in outputs:
            target = need(item["path"], "output")
            if target is not None and file_sha256(target) != item["sha256"]:
                f(f"output `{item['path']}` hash does not match the manifest")
    ledger_rel = d.get("specification_ledger")
    if ledger_rel:
        target = need(ledger_rel, "specification_ledger", overridable=False)
        if target is not None:
            rows, err = _read_table(target, "ledger")
            if err:
                f(f"specification ledger: {err}", overridable=False)
            else:
                failed = {str(b.get("spec_id")) for b in d.get("failed_branches") or []}
                for row in rows:
                    if row["status"].lower() == "failed" and row["spec_id"] not in failed:
                        f(
                            f"failed specification `{row['spec_id']}` has no `failed_branches` entry",
                            overridable=False,
                        )
    panel = d.get("seed_panel")
    if isinstance(panel, dict):
        target = need(panel["file"], "seed_panel", overridable=False)
        if target is not None:
            _, err = _read_table(target, "panel")
            if err:
                f(f"seed panel: {err}", overridable=False)
    try:
        lq_findings = check_ga17_bundles(base, repo_root=root)
    except (OSError, ValueError) as exc:  # e.g. a NUL byte in a config path
        f(f"bundle could not be checked ({exc})", overridable=False)
        lq_findings = []
    for lq in lq_findings:
        f(f"[{lq.code}] {lq.message}")
    return out


def _gov010(ctx: _Ctx, report: Report) -> list[Finding]:
    d, out = ctx.claim.data, []
    analyst = d["analyst"]
    reviewer = d.get("reviewer")
    state = d["state"]
    if state != "unreviewed":
        if reviewer is None:
            out.append(ctx.f("GOV-010", f"state `{state}` needs an independent `reviewer`"))
        else:
            if _ident(reviewer["agent"]) == _ident(analyst["agent"]):
                out.append(
                    ctx.f("GOV-010", "the reviewer is the analyst; review must be independent")
                )
            if _ident(reviewer["family"]) == _ident(analyst["family"]) and not _nonempty_str(
                reviewer.get("same_family_reason")
            ):
                out.append(
                    ctx.f(
                        "GOV-010",
                        "same-family review needs a `same_family_reason` (cross-family preferred)",
                    )
                )
    last = d["history"][-1]
    if last["state"] != state:
        out.append(
            ctx.f(
                "GOV-010", f"the last history entry records `{last['state']}`, card says `{state}`"
            )
        )
    elif state != "unreviewed" and last["by"] not in ("reviewer", "human"):
        out.append(
            ctx.f(
                "GOV-010",
                f"state `{state}` was set by `{last['by']}`; only the reviewer or a human may",
            )
        )
    if state in PROMOTED:
        approval = d.get("approval") or {}
        agents = {_ident(analyst["agent"])}
        if reviewer is not None:
            agents.add(_ident(reviewer["agent"]))
        if not _nonempty_str(approval.get("by")) or _ident(approval["by"]) in agents:
            out.append(
                ctx.f(
                    "GOV-010",
                    f"`{state}` needs a human `approval.by` (not the analyst or reviewer)",
                )
            )
        if not _is_date(approval.get("on")):
            out.append(ctx.f("GOV-010", f"`{state}` needs an ISO date in `approval.on`"))
    return out


def _gov011(ctx: _Ctx, report: Report) -> list[Finding]:
    d = ctx.claim.data
    open_errors = [e for e in d.get("post_release_errors", []) if e["status"] == "open"]
    if open_errors and d["state"] in PROMOTED:
        ids = [e.get("id") for e in open_errors]
        return [
            ctx.f(
                "GOV-011",
                f"open post-release errors {ids}: demote to revised, blocked, or rejected",
            )
        ]
    return []


CLAIM_RULES = (_gov002, _gov003, _gov004, _gov005, _gov006, _gov007, _gov008, _gov010, _gov011)


def _valid_override(o: dict[str, Any], agents: set[str]) -> bool:
    return (
        all(
            _nonempty_str(o.get(k)) or (k == "on" and _is_date(o.get(k)))
            for k in ("by", "on", "reason")
        )
        and _ident(o["by"]) not in agents
    )


def _overrides(claim: Card) -> set[str]:
    d = claim.data
    agents = {_ident(d["analyst"]["agent"])}
    if d.get("reviewer"):
        agents.add(_ident(d["reviewer"]["agent"]))
    return {
        o["rule"]
        for o in d.get("overrides", [])
        if o["rule"] not in NOT_OVERRIDABLE and _valid_override(o, agents)
    }


def check_repo(root: Path) -> Report:
    """Run GOV-001..GOV-011 over an analysis repository."""
    root = Path(root)
    report = Report()
    _load(root, report)
    git = _git_toplevel(root)
    citing: dict[str, list[Card]] = {}
    for claim in report.claims.values():
        if not claim.valid:
            continue
        d = claim.data
        commitment = report.commitments.get(d.get("commitment") or "")
        bundles = [report.bundles[b] for b in d["bundles"] if b in report.bundles]
        for b in bundles:
            citing.setdefault(b.path.parent.name, []).append(claim)
        if (commitment is not None and not commitment.valid) or any(not b.valid for b in bundles):
            continue
        facts = commitment.data if commitment is not None else d
        if d["provenance"] == "prospective" and commitment is None:
            facts = {}
        ctx = _Ctx(root, claim, commitment, bundles, facts, git)
        suppress = _overrides(claim)
        for rule in CLAIM_RULES:
            if rule in (_gov006, _gov007, _gov008) and not facts:
                continue
            for finding in rule(ctx, report):
                waived = finding.overridable and finding.code in suppress
                (report.overridden if waived else report.findings).append(finding)
    for run_id, bundle in report.bundles.items():
        if not bundle.valid:
            continue
        cites = [c for c in citing.get(run_id, []) if c.valid]
        for finding in _bundle_gov009(root, bundle):
            if finding.overridable and cites and all(finding.code in _overrides(c) for c in cites):
                report.overridden.append(finding)
            else:
                report.findings.append(finding)
    return report


# ---------------------------------------------------------------------------
# GOV-012: claim parity (report-only)
# ---------------------------------------------------------------------------

# The captured token runs to the end of the ID-like text (a hyphen that starts `-->` ends it), so
# `TOY-C01b`, `TOY-C01-OLD`, or a lowercase typo like `toy-c01` is read whole and reported as
# having no card, never cut to `TOY-C01` or silently skipped.
MARKER_RE = re.compile(
    r"(?:(?<!\\)%|//|#|<!--)\s*claim:\s*([A-Za-z0-9][A-Za-z0-9_]*(?:(?:-(?!->)|\.)[A-Za-z0-9_]+)*)\s*(?:-->)?"
)
LEXICON: tuple[tuple[str, int | None], ...] = (
    ("proves", None),
    ("proven", None),
    ("causes", None),
    ("causal", None),
    ("mechanism*", None),
    ("definitively", None),
    ("generaliz*", 4),
    ("replicat*", 4),
    ("biomarker*", 4),
    ("universal*", 4),
    ("externally valid*", 4),
    ("validated", 3),
    ("confirms", 3),
    ("confirmed", 3),
    ("establishes", 3),
    ("demonstrates", 3),
    ("robust*", 2),
    ("reliabl*", 2),
    ("consistent across", 2),
)
POST_HOC_FRAMING = (
    "as predicted",
    "as hypothesized",
    "as hypothesised",
    "preregistered",
    "pre-registered",
    "confirmatory",
)


def _term_re(term: str) -> re.Pattern[str]:
    body = re.escape(term.rstrip("*")).replace(r"\ ", r"\s+")
    return re.compile(r"\b" + body + (r"\w*" if term.endswith("*") else r"\b"), re.IGNORECASE)


_LEXICON_RES = [(t, _term_re(t), rank) for t, rank in LEXICON]
_FRAMING_RES = [(t, _term_re(t)) for t in POST_HOC_FRAMING]


def check_parity(root: Path, sources: list[Path]) -> list[Finding]:
    """GOV-012: compare wording beside each claim marker with the claim card (report-only)."""
    root = Path(root)
    report = Report()
    findings: list[Finding] = []
    if not (root / "governance" / "claims").is_dir():
        return [
            Finding("GOV-012", _rel(root, root), "no `governance/claims/` to check markers against")
        ]
    _load(root, report)
    for source in sources:
        rel = _rel(root, Path(source))
        try:
            lines = Path(source).read_text(encoding="utf-8").splitlines()
        except (OSError, UnicodeDecodeError) as exc:
            findings.append(Finding("GOV-012", rel, f"unreadable source ({exc})"))
            continue
        for lineno, line in enumerate(lines, start=1):
            for m in MARKER_RE.finditer(line):
                cid = m.group(1)
                first = MARKER_RE.search(line)
                text = line[: first.start()].strip() if first else ""
                if not text:
                    text = MARKER_RE.sub("", line).strip()
                if not text:
                    text = next(
                        (
                            MARKER_RE.sub("", ln).strip()
                            for ln in reversed(lines[: lineno - 1])
                            if MARKER_RE.sub("", ln).strip()
                        ),
                        "",
                    )
                where = f"{rel}:{lineno}"
                card = report.claims.get(cid)
                if card is None or not card.valid:
                    findings.append(
                        Finding("GOV-012", where, f"`{cid}` has no valid claim card", cid)
                    )
                    continue
                d = card.data
                if d["state"] not in PROMOTED:
                    findings.append(
                        Finding(
                            "GOV-012",
                            where,
                            f"cites `{cid}` in state `{d['state']}`; only accepted or qualified claims are reportable",
                            cid,
                        )
                    )
                rank = LANGUAGE_RANK[d["allowed_language"]]
                for term, rx, need in _LEXICON_RES:
                    if rx.search(text) and (need is None or rank < need):
                        limit = "never allowed" if need is None else f"needs {_lang_name(need)}"
                        findings.append(
                            Finding(
                                "GOV-012",
                                where,
                                f"`{term}` exceeds `{d['allowed_language']}` for `{cid}` ({limit})",
                                cid,
                            )
                        )
                if d["provenance"] == "post_hoc":
                    for term, rx in _FRAMING_RES:
                        if rx.search(text):
                            findings.append(
                                Finding(
                                    "GOV-012",
                                    where,
                                    f"post-hoc claim `{cid}` uses confirmatory framing `{term}`",
                                    cid,
                                )
                            )
    return findings


def _lang_name(rank: int) -> str:
    return next(name for name, r in LANGUAGE_RANK.items() if r == rank)


# ---------------------------------------------------------------------------
# Output and CLI
# ---------------------------------------------------------------------------


def _state_rows(report: Report) -> list[dict[str, str]]:
    open_by_claim: dict[str, list[str]] = {}
    for f in report.findings:
        if f.claim:
            open_by_claim.setdefault(f.claim, []).append(f.code)
            continue
        for cid, card in report.claims.items():
            runs = card.data.get("bundles") if isinstance(card.data, dict) else None
            if isinstance(runs, list) and any(
                f.path.startswith(f"governance/bundles/{r}/") for r in runs if isinstance(r, str)
            ):
                open_by_claim.setdefault(cid, []).append(f.code)
    rows = []
    for cid, card in sorted(report.claims.items()):
        d = card.data
        part = d.get("support_partition")
        conds = d.get("conditions")
        conditions = "; ".join(str(c) for c in conds) if isinstance(conds, list) and conds else "-"
        rows.append(
            {
                "claim": cid,
                "provenance": str(d.get("provenance", "?")),
                "state": str(d.get("state", "?")),
                "ladder": str(d.get("ladder_level", "?")),
                "language": str(d.get("allowed_language", "?")),
                "conditions": conditions,
                "partition": str(part.get("axis")) if isinstance(part, dict) else "-",
                "findings": ", ".join(sorted(set(open_by_claim.get(cid, [])))) or "none",
            }
        )
    return rows


def _table(rows: list[dict[str, str]]) -> str:
    if not rows:
        return "(no claims)"
    cols = list(rows[0])
    widths = {c: max(len(c), *(len(r[c]) for r in rows)) for c in cols}
    line = lambda r: "  ".join(r[c].ljust(widths[c]) for c in cols)
    return "\n".join(
        [line({c: c for c in cols}), line({c: "-" * widths[c] for c in cols}), *map(line, rows)]
    )


def _gfm_cell(value: str) -> str:
    flat = value.replace("\r\n", " ").replace("\n", " ").replace("\r", " ")
    return re.sub(r"(\\*)\|", lambda m: m.group(1) * 2 + r"\|", flat)


def render_index(repos: list[tuple[str, Path]]) -> str:
    out = [
        "---",
        "title: Claim Index",
        "type: index",
        f"generated_by: lab-governed index (lab-repo-kit {__version__})",
        "---",
        "",
        "# Claim Index",
        "",
        (
            "Generated by `lab-governed index` from each analysis repository's claim cards (GA-036). "
            "Do not edit by hand: change the card in its repository, then regenerate. Cite a claim by "
            "its ID beside the stated result (GA-020)."
        ),
        "",
    ]
    if not repos:
        out.append("No analysis repository is registered yet.")
    for name, path in repos:
        report = check_repo(path)
        out += [f"## {name}", ""]
        repo_level = sorted(
            {
                f.code
                for f in report.findings
                if not f.claim and not f.path.startswith("governance/bundles/")
            }
        )
        if repo_level:
            out += [f"Repository findings: {', '.join(repo_level)} (run `lab-governed check`).", ""]
        rows = _state_rows(report)
        if not rows:
            out += ["(no claims)", ""]
            continue
        out.append(
            "| Claim | State | Provenance | Ladder | Allowed language | Conditions | Open findings |"
        )
        out.append("|---|---|---|---|---|---|---|")
        for r in rows:
            cells = [
                _gfm_cell(r[k])
                for k in (
                    "claim",
                    "state",
                    "provenance",
                    "ladder",
                    "language",
                    "conditions",
                    "findings",
                )
            ]
            out.append(f"| {' | '.join(cells)} |")
        out.append("")
    return "\n".join(out).rstrip() + "\n"


def _print_findings(findings: list[Finding], report: Report | None = None) -> None:
    for f in findings:
        print(f.render())
    if report is not None:
        for note in report.notes:
            print(f"note: {note}")
        for f in report.overridden:
            print(f"overridden: {f.render()}")
    print(f"{len(findings)} finding(s)")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="lab-governed", description=__doc__.splitlines()[0])
    sub = parser.add_subparsers(dest="cmd", required=True)
    for name in ("check", "state"):
        p = sub.add_parser(name)
        p.add_argument("repo", type=Path)
        p.add_argument("--json", action="store_true")
    p = sub.add_parser("parity")
    p.add_argument("repo", type=Path)
    p.add_argument("sources", type=Path, nargs="+")
    p = sub.add_parser("seal")
    p.add_argument("card", type=Path)
    p = sub.add_parser("hash")
    p.add_argument("files", type=Path, nargs="+")
    p = sub.add_parser("index")
    p.add_argument("--repo", action="append", default=[], metavar="NAME=PATH")
    p.add_argument("--out", type=Path)
    try:
        args = parser.parse_args(argv)
    except SystemExit as exc:
        return 2 if exc.code else 0

    if args.cmd in ("check", "state"):
        if not args.repo.is_dir():
            print(f"error: not a directory: {args.repo}", file=sys.stderr)
            return 2
        report = check_repo(args.repo)
        if args.json:
            print(
                json.dumps(
                    {
                        "findings": [f.__dict__ for f in report.findings],
                        "overridden": [f.__dict__ for f in report.overridden],
                        "notes": report.notes,
                        "claims": _state_rows(report),
                    },
                    indent=2,
                )
            )
        else:
            if args.cmd == "state":
                print(_table(_state_rows(report)))
                print()
            _print_findings(report.findings, report)
        return 1 if report.findings else 0
    if args.cmd == "parity":
        if not args.repo.is_dir():
            print(f"error: not a directory: {args.repo}", file=sys.stderr)
            return 2
        findings = check_parity(args.repo, args.sources)
        _print_findings(findings)
        return 1 if findings else 0
    if args.cmd == "seal":
        if not args.card.is_file():
            print(f"error: not a file: {args.card}", file=sys.stderr)
            return 2
        card = args.card.resolve()
        current = seal_sha256(card)
        top = _git_toplevel(card.parent)
        commits: list[str] = []
        if top is not None:
            rel = card.relative_to(top).as_posix()
            added = _git(top, "log", "--diff-filter=A", "--format=%H", "--", rel)
            commits = added.stdout.split() if added.returncode == 0 else []
        if not commits:
            print(f"sha256: {current}")
            print("commit: (not committed yet: commit the card to seal it)")
            return 0
        first = commits[-1]  # the seal is the first add (GOV-003)
        shown = subprocess.run(
            ["git", "-C", str(top), "show", f"{first}:{rel}"],
            env=_git_env(),
            capture_output=True,
            check=False,
        )
        sealed = (
            hashlib.sha256(shown.stdout.replace(b"\r\n", b"\n")).hexdigest()
            if shown.returncode == 0
            else current
        )
        print(f"sha256: {sealed}")
        print(f"commit: {first}")
        if sealed != current:
            print(
                "warning: the working copy differs from the card as first committed; a sealed "
                "commitment is immutable (restore it, or seal a successor under a new ID)",
                file=sys.stderr,
            )
        return 0
    if args.cmd == "hash":
        missing = [str(p) for p in args.files if not Path(p).is_file()]
        if missing:
            print(f"lab-governed: no such file: {', '.join(missing)}", file=sys.stderr)
            return 2
        for path in args.files:
            print(f"{file_sha256(path)}  {path}")
        return 0
    if args.cmd == "index":
        repos = []
        for item in args.repo:
            name, sep, path = item.partition("=")
            if not sep:
                print(f"error: --repo needs NAME=PATH, got {item}", file=sys.stderr)
                return 2
            if not Path(path).is_dir():
                print(f"error: --repo {name}: no such directory {path}", file=sys.stderr)
                return 2
            repos.append((name, Path(path)))
        text = render_index(repos)
        if args.out:
            args.out.write_text(text, encoding="utf-8")
        else:
            print(text, end="")
        return 0
    return 2


if __name__ == "__main__":
    sys.exit(main())
