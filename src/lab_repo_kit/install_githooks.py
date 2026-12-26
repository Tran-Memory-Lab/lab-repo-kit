"""Install tracked .githooks/ into a Tran-Memory-Lab repository.

Writes executable hooks under ``<repo>/.githooks/`` (`raw_data_guard.py`, `pre-commit`,
`commit-msg`, and optional Git LFS forwarding hooks) and configures local
`core.hooksPath = .githooks` unless `--no-git-config` is passed.
"""

from __future__ import annotations

import argparse
import os
import subprocess
import sys
from collections.abc import Mapping, Sequence
from pathlib import Path

from lab_repo_kit.code_standards import LIZARD_REQUIREMENT

LFS_HOOKS: tuple[str, ...] = ("post-checkout", "post-commit", "post-merge", "pre-push")
MAC_USER_PATH_PREFIX = "/opt/homebrew/bin:/usr/local/bin:$HOME/.local/bin"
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


def _clean_git_env(base_env: Mapping[str, str] | None = None) -> dict[str, str]:
    """Return an environment dict with repo-targeting ``GIT_*`` variables removed."""
    env = dict(os.environ if base_env is None else base_env)
    for var in GIT_REPO_ENV_VARS:
        env.pop(var, None)
    return env


def repo_uses_lfs(repo: Path) -> bool:
    """Return True when ``<repo>/.gitattributes`` configures ``filter=lfs``."""
    gitattributes = repo / ".gitattributes"
    if not gitattributes.is_file():
        return False
    for line in gitattributes.read_text(encoding="utf-8", errors="replace").splitlines():
        stripped = line.strip()
        if stripped and not stripped.startswith("#") and "filter=lfs" in stripped:
            return True
    return False


def _normalize_prefixes(prefixes: Sequence[str]) -> tuple[str, ...]:
    normalized: list[str] = []
    for raw in prefixes:
        clean = raw.strip().replace("\\", "/").strip("/")
        if clean:
            item = f"{clean}/"
            if item not in normalized:
                normalized.append(item)
    return tuple(normalized)


def _normalize_globs(globs: Sequence[str]) -> tuple[str, ...]:
    normalized: list[str] = []
    for raw in globs:
        clean = raw.strip().replace("\\", "/")
        if clean and clean not in normalized:
            normalized.append(clean)
    return tuple(normalized)


def render_raw_data_guard() -> str:
    """Return executable ``raw_data_guard.py`` source copied from the package."""
    src = Path(__file__).with_name("raw_data_guard.py").read_text(encoding="utf-8")
    if src.startswith("#!"):
        return src
    return "#!/usr/bin/env python3\n" + src


def render_quality_guard() -> str:
    """Return executable ``quality_guard.py`` source copied from the package."""
    src = Path(__file__).with_name("quality_guard.py").read_text(encoding="utf-8")
    if src.startswith("#!"):
        return src
    return "#!/usr/bin/env python3\n" + src


def render_code_standards() -> str:
    """Return executable ``code_standards.py`` source copied from the package."""
    return "#!/usr/bin/env python3\n" + Path(__file__).with_name("code_standards.py").read_text(
        encoding="utf-8"
    )


