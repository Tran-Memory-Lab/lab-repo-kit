"""Tests for lab_repo_kit.install_githooks using isolated temporary git repositories."""

from __future__ import annotations

import os
import subprocess
import sys
import tempfile
from pathlib import Path

from lab_repo_kit.install_githooks import (
    GIT_REPO_ENV_VARS,
    LFS_HOOKS,
    MAC_USER_PATH_PREFIX,
    main,
    render_commit_msg,
    render_lfs_hook,
    render_pre_commit,
    render_raw_data_guard,
)

REPO_ROOT = Path(__file__).resolve().parent.parent


def _clean_env(
    overrides: dict[str, str] | None = None, *, drop: tuple[str, ...] = ()
) -> dict[str, str]:
    env = {k: v for k, v in os.environ.items() if k not in GIT_REPO_ENV_VARS and k not in drop}
    if overrides:
        env.update(overrides)
    return env


def _git(repo: Path, *args: str, env: dict[str, str] | None = None) -> subprocess.CompletedProcess:
    return subprocess.run(
        ["git", "-C", str(repo), *args],
        capture_output=True,
        text=True,
        env=_clean_env(env),
        check=False,
    )


def _init_repo(tmp_path: Path, name: str = "repo") -> Path:
    repo = tmp_path / name
    repo.mkdir(parents=True, exist_ok=True)
    assert _git(repo, "init").returncode == 0
    assert _git(repo, "config", "user.name", "Synthetic Test").returncode == 0
    assert _git(repo, "config", "user.email", "synthetic@example.com").returncode == 0
    return repo


def _stage_file(repo: Path, rel: str, content: str) -> Path:
    path = repo / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")
    assert _git(repo, "add", "--", rel).returncode == 0
    return path


def test_all_three_hook_renderers_prepend_mac_user_path() -> None:
    expected = f'PATH="{MAC_USER_PATH_PREFIX}:$PATH"'
    assert expected in render_pre_commit()
    assert expected in render_commit_msg()
    for hook_name in LFS_HOOKS:
        assert expected in render_lfs_hook(hook_name)
    assert '"$PYTHON" -c "import tomllib, yaml"' in render_commit_msg()
    assert "/Users/" not in render_commit_msg()


def test_pre_commit_blocks_wav_and_participant_csv_and_allows_clean_code(tmp_path: Path) -> None:
    repo = _init_repo(tmp_path)
    empty_home = tmp_path / "home"
    empty_home.mkdir()
    env = {"HOME": str(empty_home)}

    assert main(["--repo", str(repo)]) == 0
    hooks_path = _git(repo, "config", "--get", "core.hooksPath")
    assert hooks_path.stdout.strip() == ".githooks"

    for hook_name in ("raw_data_guard.py", "pre-commit", "commit-msg"):
        hook_file = repo / ".githooks" / hook_name
        assert hook_file.is_file(), hook_name
        assert os.access(hook_file, os.X_OK), hook_name

    # 1a. Staged .wav file is blocked.
    _stage_file(repo, "audio/recording.wav", "RIFF....")
    wav_commit = _git(repo, "commit", "-m", "Add wav", env=env)
    assert wav_commit.returncode != 0
    assert "blocked extension .wav" in (wav_commit.stdout + wav_commit.stderr)
    assert _git(repo, "reset", "--hard").returncode == 0
    (repo / "audio" / "recording.wav").unlink(missing_ok=True)

    # 1b. Staged participant CSV (sub-YA001_trials.csv) is blocked even without participant_id header.
    _stage_file(repo, "sub-YA001_trials.csv", "trial,rt\n1,0.52\n")
    csv_commit = _git(repo, "commit", "-m", "Add trials", env=env)
    assert csv_commit.returncode != 0
    assert "sub-YA001_trials.csv" in (csv_commit.stdout + csv_commit.stderr)
    assert _git(repo, "reset", "--hard").returncode == 0
    (repo / "sub-YA001_trials.csv").unlink(missing_ok=True)

    # 1c. Clean Python code commits cleanly.
    _stage_file(repo, "src/clean.py", "def add(a: int, b: int) -> int:\n    return a + b\n")
    ok_commit = _git(repo, "commit", "-m", "Add clean code", env=env)
    assert ok_commit.returncode == 0, ok_commit.stdout + ok_commit.stderr


