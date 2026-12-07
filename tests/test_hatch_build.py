"""hatch_build.py: an sdist or wheel built in a git clone takes only the files git tracks."""

import os
import shutil
import subprocess
import sys
import tomllib
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent

pytestmark = pytest.mark.skipif(
    shutil.which("git") is None or shutil.which("uv") is None, reason="needs git and uv"
)

# A small project that builds as this one does, with this repository's hook.
PYPROJECT = """\
[project]
name = "demo"
version = "1.0"
requires-python = ">=3.11"

[build-system]
requires = ["hatchling>=1.27"]
build-backend = "hatchling.build"

[tool.hatch.build.targets.wheel]
packages = ["src/demo"]

[tool.hatch.build.targets.sdist]
include = ["src/demo", "docs"]

[tool.hatch.build.hooks.custom]
"""


def _project(root: Path, *, clone: bool = True) -> Path:
    """The small project in root, with every file added to git when it is a clone."""
    files = {
        "pyproject.toml": PYPROJECT,
        ".gitignore": "*.db\n",
        "src/demo/__init__.py": "",
        "docs/guide.md": "# Guide\n",
    }
    for name, text in files.items():
        (root / name).parent.mkdir(parents=True, exist_ok=True)
        (root / name).write_text(text, encoding="utf-8")
    shutil.copy(ROOT / "hatch_build.py", root)
    if clone:
        _git(root, "init", "--quiet")
        _git(root, "add", ".")
    return root


def _git(root: Path, *args: str) -> None:
    subprocess.run(["git", "-C", str(root), *args], check=True, capture_output=True)


def _uv(
    *args: str, cwd: Path | None = None, env: dict[str, str] | None = None
) -> subprocess.CompletedProcess[str]:
    """Run uv. Skips the test when uv can get hatchling neither from the network nor from
    its cache."""
    done = subprocess.run(["uv", *args], cwd=cwd, capture_output=True, text=True, env=env)
    if "Failed to resolve requirements from `build-system.requires`" in done.stderr:
        pytest.skip("uv can get hatchling neither from the network nor from its cache")
    return done


def _build(
    root: Path, *args: str, env: dict[str, str] | None = None
) -> tuple[subprocess.CompletedProcess[str], list[str]]:
    """uv build in root, and the names of the files it wrote."""
    out = root.parent / "dist"
    done = _uv("build", "--out-dir", str(out), *args, cwd=root, env=env)
    built = sorted(p.name for p in out.iterdir()) if out.exists() else []
    return done, [name for name in built if name != ".gitignore"]


def test_this_repository_builds_with_the_hook():
    build = tomllib.loads((ROOT / "pyproject.toml").read_text())["tool"]["hatch"]["build"]
    assert build["hooks"]["custom"] == {}


def test_a_clean_clone_builds_the_sdist_and_the_wheel_from_it(tmp_path):
    root = _project(tmp_path / "demo")
    (root / "src/demo/cache.db").write_text("ignored, so left out")
    # uv builds the wheel from the sdist, so the sdist holds the hook too.
    done, built = _build(root)
    assert done.returncode == 0, done.stderr
    assert built == ["demo-1.0-py3-none-any.whl", "demo-1.0.tar.gz"]


def test_a_file_git_does_not_track_stops_the_build(tmp_path):
    root = _project(tmp_path / "demo")
    (root / "src/demo/draft.py").write_text("")
    (root / "docs/notes.md").write_text("")
    # git ignores it, but only in this clone: .gitignore doesn't list it.
    (root / "src/demo/private.txt").write_text("")
    with (root / ".git/info/exclude").open("a") as exclude:
        exclude.write("private.txt\n")

    done, _ = _build(root, "--sdist")
    assert done.returncode != 0
    assert (
        "the sdist would take them:\ndocs/notes.md\nsrc/demo/draft.py\nsrc/demo/private.txt\n"
        in done.stderr
    )
    done, built = _build(root, "--wheel")
    assert "the wheel would take them:\nsrc/demo/draft.py\nsrc/demo/private.txt\n" in done.stderr
    assert built == []


def test_a_symlink_counts_where_it_leads(tmp_path):
    root = _project(tmp_path / "demo")
    (tmp_path / "notes.md").write_text("")
    # git tracks the link, but not the file outside the repository that it leads to.
    (root / "docs/notes.md").symlink_to(tmp_path / "notes.md")
    # A link to a file git tracks is fine.
    (root / "docs/guide-link.md").symlink_to("guide.md")
    _git(root, "add", "docs")
    # git tracks the file it leads to, but not the link.
    (root / "src/demo/secret_name.py").symlink_to("__init__.py")
    done, _ = _build(root, "--sdist")
    assert "the sdist would take them:\n../notes.md\nsrc/demo/secret_name.py\nCommit" in (
        done.stderr
    )


def test_an_editable_install_is_not_checked(tmp_path):
    root = _project(tmp_path / "demo")
    (root / "src/demo/draft.py").write_text("")
    venv = tmp_path / "venv"
    _uv("venv", "--quiet", "--python", sys.executable, str(venv))
    done = _uv("pip", "install", "--python", str(venv), "--editable", str(root))
    assert done.returncode == 0, done.stderr


def test_a_root_without_git_is_not_checked(tmp_path):
    # A source archive, unpacked inside another repository's work tree (a home folder kept
    # in git), or a project in a subfolder of a repository.
    _git(tmp_path, "init", "--quiet")
    root = _project(tmp_path / "demo", clone=False)
    (root / "src/demo/draft.py").write_text("")
    done, _ = _build(root)
    assert done.returncode == 0, done.stderr


def test_a_repository_git_refuses_stops_the_build(tmp_path):
    root = _project(tmp_path / "demo")
    # git then acts as if another user owns the repository, and refuses it. A safe.directory
    # setting on this machine must not let git accept it.
    env = {
        **os.environ,
        "GIT_TEST_ASSUME_DIFFERENT_OWNER": "1",
        "GIT_CONFIG_GLOBAL": os.devnull,
        "GIT_CONFIG_NOSYSTEM": "1",
    }
    done, _ = _build(root, "--sdist", env=env)
    assert done.returncode != 0
    assert "dubious ownership" in done.stderr


def test_a_clone_without_git_stops_the_build(tmp_path):
    root = _project(tmp_path / "demo")
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    (bin_dir / "uv").symlink_to(shutil.which("uv") or "uv")
    env = {**os.environ, "PATH": str(bin_dir)}
    done, _ = _build(root, "--sdist", "--python", sys.executable, env=env)
    assert done.returncode != 0
    assert "git is not installed" in done.stderr