def _code_standards_step() -> str:
    """Return the pre-commit step that runs the code-standards check on the staged change.

    It ignores the excluded prefixes: those name folders of assets, which can also hold code. When
    the hook's Python has no Lizard, uv supplies it, from its cache first; without either, the
    check itself exits 2 and says what to install.
    """
    return f"""
# 2b. Function length and copied code (.lab-code-standards.json holds this check's own exclusions).
standards_env = dict(sub_env)
if "GIT_INDEX_FILE" in os.environ:  # `git commit --only` stages into a temporary index
    standards_env["GIT_INDEX_FILE"] = os.environ["GIT_INDEX_FILE"]
standards_python = [sys.executable]
if importlib.util.find_spec("lizard") is None and shutil.which("uv"):
    uv_python = ["--no-project", "--with", {LIZARD_REQUIREMENT!r}, "python"]
    offline = subprocess.run(
        ["uv", "run", "--offline", *uv_python, "-c", "import lizard"],
        stdin=subprocess.DEVNULL,
        capture_output=True,
        env=sub_env,
        check=False,
    )
    standards_python = ["uv", "run", *(["--offline"] if offline.returncode == 0 else []), *uv_python]
standards_proc = subprocess.run(
    [*standards_python, ".githooks/code_standards.py", "--staged"],
    stdin=subprocess.DEVNULL,
    env=standards_env,
    check=False,
)
if standards_proc.returncode != 0:
    sys.exit(standards_proc.returncode)
"""


