"""Render every Markdown file in the repository into the static documentation site.

    uv run python scripts/build_docs.py            # write html/
    uv run python scripts/build_docs.py --watch    # and rebuild whenever a source changes

README.md becomes index.html in its directory and every other X.md becomes X.html. Each
page carries the same left-hand navigation and a link to the GitHub repository. Links
between Markdown files are rewritten to the matching pages, links to other repository
files point at GitHub, and images and PDFs are copied alongside. An internal link or anchor
that does not resolve fails the build, so CI catches documentation rot.

A file git ignores is left out. Notes a developer keeps beside the tree, listed in
.gitignore, are never committed, and a site built from the working folder must not turn
them into pages or copy them either. A link or image that points at such a file fails
the build. A path counts both where it sits and where it leads, past every symlink. A
path that leads outside the repository or into .git is private too. Outside a git
repository (a source archive), only those are left out. A public page or link that leads
nowhere fails the build. In a repository, the build stops when git is missing or fails.

The output uses relative URLs only and no JavaScript, so it works on GitHub Pages, behind
a web server under any path, and straight from the file system.
"""

from __future__ import annotations

import argparse
import errno
import hashlib
import html
import os
import posixpath
import re
import shutil
import subprocess
import sys
import time
import tomllib
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath
from typing import Any
from urllib.parse import quote, unquote, urlsplit

from markdown_it import MarkdownIt
from markdown_it.token import Token
from mdit_py_plugins.tasklists import tasklists_plugin
from pygments import highlight
from pygments.formatters.html import HtmlFormatter
from pygments.lexers import get_lexer_by_name
from pygments.util import ClassNotFound

ROOT = Path(__file__).resolve().parent.parent
CSS = Path(__file__).with_name("docs.css")
FAVICON = ROOT / "web" / "public" / "favicon.svg"
BRANCH = "main"
SKIP_DIRS = {"node_modules", "html", "dist", "build", "stage", "staging", "__pycache__"}

# Navigation order and labels (None: the page's first heading). Pages not listed here sit
# between the two groups, alphabetically.
LEADING: list[tuple[str, str | None]] = [
    ("README.md", "Overview"),
    ("docs/at-a-glance.md", "At a glance"),
    ("docs/install.md", "Install"),
    ("docs/container.md", "Container"),
    ("docs/t2s.md", "t2s client"),
    ("docs/configuration.md", None),
    ("docs/access.md", None),
    ("docs/traffic.md", None),
    ("docs/clients.md", None),
    ("docs/cpu.md", None),
    ("docs/security.md", None),
    ("docs/methodology.md", None),
    ("docs/experience.md", None),
    ("docs/api.md", None),
    ("docs/development.md", None),
    ("docs/roadmap.md", None),
]
TRAILING: list[tuple[str, str | None]] = [
    ("SECURITY.md", "Security policy"),
    ("LICENSE.md", "License"),
    ("legacy/README.md", "Legacy prototype"),
]

GITHUB_MARK = (
    '<svg class="mark" viewBox="0 0 16 16" aria-hidden="true" focusable="false">'
    '<path fill="currentColor" d="M8 0c4.42 0 8 3.58 8 8a8.013 8.013 0 0 1-5.45 7.59c-.4.08'
    "-.55-.17-.55-.38 0-.27.01-1.13.01-2.2 0-.75-.25-1.23-.54-1.48 1.78-.2 3.65-.88 3.65-3.95 "
    "0-.88-.31-1.59-.82-2.15.08-.2.36-1.02-.08-2.12 0 0-.67-.22-2.2.82-.64-.18-1.32-.27-2-.27-.68 "
    "0-1.36.09-2 .27-1.53-1.03-2.2-.82-2.2-.82-.44 1.1-.16 1.92-.08 2.12-.51.56-.82 1.28-.82 2.15 "
    "0 3.06 1.86 3.75 3.64 3.95-.23.2-.44.55-.51 1.07-.46.21-1.61.55-2.33-.66-.15-.24-.6-.83-1.23"
    "-.82-.67.01-.27.38.01.53.34.19.73.9.82 1.13.16.45.68 1.31 2.69.94 0 .67.01 1.3.01 1.49 0 "
    '.21-.15.45-.55.38A7.995 7.995 0 0 1 0 8c0-4.42 3.58-8 8-8Z"/></svg>'
)

