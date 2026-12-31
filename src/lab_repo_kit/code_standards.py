"""Check the code a change adds: function length and copied code.

Compares a head commit (or the staged index) with a base commit and fails on:

- CS-LEN-001: a C# or Python function over 60 code lines that is new, that the change pushed over
  the limit, or that was already over it and grew by more than 3 code lines;
- CS-COPY-001: 20 or more added code lines that repeat another place word for word;
- CS-COPY-002: 40 or more lines, over the whole change, of added functions that have at least 8
  code lines and are each at least 0.75 alike to an existing function once names and values are
  ignored. Shorter ones are only hints.

Long test functions and long R or JavaScript functions are reported and never fail. Contract:
docs/code-standards.md. Needs Lizard for length; everything else is standard library, so that
`lab-install-githooks --with-code-standards` can copy this one file into `.githooks/`.
"""

from __future__ import annotations

import argparse
import ast
import contextlib
import hashlib
import io
import json
import keyword
import os
import posixpath
import re
import subprocess
import sys
import tokenize
import warnings
from bisect import bisect_left, bisect_right
from collections import Counter, defaultdict
from collections.abc import Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass, field
from functools import cached_property
from itertools import pairwise
from pathlib import Path
from typing import NamedTuple

LENGTH_LIMIT = 60
GROWTH_ALLOWANCE = 3
EXACT_COPY_LINES = 20
REWORDED_COPY_LINES = 40
REWORDED_MIN_FUNCTION_LINES = 8  # shorter added functions never count toward the 40
HINT_LINES = 20
SIMILARITY = 0.75

# Below these a match says nothing: tiny functions all look alike, and a table of zeros repeats.
MIN_FUNCTION_TOKENS = 30
MIN_DISTINCT_LINES = 5
SHINGLE_TOKENS = 5

LIZARD_REQUIREMENT = "lizard>=1.26.2"
CONFIG_FILENAME = ".lab-code-standards.json"

LANGUAGES = {
    ".cs": "C#",
    ".py": "Python",
    ".r": "R",
    ".js": "JavaScript",
    ".cjs": "JavaScript",
    ".mjs": "JavaScript",
}
ENFORCED_LANGUAGES = frozenset({"C#", "Python"})
SOURCE_PATHSPECS = tuple(f":(icase)*{suffix}" for suffix in LANGUAGES)

# Code the repository does not write by hand. Compared without case, `-`, `_` or spaces.
VENDORED_DIRS = frozenset({"thirdparty", "vendor", "vendored", "nodemodules", "renv", ".githooks"})
GENERATED_FILE_RE = re.compile(r"\.(?:g|g\.i|designer)\.cs$|\.min\.js$", re.IGNORECASE)
TEST_PATH_RE = re.compile(r"(?:^|/)tests?/|(?:^|/)(?:test_[^/]*|conftest\.py)$", re.IGNORECASE)

EXCEPTION_RE = re.compile(r"(?:#|//)\s*code-standards:\s*allow-long\b[\s:–—-]*(?P<reason>.*)$")
# Lizard drops functions and whole files on these comments; here only a written reason counts.
LIZARD_SWITCH_RE = re.compile(r"(?P<first>lizard|GENERATED)[ \t](?P<second>[ \t]*(?:forgive|CODE))")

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

FAIL, REPORT, HINT = "fail", "report", "hint"
LONG, EXACT_COPY, REWORDED_COPY = "CS-LEN-001", "CS-COPY-001", "CS-COPY-002"
CONFIG_ENTRY = "CS-CONF-001"

ADVICE = {
    LONG: (
        "Long function: split it where a step has a name of its own, one a reader could understand "
        'without the rest. Never split into "part 1" and "part 2". If it truly reads better whole, '
        "write one line directly above it: `code-standards: allow-long - <reason>`, as a comment."
    ),
    EXACT_COPY: (
        "Copied code: call the code that is already there, or move the shared step into one "
        "function that both places call."
    ),
    REWORDED_COPY: (
        "Reworded copy: the added functions do what existing ones do under other names. Share one "
        "function and pass in what differs."
    ),
}
ACCEPT_ADVICE = (
    f"To keep a copy on purpose, add its entry to `accepted_copies` in {CONFIG_FILENAME} and "
    "write the reason."
)


class CheckError(Exception):
    """The check could not run, which is never the same as a pass."""


@dataclass(frozen=True)
class Finding:
    """One result at a file and 1-based line. Only level ``fail`` changes the exit code."""

    level: str
    code: str
    path: str
    line: int
    message: str
    details: tuple[str, ...] = ()

    def format(self) -> str:
        head = f"{self.level}: {self.path}:{self.line}: [{self.code}] {self.message}"
        return "\n".join([head, *(f"    {detail}" for detail in self.details)])


# ---------------------------------------------------------------------------
# Git: which files changed, which lines were added, and what the files say
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class Change:
    """One changed source file. ``path`` is None when deleted, ``base_path`` when added."""

    path: str | None
    base_path: str | None
    added: frozenset[int]


