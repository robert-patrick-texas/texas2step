"""scripts/build_docs.py: files git ignores never become pages of the documentation site, and
a table too crowded for the page becomes one column."""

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
    assert spec is not None and spec.loader is not None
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


def test_a_link_through_a_symlink_to_a_private_file_fails_the_build(tmp_path):
    root, out = tmp_path / "repo", tmp_path / "html"
    root.mkdir()
    _tree(root)
    (root / "local-notes" / "pic.png").write_text(SECRET, encoding="utf-8")
    (tmp_path / "elsewhere").mkdir()
    (tmp_path / "elsewhere" / "pic.png").write_text(SECRET, encoding="utf-8")
    # A folder that git ignores, a folder outside the repository, and one ignored file.
    (root / "docs" / "notes").symlink_to("../local-notes")
    (root / "docs" / "away").symlink_to(tmp_path / "elsewhere")
    (root / "docs" / "pic.png").symlink_to("../local-notes/pic.png")
    # The last link climbs out of the repository and back in: still outside.
    (root / "docs" / "guide.md").write_text(
        "# Guide\n\n![a](notes/pic.png) [b](notes/servers.md) ![c](away/pic.png) ![d](pic.png)"
        " [e](../../repo/README.md)\n",
        encoding="utf-8",
    )
    _git(root, "init", "--quiet")

    site = docs.Site(root)
    site.render()
    site.write(out)
    assert site.problems == [
        "docs/guide.md: notes/pic.png points at a file git ignores",
        "docs/guide.md: notes/servers.md points at a file git ignores",
        "docs/guide.md: away/pic.png points outside the repository",
        "docs/guide.md: pic.png points at a file git ignores",
        "docs/guide.md: ../../repo/README.md points outside the repository",
    ]
    written = {p.relative_to(out).as_posix() for p in out.rglob("*") if p.is_file()}
    for name in written:
        assert SECRET.encode() not in (out / name).read_bytes(), name
    page = (out / "docs" / "guide.html").read_text(encoding="utf-8")
    assert "local-notes" not in page


def test_a_link_through_a_symlinked_folder_leads_to_the_real_file(tmp_path):
    root, out = tmp_path / "repo", tmp_path / "html"
    root.mkdir()
    _tree(root)
    for name, text in {
        "shared/note.md": "# Note\n\n## Part\n",
        "shared/pic.png": "a shared picture",
        "shared/tool.py": "print()\n",
    }.items():
        (root / name).parent.mkdir(parents=True, exist_ok=True)
        (root / name).write_text(text, encoding="utf-8")
    (root / "docs" / "shared").symlink_to("../shared")
    (root / "docs" / "guide.md").write_text(
        "# Guide\n\n[n](shared/note.md#part) ![p](shared/pic.png) [t](shared/tool.py)"
        " [d](shared/)\n",
        encoding="utf-8",
    )
    _git(root, "init", "--quiet")
    _git(root, "add", "shared", "docs/shared")

    site = docs.Site(root)
    site.render()
    site.write(out)
    assert site.problems == []
    # The page and the picture sit where the real files are, once each.
    assert PurePosixPath("shared/note.md") in site.pages
    assert PurePosixPath("docs/shared/note.md") not in site.pages
    assert (out / "shared" / "pic.png").read_text(encoding="utf-8") == "a shared picture"
    assert not (out / "docs" / "shared").exists()
    page = (out / "docs" / "guide.html").read_text(encoding="utf-8")
    assert 'href="../shared/note.html#part"' in page
    assert 'src="../shared/pic.png"' in page
    # GitHub shows a symlink as a file, so its links take the real path.
    assert 'href="https://example.com/repo/blob/main/shared/tool.py"' in page
    assert 'href="https://example.com/repo/tree/main/shared"' in page


def test_a_page_that_is_a_symlink_to_a_private_file_is_left_out(tmp_path):
    root = tmp_path / "repo"
    root.mkdir()
    _tree(root)
    (tmp_path / "away.md").write_text(f"# Away\n\n{SECRET}\n", encoding="utf-8")
    (root / "docs" / "notes.md").symlink_to("../local-notes/servers.md")
    (root / "docs" / "away.md").symlink_to(tmp_path / "away.md")
    _git(root, "init", "--quiet")

    assert set(docs.discover(root)) == {
        PurePosixPath("README.md"),
        PurePosixPath("docs/guide.md"),
        PurePosixPath("docs/new.md"),
    }


