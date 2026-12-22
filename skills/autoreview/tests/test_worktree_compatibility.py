from __future__ import annotations

import ntpath
import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from .test_autoreview_hardening import git, init_repo, load_helper


class WorktreeCompatibilityTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.helper = load_helper()

    def setUp(self) -> None:
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.repo = init_repo(Path(directory.name).resolve())
        git(self.repo, "commit", "--allow-empty", "-qm", "base")
        self.child = self.repo / "scratch" / "review branch"
        git(self.repo, "worktree", "add", "--detach", str(self.child), "HEAD")

    def inventory(self, code: int = 129, *, listing: str | None = None):
        original = self.helper["git_result"]
        self.calls = []

        def run(repo: Path, *args: str, **kwargs):
            self.calls.append(args)
            if args == ("worktree", "list", "--porcelain", "-z"):
                return subprocess.CompletedProcess(args, code, "", "nicht unterstützte Option")
            if args == ("worktree", "list", "--porcelain") and listing is not None:
                return subprocess.CompletedProcess(args, 0, listing, "")
            return original(repo, *args, **kwargs)

        collect = self.helper["untracked_sources"]
        with mock.patch.dict(collect.__globals__, {"git_result": run}):
            return collect(self.repo)

    def test_git_234_fallback_finds_a_nested_worktree(self) -> None:
        sources = self.inventory()
        self.assertEqual([entry[0] for entry in sources.worktrees], ["scratch/review branch/"])
        self.assertEqual(sources.files, [])
        self.assertIn(("worktree", "list", "--porcelain"), self.calls)

    def test_git_234_matches_windows_spelling(self) -> None:
        listing = f"worktree {self.child.as_posix().upper()}\nHEAD {git(self.repo, 'rev-parse', 'HEAD')}"
        with mock.patch.object(os.path, "normcase", ntpath.normcase):
            sources = self.inventory(listing=listing)
        self.assertEqual([entry[0] for entry in sources.worktrees], ["scratch/review branch/"])

    @unittest.skipIf(os.name == "nt", "Windows paths cannot contain newlines")
    def test_git_234_keeps_newlines_and_rejects_false_entries(self) -> None:
        prefix = self.repo / "short name"
        embedded = self.repo / "other name"
        name = f"short name\n\nworktree {embedded}\nlast line "
        git(self.repo, "worktree", "add", "--detach", str(self.repo / name), "HEAD")
        for alias in (prefix, embedded):
            alias.mkdir()
            (alias / ".git").write_bytes((self.child / ".git").read_bytes())
        (self.repo / "ordinary file").write_text("parent edit\n", encoding="utf-8")

        sources = self.inventory()
        self.assertEqual({entry[0] for entry in sources.worktrees}, {"scratch/review branch/", name + "/"})
        self.assertEqual(set(sources.files), {"ordinary file", "short name/", "other name/"})

    def test_non_129_worktree_failure_does_not_use_the_fallback(self) -> None:
        with self.assertRaisesRegex(SystemExit, "128"):
            self.inventory(128)
        self.assertNotIn(("worktree", "list", "--porcelain"), self.calls)


if __name__ == "__main__":
    unittest.main()