class Repository:
    """Read-only access to one repository's commits and index."""

    def __init__(self, root: Path, *, staged: bool) -> None:
        self._env = dict(os.environ)
        for name in GIT_REPO_ENV_VARS:
            # `git commit --only` stages into a temporary index named by GIT_INDEX_FILE.
            if not (staged and name == "GIT_INDEX_FILE"):
                self._env.pop(name, None)
        self._root = root
        self._root = Path(self.git("rev-parse", "--show-toplevel").decode().rstrip("\n"))

    def git(self, *args: str, stdin: bytes | None = None) -> bytes:
        proc = subprocess.run(
            ["git", "-C", str(self._root), *args],
            input=stdin,
            capture_output=True,
            env=self._env,
            check=False,
        )
        if proc.returncode != 0:
            detail = proc.stderr.decode("utf-8", errors="replace").strip()
            raise CheckError(f"git {args[0]} failed: {detail}")
        return proc.stdout

    def commit(self, ref: str) -> str:
        found = self.git("rev-parse", "--verify", "--end-of-options", f"{ref}^{{commit}}")
        return found.decode().strip()

    def has_ref(self, ref: str) -> bool:
        try:
            self.commit(ref)
        except CheckError:
            return False
        return True

    def merge_base(self, base: str, head: str) -> str:
        return self.git("merge-base", self.commit(base), self.commit(head)).decode().strip()

    def empty_tree(self) -> str:
        return self.git("hash-object", "-t", "tree", "--stdin", stdin=b"").decode().strip()

    def files(self, commit: str | None) -> dict[str, str]:
        """Return path -> blob id for a commit, or for the index when ``commit`` is None."""
        if commit is None:
            rows = self.git("ls-files", "-s", "-z")
        else:
            rows = self.git("ls-tree", "-r", "-z", "--full-tree", commit)
        found: dict[str, str] = {}
        for row in _nul_split(rows):
            meta, path = row.split("\t", 1)
            fields = meta.split()
            if fields[0].startswith("100"):
                found[path] = fields[1] if commit is None else fields[2]
        return found

    def texts(self, blobs: Mapping[str, str]) -> dict[str, str]:
        """Return path -> decoded text for path -> blob id."""
        if not blobs:
            return {}
        raw = self.git("cat-file", "--batch", stdin="\n".join(blobs.values()).encode() + b"\n")
        texts: dict[str, str] = {}
        at = 0
        for path in blobs:
            header_end = raw.index(b"\n", at)
            header = raw[at:header_end].split()
            if len(header) != 3:
                raise CheckError(f"git has no content for {path}")
            start, size = header_end + 1, int(header[2])
            text = raw[start : start + size].decode("utf-8-sig", errors="replace")
            texts[path] = text.replace("\r\n", "\n")
            at = start + size + 1
        return texts

    def changes(self, base: str, head: str | None) -> list[Change]:
        """Return the source files that differ between ``base`` and ``head`` (None: the index)."""
        targets = ["--cached", base] if head is None else [base, head]
        common = ["diff", "-M", "-l0", "--diff-filter=ADMR", *targets]
        entries = _raw_entries(self.git(*common, "--raw", "-z", "--", *SOURCE_PATHSPECS))
        patch = self.git(
            *common[:1],
            *("-U0", "--inter-hunk-context=0", "--diff-algorithm=default", "--text"),
            *("--no-color", "--no-ext-diff", "--no-textconv"),
            *common[1:],
            "--",
            *SOURCE_PATHSPECS,
        )
        added = _added_lines(patch.decode("utf-8", errors="replace"))
        if len(added) != len(entries):
            raise CheckError("git listed different files in its summary and its patch")
        return [Change(*entry, added[i]) for i, entry in enumerate(entries)]


def _nul_split(raw: bytes) -> list[str]:
    return [item for item in raw.decode("utf-8", errors="surrogateescape").split("\0") if item]


def _raw_entries(raw: bytes) -> list[tuple[str | None, str | None]]:
    """Parse ``git diff --raw -z`` into (path, base path) pairs."""
    fields = iter(_nul_split(raw))
    entries: list[tuple[str | None, str | None]] = []
    for meta in fields:
        status = meta.split()[-1][0]
        first = next(fields)
        if status == "R":
            entries.append((next(fields), first))
        else:
            entries.append((None if status == "D" else first, None if status == "A" else first))
    return entries


def _added_lines(patch: str) -> list[frozenset[int]]:
    """Return the added line numbers of each file section of a zero-context patch."""
    sections: list[set[int]] = []
    for line in patch.split("\n"):
        if line.startswith("diff --git "):
            sections.append(set())
        hunk = re.match(r"@@ -\S+ \+(\d+)(?:,(\d+))? @@", line)
        if hunk:
            start, count = int(hunk[1]), int(hunk[2] or 1)
            sections[-1].update(range(start, start + count))
    return [frozenset(section) for section in sections]


# ---------------------------------------------------------------------------
# Configuration: excluded folders and accepted copies
# ---------------------------------------------------------------------------


class Accepted(NamedTuple):
    copy: str
    reason: str


@dataclass(frozen=True)
class Config:
    exclude: tuple[str, ...] = ()
    accepted: Mapping[str, Accepted] = field(default_factory=dict)  # by copy id

    def skips(self, path: str) -> bool:
        """Return True for code the repository does not write by hand, or has excluded."""
        folders = [re.sub(r"[-_ ]", "", part).lower() for part in path.split("/")[:-1]]
        return (
            any(folder in VENDORED_DIRS for folder in folders)
            or bool(GENERATED_FILE_RE.search(path))
            or any(path.startswith(f"{root}/") for root in self.exclude)
        )


def parse_config(text: str, source: str) -> Config:
    """Parse the repository's configuration; anything unexpected stops the check."""
    try:
        data = json.loads(text)
    except json.JSONDecodeError as exc:
        raise CheckError(f"{source} is not valid JSON: {exc}") from exc
    if not isinstance(data, dict) or set(data) - {"exclude", "accepted_copies"}:
        raise CheckError(f"{source} must be an object with only `exclude` and `accepted_copies`")
    exclude, accepted = data.get("exclude", []), data.get("accepted_copies", [])
    if not isinstance(exclude, list) or not isinstance(accepted, list):
        raise CheckError(f"{source}: `exclude` and `accepted_copies` must be lists")
    return Config(
        exclude=tuple(_parse_folder(item, source) for item in exclude),
        accepted=dict(_parse_accepted(item, source) for item in accepted),
    )


def _parse_folder(item: object, source: str) -> str:
    folder = item.strip().rstrip("/") if isinstance(item, str) else ""
    if not folder or folder != posixpath.normpath(folder) or folder.startswith(("/", "..", ".\\")):
        raise CheckError(f"{source}: `exclude` entry {item!r} is not a folder in the repository")
    if folder == ".":
        raise CheckError(f"{source}: `exclude` cannot cover the whole repository")
    return folder


def _written_reason(text: str) -> str:
    """Return the reason on one line, or "" when it is only the placeholder, spaces or signs."""
    return " ".join(text.split()) if re.search(r"\w", text.replace("<reason>", "")) else ""


def _parse_accepted(item: object, source: str) -> tuple[str, Accepted]:
    fields = item if isinstance(item, dict) else {}
    if set(fields) != {"id", "copy", "reason"} or not all(
        isinstance(value, str) and _written_reason(value) for value in fields.values()
    ):
        raise CheckError(
            f"{source}: each accepted copy needs a non-empty `id`, `copy` and `reason`: {item!r}"
        )
    accepted = Accepted(" ".join(fields["copy"].split()), _written_reason(fields["reason"]))
    return fields["id"], accepted


def _added_entries(before: Config, after: Config) -> list[Finding]:
    """Return a line for each way past the check that the change itself adds, for a reviewer."""
    entries = [
        f"this change excludes `{folder}` from the check"
        for folder in after.exclude
        if folder not in before.exclude
    ]
    entries += [
        f"this change accepts copy {copy_id}, {entry.copy}: {entry.reason}"
        for copy_id, entry in after.accepted.items()
        if before.accepted.get(copy_id) != entry
    ]
    return [Finding(REPORT, CONFIG_ENTRY, CONFIG_FILENAME, 1, entry) for entry in entries]