PAGE = """<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="color-scheme" content="light dark">
<title>{title}</title>
<meta name="description" content="{description}">
<link rel="icon" href="{root}assets/favicon.svg" type="image/svg+xml">
<link rel="stylesheet" href="{root}assets/docs.css?v={css_version}">
</head>
<body>
<a class="skip" href="#content">Skip to content</a>
<header class="topbar">
  <div class="topbar-inner">
    <a class="brand" href="{home}">{logo}<span class="brand-name">texas2step</span>\
<span class="brand-tag">docs</span></a>
    <a class="repo" href="{repo}">{github}<span class="wide">Source on GitHub</span>\
<span class="narrow">GitHub</span></a>
  </div>
</header>
<div class="layout">
  <nav class="sidebar" aria-label="Documentation">
{nav}
  </nav>
  <main id="content" class="doc">
    <article class="prose">
{body}    </article>
    <footer class="page-foot">
      <a href="{source}">View {src} on GitHub</a>
      <span>texas2step is open source under the {license}.</span>
    </footer>
  </main>
</div>
</body>
</html>
"""


def output_path(src: PurePosixPath) -> PurePosixPath:
    """README.md is its directory's index; everything else keeps its name as .html."""
    if src.name == "README.md":
        return src.parent / "index.html"
    return src.with_suffix(".html")


def relative(target: PurePosixPath, start: PurePosixPath) -> str:
    return posixpath.relpath(str(target), str(start))


def link_target(src: PurePosixPath, path: str) -> PurePosixPath:
    """The repository path that a link's ``path``, written on page ``src``, points at."""
    path = unquote(path)
    joined = path.lstrip("/") if path.startswith("/") else posixpath.join(src.parent, path)
    return PurePosixPath(posixpath.normpath(joined))


def real_path(root: Path, path: PurePosixPath) -> PurePosixPath | None:
    """Where ``path`` leads in the repository once every symlink is followed.

    None means outside the repository: the path climbs out of it, or a symlink leads out.
    A symlink can also lead into a folder git ignores, so the build checks the real path.
    git refuses a path through a symlinked folder, and GitHub has no address through one,
    so the build links the real path too.

    Raises ValueError, with the reason, when the path leads nowhere: a symlink loop, or a
    NUL character in its name.
    """
    if path.parts[:1] == ("..",):
        return None
    base = root.resolve()
    try:
        # Only a strict resolve reports a symlink loop on Python 3.13 and later.
        real = (root / path).resolve(strict=True)
    except (FileNotFoundError, NotADirectoryError):
        # A missing file: resolve what exists. The build reports a link to it.
        real = (root / path).resolve()
    except (OSError, RuntimeError) as error:
        # A symlink loop: OSError since Python 3.13, RuntimeError before. OSError can also
        # be a name too long, or a folder the build may not open. The reason leaves out
        # the file name: that could tell where a private symlink leads.
        loop = isinstance(error, RuntimeError) or error.errno == errno.ELOOP
        raise ValueError("a symlink loop" if loop else str(error.strerror).lower()) from error
    except ValueError as error:
        raise ValueError("a NUL character in its name") from error
    if not real.is_relative_to(base):
        return None
    return PurePosixPath(real.relative_to(base).as_posix())


def slugify(text: str) -> str:
    """GitHub's heading anchors (github-slugger): lower case, punctuation dropped."""
    return re.sub(r"[^\w\- ]", "", text.lower()).replace(" ", "-")


def plain(inline: Token) -> str:
    """The visible text of an inline token, without markup."""
    return "".join(
        child.content for child in inline.children or [] if child.type in ("text", "code_inline")
    ).strip()


def highlight_code(code: str, lang: str, _attrs: str) -> str:
    try:
        lexer = get_lexer_by_name(lang or "text")
    except ClassNotFound:
        lexer = get_lexer_by_name("text")
    return highlight(code, lexer, HtmlFormatter(nowrap=True))


def render_heading_close(self: Any, tokens: list[Token], idx: int, options: Any, env: Any) -> str:
    token = tokens[idx]
    anchor = token.meta.get("anchor")
    link = ""
    if anchor and token.tag != "h1":
        link = f'<a class="anchor" href="#{anchor}" aria-label="Link to this section">#</a>'
    return f"{link}</{token.tag}>\n"


