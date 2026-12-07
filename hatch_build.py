"""hatchling build hook: in a git clone, the sdist and the wheel take only files git tracks.

hatchling takes every file that .gitignore doesn't list, so a draft or a note that git
doesn't track would go into the package. This hook stops the build instead. A clone is a
project root that holds .git (a folder, or a file in a worktree). A source archive, an
unpacked sdist and a project inside another repository have none, so there is nothing to
check. In a clone, the build stops when git is missing or refuses the repository.
"""

import os
import shutil
import subprocess
import sys
from typing import Any

# hatchling is in the build's own environment, not in the project's.
from hatchling.builders.hooks.plugin.interface import BuildHookInterface  # ty: ignore[import-not-found]


class TrackedFilesOnly(BuildHookInterface):
    """Stops the build when it would take a file that git doesn't track."""

    def initialize(self, version: str, build_data: dict[str, Any]) -> None:
        """Check every file the build takes, in a clone. An editable install takes none."""
        if version == "editable" or not os.path.exists(os.path.join(self.root, ".git")):
            return
        tracked = tracked_files(self.root)
        # hatch documents no way for a hook to reach the files its build takes, so a new
        # hatchling may move this one.
        builder = getattr(self.build_config, "builder", None)
        if builder is None:
            sys.exit("hatch_build.py cannot list the build's files: no build_config.builder")
        files = [file.path for file in builder.recurse_included_files()]
        files += list(build_data["force_include"])
        # git must track each path, and for a symlink the file it leads to as well.
        root = os.path.realpath(self.root)
        names = {os.path.relpath(file, self.root) for file in files}
        names |= {os.path.relpath(os.path.realpath(file), root) for file in files}
        untracked = "\n".join(sorted(names - tracked))
        if untracked:
            sys.exit(
                f"error: git does not track these files, and the {self.target_name} would take"
                f" them:\n{untracked}\nCommit, move or delete them, then build again."
            )


def tracked_files(root: str) -> set[str]:
    """The files git tracks in the clone at root. Stops the build when git is missing or
    refuses the repository (another user owns it)."""
    git = shutil.which("git")
    if git is None:
        sys.exit("git is not installed, so the build cannot tell which files git tracks")
    done = subprocess.run([git, "-C", root, "ls-files", "-z"], capture_output=True, text=True)
    if done.returncode != 0:
        sys.exit(f"git cannot say which files it tracks:\n{done.stderr.strip()}")
    return set(done.stdout.split("\0"))