def test_pre_commit_sets_fallback_uv_cache_dir_and_prefers_venv_ruff(tmp_path: Path) -> None:
    repo = _init_repo(tmp_path)
    ro_home = tmp_path / "ro-home"
    unwritable_cache = ro_home / ".cache" / "uv"
    unwritable_cache.parent.mkdir(parents=True)
    unwritable_cache.mkdir()
    unwritable_cache.chmod(0o555)

    venv_bin = repo / ".venv" / "bin"
    venv_bin.mkdir(parents=True)
    ruff_log = tmp_path / "venv_ruff.log"
    fake_venv_ruff = venv_bin / "ruff"
    fake_venv_ruff.write_text(
        f'#!/usr/bin/env sh\necho "venv-ruff:$*" >> "{ruff_log}"\nexit 0\n',
        encoding="utf-8",
    )
    fake_venv_ruff.chmod(0o755)

    uv_cache_record = tmp_path / "uv_cache_seen.txt"
    assert (
        main(
            [
                "--repo",
                str(repo),
                "--no-git-config",
                "--test-cmd",
                f'printf "%s" "$UV_CACHE_DIR" > "{uv_cache_record}"',
            ]
        )
        == 0
    )

    _stage_file(repo, "src/mod.py", "VALUE = 42\n")
    env = _clean_env({"HOME": str(ro_home)}, drop=("UV_CACHE_DIR",))
    try:
        res = subprocess.run(
            [str(repo / ".githooks" / "pre-commit")],
            cwd=repo,
            env=env,
            capture_output=True,
            text=True,
            check=False,
        )
    finally:
        unwritable_cache.chmod(0o755)

    assert res.returncode == 0, res.stdout + res.stderr
    assert uv_cache_record.read_text(encoding="utf-8") == str(
        Path(tempfile.gettempdir()) / "uv-cache"
    )
    assert "venv-ruff:check" in ruff_log.read_text(encoding="utf-8")


def test_exclude_prefix_allows_unity_wav_but_blocks_edf_and_sub_paths(tmp_path: Path) -> None:
    repo = _init_repo(tmp_path)
    empty_home = tmp_path / "home"
    empty_home.mkdir()
    env = {"HOME": str(empty_home)}

    assert (
        main(
            [
                "--repo",
                str(repo),
                "--exclude-prefix",
                "Assets/",
                "--exclude-prefix",
                "Packages/",
            ]
        )
        == 0
    )

    # Legitimate Unity sound effect inside Assets/ passes.
    _stage_file(repo, "Assets/Audio/click.wav", "RIFF")
    ok = _git(repo, "commit", "-m", "Add Unity audio clip", env=env)
    assert ok.returncode == 0, ok.stdout + ok.stderr

    # Eye-tracking .edf inside Assets/ is still blocked.
    _stage_file(repo, "Assets/eye_session.edf", "EDF")
    bad_edf = _git(repo, "commit", "-m", "Accidental EDF", env=env)
    assert bad_edf.returncode != 0
    assert ".edf" in (bad_edf.stdout + bad_edf.stderr)
    assert _git(repo, "reset", "--hard").returncode == 0
    (repo / "Assets" / "eye_session.edf").unlink(missing_ok=True)

    # Participant path inside Packages/ is still blocked.
    _stage_file(repo, "Packages/sub-YA001_trials.csv", "trial,rt\n1,0.5\n")
    bad_sub = _git(repo, "commit", "-m", "Accidental participant CSV", env=env)
    assert bad_sub.returncode != 0
    assert "sub-YA001_trials.csv" in (bad_sub.stdout + bad_sub.stderr)