def render_table_open(self: Any, tokens: list[Token], idx: int, options: Any, env: Any) -> str:
    # The wrapper scrolls a wide table sideways, so the table itself can fill the column.
    return '<div class="table-wrap">\n' + self.renderToken(tokens, idx, options, env)


def render_table_close(self: Any, tokens: list[Token], idx: int, options: Any, env: Any) -> str:
    return self.renderToken(tokens, idx, options, env) + "</div>\n"


# ---- tables ------------------------------------------------------------------------

# A build has no browser to measure with, so a table is judged by its characters: how many
# fill a line of the page at its full width, and how many a cell's padding takes. docs.css
# sets both, so change them together.
LINE_CHARS = 112
PADDING_CHARS = 3
# The most lines a row may have. Two or three columns gain little by standing side by side,
# so they become one column sooner.
FEW_COLUMNS = 3
FEW_COLUMNS_LINES = 10
MANY_COLUMNS_LINES = 14
# A column whose cells are no longer than this holds facts, shown beside the item's name.
FACT_CHARS = 70
# An ID such as D-01, which reads badly broken over two lines.
ID = re.compile(r"[A-Za-z][A-Za-z0-9]{0,7}(-[A-Za-z0-9]{1,5}){1,2}")


@dataclass
class Table:
    """A table among a page's tokens: where it opens and closes, and its cells by row. The
    first row holds the column names."""

    start: int
    end: int
    rows: list[list[Token]]

    @property
    def names(self) -> tuple[str, ...]:
        return tuple(plain(cell) for cell in self.rows[0])


def find_tables(tokens: list[Token]) -> list[Table]:
    tables: list[Table] = []
    for i, token in enumerate(tokens):
        if token.type == "table_open":
            tables.append(Table(i, i, []))
        elif token.type == "tr_open":
            tables[-1].rows.append([])
        elif token.type in ("th_open", "td_open"):
            tables[-1].rows[-1].append(tokens[i + 1])
        elif token.type == "table_close":
            tables[-1].end = i
    return tables


def longest_word(cell: Token) -> int:
    """The longest run of characters in a cell that stays on one line: an ID, a code span
    (docs.css keeps it whole), or what stands between spaces and hyphens."""
    if ID.fullmatch(plain(cell)):
        return len(plain(cell))
    words = [""]
    for child in cell.children or []:
        if child.type == "code_inline":
            words.append(child.content)
        elif child.type == "text":
            words += re.findall(r"[^\s-]+-?", child.content)
    return max(map(len, words))


def is_crowded(table: Table) -> bool:
    """Whether a table is hard to read side by side: it would scroll sideways, or a row of
    it would be very tall.

    A browser gives each column its longest word, then shares the room that is left by how
    much more each column could use. The same sum here says how wide each column becomes,
    and so how many lines its longest cell takes.
    """
    columns = list(zip(*table.rows, strict=True))
    most = [max(len(plain(cell)) for cell in column) for column in columns]
    least = [max(longest_word(cell) for cell in column) for column in columns]
    spare = LINE_CHARS - PADDING_CHARS * len(columns) - sum(least)
    if spare < 0:
        return True
    share = spare / max(1, sum(most) - sum(least))
    lines = max(
        longest / (word + share * (longest - word))
        for word, longest in zip(least, most, strict=True)
        if longest
    )
    return lines > (FEW_COLUMNS_LINES if len(columns) <= FEW_COLUMNS else MANY_COLUMNS_LINES)


def fit_tables(tokens: list[Token]) -> None:
    """Write each crowded table of a page as one column, a row for each item.

    Tables on one page with the same column names are treated alike. In a table that keeps
    its columns, an ID stays on one line. A table that is written as one column already only
    gets the same look.
    """
    tables = [table for table in find_tables(tokens) if len(table.names) > 1]
    for table in find_tables(tokens):
        if table not in tables:
            tokens[table.start].attrSet("class", "items")
    crowded = {table.names for table in tables if is_crowded(table)}
    # From the last to the first, so that the places of the others stay true.
    for table in reversed(tables):
        if table.names in crowded:
            alike = [row for other in tables if other.names == table.names for row in other.rows]
            widest = [
                max(len(plain(cell)) for cell in column) for column in zip(*alike, strict=True)
            ]
            facts = [i for i, chars in enumerate(widest) if i and chars <= FACT_CHARS]
            tokens[table.start : table.end + 1] = one_column(table, facts)
            continue
        for i in range(table.start, table.end):
            if tokens[i].type == "td_open" and ID.fullmatch(plain(tokens[i + 1])):
                tokens[i].attrSet("class", "id")