# ---------------------------------------------------------------------------
# Reading C# and Python: tokens, functions and code lines
# ---------------------------------------------------------------------------


class Token(NamedTuple):
    kind: str  # id, kw, lit, op, or text (the plain part of a Python f-string)
    text: str
    line: int


CSHARP_KEYWORDS = """
    abstract as async await base bool break byte case catch char checked class const
    continue decimal default delegate do double else enum event explicit extern false
    finally fixed float for foreach get goto if implicit in init int interface internal is
    lock long nameof namespace new null object operator out override params private
    protected public readonly record ref return sbyte sealed set short sizeof stackalloc
    static string struct switch this throw true try typeof uint ulong unchecked unsafe
    ushort using var virtual void volatile when where while yield
"""
CSHARP_KEYWORD_SET = frozenset(CSHARP_KEYWORDS.split())
CSHARP_TYPE_WORDS = frozenset({"class", "struct", "interface", "record"})
CSHARP_TOKEN_RE = re.compile(
    r'''(?P<ws>\s+)
    |(?P<comment>//[^\n]*|/\*.*?\*/)
    |(?P<str>\$*"""+.*?"""+|(?:\$@|@\$|@)"(?:""|[^"])*"|"(?:\\.|[^"\\\n])*"|'(?:\\.|[^'\\\n])+')
    |(?P<interpolated>\$")
    |(?P<num>\d[\w.]*)
    |(?P<id>@?[A-Za-z_]\w*)
    |(?P<op>=>|\?\?=?|\?\.|&&|\|\||[-+*/%&|^=!<>]=|\+\+|--|::|.)''',
    re.DOTALL | re.VERBOSE,
)


def _interpolated_string_end(source: str, at: int) -> int:
    """Return the index after a C# ``$"..."`` string whose content starts at ``at``."""
    depth = 0
    while at < len(source):
        char = source[at]
        if depth == 0:
            if char == '"':
                return at + 1
            if char == "\n":
                return at
            if char == "\\" or source.startswith("{{", at):
                at += 1
            elif char == "{":
                depth = 1
        elif char == "{":
            depth += 1
        elif char == "}":
            depth -= 1
        elif char == '"':
            at += 1
            while at < len(source) and source[at] not in '"\n':
                at += 2 if source[at] == "\\" else 1
        at += 1
    return len(source)


def csharp_tokens(source: str) -> list[Token]:
    tokens: list[Token] = []
    at, line, line_start = 0, 1, True
    while at < len(source):
        if line_start and source[at] == "#":  # preprocessor directive
            newline = source.find("\n", at)
            at = len(source) if newline < 0 else newline
            continue
        match = CSHARP_TOKEN_RE.match(source, at)
        kind, text = match.lastgroup, match.group()
        if kind == "interpolated":
            text = source[at : _interpolated_string_end(source, match.end())]
        if kind in ("str", "interpolated", "num"):
            tokens.append(Token("lit", text, line))
        elif kind == "id":
            tokens.append(Token("kw" if text in CSHARP_KEYWORD_SET else "id", text, line))
        elif kind == "op":
            tokens.append(Token("op", text, line))
        line_start = kind == "ws" and ("\n" in text or at == 0)
        line += text.count("\n")
        at += len(text)
    return tokens


@dataclass(frozen=True, eq=False)
class Member:
    """One function, method or property with a body."""

    name: str  # with the classes around it: Lamp.Warm
    start: int
    end: int
    tokens: tuple[Token, ...]
    # Not Lizard's count: that has no properties, and leaves nested Python functions out.
    code_lines: int

    @property
    def counts_as_reworded(self) -> bool:
        """True when long enough to count toward a failing total of reworded copies."""
        return self.code_lines >= REWORDED_MIN_FUNCTION_LINES

    @cached_property
    def wording(self) -> tuple[str, ...]:
        """The tokens with only literals blanked: equal wording means the same function."""
        return tuple("LIT" if t.kind == "lit" else t.text for t in self.tokens)

    @cached_property
    def words(self) -> tuple[str, ...]:
        """The tokens with values and names blanked, except names of what is called.

        A name after a dot, a type name before one and a type after ``new`` say what the code
        uses, and a copy usually keeps them.
        """
        words: list[str] = []
        for i, token in enumerate(self.tokens):
            before = self.tokens[i - 1].text if i else ""
            after = self.tokens[i + 1].text if i + 1 < len(self.tokens) else ""
            called = before in (".", "?.", "new") or (after == "." and token.text[:1].isupper())
            if token.kind == "lit":
                words.append("LIT")
            elif token.kind == "id" and not called:
                words.append("ID")
            else:
                words.append(token.text)
        return tuple(words)

    @cached_property
    def shingles(self) -> Counter[tuple[str, ...]]:
        """Runs of five words."""
        words = self.words
        return Counter(
            words[i : i + SHINGLE_TOKENS] for i in range(len(words) - SHINGLE_TOKENS + 1)
        )


def alike(a: Member, b: Member) -> float:
    """Return how much of two functions is shared once names and values are ignored (0 to 1)."""
    if min(len(a.tokens), len(b.tokens)) * 2.3 < max(len(a.tokens), len(b.tokens)):
        return 0.0
    shared = sum((a.shingles & b.shingles).values())
    return 2 * shared / max(1, sum(a.shingles.values()) + sum(b.shingles.values()))


def _closing_braces(tokens: Sequence[Token]) -> dict[int, int]:
    """Map each ``{`` to its ``}``, or to the last token when it is never closed."""
    closing: dict[int, int] = {}
    unclosed: list[int] = []
    for i, token in enumerate(tokens):
        if token.kind != "op":
            continue
        if token.text == "{":
            unclosed.append(i)
        elif token.text == "}" and unclosed:
            closing[unclosed.pop()] = i
    closing.update(dict.fromkeys(unclosed, len(tokens) - 1))
    return closing