def test_a_picture_or_pdf_that_is_a_symlink_to_a_private_file_is_left_out(tmp_path):
    root, out = tmp_path / "repo", tmp_path / "html"
    root.mkdir()
    _tree(root)
    (root / "local-notes" / "pic.png").write_text(SECRET, encoding="utf-8")
    (tmp_path / "away.png").write_text(SECRET, encoding="utf-8")
    (root / "docs" / "images" / "notes.png").symlink_to("../../local-notes/pic.png")
    (root / "docs" / "images" / "away.png").symlink_to(tmp_path / "away.png")
    (root / "docs" / "draft.pdf").symlink_to("sheet.draft.pdf")
    _git(root, "init", "--quiet")

    site = docs.Site(root)
    site.render()
    site.write(out)
    assert site.problems == []
    assert site.assets == {PurePosixPath("docs/sheet.pdf"), PurePosixPath("docs/images/shot.png")}
    written = {p.relative_to(out).as_posix() for p in out.rglob("*") if p.is_file()}
    for name in written:
        assert SECRET.encode() not in (out / name).read_bytes(), name


@pytest.mark.parametrize("folder", ["pictures", "local-notes/pictures"])
def test_a_symlinked_images_folder_counts_where_it_leads(tmp_path, folder):
    root, out = tmp_path / "repo", tmp_path / "html"
    root.mkdir()
    _tree(root)
    # docs/images moves to a public folder or to one git ignores, and a symlink takes its place.
    (root / "docs" / "images").rename(root / folder)
    (root / "docs" / "images").symlink_to(f"../{folder}")
    _git(root, "init", "--quiet")

    site = docs.Site(root)
    site.render()
    site.write(out)
    assert site.problems == []
    public = folder == "pictures"
    # A public picture keeps its address in the site: other sites link to it there.
    assert (PurePosixPath("docs/images/shot.png") in site.assets) is public
    assert (out / "docs" / "images" / "shot.png").exists() is public


def test_outside_a_repository_a_symlink_out_of_the_tree_is_left_out(tmp_path, monkeypatch):
    root = tmp_path / "tree"
    root.mkdir()
    _tree(root)
    (tmp_path / "away.md").write_text(f"# Away\n\n{SECRET}\n", encoding="utf-8")
    (root / "away.md").symlink_to(tmp_path / "away.md")
    monkeypatch.setenv("GIT_CEILING_DIRECTORIES", str(tmp_path))
    pages = docs.discover(root)
    assert PurePosixPath("STATUS.md") in pages
    assert PurePosixPath("away.md") not in pages


def test_a_symlink_that_git_ignores_is_left_out_wherever_it_leads(tmp_path):
    root, out = tmp_path / "repo", tmp_path / "html"
    root.mkdir()
    _tree(root)
    with (root / ".gitignore").open("a", encoding="utf-8") as gitignore:
        gitignore.write("docs/images/private-*\n")
    # git ignores each name, which can hold a server's name. Each leads to a public file.
    (root / "local-notes" / "austin.example.net.md").symlink_to("../docs/guide.md")
    (root / "local-notes" / "austin.png").symlink_to("../docs/images/shot.png")
    (root / "docs" / "images" / "private-austin.png").symlink_to("shot.png")
    (root / "docs" / "plan.draft.pdf").symlink_to("sheet.pdf")
    (root / "docs" / "guide.md").write_text(
        "# Guide\n\n![a](../local-notes/austin.png)\n", encoding="utf-8"
    )
    _git(root, "init", "--quiet")

    site = docs.Site(root)
    site.render()
    site.write(out)
    assert site.problems == [
        "docs/guide.md: ../local-notes/austin.png points at a file git ignores"
    ]
    assert PurePosixPath("local-notes/austin.example.net.md") not in site.pages
    assert site.assets == {PurePosixPath("docs/sheet.pdf"), PurePosixPath("docs/images/shot.png")}
    written = {p.relative_to(out).as_posix() for p in out.rglob("*") if p.is_file()}
    assert not [name for name in written if "austin" in name]
    assert "austin" not in (out / "index.html").read_text(encoding="utf-8")