def render_pre_commit(
    *,
    exclude_prefixes: Sequence[str] = (),
    exclude_globs: Sequence[str] = (),
    ruff_format: bool = False,
    ruff_select: str | None = None,
    test_cmd: str | None = None,
    with_quality_guard: bool = False,
    with_code_standards: bool = False,
) -> str:
    """Render the tracked ``.githooks/pre-commit`` script."""
    norm_prefixes = _normalize_prefixes(exclude_prefixes)
    norm_globs = _normalize_globs(exclude_globs)
    effective_select = (
        ruff_select if ruff_select is not None else (None if ruff_format else "E9,F63,F7,F82")
    )
    code_standards_step = _code_standards_step() if with_code_standards else ""
    code_standards_import = "import importlib.util\n" if with_code_standards else ""

    return f"""#!/usr/bin/env sh
# Generated by lab-install-githooks (Tran-Memory-Lab/lab-repo-kit).
set -eu

HOOK_DIR="$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)"
REPO_ROOT="$(CDPATH= cd -- "$HOOK_DIR/.." && pwd)"
cd "$REPO_ROOT"

PATH="{MAC_USER_PATH_PREFIX}:$PATH"
if [ -d "$REPO_ROOT/.venv/bin" ]; then
    PATH="$REPO_ROOT/.venv/bin:$PATH"
elif [ -d "$REPO_ROOT/.venv/Scripts" ]; then
    PATH="$REPO_ROOT/.venv/Scripts:$PATH"
fi
export PATH

if [ -x "$REPO_ROOT/.venv/bin/python" ]; then
    PYTHON="$REPO_ROOT/.venv/bin/python"
elif [ -x "$REPO_ROOT/.venv/Scripts/python.exe" ]; then
    PYTHON="$REPO_ROOT/.venv/Scripts/python.exe"
elif command -v python3 >/dev/null 2>&1; then
    PYTHON=python3
elif command -v python >/dev/null 2>&1; then
    PYTHON=python
else
    echo "pre-commit: python3 or python is required on PATH." >&2
    exit 1
fi

"$PYTHON" - <<'PY'
import fnmatch
{code_standards_import}import os
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

EXCLUDE_PREFIXES = {norm_prefixes!r}
EXCLUDE_GLOBS = {norm_globs!r}
RUFF_FORMAT = {ruff_format!r}
RUFF_SELECT = {effective_select!r}
TEST_CMD = {test_cmd!r}
QUALITY_GUARD = {with_quality_guard!r}

HARD_RAW_EXTENSIONS = (
    ".tsv.gz",
    ".gazedata",
    ".psydat",
    ".edf",
    ".xdf",
    ".idf",
    ".bdf",
    ".fif",
)
HARD_PARTICIPANT_PATTERNS = tuple(
    re.compile(p, re.IGNORECASE)
    for p in (
        r"(^|/)sub-[a-z0-9]*[0-9]+",
        r"(^|/)participants?/",
        r"(^|/)P[0-9]{{3,}}[_/.-]",
        r"(^|/)uxf_data/",
    )
)
SYNTHETIC_GLOBS = ("*/fixtures/synthetic/*", "fixtures/synthetic/*")


def _is_synthetic(posix_path: str) -> bool:
    return any(fnmatch.fnmatch(posix_path, g) for g in SYNTHETIC_GLOBS)


def _is_excluded(posix_path: str) -> bool:
    if any(posix_path.startswith(prefix) for prefix in EXCLUDE_PREFIXES):
        return True
    return any(fnmatch.fnmatch(posix_path, pattern) for pattern in EXCLUDE_GLOBS)


def _uv_cache_writable(cache_dir: Path) -> bool:
    probe = cache_dir
    while not probe.exists() and probe != probe.parent:
        probe = probe.parent
    if not os.access(probe, os.W_OK):
        return False
    try:
        cache_dir.mkdir(parents=True, exist_ok=True)
        probe_file = cache_dir / f".probe-{{os.getpid()}}"
        probe_file.write_bytes(b"")
        probe_file.unlink()
        return True
    except OSError:
        return False


sub_env = dict(os.environ)
for _git_var in (
    "GIT_DIR",
    "GIT_WORK_TREE",
    "GIT_INDEX_FILE",
    "GIT_COMMON_DIR",
    "GIT_PREFIX",
    "GIT_OBJECT_DIRECTORY",
    "GIT_ALTERNATE_OBJECT_DIRECTORIES",
    "GIT_CONFIG_PARAMETERS",
    "GIT_CONFIG_COUNT",
):
    sub_env.pop(_git_var, None)
configured_uv_cache = Path(sub_env.get("UV_CACHE_DIR") or (Path.home() / ".cache" / "uv"))
if not _uv_cache_writable(configured_uv_cache):
    sub_env["UV_CACHE_DIR"] = str(Path(tempfile.gettempdir()) / "uv-cache")

res = subprocess.run(
    ["git", "diff", "--cached", "--name-only", "--diff-filter=ACMR", "-z"],
    capture_output=True,
    check=False,
)
if res.returncode != 0:
    sys.stderr.write(res.stderr.decode("utf-8", errors="replace"))
    sys.exit(res.returncode)

staged = [
    p.replace("\\\\", "/")
    for p in res.stdout.decode("utf-8", errors="replace").split("\\0")
    if p
]
if not staged:
    sys.exit(0)

# 1. Hard raw-recording / participant-path check applies everywhere (even under excluded prefixes).
hard_failed = False
for rel in staged:
    lower = rel.lower()
    matched_ext = next((ext for ext in HARD_RAW_EXTENSIONS if lower.endswith(ext)), None)
    if matched_ext:
        print(f"{{rel}}: blocked raw recording extension {{matched_ext}}")
        hard_failed = True
        continue
    if not _is_synthetic(rel):
        for pattern in HARD_PARTICIPANT_PATTERNS:
            if pattern.search(rel):
                print(f"{{rel}}: participant-data path ({{pattern.pattern}})")
                hard_failed = True
                break

if hard_failed:
    print("\\nLikely raw participant data. Keep it in approved institutional storage.")
    sys.exit(1)

# 2. Full raw_data_guard scan on staged files outside excluded prefixes/globs.
guard_files = [rel for rel in staged if not _is_excluded(rel)]
if guard_files:
    guard_proc = subprocess.run(
        [sys.executable, ".githooks/raw_data_guard.py", "--", *guard_files],
        stdin=subprocess.DEVNULL,
        env=sub_env,
        check=False,
    )
    if guard_proc.returncode != 0:
        sys.exit(guard_proc.returncode)
    if QUALITY_GUARD and Path(".githooks/quality_guard.py").is_file():
        q_proc = subprocess.run(
            [sys.executable, ".githooks/quality_guard.py", "--", *guard_files],
            stdin=subprocess.DEVNULL,
            env=sub_env,
            check=False,
        )
        if q_proc.returncode != 0:
            sys.exit(q_proc.returncode)
{code_standards_step}
# 3. Lint staged Python files outside excluded prefixes (prefer $REPO_ROOT/.venv/bin/ruff).
py_files = [
    rel
    for rel in staged
    if not any(rel.startswith(prefix) for prefix in EXCLUDE_PREFIXES)
    and rel.endswith(".py")
    and Path(rel).is_file()
]
if py_files:
    venv_ruff = next(
        (
            str(cand)
            for cand in (Path(".venv/bin/ruff"), Path(".venv/Scripts/ruff.exe"))
            if cand.is_file() and os.access(cand, os.X_OK)
        ),
        None,
    )
    ruff_bin = venv_ruff or shutil.which("ruff")
    select_args = ["--select", RUFF_SELECT] if RUFF_SELECT else []
    if RUFF_FORMAT:
        ruff_prefix = [ruff_bin] if ruff_bin else [sys.executable, "-m", "ruff"]
        chk = subprocess.run(
            [*ruff_prefix, "check", "--force-exclude", *select_args, "--", *py_files],
            stdin=subprocess.DEVNULL,
            env=sub_env,
            check=False,
        )
        if chk.returncode != 0:
            sys.exit(chk.returncode)
        fmt = subprocess.run(
            [*ruff_prefix, "format", "--check", "--force-exclude", "--", *py_files],
            stdin=subprocess.DEVNULL,
            env=sub_env,
            check=False,
        )
        if fmt.returncode != 0:
            sys.exit(fmt.returncode)
    elif ruff_bin:
        chk = subprocess.run(
            [ruff_bin, "check", "--force-exclude", *select_args, "--", *py_files],
            stdin=subprocess.DEVNULL,
            env=sub_env,
            check=False,
        )
        if chk.returncode != 0:
            sys.exit(chk.returncode)
    else:
        comp = subprocess.run(
            [sys.executable, "-m", "py_compile", *py_files],
            stdin=subprocess.DEVNULL,
            env=sub_env,
            check=False,
        )
        if comp.returncode != 0:
            sys.exit(comp.returncode)

# 4. Optional repository test command when non-Markdown files are staged.
def _resolve_venv_runner(token: str, path: str | None = None) -> list[str]:
    if token == ".venv/bin/pytest":
        if Path(".venv/bin/pytest").is_file() and os.access(".venv/bin/pytest", os.X_OK):
            return [str(Path(".venv/bin/pytest"))]
        if Path(".venv/Scripts/pytest.exe").is_file():
            return [str(Path(".venv/Scripts/pytest.exe"))]
        if Path("uv.lock").is_file() and shutil.which("uv", path=path):
            return ["uv", "run", "--frozen", "pytest"]
        if shutil.which("uv", path=path) and Path("pyproject.toml").is_file():
            return ["uv", "run", "pytest"]
        if shutil.which("pytest", path=path):
            return ["pytest"]
        return [sys.executable, "-m", "pytest"]
    if token == ".venv/bin/python":
        if Path(".venv/bin/python").is_file() and os.access(".venv/bin/python", os.X_OK):
            return [str(Path(".venv/bin/python"))]
        if Path(".venv/Scripts/python.exe").is_file():
            return [str(Path(".venv/Scripts/python.exe"))]
        if Path("uv.lock").is_file() and shutil.which("uv", path=path):
            return ["uv", "run", "--frozen", "python"]
        return [sys.executable]
    return [token]


def _quote_for_shell(argv: list[str]) -> str:
    if os.name == "nt":
        norm = [a.replace("/", "\\\\") if a.startswith(".venv/") else a for a in argv]
        return subprocess.list2cmdline(norm)
    return " ".join(shlex.quote(a) for a in argv)


def _prepare_nt_exec(argv: list[str], env: dict[str, str]) -> tuple[list[str], bool]:
    if os.name != "nt" or not argv:
        return argv, False
    exe = argv[0]
    if not Path(exe).is_file():
        found = shutil.which(exe, path=env.get("PATH"))
        if found:
            exe = found
    use_shell = exe.lower().endswith((".cmd", ".bat"))
    return [exe, *argv[1:]], use_shell


if TEST_CMD and any(not rel.lower().endswith(".md") for rel in staged):
    test_env = dict(sub_env)
    cmd_rest = TEST_CMD.strip()
    has_shell_ops = any(
        op in cmd_rest for op in ("&", "|", ";", ">", "<", "$", "`", "*", "?", "(", ")")
    )
    if not has_shell_ops:
        tokens = shlex.split(cmd_rest, posix=True)
        while tokens and re.match(r"^[A-Za-z_][A-Za-z0-9_]*=", tokens[0]):
            env_key, env_val = tokens.pop(0).split("=", 1)
            test_env[env_key] = env_val
        if not tokens:
            sys.exit(0)
        resolved = _resolve_venv_runner(tokens[0], path=test_env.get("PATH"))
        argv, use_shell = _prepare_nt_exec([*resolved, *tokens[1:]], test_env)
        test_proc = subprocess.run(
            argv,
            shell=use_shell,
            stdin=subprocess.DEVNULL,
            env=test_env,
            check=False,
        )
    else:
        cmd_to_run = re.sub(
            r"(?<!\\S)\\.venv/bin/(?:pytest|python)(?!\\S)",
            lambda m: _quote_for_shell(_resolve_venv_runner(m.group(0), path=test_env.get("PATH"))),
            cmd_rest,
        )
        test_proc = subprocess.run(
            cmd_to_run,
            shell=True,
            stdin=subprocess.DEVNULL,
            env=test_env,
            check=False,
        )
    if test_proc.returncode != 0:
        sys.exit(test_proc.returncode)
PY
"""