def csharp_members(tokens: Sequence[Token]) -> list[Member]:
    closing = _closing_braces(tokens)
    members: list[Member] = []
    # Files, namespaces and types whose declarations are still to read, with the types around them.
    bodies = [(0, len(tokens), "")]
    while bodies:
        at, end, scope = bodies.pop()
        start, depth, header = at, 0, []
        while at < end:
            token = tokens[at]
            text = token.text if token.kind == "op" else ""
            if text in ("(", "["):
                depth += 1
            elif text in (")", "]"):
                depth -= 1
            elif text == "{" and (depth or {"=", "=>"} & set(header)):
                at = closing[at]  # a lambda, an initializer or an expression body: go on to the ;
            elif text == "{":
                if _opens_type(header):
                    bodies.append((at + 1, closing[at], scope + _type_scope(header)))
                elif "enum" not in header:
                    members.extend(_csharp_member(tokens[start : closing[at] + 1], scope))
                at = closing[at]
                start, header = at + 1, []
            elif text == ";" and depth == 0:
                if "=>" in header:
                    members.extend(_csharp_member(tokens[start : at + 1], scope))
                start, header = at + 1, []
            elif depth == 0:
                header.append(token.text)
            at += 1
    return sorted(members, key=lambda member: member.start)


def _opens_type(header: Sequence[str]) -> bool:
    before_where = header[: header.index("where")] if "where" in header else header
    return "namespace" in header or bool(CSHARP_TYPE_WORDS & set(before_where))


def _type_scope(header: Sequence[str]) -> str:
    """Return ``Name.`` for the type this header opens, "" for a namespace."""
    for word, following in pairwise(header):
        if word in CSHARP_TYPE_WORDS and following not in CSHARP_TYPE_WORDS:
            return f"{following}."
    return ""


def _csharp_member(tokens: Sequence[Token], scope: str) -> Iterator[Member]:
    """Yield the member these tokens declare, without its attributes."""
    while tokens and tokens[0].text == "[":
        depth = 0
        for i, token in enumerate(tokens):
            depth += (token.text == "[") - (token.text == "]")
            if depth == 0:
                break
        tokens = tokens[i + 1 :]
    if tokens:
        name = scope + _csharp_name(tokens)
        size = len(_code_lines(tokens, set()))
        yield Member(name, tokens[0].line, tokens[-1].line, tuple(tokens), size)


def _csharp_name(tokens: Sequence[Token]) -> str:
    for i, token in enumerate(tokens):
        if i and token.text in ("(", "{", "=>"):
            at = i - 1
            if tokens[at].text == ">":  # Name<T>(
                while at and tokens[at].text != "<":
                    at -= 1
                at -= 1
            return tokens[at].text
    return "?"


PYTHON_TOKEN_KINDS = {
    "STRING": "lit",
    "NUMBER": "lit",
    "FSTRING_START": "lit",
    "TSTRING_START": "lit",
    "FSTRING_MIDDLE": "text",
    "TSTRING_MIDDLE": "text",
    "FSTRING_END": "text",
    "TSTRING_END": "text",
    "OP": "op",
}


def python_tokens(source: str) -> list[Token]:
    tokens: list[Token] = []
    for item in tokenize.generate_tokens(io.StringIO(source).readline):
        kind = PYTHON_TOKEN_KINDS.get(tokenize.tok_name[item.type])
        if item.type == tokenize.NAME:
            kind = "kw" if keyword.iskeyword(item.string) else "id"
        if kind:
            tokens.append(Token(kind, item.string, item.start[0]))
    return tokens


UNPARSED = (SyntaxError, ValueError, RecursionError, tokenize.TokenError)


def _parse_python(source: str) -> ast.Module:
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        return ast.parse(source)


def _python_names(tree: ast.Module) -> dict[int, str]:
    """Return first line -> name with the classes and functions around it, for each function."""
    names: dict[int, str] = {}
    pending: list[tuple[ast.AST, str]] = [(tree, "")]
    while pending:
        node, scope = pending.pop()
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            if not isinstance(node, ast.ClassDef):
                names[node.lineno] = scope + node.name
            scope += f"{node.name}."
        pending.extend((child, scope) for child in ast.iter_child_nodes(node))
    return names


def _python_lines(tree: ast.Module) -> tuple[list[ast.AST], set[int], set[int]]:
    """Return the outermost functions, the docstring lines and the import lines."""
    functions: list[ast.AST] = []
    docstrings: set[int] = set()
    imports: set[int] = set()
    pending: list[tuple[ast.AST, bool]] = [(tree, False)]
    while pending:
        node, in_function = pending.pop()
        is_function = isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
        if is_function and not in_function:
            functions.append(node)
        if isinstance(node, (ast.Import, ast.ImportFrom)):
            imports.update(range(node.lineno, node.end_lineno + 1))
        documented = is_function or isinstance(node, (ast.ClassDef, ast.Module))
        if documented and ast.get_docstring(node, clean=False) is not None:
            docstrings.update(range(node.body[0].lineno, node.body[0].end_lineno + 1))
        pending.extend((child, in_function or is_function) for child in ast.iter_child_nodes(node))
    return sorted(functions, key=lambda node: node.lineno), docstrings, imports


@dataclass(frozen=True, eq=False)
class SourceFile:
    """One C# or Python file as the copy checks see it."""

    members: tuple[Member, ...]
    line_numbers: tuple[int, ...]  # of the code lines: no blanks, comments, docstrings, imports
    line_texts: tuple[str, ...]


def _code_lines(tokens: Iterable[Token], dropped: set[int]) -> dict[int, str]:
    """Return line number -> code on it, so that spacing and comments do not matter."""
    words: dict[int, list[str]] = defaultdict(list)
    for token in tokens:
        for offset, part in enumerate(token.text.split("\n")):
            if part.strip() and token.line + offset not in dropped:
                words[token.line + offset].append(part.strip())
    return {line: " ".join(parts) for line, parts in sorted(words.items())}


def read_csharp(source: str) -> SourceFile:
    tokens = csharp_tokens(source)
    lines = {
        line: text
        for line, text in _code_lines(tokens, set()).items()
        if not re.fullmatch(r"(?:global )?using [^(]*;", text)
    }
    members = [m for m in csharp_members(tokens) if len(m.tokens) >= MIN_FUNCTION_TOKENS]
    return SourceFile(tuple(members), tuple(lines), tuple(lines.values()))


def read_python(source: str) -> SourceFile:
    tree = _parse_python(source)
    names = _python_names(tree)
    functions, docstrings, imports = _python_lines(tree)
    everything = python_tokens(source)
    lines = _without_spaces(_code_lines(everything, docstrings | imports))
    # Counted with the text of f-strings, which Python 3.12 and later split into tokens of its own.
    numbers = list(_code_lines(everything, docstrings))
    tokens = [t for t in everything if t.kind != "text" and t.line not in docstrings]
    starts = [t.line for t in tokens]
    members = []
    for node in functions:
        first, last = bisect_left(starts, node.lineno), bisect_right(starts, node.end_lineno)
        if last - first >= MIN_FUNCTION_TOKENS:
            body = tuple(tokens[first:last])
            size = bisect_right(numbers, node.end_lineno) - bisect_left(numbers, node.lineno)
            members.append(Member(names[node.lineno], node.lineno, node.end_lineno, body, size))
    return SourceFile(tuple(members), tuple(lines), tuple(lines.values()))