def test_a_symlink_loop_or_a_nul_character_is_reported(tmp_path):
    root = tmp_path / "repo"
    root.mkdir()
    _tree(root)
    (root / "docs" / "loop").symlink_to("loop")
    # git splits a name at a NUL: it must never see "x%00..", or it would check "..".
    (root / "docs" / "guide.md").write_text(
        "# Guide\n\n![a](loop/x.png) [b](loop) [c](a%00b.md) [d](x%00..)\n", encoding="utf-8"
    )
    _git(root, "init", "--quiet")

    site = docs.Site(root)
    site.render()
    assert site.problems == [
        "docs/guide.md: loop/x.png does not resolve: a symlink loop",
        "docs/guide.md: loop does not resolve: a symlink loop",
        "docs/guide.md: a%00b.md does not resolve: a NUL character in its name",
        "docs/guide.md: x%00.. does not resolve: a NUL character in its name",
    ]


def test_a_page_that_is_a_broken_symlink_fails_the_build(tmp_path):
    root, out = tmp_path / "repo", tmp_path / "html"
    root.mkdir()
    _tree(root)
    (root / "docs" / "loop.md").symlink_to("loop.md")
    (root / "docs" / "gone.md").symlink_to("../nowhere/gone.md")
    # Private ones stay out without a word: not even their names may show.
    (root / "local-notes" / "austin-loop.md").symlink_to("austin-loop.md")
    (root / "local-notes" / "austin-gone.md").symlink_to("../nowhere/austin.md")
    (root / "docs" / "away.md").symlink_to(tmp_path / "austin" / "gone.md")
    _git(root, "init", "--quiet")

    site = docs.Site(root)
    site.render()
    site.write(out)
    assert site.problems == [
        "docs/gone.md does not resolve: no such file",
        "docs/loop.md does not resolve: a symlink loop",
    ]
    assert set(site.pages) == {
        PurePosixPath("README.md"),
        PurePosixPath("docs/guide.md"),
        PurePosixPath("docs/new.md"),
    }
    written = {p.relative_to(out).as_posix() for p in out.rglob("*") if p.is_file()}
    assert not [name for name in written if "gone" in name or "loop" in name]


def test_a_path_into_dot_git_is_private(tmp_path):
    root, out = tmp_path / "repo", tmp_path / "html"
    root.mkdir()
    _tree(root)
    _git(root, "init", "--quiet")
    (root / "docs" / "g").symlink_to("../.git")
    (root / "docs" / "config.md").symlink_to("../.git/config")
    (root / "docs" / "guide.md").write_text(
        "# Guide\n\n[c](g/config) [d](../.git/description)\n", encoding="utf-8"
    )

    site = docs.Site(root)
    site.render()
    site.write(out)
    assert PurePosixPath("docs/config.md") not in site.pages
    assert site.problems == [
        "docs/guide.md: g/config points at a file git ignores",
        "docs/guide.md: ../.git/description points at a file git ignores",
    ]
    assert "blob/main/.git" not in (out / "docs" / "guide.html").read_text(encoding="utf-8")


def test_a_nested_clone_git_folder_is_private(tmp_path):
    root, out = tmp_path / "repo", tmp_path / "html"
    root.mkdir()
    _tree(root)
    _git(root, "init", "--quiet")
    other = root / "vendor" / "other"
    other.mkdir(parents=True)
    _git(other, "init", "--quiet")
    # A remote's address in .git/config can hold a password.
    with (other / ".git" / "config").open("a", encoding="utf-8") as config:
        config.write(f'[remote "origin"]\n\turl = https://user:{SECRET}@example.com/x.git\n')
    (root / "docs" / "config.md").symlink_to("../vendor/other/.git/config")
    (root / "docs" / "guide.md").write_text(
        "# Guide\n\n[c](../vendor/other/.git/config)\n", encoding="utf-8"
    )

    site = docs.Site(root)
    site.render()
    site.write(out)
    assert PurePosixPath("docs/config.md") not in site.pages
    assert site.problems == [
        "docs/guide.md: ../vendor/other/.git/config points at a file git ignores"
    ]
    written = {p.relative_to(out).as_posix() for p in out.rglob("*") if p.is_file()}
    for name in written:
        assert SECRET.encode() not in (out / name).read_bytes(), name