def one_column(table: Table, facts: list[int]) -> list[Token]:
    """The tokens of a table with one cell for each item: its name, the columns ``facts``
    beside the name, and the others below. An empty cell is left out."""

    def raw(markup: str) -> Token:
        return Token("html_block", "", 0, content=markup)

    names = [html.escape(name) for name in table.names]
    head = " · ".join(name for name in names if name)
    out = [
        raw('<div class="table-wrap">\n<table class="items">\n<thead>\n<tr><th>'),
        raw(f"{head}</th></tr>\n</thead>\n<tbody>\n"),
    ]
    columns = range(1, len(names))
    for row in table.rows[1:]:
        out += [raw("<tr><td><p><strong>"), row[0], raw("</strong>")]
        if len(row) == 2:
            # With two columns, the name leads into the text, which needs no label.
            out += [raw(" "), row[1]]
        else:
            for c in (c for c in facts if row[c].content.strip()):
                out += [raw(f' <span class="fact"><b>{names[c]}:</b> '), row[c], raw("</span>")]
            for c in (c for c in columns if c not in facts and row[c].content.strip()):
                out += [raw(f"</p>\n<p><b>{names[c]}:</b> "), row[c]]
        out.append(raw("</p></td></tr>\n"))
    return [*out, raw("</tbody>\n</table>\n</div>\n")]


def ignored(root: Path, paths: list[PurePosixPath]) -> set[PurePosixPath]:
    """Those of ``paths`` that are private: git ignores them, or they lead out of the repository.

    A path counts both where it sits and where it leads (real_path). So a symlink is private
    when git ignores its own name, which can hold a server's name, or the file it leads to.
    A path into any .git folder is private too. A path that leads nowhere (a symlink loop)
    counts only where it sits: if that is public, the build reports it as broken. git never
    reports a file it tracks.

    Outside a git repository (a source archive), git ignores nothing, and only those other
    paths are private. In a repository, the build stops when git is missing or fails: git
    may refuse a repository that another user owns, and the build must not then publish the
    files it cannot check.
    """

    def places(path: PurePosixPath) -> list[PurePosixPath | None]:
        """Where ``path`` sits (the real path of its folder, and its name) and where it leads.

        None stands for a place that is private whatever git says: outside the repository,
        or in any .git folder, a nested clone's too. A place that leads nowhere is left out.
        A name with a NUL character has no place: git would split it.
        """
        if "\0" in str(path):
            return []
        found: list[PurePosixPath | None] = []
        for start, name in ((path.parent, path.name), (path, "")):
            try:
                where = real_path(root, start)
            except ValueError:
                # The system may still open what Python cannot follow, such as a real path
                # longer than Python can check: then it is private.
                if os.path.exists(root / start):
                    found.append(None)
                continue
            found.append(None if where is None or ".git" in where.parts else where / name)
        return found

    where = {path: places(path) for path in paths}
    private = {path for path in paths if None in where[path]}
    asked = sorted({place for path in paths for place in where[path] if place is not None})
    git = shutil.which("git")
    if not asked:
        return private
    if git is None:
        # A source archive has no .git, so git leaves nothing in it out. A clone needs git.
        if (root / ".git").exists():
            sys.exit("git is not installed, so the build cannot tell which files to leave out")
        return private
    done = subprocess.run(
        [git, "-C", str(root), "check-ignore", "-z", "--stdin"],
        input="".join(f"{path}\0" for path in asked),
        capture_output=True,
        text=True,
        # git's messages in English, whatever the locale, for the check below.
        env={**os.environ, "LC_ALL": "C"},
    )
    # 0: some are ignored; 1: none is.
    if done.returncode in (0, 1):
        hits = {PurePosixPath(name) for name in done.stdout.split("\0") if name}
        return private | {path for path in paths if hits.intersection(where[path])}
    # git found no repository in root or above it: a source archive. A .git file that
    # points nowhere gets another message, so it stops the build.
    if "not a git repository (or any" in done.stderr:
        return private
    sys.exit(f"git cannot say which files to leave out of the site:\n{done.stderr.strip()}")