def _without_spaces(lines: Mapping[int, str]) -> dict[int, str]:
    """Return the lines that hold code, written the same way however they were read."""
    packed = {line: "".join(text.split()) for line, text in lines.items()}
    return {line: text for line, text in packed.items() if text}


UNPARSED_PYTHON_RE = re.compile(
    r'''^[ \t]*[rRuU]?(?P<quotes>"""|\'\'\')(?:\\.|[^\\])*?(?P=quotes)[ \t]*$  # a docstring
    |^[ \t]*(?:import|from[ \t]+\S+[ \t]+import)\b[^\n(]*(?:\([^)]*\))?[^\n]*
    |\#[^\n]*
    |(?P<string>"""(?:\\.|[^\\])*?"""|\'\'\'(?:\\.|[^\\])*?\'\'\'
        |"(?:\\.|[^"\\\n])*"|\'(?:\\.|[^\'\\\n])*\')''',
    re.DOTALL | re.MULTILINE | re.VERBOSE,
)


def read_unparsed_python(source: str) -> SourceFile:
    """Return the code lines of a file with a syntax error, and no functions."""
    text = UNPARSED_PYTHON_RE.sub(lambda m: m["string"] or "\n" * m[0].count("\n"), source)
    lines = _without_spaces(dict(enumerate(text.split("\n"), 1)))
    return SourceFile((), tuple(lines), tuple(lines.values()))


# ---------------------------------------------------------------------------
# Length
# ---------------------------------------------------------------------------


@dataclass(frozen=True, eq=False)
class Function:
    """One function as Lizard measures it."""

    path: str
    name: str  # with the classes around it, where the file parses
    start: int
    code_lines: int
    lines: tuple[str, ...]  # stripped, without those that hold only signs such as a brace


def _load_lizard():
    try:
        import lizard
    except ImportError as exc:
        raise CheckError(
            f"function length needs Lizard; install it with `pip install '{LIZARD_REQUIREMENT}'`"
        ) from exc
    return lizard


def measure_functions(path: str, text: str) -> list[Function]:
    """Return every function Lizard finds, whatever its own switch-off comments say."""
    names: dict[int, str] = {}
    if language_of(path) == "Python":  # Lizard leaves the class out of a Python name
        with contextlib.suppress(*UNPARSED):
            names = _python_names(_parse_python(text))
    text = LIZARD_SWITCH_RE.sub(r"\g<first>_\g<second>", text)
    lines = [line.strip() for line in text.split("\n")]
    return [
        Function(
            path,
            names.get(info.start_line, info.name),
            info.start_line,
            info.nloc,
            tuple(s for s in lines[info.start_line - 1 : info.end_line] if re.search(r"\w", s)),
        )
        for info in _load_lizard().analyze_file.analyze_source_code(path, text).function_list
    ]


def _is_long(function: Function) -> bool:
    return function.code_lines > LENGTH_LIMIT


def _shared_lines(a: Function, b: Function) -> int:
    return sum((Counter(a.lines) & Counter(b.lines)).values())


def _best_pairs(scored: Iterable[tuple[object, Function, Function]]) -> dict[Function, Function]:
    """Pair new functions with old ones, each used once, from the highest score down."""
    pairs: dict[Function, Function] = {}
    taken: set[Function] = set()
    for _, function, old in sorted(scored, key=lambda item: item[0], reverse=True):
        if function not in pairs and old not in taken:
            pairs[function] = old
            taken.add(old)
    return pairs


def pair_with_base(
    files: Iterable[tuple[Sequence[Function], Sequence[Function]]],
) -> list[tuple[Function, Function | None]]:
    """Pair every function with its base version, following renames and moves between files."""
    paired: list[tuple[Function, Function | None]] = []
    unpaired: list[Function] = []
    gone: list[Function] = []
    for new, old in files:
        named = _best_pairs(
            ((f.lines == o.lines, _shared_lines(f, o)), f, o)  # so that overloads do not swap
            for f in new
            for o in old
            if f.name == o.name
        )
        kept = set(named.values())
        paired.extend(named.items())
        unpaired.extend(f for f in new if f not in named)
        gone.extend(o for o in old if _is_long(o) and o not in kept)
    # Measured on the shorter of the two, so a function that shrank on its way is still the same.
    moved = _best_pairs(
        (shared, f, o)
        for f in unpaired
        if _is_long(f)
        for o in gone
        if (shared := _shared_lines(f, o)) >= SIMILARITY * min(len(f.lines), len(o.lines))
    )
    return paired + [(f, moved.get(f)) for f in unpaired]


def _length_problem(new: Function, old: Function | None) -> str | None:
    """Say what the change did wrong to this function's length, if anything."""
    size = new.code_lines
    if not _is_long(new):
        return None
    if old is None:
        return f"`{new.name}` is new and {size} code lines long; the limit is {LENGTH_LIMIT}"
    if not _is_long(old):
        return (
            f"`{new.name}` grew from {old.code_lines} to {size} code lines; "
            f"the limit is {LENGTH_LIMIT}"
        )
    if size > old.code_lines + GROWTH_ALLOWANCE:
        return (
            f"`{new.name}` was already over {LENGTH_LIMIT} code lines and grew from "
            f"{old.code_lines} to {size}; one change may add {GROWTH_ALLOWANCE}, enough to call "
            "a new function that holds the new logic"
        )
    return None


def _written_exception(function: Function, file_lines: Sequence[str]) -> str | None:
    """Return the reason on the function's own exception line, "" without one, None if absent."""
    at = function.start - 1
    own_lines = [file_lines[at]]
    while at > 0 and file_lines[at - 1].strip().startswith(("#", "//", "@", "[")):
        at -= 1
        own_lines.append(file_lines[at])
    for line in own_lines:
        match = EXCEPTION_RE.search(line)
        if match:
            return _written_reason(match["reason"])
    return None