def render_commit_msg() -> str:
    """Render ``.githooks/commit-msg`` preserving ``check_orientation.py`` when available."""
    return f"""#!/usr/bin/env sh
# Generated by lab-install-githooks (Tran-Memory-Lab/lab-repo-kit).
# Runs check_orientation.py when available; exits 0 cleanly when absent.
set -eu

PATH="{MAC_USER_PATH_PREFIX}:$PATH"
export PATH

MSG_FILE="${{1:-}}"
if [ -z "$MSG_FILE" ]; then
    exit 0
fi

case "$MSG_FILE" in
    /*) ;;
    *) MSG_FILE="$(pwd)/$MSG_FILE" ;;
esac

HOOK_DIR="$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)"
REPO_ROOT="$(CDPATH= cd -- "$HOOK_DIR/.." && pwd)"
cd "$REPO_ROOT"

if command -v python3 >/dev/null 2>&1; then
    PYTHON=python3
elif command -v python >/dev/null 2>&1; then
    PYTHON=python
else
    exit 0
fi

CHECK_SCRIPT="${{LAB_CHECK_ORIENTATION:-}}"
if [ -z "$CHECK_SCRIPT" ]; then
    if [ -f "$REPO_ROOT/tools/check_orientation.py" ]; then
        CHECK_SCRIPT="$REPO_ROOT/tools/check_orientation.py"
    elif [ -f "$REPO_ROOT/operations/scripts/check_orientation.py" ]; then
        CHECK_SCRIPT="$REPO_ROOT/operations/scripts/check_orientation.py"
    elif [ -f "$REPO_ROOT/.agents/project.toml" ]; then
        if command -v check_orientation.py >/dev/null 2>&1; then
            CHECK_SCRIPT="$(command -v check_orientation.py)"
        elif [ -f "$HOME/Obsidian vaults/Hippocampus/operations/scripts/check_orientation.py" ]; then
            CHECK_SCRIPT="$HOME/Obsidian vaults/Hippocampus/operations/scripts/check_orientation.py"
        fi
    fi
fi

if [ -n "$CHECK_SCRIPT" ] && [ -f "$CHECK_SCRIPT" ]; then
    if [ -x "$HOME/Obsidian vaults/Hippocampus/.venv/bin/python" ] && "$HOME/Obsidian vaults/Hippocampus/.venv/bin/python" -c "import tomllib, yaml" >/dev/null 2>&1; then
        exec "$HOME/Obsidian vaults/Hippocampus/.venv/bin/python" "$CHECK_SCRIPT" --repo "$REPO_ROOT" --staged --commit-msg-file "$MSG_FILE"
    elif "$PYTHON" -c "import tomllib, yaml" >/dev/null 2>&1; then
        exec "$PYTHON" "$CHECK_SCRIPT" --repo "$REPO_ROOT" --staged --commit-msg-file "$MSG_FILE"
    elif command -v uv >/dev/null 2>&1; then
        if [ ! -w "${{UV_CACHE_DIR:-$HOME/.cache/uv}}" ]; then
            UV_CACHE_DIR=/tmp/uv-cache
            export UV_CACHE_DIR
        fi
        if uv run --offline --no-project --python '>=3.11' --with pyyaml python -c "import tomllib, yaml" >/dev/null 2>&1; then
            exec uv run --offline --no-project --python '>=3.11' --with pyyaml python "$CHECK_SCRIPT" --repo "$REPO_ROOT" --staged --commit-msg-file "$MSG_FILE"
        fi
        exec uv run --no-project --python '>=3.11' --with pyyaml python "$CHECK_SCRIPT" --repo "$REPO_ROOT" --staged --commit-msg-file "$MSG_FILE"
    fi
    exec "$PYTHON" "$CHECK_SCRIPT" --repo "$REPO_ROOT" --staged --commit-msg-file "$MSG_FILE"
fi

exit 0
"""