def discover(root: Path) -> list[PurePosixPath]:
    found = []
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = sorted(d for d in dirnames if not d.startswith(".") and d not in SKIP_DIRS)
        found += [
            PurePosixPath(Path(dirpath, name).relative_to(root).as_posix())
            for name in filenames
            if name.endswith(".md")
        ]
    private = ignored(root, found)
    return [path for path in found if path not in private]


def repository_url(root: Path) -> str:
    project = tomllib.loads((root / "pyproject.toml").read_text())["project"]
    return project["urls"]["Repository"].rstrip("/")


@dataclass
class Page:
    src: PurePosixPath
    label: str = ""
    title: str = ""
    description: str = ""
    body: str = ""
    ids: set[str] = field(default_factory=set)
    sections: list[tuple[str, str]] = field(default_factory=list)

    @property
    def out(self) -> PurePosixPath:
        return output_path(self.src)

    @property
    def root(self) -> str:
        return "../" * (len(self.out.parts) - 1)


class Site:
    def __init__(self, root: Path) -> None:
        self.root = root
        self.repo = repository_url(root)
        # Task lists ("- [x] done") as checkboxes, as GitHub shows them.
        self.md = MarkdownIt("gfm-like", {"highlight": highlight_code}).use(tasklists_plugin)
        # Like GitHub, link bare URLs only when they carry a scheme: "app.py" is not a site.
        if self.md.linkify is not None:
            self.md.linkify.set({"fuzzy_link": False})
        self.md.add_render_rule("heading_close", render_heading_close)
        self.md.add_render_rule("table_open", render_table_open)
        self.md.add_render_rule("table_close", render_table_close)

        labels = dict(LEADING + TRAILING)
        found = set(discover(root))
        self.problems: list[str] = []
        # A page that is a broken symlink fails the build: a mistake to fix, not a private
        # file. discover() has already left out the private ones, unread and unnamed.
        for src in sorted(found):
            if (root / src).is_file():
                continue
            found.discard(src)
            try:
                real_path(root, src)
            except ValueError as error:
                why = str(error)
            else:
                why = "no such file"
            self.problems.append(f"{src} does not resolve: {why}")
        lead = [p for p, _ in LEADING if PurePosixPath(p) in found]
        tail = [p for p, _ in TRAILING if PurePosixPath(p) in found]
        middle = sorted(found - {PurePosixPath(p) for p in lead + tail})
        self.lead = [PurePosixPath(p) for p in lead] + middle
        self.tail = [PurePosixPath(p) for p in tail]
        self.pages = {
            src: Page(src, label=labels.get(str(src)) or "") for src in self.lead + self.tail
        }
        # Every PDF under docs/ and every file in docs/images/ is published, linked or not:
        # other sites, and pages with absolute links such as the at-a-glance page, link to
        # them by their address on this one. Other images join as pages show them.
        published = [*(root / "docs").rglob("*.pdf"), *(root / "docs" / "images").glob("*")]
        self.assets: set[PurePosixPath] = {
            PurePosixPath(p.relative_to(root).as_posix()) for p in published if p.is_file()
        }
        self.assets -= ignored(root, sorted(self.assets))
        # The files that the pages link to and git ignores. render() fills it.
        self.private: set[PurePosixPath] = set()
        self.anchors: list[tuple[Page, PurePosixPath, str, str]] = []

    # ---- rendering -------------------------------------------------------------------

    def render(self) -> None:
        parsed = [
            (page, self.md.parse((self.root / page.src).read_text(encoding="utf-8")))
            for page in self.pages.values()
        ]
        # Ask git once which linked files it ignores, not once for each link.
        linked = set()
        for page, tokens in parsed:
            for child in (c for token in tokens for c in token.children or []):
                if child.type not in ("link_open", "image"):
                    continue
                parts = urlsplit(str(child.attrGet("src" if child.type == "image" else "href")))
                if parts.path and not (parts.scheme or parts.netloc):
                    linked.add(link_target(page.src, parts.path))
        self.private = ignored(self.root, sorted(linked))
        for page, tokens in parsed:
            self._annotate(page, tokens)
            fit_tables(tokens)
            page.body = self.md.renderer.render(tokens, self.md.options, {})
            page.label = page.label or page.title or page.src.stem
        for page, target, fragment, href in self.anchors:
            if fragment not in self.pages[target].ids:
                self.problems.append(f"{page.src}: no heading for #{fragment} in {target} ({href})")

    def _annotate(self, page: Page, tokens: list[Token]) -> None:
        seen: set[str] = set()
        for i, token in enumerate(tokens):
            if token.type == "heading_open":
                text = plain(tokens[i + 1])
                base = slug = slugify(text)
                n = 0
                while slug in seen:
                    n += 1
                    slug = f"{base}-{n}"
                seen.add(slug)
                page.ids.add(slug)
                token.attrSet("id", slug)
                tokens[i + 2].meta["anchor"] = slug
                if token.tag == "h1" and not page.title:
                    page.title = text
                elif token.tag == "h2":
                    page.sections.append((slug, text))
            elif token.type == "paragraph_open" and not page.description:
                page.description = " ".join(plain(tokens[i + 1]).split())[:200]
            elif token.type == "inline":
                for child in token.children or []:
                    if child.type == "link_open":
                        child.attrSet("href", self._link(page, str(child.attrGet("href"))))
                    elif child.type == "image":
                        child.attrSet("src", self._link(page, str(child.attrGet("src")), True))

    def _link(self, page: Page, href: str, image: bool = False) -> str:
        parts = urlsplit(href)
        if parts.scheme or parts.netloc:
            return href
        fragment = parts.fragment
        if not parts.path:
            if fragment:
                self.anchors.append((page, page.src, fragment, href))
            return href

        target = link_target(page.src, parts.path)
        try:
            real = real_path(self.root, target)
        except ValueError as error:
            self.problems.append(f"{page.src}: {href} does not resolve: {error}")
            return href
        if real is None:
            self.problems.append(f"{page.src}: {href} points outside the repository")
            return href
        # A file git ignores is private: no copy and no GitHub link. The build fails.
        if target in self.private:
            self.problems.append(f"{page.src}: {href} points at a file git ignores")
            return href
        # A page keeps its own address, even as a symlink. Anything else takes the real
        # path, past any symlink: GitHub has no address through one.
        if target not in self.pages:
            target = real
        on_disk = self.root / target
        suffix = f"#{fragment}" if fragment else ""

        if image or target.suffix == ".pdf":
            if on_disk.is_file():
                self.assets.add(target)
                return quote(relative(target, page.out.parent)) + suffix
            kind = "image" if image else "file"
            self.problems.append(f"{page.src}: {kind} {href} does not exist")
            return href
        if on_disk.is_dir() and target / "README.md" in self.pages:
            target = target / "README.md"
        if target in self.pages:
            if fragment:
                self.anchors.append((page, target, fragment, href))
            return quote(relative(self.pages[target].out, page.out.parent)) + suffix
        if on_disk.is_file():
            return f"{self.repo}/blob/{BRANCH}/{quote(str(target))}{suffix}"
        if on_disk.is_dir():
            return f"{self.repo}/tree/{BRANCH}/{quote(str(target))}"
        self.problems.append(f"{page.src}: link {href} does not resolve")
        return href

    # ---- output ----------------------------------------------------------------------

    def _nav(self, current: Page) -> str:
        def items(sources: list[PurePosixPath]) -> str:
            out = []
            for src in sources:
                page = self.pages[src]
                href = quote(relative(page.out, current.out.parent))
                mark = ' aria-current="page"' if page is current else ""
                toc = ""
                if page is current and page.sections:
                    links = "".join(
                        f'<li><a href="#{sid}">{html.escape(text)}</a></li>'
                        for sid, text in page.sections
                    )
                    toc = f'<ul class="toc">{links}</ul>'
                out.append(f'<li><a href="{href}"{mark}>{html.escape(page.label)}</a>{toc}</li>')
            return "".join(out)

        nav = f'    <ul class="pages">{items(self.lead)}</ul>'
        if self.tail:
            nav += (
                f'\n    <p class="group">Project</p>\n    <ul class="pages">{items(self.tail)}</ul>'
            )
        return nav

    def write(self, out: Path) -> None:
        css = CSS.read_text(encoding="utf-8")
        logo = (
            FAVICON.read_text(encoding="utf-8")
            .strip()
            .replace('id="g"', 'id="t2s-sun"')
            .replace("url(#g)", "url(#t2s-sun)")
            .replace("<svg ", '<svg class="logo" aria-hidden="true" focusable="false" ', 1)
        )
        license_src = PurePosixPath("LICENSE.md")
        rendered = {}
        for page in self.pages.values():
            if license_src in self.pages:
                href = quote(relative(self.pages[license_src].out, page.out.parent))
                license_link = f'<a href="{href}">Apache License 2.0</a>'
            else:
                license_link = "Apache License 2.0"
            title = (
                "texas2step documentation"
                if page.src == PurePosixPath("README.md")
                else f"{page.title or page.label} · texas2step docs"
            )
            rendered[page.out] = PAGE.format(
                title=html.escape(title),
                description=html.escape(page.description, quote=True),
                root=page.root,
                css_version=hashlib.sha256(css.encode()).hexdigest()[:10],
                home=quote(relative(PurePosixPath("index.html"), page.out.parent)),
                logo=logo,
                repo=html.escape(self.repo),
                github=GITHUB_MARK,
                nav=self._nav(page),
                body=page.body,
                source=html.escape(f"{self.repo}/blob/{BRANCH}/{quote(str(page.src))}"),
                src=html.escape(str(page.src)),
                license=license_link,
            )

        # Everything is rendered before html/ is touched, so a failure leaves it intact.
        # The directory itself stays: it may be a symlink's target, or what a server serves.
        out.mkdir(parents=True, exist_ok=True)
        for child in out.iterdir():
            if child.is_dir() and not child.is_symlink():
                shutil.rmtree(child)
            else:
                child.unlink()
        for path, text in rendered.items():
            (out / path).parent.mkdir(parents=True, exist_ok=True)
            (out / path).write_text(text, encoding="utf-8")
        (out / "assets").mkdir(exist_ok=True)
        (out / "assets" / "docs.css").write_text(css, encoding="utf-8")
        shutil.copyfile(FAVICON, out / "assets" / "favicon.svg")
        for asset in self.assets:
            (out / asset).parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(self.root / asset, out / asset)
        # A .nojekyll marker makes GitHub Pages publish the files exactly as written.
        (out / ".nojekyll").write_text("")