def _length_finding(new: Function, problem: str, file_lines: Sequence[str]) -> Finding:
    def finding(level: str, note: str = "") -> Finding:
        return Finding(level, LONG, new.path, new.start, problem + note)

    language = language_of(new.path)
    if is_test(new.path):
        return finding(REPORT, " (test: reported only)")
    if language not in ENFORCED_LANGUAGES:
        return finding(REPORT, f" ({language}: reported only)")
    reason = _written_exception(new, file_lines)
    if reason is None:
        return finding(FAIL)
    if not reason:
        return finding(FAIL, "; its exception line gives no reason")
    return finding(REPORT, f"; exception: {reason}")


def check_length(
    changes: Sequence[Change], head: Mapping[str, str], base: Mapping[str, str]
) -> list[Finding]:
    """Return a finding for each function this change made too long."""
    groups: dict[tuple[str, bool], list[tuple[list[Function], list[Function]]]] = defaultdict(list)
    for change in changes:
        path, base_path = change.path, change.base_path
        new = measure_functions(path, head[path]) if path in head else []
        old = measure_functions(base_path, base[base_path]) if base_path in base else []
        kind = path if path in head else base_path
        if kind:
            groups[language_of(kind), is_test(kind)].append((new, old))
    findings = []
    for files in groups.values():
        for new, old in pair_with_base(files):
            problem = _length_problem(new, old)
            if problem:
                findings.append(_length_finding(new, problem, head[new.path].split("\n")))
    return findings


# ---------------------------------------------------------------------------
# Copies
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class ExactCopy:
    """Added code lines that repeat another place word for word."""

    path: str
    start: int
    end: int
    other_path: str
    other_start: int
    other_end: int
    lines: int
    text: str


class CopyCheck:
    """Compares the code a change added with all the code at the head."""

    def __init__(
        self,
        changes: Sequence[Change],
        head: Mapping[str, SourceFile],
        base: Mapping[str, SourceFile],
        accepted: Mapping[str, Accepted],
    ) -> None:
        self.head = head
        self.base = base
        self.accepted = accepted
        self.added = {c.path: c.added for c in changes if c.path in head}
        self.base_paths = {c.path: c.base_path for c in changes if c.path in head}
        # Files the change did not touch hold the same functions on both sides and cancel out.
        head_wordings = Counter(m.wording for p in self.added for m in head[p].members)
        base_wordings = Counter(m.wording for f in base.values() for m in f.members)
        self.new_wordings = head_wordings - base_wordings
        gone = base_wordings - head_wordings
        self.gone = [m for f in base.values() for m in f.members if m.wording in gone]

    def run(self) -> list[Finding]:
        exact = self.exact_copies()
        return [self._exact_finding(copy) for copy in exact] + self.reworded_copies(exact)

    # -- word for word ------------------------------------------------------

    def exact_copies(self) -> list[ExactCopy]:
        """Return the longest added runs of 20 or more code lines found elsewhere."""
        places = self._repeated_windows()
        found: list[ExactCopy] = []
        for path in self.added:
            texts = self.head[path].line_texts
            offsets: dict[tuple[str, int], list[int]] = defaultdict(list)
            for i in range(len(texts) - EXACT_COPY_LINES + 1):
                for other, j in places.get(texts[i : i + EXACT_COPY_LINES], ()):
                    if other != path or abs(i - j) >= EXACT_COPY_LINES:
                        offsets[other, j - i].append(i)
            for (other, offset), starts in offsets.items():
                for first, last in _runs(starts):
                    copy = self._exact_copy(path, first, last + EXACT_COPY_LINES, other, offset)
                    if copy:
                        found.append(copy)
        return _without_repeats(found)

    def _repeated_windows(self) -> dict[tuple[str, ...], list[tuple[str, int]]]:
        """Return each 20-line window this change made more common -> every place it stands."""
        in_change = Counter(w for p in self.added for _, w in _windows(self.head[p]))
        in_change -= Counter(w for f in self.base.values() for _, w in _windows(f))
        wanted = {w for w in in_change if len(set(w)) >= MIN_DISTINCT_LINES}
        places: dict[tuple[str, ...], list[tuple[str, int]]] = defaultdict(list)
        if wanted:
            for path, file in self.head.items():
                for i, window in _windows(file):
                    if window in wanted:
                        places[window].append((path, i))
        return {window: found for window, found in places.items() if len(found) > 1}

    def _exact_copy(
        self, path: str, first: int, stop: int, other: str, offset: int
    ) -> ExactCopy | None:
        file, other_file = self.head[path], self.head[other]
        numbers = file.line_numbers[first:stop]
        if sum(number in self.added[path] for number in numbers) < EXACT_COPY_LINES:
            return None
        other_numbers = other_file.line_numbers[first + offset : stop + offset]
        mine = _enclosing(file, numbers[0], numbers[-1])
        theirs = _enclosing(other_file, other_numbers[0], other_numbers[-1])
        if mine and theirs and self._already_alike(path, mine, other, theirs):
            return None
        return ExactCopy(
            path,
            numbers[0],
            numbers[-1],
            other,
            other_numbers[0],
            other_numbers[-1],
            stop - first,
            "\n".join(file.line_texts[first:stop]),
        )

    def _exact_finding(self, copy: ExactCopy) -> Finding:
        copy_id = _copy_id(copy.path, copy.text)
        where = f"{copy.other_path}:{copy.other_start}-{copy.other_end}"
        message = f"{copy.lines} added code lines (to line {copy.end}) repeat {where} word for word"
        if copy_id in self.accepted:
            note = f"; accepted: {self.accepted[copy_id].reason}"
            return Finding(REPORT, EXACT_COPY, copy.path, copy.start, message + note)
        entry = _accept_entry(copy_id, f"{copy.path} repeats {copy.other_path}")
        return Finding(FAIL, EXACT_COPY, copy.path, copy.start, message, (entry,))

    # -- reworded -----------------------------------------------------------

    def reworded_copies(
        self, exact: Sequence[ExactCopy], *, per_pair: bool = False
    ) -> list[Finding]:
        """Return a finding for each pair of files, a failure or a hint by the change's totals.

        Only functions of 8 or more code lines count toward a failure; a hint counts them all.
        ``per_pair`` judges each pair of files by its own total; it exists to measure the rule.
        """
        findings: list[Finding] = []
        pairs: dict[tuple[str, str], list[tuple[float, Member, Member]]] = defaultdict(list)
        for path, mine, other, theirs, score in self._reworded_pairs(exact):
            copy_id = _member_pair_id(path, mine, other, theirs)
            if copy_id in self.accepted:
                message = (
                    f"`{mine.name}` is {score:.2f} alike to `{theirs.name}` in {other}; "
                    f"accepted: {self.accepted[copy_id].reason}"
                )
                findings.append(Finding(REPORT, REWORDED_COPY, path, mine.start, message))
            else:
                pairs[path, other].append((score, mine, theirs))
        added = [(path, m) for (path, _), found in pairs.items() for _, m, _ in found]
        for (path, other), matches in sorted(pairs.items()):
            mine = [(path, m) for _, m, _ in matches]
            change = mine if per_pair else added
            counted = _repeated_lines(mine, counted_only=True)
            counted_total = _repeated_lines(change, counted_only=True)
            lines, total = _repeated_lines(mine), _repeated_lines(change)
            if counted and counted_total >= REWORDED_COPY_LINES:
                size = (counted, counted_total)
                findings.append(_reworded_finding(FAIL, path, other, matches, size))
            elif total >= HINT_LINES:
                findings.append(_reworded_finding(HINT, path, other, matches, (lines, total)))
        return findings

    def _reworded_pairs(
        self, exact: Sequence[ExactCopy]
    ) -> Iterator[tuple[str, Member, str, Member, float]]:
        added = self._added_members(exact)
        added_keys = {(path, m.start) for path, m in added}
        for other, file in self.head.items():
            for theirs in file.members:
                for path, mine in added:
                    if theirs is mine:
                        continue
                    here, there = (path, mine.start), (other, theirs.start)
                    if there in added_keys and there > here:
                        continue  # both are new: count the pair once
                    score = alike(mine, theirs)
                    if score >= SIMILARITY and not self._already_alike(path, mine, other, theirs):
                        yield path, mine, other, theirs, score

    def _added_members(self, exact: Sequence[ExactCopy]) -> list[tuple[str, Member]]:
        """Return the functions this change wrote, except those already reported word for word."""
        found = []
        for path, added in self.added.items():
            for member in self.head[path].members:
                size = member.end - member.start + 1
                mostly_added = sum(member.start <= line <= member.end for line in added) * 2 >= size
                reported = any(
                    copy.path == path and copy.start <= member.start and member.end <= copy.end
                    for copy in exact
                )
                if mostly_added and not reported and member.wording in self.new_wordings:
                    found.append((path, member))
        return found

    def _already_alike(self, path: str, mine: Member, other: str, theirs: Member) -> bool:
        """Return True when the two functions were this alike before the change."""
        return any(
            a is not b and alike(a, b) >= SIMILARITY
            for a in self._base_versions(path, mine)
            for b in self._base_versions(other, theirs)
        )

    def _base_versions(self, path: str, member: Member) -> list[Member]:
        """Return what this function was at the base, following an edit, a rename or a move."""
        if path not in self.base_paths:
            return [member]
        base_file = self.base.get(self.base_paths[path] or "")
        before = base_file.members if base_file else ()
        same = [m for m in before if m.wording == member.wording]
        edited = [m for m in self.gone if m.name == member.name and m in before]
        return same or edited or [m for m in self.gone if alike(m, member) >= SIMILARITY]


