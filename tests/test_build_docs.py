"""scripts/build_docs.py: files git ignores never become pages of the documentation site."""

import importlib.util
import os
import shutil
import subprocess
import sys
from pathlib import Path, PurePosixPath

import pytest

ROOT = Path(__file__).resolve().parent.parent
SCRIPT = ROOT / "scripts" / "build_docs.py"
SECRET = "kept-beside-the-tree"

pytestmark = pytest.mark.skipif(shutil.which("git") is None, reason="needs git")


def _script():
    spec = importlib.util.spec_from_file_location("build_docs", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module  # for its dataclasses
    spec.loader.exec_module(module)
    return module


docs = _script()


def _tree(root: Path) -> None:
    """A small repository's working folder, with a developer's notes beside the tree."""
    files = {
        "pyproject.toml": '[project.urls]\nRepository = "https://example.com/repo"\n',
        ".gitignore": "/STATUS.md\n/CLAUDE.local.md\n/local-notes/\n*.draft.pdf\n",
        "README.md": "# Readme\n\nSee [the guide](docs/guide.md).\n",
        "docs/guide.md": "# Guide\n\nText.\n",
        "docs/new.md": "# New\n\nNot added yet, and not ignored.\n",
        "docs/sheet.pdf": "a sheet",
        "docs/sheet.draft.pdf": SECRET,
        "docs/images/shot.png": "a picture",
        "STATUS.md": f"# Status\n\n{SECRET}\n",
        "CLAUDE.local.md": f"# Local\n\n{SECRET}\n",
        "local-notes/servers.md": f"# Servers\n\n{SECRET}\n",
        "local-notes/deep/more.md": f"# More\n\n{SECRET}\n",
    }
    for name, text in files.items():
        (root / name).parent.mkdir(parents=True, exist_ok=True)
        (root / name).write_text(text, encoding="utf-8")


def _git(root: Path, *args: str) -> None:
    subprocess.run(["git", "-C", str(root), *args], check=True, capture_output=True)


def test_ignored_files_are_left_out_of_the_site(tmp_path):
    root, out = tmp_path / "repo", tmp_path / "html"
    root.mkdir()
    _tree(root)
    _git(root, "init", "--quiet")

    assert set(docs.discover(root)) == {
        PurePosixPath("README.md"),
        PurePosixPath("docs/guide.md"),
        PurePosixPath("docs/new.md"),
    }

    site = docs.Site(root)
    site.render()
    site.write(out)
    assert site.problems == []
    written = {p.relative_to(out).as_posix() for p in out.rglob("*") if p.is_file()}
    assert written == {
        ".nojekyll",
        "index.html",
        "docs/guide.html",
        "docs/new.html",
        "docs/sheet.pdf",
        "docs/images/shot.png",
        "assets/docs.css",
        "assets/favicon.svg",
    }
    for name in written:
        assert SECRET.encode() not in (out / name).read_bytes(), name
    # No page's navigation names them either.
    page = (out / "index.html").read_text(encoding="utf-8")
    assert "STATUS" not in page and "local-notes" not in page and "CLAUDE" not in page


def test_a_tracked_file_is_a_page_whatever_gitignore_says(tmp_path):
    _tree(tmp_path)
    _git(tmp_path, "init", "--quiet")
    _git(tmp_path, "add", "--force", "STATUS.md")
    assert PurePosixPath("STATUS.md") in docs.discover(tmp_path)
    assert PurePosixPath("CLAUDE.local.md") not in docs.discover(tmp_path)


def test_outside_a_repository_nothing_is_left_out(tmp_path, monkeypatch):
    _tree(tmp_path)
    # A folder above tmp_path must not count as its repository.
    monkeypatch.setenv("GIT_CEILING_DIRECTORIES", str(tmp_path.parent))
    assert PurePosixPath("STATUS.md") in docs.discover(tmp_path)
    assert len(docs.discover(tmp_path)) == 7


def test_a_repository_git_refuses_stops_the_build(tmp_path, monkeypatch):
    _tree(tmp_path)
    _git(tmp_path, "init", "--quiet")
    # git then acts as if another user owns the repository, and refuses it.
    monkeypatch.setenv("GIT_TEST_ASSUME_DIFFERENT_OWNER", "1")
    # A safe.directory setting on this machine must not let git accept it.
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", os.devnull)
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")
    with pytest.raises(SystemExit) as stop:
        docs.discover(tmp_path)
    assert "dubious ownership" in str(stop.value.code)


def test_a_repository_without_git_stops_the_build(tmp_path, monkeypatch):
    _tree(tmp_path)
    _git(tmp_path, "init", "--quiet")
    monkeypatch.setattr(docs.shutil, "which", lambda name: None)
    with pytest.raises(SystemExit) as stop:
        docs.discover(tmp_path)
    assert "git is not installed" in str(stop.value.code)


def test_a_link_to_an_ignored_file_fails_the_build_and_copies_nothing(tmp_path):
    root, out = tmp_path / "repo", tmp_path / "html"
    root.mkdir()
    _tree(root)
    (root / "local-notes" / "pic.png").write_text(SECRET, encoding="utf-8")
    (root / "docs" / "guide.md").write_text(
        "# Guide\n\n![p](../local-notes/pic.png) [s](sheet.draft.pdf) [n](../STATUS.md)\n",
        encoding="utf-8",
    )
    _git(root, "init", "--quiet")

    site = docs.Site(root)
    site.render()
    site.write(out)
    assert site.problems == [
        "docs/guide.md: ../local-notes/pic.png points at a file git ignores",
        "docs/guide.md: sheet.draft.pdf points at a file git ignores",
        "docs/guide.md: ../STATUS.md points at a file git ignores",
    ]
    written = {p.relative_to(out).as_posix() for p in out.rglob("*") if p.is_file()}
    assert "local-notes/pic.png" not in written
    assert "docs/sheet.draft.pdf" not in written
    for name in written:
        assert SECRET.encode() not in (out / name).read_bytes(), name
    page = (out / "docs" / "guide.html").read_text(encoding="utf-8")
    assert "example.com/repo/blob/main/STATUS.md" not in page


def test_this_repository_publishes_none_of_its_ignored_files():
    pages = docs.discover(ROOT)
    assert PurePosixPath("README.md") in pages
    assert docs.ignored(ROOT, pages) == set()
    private = {"STATUS.md", "CLAUDE.local.md", "local-notes"}
    assert not [page for page in pages if page.parts[0] in private]