def render_lfs_hook(hook_name: str) -> str:
    """Render a Git LFS forwarding hook script."""
    if hook_name not in LFS_HOOKS:
        raise ValueError(f"Unsupported Git LFS hook: {hook_name}")
    return f"""#!/usr/bin/env sh
# Generated by lab-install-githooks — forward to Git LFS when installed.
PATH="{MAC_USER_PATH_PREFIX}:$PATH"
export PATH

if command -v git-lfs >/dev/null 2>&1; then
    exec git lfs {hook_name} "$@"
fi
exit 0
"""


def _write_executable(path: Path, content: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="\n") as fh:
        fh.write(content)
    path.chmod(0o755)


def _write_guards(hooks_dir: Path, *, quality_guard: bool, code_standards: bool) -> list[Path]:
    """Write the checks that ``pre-commit`` calls, copied from the package."""
    sources = {"raw_data_guard.py": render_raw_data_guard()}
    if quality_guard:
        sources["quality_guard.py"] = render_quality_guard()
    if code_standards:
        sources["code_standards.py"] = render_code_standards()
    for name, source in sources.items():
        _write_executable(hooks_dir / name, source)
    return [hooks_dir / name for name in sources]


def install_githooks(
    repo: Path,
    *,
    test_cmd: str | None = None,
    ruff_format: bool = False,
    ruff_select: str | None = None,
    exclude_prefixes: Sequence[str] = (),
    exclude_globs: Sequence[str] = (),
    with_lfs: bool = False,
    with_quality_guard: bool = False,
    with_code_standards: bool = False,
    include_commit_msg: bool = True,
    configure_git: bool = True,
) -> list[Path]:
    """Write ``.githooks/`` files into ``repo`` and return the written paths."""
    hooks_dir = repo / ".githooks"
    written = _write_guards(
        hooks_dir, quality_guard=with_quality_guard, code_standards=with_code_standards
    )

    pre_commit_path = hooks_dir / "pre-commit"
    _write_executable(
        pre_commit_path,
        render_pre_commit(
            exclude_prefixes=exclude_prefixes,
            exclude_globs=exclude_globs,
            ruff_format=ruff_format,
            ruff_select=ruff_select,
            test_cmd=test_cmd,
            with_quality_guard=with_quality_guard,
            with_code_standards=with_code_standards,
        ),
    )
    written.append(pre_commit_path)

    if include_commit_msg:
        commit_msg_path = hooks_dir / "commit-msg"
        _write_executable(commit_msg_path, render_commit_msg())
        written.append(commit_msg_path)

    if with_lfs or repo_uses_lfs(repo):
        for hook_name in LFS_HOOKS:
            lfs_path = hooks_dir / hook_name
            _write_executable(lfs_path, render_lfs_hook(hook_name))
            written.append(lfs_path)

    if configure_git:
        proc = subprocess.run(
            ["git", "-C", str(repo), "config", "core.hooksPath", ".githooks"],
            capture_output=True,
            text=True,
            env=_clean_git_env(),
            check=False,
        )
        if proc.returncode != 0:
            detail = proc.stderr.strip() or "git config core.hooksPath failed"
            raise RuntimeError(detail)

    return written


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--repo", default=".", help="target repository root (default: .)")
    parser.add_argument(
        "--test-cmd",
        default=None,
        help="shell command run in pre-commit when non-Markdown files are staged",
    )
    parser.add_argument(
        "--ruff-format",
        action="store_true",
        help="run full ruff check and ruff format --check on staged *.py files",
    )
    parser.add_argument(
        "--ruff-select",
        default=None,
        help="explicit ruff --select rule codes for staged *.py files",
    )
    parser.add_argument(
        "--exclude-prefix",
        action="append",
        default=[],
        help="path prefix excluded from general guard/lint checks (repeatable, e.g. Assets/)",
    )
    parser.add_argument(
        "--exclude-glob",
        action="append",
        default=[],
        help="fnmatch glob excluded from general raw_data_guard checks (repeatable)",
    )
    parser.add_argument(
        "--with-lfs",
        action="store_true",
        help="install Git LFS hooks (also enabled automatically when .gitattributes has filter=lfs)",
    )
    parser.add_argument(
        "--with-quality-guard",
        action="store_true",
        help="install .githooks/quality_guard.py and run lab-quality-guard on staged files",
    )
    parser.add_argument(
        "--with-code-standards",
        action="store_true",
        help="install .githooks/code_standards.py and check function length and copied code in "
        "each staged change",
    )
    parser.add_argument(
        "--no-commit-msg",
        action="store_true",
        help="skip installing .githooks/commit-msg",
    )
    parser.add_argument(
        "--no-git-config",
        action="store_true",
        help="skip setting local git config core.hooksPath .githooks",
    )
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = _build_parser().parse_args(argv)

    repo = Path(args.repo)
    if not repo.is_dir():
        print(f"Error: repository directory does not exist: {repo}", file=sys.stderr)
        return 1

    try:
        written = install_githooks(
            repo,
            test_cmd=args.test_cmd,
            ruff_format=args.ruff_format,
            ruff_select=args.ruff_select,
            exclude_prefixes=args.exclude_prefix,
            exclude_globs=args.exclude_glob,
            with_lfs=args.with_lfs,
            with_quality_guard=args.with_quality_guard,
            with_code_standards=args.with_code_standards,
            include_commit_msg=not args.no_commit_msg,
            configure_git=not args.no_git_config,
        )
    except (OSError, RuntimeError, ValueError) as exc:
        print(f"Error installing githooks: {exc}", file=sys.stderr)
        return 1

    rels = ", ".join(p.relative_to(repo).as_posix() for p in written)
    print(f"installed ({len(written)}): {rels}")
    if not args.no_git_config:
        print("configured: git config core.hooksPath .githooks")
    return 0


if __name__ == "__main__":
    sys.exit(main())