def _windows(file: SourceFile) -> Iterator[tuple[int, tuple[str, ...]]]:
    for i in range(len(file.line_texts) - EXACT_COPY_LINES + 1):
        yield i, file.line_texts[i : i + EXACT_COPY_LINES]


def _runs(numbers: Sequence[int]) -> Iterator[tuple[int, int]]:
    """Yield (first, last) for each stretch of consecutive ascending numbers."""
    first = last = numbers[0]
    for number in numbers[1:]:
        if number != last + 1:
            yield first, last
            first = number
        last = number
    yield first, last


def _without_repeats(copies: Iterable[ExactCopy]) -> list[ExactCopy]:
    """Keep the longest copies, dropping those inside a kept one and the mirror of a kept pair."""
    kept: list[ExactCopy] = []
    order = sorted(copies, key=lambda c: (-c.lines, c.other_path, c.other_start, c.path, c.start))
    for copy in order:
        inside = any(
            k.path == copy.path and k.start <= copy.start and copy.end <= k.end for k in kept
        )
        mirror = any(
            (k.other_path, k.other_start, k.path, k.start)
            == (copy.path, copy.start, copy.other_path, copy.other_start)
            for k in kept
        )
        if not inside and not mirror:
            kept.append(copy)
    return kept


def _enclosing(file: SourceFile, start: int, end: int) -> Member | None:
    return next((m for m in file.members if m.start <= start and end <= m.end), None)


def _repeated_lines(members: Iterable[tuple[str, Member]], *, counted_only: bool = False) -> int:
    """Count the lines of these functions, each function once however many others it resembles."""
    return len(
        {
            (path, n)
            for path, m in members
            if m.counts_as_reworded or not counted_only
            for n in range(m.start, m.end + 1)
        }
    )


def _reworded_finding(
    level: str,
    path: str,
    other: str,
    matches: Sequence[tuple[float, Member, Member]],
    size: tuple[int, int],
) -> Finding:
    """Return the finding for one pair of files; ``size`` is its lines and the whole change's."""
    lines, total = size
    matches = sorted(matches, key=lambda match: (match[1].start, match[2].start))
    details = []
    short = f" (under {REWORDED_MIN_FUNCTION_LINES} code lines: a hint only)"
    for score, mine, theirs in matches:
        details.append(
            f"{mine.name} {mine.start}-{mine.end} is {score:.2f} alike to "
            f"{theirs.name} {theirs.start}-{theirs.end}{'' if mine.counts_as_reworded else short}"
        )
        if level == FAIL and mine.counts_as_reworded:
            copy = f"{path} {mine.name} ~ {other} {theirs.name}"
            details.append(_accept_entry(_member_pair_id(path, mine, other, theirs), copy))
    where = "functions in the same file" if other == path else f"functions in {other}"
    message = f"{lines} lines of added functions reword {where}"
    if total != lines:
        message += f"; {total} such lines in the whole change"
    first = next(m.start for _, m, _ in matches if level != FAIL or m.counts_as_reworded)
    return Finding(level, REWORDED_COPY, path, first, message, tuple(details))


def _copy_id(*parts: str) -> str:
    return hashlib.sha256("\n".join(parts).encode("utf-8", "surrogateescape")).hexdigest()[:12]


def _member_pair_id(path: str, mine: Member, other: str, theirs: Member) -> str:
    """Identify this copy by both functions' files, names and code, so a later one is not covered."""
    sides = ((path, mine), (other, theirs))
    return _copy_id(*sorted(f"{p}:{m.name}:{' '.join(m.words)}" for p, m in sides))