def test_a_private_file_past_the_longest_path_python_follows_is_left_out(tmp_path):
    root, out = tmp_path / "repo", tmp_path / "html"
    root.mkdir()
    _tree(root)
    # 17 folders of 250 characters: the real path passes PATH_MAX (4096 bytes on Linux), so
    # Python cannot resolve it, but the system still opens the files through the symlinks.
    step = "a" * 250
    folder = os.open(root / "local-notes", os.O_RDONLY)
    for _ in range(17):
        os.mkdir(step, dir_fd=folder)
        folder, parent = os.open(step, os.O_RDONLY, dir_fd=folder), folder
        os.close(parent)
    for leaf in ("f.md", "f.png"):
        file = os.open(leaf, os.O_WRONLY | os.O_CREAT, 0o644, dir_fd=folder)
        os.write(file, SECRET.encode())
        os.close(file)
    os.close(folder)
    # A short hop to the 16th folder keeps each symlink's own text under PATH_MAX.
    (root / "deep").symlink_to("local-notes/" + "/".join([step] * 16))
    (root / "docs" / "x.md").symlink_to(f"../deep/{step}/f.md")
    (root / "docs" / "images" / "x.png").symlink_to(f"../../deep/{step}/f.png")
    _git(root, "init", "--quiet")

    site = docs.Site(root)
    site.render()
    site.write(out)
    assert site.problems == []
    assert PurePosixPath("docs/x.md") not in site.pages
    assert PurePosixPath("docs/images/x.png") not in site.assets
    written = {p.relative_to(out).as_posix() for p in out.rglob("*") if p.is_file()}
    for name in written:
        assert SECRET.encode() not in (out / name).read_bytes(), name


def test_a_link_to_a_page_that_is_a_symlink_keeps_the_page_address(tmp_path):
    root, out = tmp_path / "repo", tmp_path / "html"
    root.mkdir()
    _tree(root)
    # The real file is no page: the build skips folders whose names start with a dot.
    (root / ".notes").mkdir()
    (root / ".notes" / "x.md").write_text("# X\n", encoding="utf-8")
    (root / "docs" / "alias.md").symlink_to("../.notes/x.md")
    (root / "docs" / "guide.md").write_text("# Guide\n\n[a](alias.md)\n", encoding="utf-8")
    _git(root, "init", "--quiet")

    site = docs.Site(root)
    site.render()
    site.write(out)
    assert site.problems == []
    # The link in the text, not the one in the navigation.
    page = (out / "docs" / "guide.html").read_text(encoding="utf-8")
    assert '<a href="alias.html">a</a>' in page
    assert ".notes" not in page


def test_this_repository_publishes_none_of_its_ignored_files():
    pages = docs.discover(ROOT)
    assert PurePosixPath("README.md") in pages
    assert docs.ignored(ROOT, pages) == set()
    private = {"STATUS.md", "CLAUDE.local.md", "local-notes"}
    assert not [page for page in pages if page.parts[0] in private]


def _body(root: Path, text: str) -> str:
    """The body of the one page of a small repository."""
    _tree(root)
    (root / "README.md").write_text(text, encoding="utf-8")
    site = docs.Site(root)
    site.render()
    return site.pages[PurePosixPath("README.md")].body


def test_a_crowded_table_becomes_one_column(tmp_path):
    long = "What this setting does, at some length, and when to change it. " * 20
    body = _body(
        tmp_path,
        "| Setting | Default | Meaning |\n|---|---|---|\n"
        f"| `port` | `8080` | {long} |\n| `name` | | Short. |\n",
    )
    assert "<th>Setting · Default · Meaning</th>" in body
    assert body.count("<td>") == 2
    assert (
        "<strong><code>port</code></strong>"
        ' <span class="fact"><b>Default:</b> <code>8080</code></span></p>'
    ) in body
    # The empty cell of the second row leaves no label behind.
    assert "<strong><code>name</code></strong></p>\n<p><b>Meaning:</b> Short.</p>" in body


def test_a_table_written_as_one_column_only_gets_the_look(tmp_path):
    long = "What this setting does, at some length, and when to change it. " * 20
    body = _body(tmp_path, f"| Setting · Meaning |\n|---|\n| **port** {long} |\n")
    assert '<table class="items">' in body
    assert "<td><strong>port</strong> What this" in body


def test_a_table_that_fits_keeps_its_columns(tmp_path):
    body = _body(tmp_path, "| ID | Use |\n|---|---|\n| T-01 | A test. |\n")
    assert '<td class="id">T-01</td>\n<td>A test.</td>' in body