def test_with_lfs_and_gitattributes_generate_executable_lfs_hooks(tmp_path: Path) -> None:
    repo = _init_repo(tmp_path, "lfs-explicit")
    assert main(["--repo", str(repo), "--with-lfs", "--no-git-config"]) == 0
    assert _git(repo, "config", "--get", "core.hooksPath").returncode != 0

    # Stub git-lfs in GIT_EXEC_PATH + $HOME/.local/bin so real `git lfs <hook>` dispatches to it
    # even when PATH is minimal (/usr/bin:/bin).
    lfs_home = tmp_path / "lfs-home"
    local_bin = lfs_home / ".local" / "bin"
    local_bin.mkdir(parents=True)
    log_file = tmp_path / "lfs_calls.log"
    fake_git_lfs = local_bin / "git-lfs"
    fake_git_lfs.write_text(
        f'#!/usr/bin/env sh\necho "$*" >> "{log_file}"\n'
        'if [ "$1" = "pre-push" ] && [ "$2" = "fail-remote" ]; then exit 7; fi\n'
        "exit 0\n",
        encoding="utf-8",
    )
    fake_git_lfs.chmod(0o755)
    lfs_env = _clean_env(
        {
            "HOME": str(lfs_home),
            "GIT_EXEC_PATH": str(local_bin),
            "PATH": "/usr/bin:/bin",
        }
    )

    for hook_name in LFS_HOOKS:
        hook_path = repo / ".githooks" / hook_name
        assert hook_path.is_file(), hook_name
        assert os.access(hook_path, os.X_OK), hook_name
        assert f"exec git lfs {hook_name}" in hook_path.read_text(encoding="utf-8")
        proc = subprocess.run(
            [str(hook_path), "arg1", "arg2"],
            env=lfs_env,
            capture_output=True,
            text=True,
            check=False,
        )
        assert proc.returncode == 0, hook_name

    lines = log_file.read_text(encoding="utf-8").splitlines()
    assert lines == [f"{h} arg1 arg2" for h in LFS_HOOKS]

    # Verify non-zero exit from git lfs pre-push propagates.
    fail_push = subprocess.run(
        [str(repo / ".githooks" / "pre-push"), "fail-remote", "https://example.invalid/repo.git"],
        env=lfs_env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert fail_push.returncode == 7

    # Also verify automatic LFS detection from .gitattributes filter=lfs without --with-lfs.
    auto_repo = _init_repo(tmp_path, "lfs-auto")
    (auto_repo / ".gitattributes").write_text(
        "*.glb filter=lfs diff=lfs merge=lfs -text\n",
        encoding="utf-8",
    )
    assert main(["--repo", str(auto_repo), "--no-git-config"]) == 0
    for hook_name in LFS_HOOKS:
        assert os.access(auto_repo / ".githooks" / hook_name, os.X_OK)


def test_commit_msg_preserves_check_orientation_when_present_and_exits_zero_when_absent(
    tmp_path: Path,
) -> None:
    repo = _init_repo(tmp_path)
    (repo / ".agents").mkdir()
    (repo / ".agents" / "project.toml").write_text('[project]\nname = "demo"\n', encoding="utf-8")
    assert main(["--repo", str(repo), "--no-git-config"]) == 0

    commit_msg_hook = repo / ".githooks" / "commit-msg"
    msg_file = tmp_path / "COMMIT_EDITMSG"
    msg_file.write_text("chore: update config\n", encoding="utf-8")

    # 1. Absent check_orientation.py -> exits 0 cleanly.
    absent_home = tmp_path / "absent-home"
    absent_home.mkdir()
    env_absent = _clean_env({"HOME": str(absent_home)}, drop=("LAB_CHECK_ORIENTATION",))
    res_absent = subprocess.run(
        [str(commit_msg_hook), str(msg_file)],
        cwd=repo,
        env=env_absent,
        capture_output=True,
        text=True,
        check=False,
    )
    assert res_absent.returncode == 0, res_absent.stdout + res_absent.stderr

    # 2. Present check_orientation.py in $HOME/Obsidian vaults/Hippocampus/operations/scripts/ -> invoked!
    present_home = tmp_path / "present-home"
    script_path = (
        present_home
        / "Obsidian vaults"
        / "Hippocampus"
        / "operations"
        / "scripts"
        / "check_orientation.py"
    )
    script_path.parent.mkdir(parents=True)
    script_path.write_text(
        "import pathlib, sys, tomllib\n"
        "msg_idx = sys.argv.index('--commit-msg-file') + 1\n"
        "text = pathlib.Path(sys.argv[msg_idx]).read_text(encoding='utf-8')\n"
        "if 'BLOCK_ME' in text:\n"
        "    print('orientation gate failed', file=sys.stderr)\n"
        "    sys.exit(3)\n"
        "print('orientation gate passed')\n"
        "sys.exit(0)\n",
        encoding="utf-8",
    )
    env_present = {**env_absent, "HOME": str(present_home)}

    res_pass = subprocess.run(
        [str(commit_msg_hook), str(msg_file)],
        cwd=repo,
        env=env_present,
        capture_output=True,
        text=True,
        check=False,
    )
    assert res_pass.returncode == 0
    assert "orientation gate passed" in res_pass.stdout

    msg_file.write_text("BLOCK_ME: missing STATE update\n", encoding="utf-8")
    res_block = subprocess.run(
        [str(commit_msg_hook), str(msg_file)],
        cwd=repo,
        env=env_present,
        capture_output=True,
        text=True,
        check=False,
    )
    assert res_block.returncode == 3
    assert "orientation gate failed" in res_block.stderr


def test_repo_own_githooks_guard_stays_in_sync() -> None:
    installed_guard = REPO_ROOT / ".githooks" / "raw_data_guard.py"
    assert installed_guard.is_file()
    assert os.access(installed_guard, os.X_OK)
    assert installed_guard.read_text(encoding="utf-8") == render_raw_data_guard()


def test_linked_git_worktree_commit_runs_hooks_cleanly(tmp_path: Path) -> None:
    main_repo = _init_repo(tmp_path, "main-repo")
    assert _git(main_repo, "config", "commit.gpgsign", "false").returncode == 0
    (main_repo / "seed.py").write_text("VALUE = 1\n", encoding="utf-8")
    assert _git(main_repo, "add", "seed.py").returncode == 0
    assert _git(main_repo, "commit", "-q", "-m", "seed").returncode == 0

    wt = tmp_path / "linked-wt"
    assert (
        _git(main_repo, "worktree", "add", "-q", "-b", "feat/wt", str(wt), "HEAD").returncode == 0
    )
    assert main(["--repo", str(wt)]) == 0

    (wt / "clean.py").write_text("ANSWER = 42\n", encoding="utf-8")
    assert (
        _git(
            wt,
            "add",
            ".githooks/raw_data_guard.py",
            ".githooks/pre-commit",
            ".githooks/commit-msg",
            "clean.py",
        ).returncode
        == 0
    )
    ok = _git(wt, "commit", "-m", "feat: commit inside linked worktree")
    assert ok.returncode == 0, ok.stderr

    (wt / "sub-YA001_trials.csv").write_text("participant_id,rt\nYA001,0.5\n", encoding="utf-8")
    assert _git(wt, "add", "sub-YA001_trials.csv").returncode == 0
    blocked = _git(wt, "commit", "-m", "bad: raw data in worktree")
    assert blocked.returncode != 0
    assert "participant-data path" in (blocked.stdout + blocked.stderr)


def test_git_dir_env_does_not_leak_into_installer_or_test_helpers(
    tmp_path: Path, monkeypatch
) -> None:
    sentinel = _init_repo(tmp_path, "sentinel")
    assert _git(sentinel, "config", "user.name", "Sentinel Owner").returncode == 0
    assert _git(sentinel, "config", "user.email", "sentinel@example.invalid").returncode == 0

    monkeypatch.setenv("GIT_DIR", str(sentinel / ".git"))
    monkeypatch.setenv("GIT_WORK_TREE", str(sentinel))

    target = _init_repo(tmp_path, "target")
    assert main(["--repo", str(target)]) == 0

    assert _git(target, "config", "--get", "core.hooksPath").stdout.strip() == ".githooks"
    assert _git(sentinel, "config", "--get", "core.hooksPath").returncode != 0
    assert _git(sentinel, "config", "--get", "user.name").stdout.strip() == "Sentinel Owner"
    assert (
        _git(sentinel, "config", "--get", "user.email").stdout.strip() == "sentinel@example.invalid"
    )


def test_pre_commit_venv_python_fallback_runs_without_local_venv(tmp_path: Path) -> None:
    repo = _init_repo(tmp_path, "no-venv")
    marker = tmp_path / "ran_verify.txt"
    (repo / "verify.py").write_text(
        f'from pathlib import Path\nPath({str(marker)!r}).write_text("ok", encoding="utf-8")\n',
        encoding="utf-8",
    )
    assert (
        main(
            [
                "--repo",
                str(repo),
                "--no-git-config",
                "--test-cmd",
                ".venv/bin/python verify.py",
            ]
        )
        == 0
    )
    _stage_file(repo, "verify.py", (repo / "verify.py").read_text(encoding="utf-8"))
    res = subprocess.run(
        [str(repo / ".githooks" / "pre-commit")],
        cwd=repo,
        env=_clean_env({"HOME": str(tmp_path)}),
        capture_output=True,
        text=True,
        check=False,
    )
    assert res.returncode == 0, res.stdout + res.stderr
    assert marker.read_text(encoding="utf-8") == "ok"


def test_pre_commit_parses_leading_env_vars_without_shell_and_quotes_windows_paths(
    tmp_path: Path,
) -> None:
    repo = _init_repo(tmp_path, "env-prefix")
    marker = tmp_path / "env_seen.txt"
    (repo / "check_env.py").write_text(
        "import os\n"
        "from pathlib import Path\n"
        f"Path({str(marker)!r}).write_text(\n"
        '    "|".join([\n'
        '        os.environ.get("LAB_BLENDER", "<unset>"),\n'
        '        os.environ.get("PYTHONPATH", "<unset>"),\n'
        '        os.environ.get("QUOTED_OPTS", "<unset>"),\n'
        '        os.environ.get("EMPTY_QUOTED", "<unset>"),\n'
        '        os.environ.get("EMPTY_BARE", "<unset>"),\n'
        "    ]),\n"
        '    encoding="utf-8",\n'
        ")\n",
        encoding="utf-8",
    )
    assert (
        main(
            [
                "--repo",
                str(repo),
                "--no-git-config",
                "--test-cmd",
                (
                    'LAB_BLENDER=/nonexistent PYTHONPATH=src QUOTED_OPTS="-p no:cacheprovider" '
                    'EMPTY_QUOTED="" EMPTY_BARE= .venv/bin/python check_env.py'
                ),
            ]
        )
        == 0
    )
    _stage_file(repo, "check_env.py", (repo / "check_env.py").read_text(encoding="utf-8"))
    res = subprocess.run(
        [str(repo / ".githooks" / "pre-commit")],
        cwd=repo,
        env=_clean_env({"HOME": str(tmp_path)}),
        capture_output=True,
        text=True,
        check=False,
    )
    assert res.returncode == 0, res.stdout + res.stderr
    assert marker.read_text(encoding="utf-8") == "/nonexistent|src|-p no:cacheprovider||"

    # Compound (&&) command with $ expansion uses shell=True + _quote_for_shell end-to-end.
    compound_marker = tmp_path / "compound.txt"
    (repo / "compound.py").write_text(
        "import os\n"
        "from pathlib import Path\n"
        f"Path({str(compound_marker)!r}).write_text(\n"
        '    os.environ.get("EXPANDED_HOME", ""), encoding="utf-8"\n'
        ")\n",
        encoding="utf-8",
    )
    assert (
        main(
            [
                "--repo",
                str(repo),
                "--no-git-config",
                "--test-cmd",
                "EXPANDED_HOME=$HOME .venv/bin/python compound.py && .venv/bin/python check_env.py",
            ]
        )
        == 0
    )
    _stage_file(repo, "compound.py", (repo / "compound.py").read_text(encoding="utf-8"))
    res_compound = subprocess.run(
        [str(repo / ".githooks" / "pre-commit")],
        cwd=repo,
        env=_clean_env({"HOME": str(tmp_path)}),
        capture_output=True,
        text=True,
        check=False,
    )
    assert res_compound.returncode == 0, res_compound.stdout + res_compound.stderr
    assert compound_marker.read_text(encoding="utf-8") == str(tmp_path)

    rendered = render_pre_commit(test_cmd=".venv/bin/python verify.py")
    assert "shell=use_shell" in rendered
    assert "subprocess.list2cmdline" in rendered
    assert r"(?<!\S)\.venv/bin/(?:pytest|python)(?!\S)" in rendered

    # Extract rendered _quote_for_shell and _prepare_nt_exec and test under simulated os.name=='nt'.
    py_body = rendered.split("\"$PYTHON\" - <<'PY'\n", 1)[1].rsplit("\nPY\n", 1)[0]
    fn_start = py_body.index("def _quote_for_shell(")
    fn_end = py_body.index("\n\nif TEST_CMD", fn_start)
    probe_script = tmp_path / "probe_nt_quote.py"
    probe_script.write_text(
        "import shlex, shutil, subprocess\n"
        "from pathlib import Path\n"
        "class _FakeOS:\n"
        "    name = 'nt'\n"
        "os = _FakeOS()\n"
        "shutil.which = lambda cmd, path=None: (\n"
        "    r'C:\\Program Files\\nodejs\\npm.cmd' if cmd == 'npm'\n"
        "    else r'C:\\Python312\\python.exe' if cmd == 'python'\n"
        "    else None\n"
        ")\n"
        f"{py_body[fn_start:fn_end]}\n"
        "assert _quote_for_shell(['.venv/Scripts/python.exe']) == r'.venv\\Scripts\\python.exe'\n"
        "assert _quote_for_shell([r'C:\\Program Files\\Python310\\python.exe']) == "
        "r'\"C:\\Program Files\\Python310\\python.exe\"'\n"
        "assert _prepare_nt_exec(['npm', 'test'], {'PATH': ''}) == (\n"
        "    [r'C:\\Program Files\\nodejs\\npm.cmd', 'test'], True\n"
        ")\n"
        "assert _prepare_nt_exec(['python', 'verify.py'], {'PATH': ''}) == (\n"
        "    [r'C:\\Python312\\python.exe', 'verify.py'], False\n"
        ")\n",
        encoding="utf-8",
    )
    nt_probe = subprocess.run(
        [sys.executable, str(probe_script)],
        capture_output=True,
        text=True,
        check=False,
    )
    assert nt_probe.returncode == 0, nt_probe.stdout + nt_probe.stderr


def test_with_quality_guard_installs_hook_and_blocks_paper_test(tmp_path: Path) -> None:
    repo = _init_repo(tmp_path)
    empty_home = tmp_path / "home"
    empty_home.mkdir()
    env = {"HOME": str(empty_home)}

    assert main(["--repo", str(repo), "--with-quality-guard", "--no-commit-msg"]) == 0
    q_hook = repo / ".githooks" / "quality_guard.py"
    assert q_hook.is_file()
    assert os.access(q_hook, os.X_OK)

    _stage_file(repo, "tests/test_empty.py", "def test_nothing():\n    x = 1\n")
    bad_commit = _git(repo, "commit", "-m", "Add paper test", env=env)
    assert bad_commit.returncode != 0
    assert "LQ-PY-TEST-001" in (bad_commit.stdout + bad_commit.stderr)

    _stage_file(repo, "tests/test_empty.py", "def test_real():\n    assert 1 + 1 == 2\n")
    ok_commit = _git(repo, "commit", "-m", "Add real test", env=env)
    assert ok_commit.returncode == 0, ok_commit.stdout + ok_commit.stderr