def _accept_entry(copy_id: str, copy: str) -> str:
    return "to accept: " + json.dumps({"id": copy_id, "copy": copy, "reason": ""})


# ---------------------------------------------------------------------------
# The whole check and its command line
# ---------------------------------------------------------------------------


def language_of(path: str) -> str | None:
    return LANGUAGES.get(posixpath.splitext(path)[1].lower())


def is_test(path: str) -> bool:
    return bool(TEST_PATH_RE.search(path))


def _checked_for_copies(path: str, config: Config) -> bool:
    return language_of(path) in ENFORCED_LANGUAGES and not is_test(path) and not config.skips(path)


def _read_sources(texts: Mapping[str, str]) -> tuple[dict[str, SourceFile], list[str]]:
    """Return path -> file, and the paths that could not be parsed and hold no functions."""
    files: dict[str, SourceFile] = {}
    unreadable: list[str] = []
    for path, text in texts.items():
        try:
            read = read_python if language_of(path) == "Python" else read_csharp
            files[path] = read(text)
        except UNPARSED:
            files[path] = read_unparsed_python(text)
            unreadable.append(path)
    return files, unreadable


@dataclass(frozen=True)
class Result:
    findings: tuple[Finding, ...]
    checked: int
    skipped: int


def check_change(
    repository: Repository, base: str, head: str | None, config_path: Path | None = None
) -> Result:
    """Compare ``head`` (None: the staged index) with ``base`` and return every finding."""
    head_blobs, base_blobs = repository.files(head), repository.files(base)
    config = _load_config(repository, head_blobs, config_path)
    findings = _added_entries(
        _config_or_empty(repository, base_blobs), _config_or_empty(repository, head_blobs)
    )
    everything = repository.changes(base, head)
    changes = [c for c in everything if not config.skips(c.path or c.base_path)]
    skipped = len(everything) - len(changes)
    if not any(change.path for change in changes):
        return Result(tuple(findings), 0, skipped)

    changed = {c.path for c in changes}
    before = {c.base_path for c in changes}
    base_texts = repository.texts({p: o for p, o in base_blobs.items() if p in before})
    copies_matter = any(p and _checked_for_copies(p, config) for p in changed)
    head_texts = repository.texts(
        {
            p: o
            for p, o in head_blobs.items()
            if p in changed or (copies_matter and _checked_for_copies(p, config))
        }
    )
    findings += check_length(changes, head_texts, base_texts)
    if copies_matter:
        head_files, unreadable = _read_sources(
            {p: t for p, t in head_texts.items() if _checked_for_copies(p, config)}
        )
        base_files, _ = _read_sources(
            {p: t for p, t in base_texts.items() if _checked_for_copies(p, config)}
        )
        findings += CopyCheck(changes, head_files, base_files, config.accepted).run()
        findings += [
            Finding(
                REPORT, REWORDED_COPY, p, 1, "not parsed; checked only for word-for-word copies"
            )
            for p in unreadable
            if p in changed
        ]
    order = {FAIL: 0, REPORT: 1, HINT: 2}
    findings.sort(key=lambda f: (order[f.level], f.path, f.line, f.code))
    return Result(tuple(findings), sum(p is not None for p in changed), skipped)


def _load_config(
    repository: Repository, head_blobs: Mapping[str, str], config_path: Path | None
) -> Config:
    if config_path is not None:
        try:
            return parse_config(config_path.read_text(encoding="utf-8"), str(config_path))
        except OSError as exc:
            raise CheckError(f"cannot read --config: {exc}") from exc
    if CONFIG_FILENAME not in head_blobs:
        return Config()
    text = repository.texts({CONFIG_FILENAME: head_blobs[CONFIG_FILENAME]})[CONFIG_FILENAME]
    return parse_config(text, CONFIG_FILENAME)


def _config_or_empty(repository: Repository, blobs: Mapping[str, str]) -> Config:
    """Return the committed configuration, or an empty one where it cannot be used."""
    try:
        return _load_config(repository, blobs, None)
    except CheckError:
        return Config()


def _print_result(result: Result, *, report_only: bool) -> None:
    for finding in result.findings:
        print(finding.format())
    failures = [f for f in result.findings if f.level == FAIL]
    codes = {f.code for f in failures}
    for code in sorted(codes, reverse=True):
        print(f"\n{ADVICE[code]}")
    if {EXACT_COPY, REWORDED_COPY} & codes:
        print(f"\n{ACCEPT_ADVICE}")
    counts = Counter(f.level for f in result.findings)
    summary = (
        f"code standards: {result.checked} changed files checked, {counts[FAIL]} failed, "
        f"{counts[REPORT]} reported, {counts[HINT]} hints"
    )
    if result.skipped:
        summary += f"; {result.skipped} vendored, generated or excluded files skipped"
    if report_only and failures:
        summary += " (report only: not failing)"
    print(summary)


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="lab-code-standards", description=__doc__, allow_abbrev=False
    )
    parser.add_argument("--repo", default=".", help="repository to check (default: .)")
    parser.add_argument(
        "--base",
        help="base ref; the change is compared with its merge base with the head "
        "(required unless --staged, where it defaults to HEAD)",
    )
    head = parser.add_mutually_exclusive_group()
    head.add_argument("--head", default="HEAD", help="head ref to check (default: HEAD)")
    head.add_argument("--staged", action="store_true", help="check the staged index (hook use)")
    parser.add_argument(
        "--config", type=Path, help=f"read this file instead of the head's {CONFIG_FILENAME}"
    )
    parser.add_argument(
        "--report-only", action="store_true", help="print the same findings but exit 0"
    )
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    parser = _build_parser()
    args = parser.parse_args(argv)
    if args.base is None and not args.staged:
        parser.error("--base is required unless --staged is given")
    try:
        repository = Repository(Path(args.repo), staged=args.staged)
        if args.staged and args.base is None and repository.has_ref("MERGE_HEAD"):
            print("code standards: a merge is in progress; the check before merging covers it")
            return 0
        head = None if args.staged else repository.commit(args.head)
        if args.base is not None:
            base = repository.merge_base(args.base, head or "HEAD")
        else:
            base = "HEAD" if repository.has_ref("HEAD") else repository.empty_tree()
        result = check_change(repository, base, head, args.config)
    except CheckError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 2
    _print_result(result, report_only=args.report_only)
    failed = any(finding.level == FAIL for finding in result.findings)
    return 1 if failed and not args.report_only else 0


if __name__ == "__main__":
    sys.exit(main())