def build(out: Path) -> tuple[bool, set[Path]]:
    """Render the site into ``out``. Returns success and the files it was built from."""
    site = Site(ROOT)
    resolved = out.resolve()
    if any((ROOT / src).resolve().is_relative_to(resolved) for src in site.pages):
        sys.exit(f"refusing to write into {out}: it contains the Markdown sources")
    site.render()
    site.write(out)
    inputs = {ROOT / src for src in site.pages} | {ROOT / a for a in site.assets}
    print(f"{out}: {len(site.pages)} pages, {len(site.assets)} images and PDFs", file=sys.stderr)
    for problem in site.problems:
        print(f"  error: {problem}", file=sys.stderr)
    return not site.problems, inputs | {CSS, FAVICON, ROOT / "pyproject.toml"}


def watch(out: Path, inputs: set[Path]) -> None:
    script = Path(__file__).resolve()

    def snapshot() -> dict[Path, float]:
        files = inputs | {ROOT / src for src in discover(ROOT)} | {script}
        return {f: f.stat().st_mtime for f in files if f.exists()}

    print("watching for changes (Ctrl-C to stop)", file=sys.stderr)
    seen = snapshot()
    while True:
        time.sleep(1)
        now = snapshot()
        if now == seen:
            continue
        if now.get(script) != seen.get(script):
            os.execv(sys.executable, [sys.executable, *sys.argv])
        _, inputs = build(out)
        seen = snapshot()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    parser.add_argument("--out", type=Path, default=ROOT / "html", help="output directory")
    parser.add_argument("--watch", action="store_true", help="rebuild when a source changes")
    args = parser.parse_args(argv)
    ok, inputs = build(args.out)
    if args.watch:
        try:
            watch(args.out, inputs)
        except KeyboardInterrupt:
            return 0
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
