from __future__ import annotations

import hashlib
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path


SCRIPT = Path(__file__).with_name("install-skills.cjs")
LAUNCHER = SCRIPT.with_suffix("")


class InstallSkillsTest(unittest.TestCase):
    def file_bytes(self, root: Path) -> dict[str, bytes]:
        return {
            path.relative_to(root).as_posix(): path.read_bytes()
            for path in root.rglob("*") if path.is_file()
        }

    def make_repo(self, root: Path, skills: tuple[str, ...] = ("sample",)) -> Path:
        repo = root / "repo"
        (repo / "scripts").mkdir(parents=True)
        shutil.copy2(SCRIPT, repo / "scripts" / SCRIPT.name)
        shutil.copy2(LAUNCHER, repo / "scripts" / LAUNCHER.name)
        for name in skills:
            skill_dir = repo / "skills" / name
            skill_dir.mkdir(parents=True)
            (skill_dir / "SKILL.md").write_text(
                f"---\nname: {name}\ndescription: {name}\n---\n", encoding="utf-8"
            )
        return repo

    def run_installer(self, repo: Path, *args: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [shutil.which("node"), str(repo / "scripts" / SCRIPT.name), *args],
            env={**os.environ, "PATH": str(repo / "empty-path")},
            check=False,
            capture_output=True,
            text=True,
        )

    def test_checkout_launchers_use_the_same_installer(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            repo = self.make_repo(root)
            launcher = repo / "scripts" / LAUNCHER.name
            expected = self.run_installer(repo, "--list")
            self.assertEqual(expected.returncode, 0, expected.stderr)
            commands = [[sys.executable, str(launcher), "--list"]]
            env = os.environ.copy()
            if os.name != "nt":
                tools = root / "tools"
                tools.mkdir()
                (tools / "node").symlink_to(Path(shutil.which("node")).resolve())
                env["PATH"] = str(tools)
                commands.append([str(launcher), "--list"])
            for command in commands:
                result = subprocess.run(command, env=env, capture_output=True, text=True)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(result.stdout, expected.stdout)
                preview = subprocess.run(
                    [*command[:-1], "--dry-run", "--target", str(root / "target"), "sample"],
                    env=env, capture_output=True, text=True,
                )
                self.assertEqual(preview.returncode, 0, preview.stderr)
                self.assertIn("would symlink sample", preview.stdout)
                self.assertFalse((root / "target").exists())

    @unittest.skipIf(os.name == "nt", "POSIX handoff launcher")
    def test_installed_handoff_help_and_blank_scopes(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            result = self.run_installer(SCRIPT.parents[1], "--target", tmp, "--mode", "copy", "team-handoff")
            self.assertEqual(result.returncode, 0, result.stderr)
            launcher = root / "team-handoff/scripts/team-handoff.sh"
            environment = {"HOME": tmp, "PATH": os.environ["PATH"]}
            for command in ([], ["probe"], ["create"], ["status"], ["archive"]):
                help_run = subprocess.run(["bash", launcher, *command, "--help"], env=environment, capture_output=True)
                self.assertEqual(help_run.returncode, 0)
                self.assertTrue(help_run.stdout.startswith(b"Usage:"))
                self.assertEqual(help_run.stderr, b"")
            for flag in ("--agent", "--project", "--name", "--base", "--message-file", "--via"):
                for values in ([], [""], [" \t"], ["--dry-run"]):
                    failed = subprocess.run(["bash", launcher, "create", "--dry-run", flag, *values],
                                            env=environment, capture_output=True, text=True)
                    self.assertEqual(failed.returncode, 2)
                    self.assertIn(flag, failed.stderr)

    def test_blank_targets_do_not_install_in_working_directory(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            repo = self.make_repo(Path(tmp))
            for values in ([], [""], [" \t"]):
                result = self.run_installer(repo, "--dry-run", "--target", *values)
                self.assertNotEqual(result.returncode, 0)
                self.assertIn("--target", result.stderr)
                self.assertFalse(result.stdout)

    @unittest.skipIf(os.name == "nt", "POSIX directory mode")
    def test_copy_from_read_only_skill_preserves_root_permissions(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            repo = self.make_repo(root)
            source = repo / "skills/sample"
            installed = root / "target/sample"
            source.chmod(0o555)
            try:
                result = self.run_installer(repo, "--target", str(installed.parent), "--mode", "copy")
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(installed.stat().st_mode & 0o777, 0o555)
                self.assertEqual(self.file_bytes(installed), self.file_bytes(source))
            finally:
                source.chmod(0o755)
                if installed.is_dir():
                    installed.chmod(0o755)

    def test_failed_copy_keeps_previous_installation(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            repo = self.make_repo(root)
            target = root / "installed"
            first = self.run_installer(repo, "--target", str(target), "--mode", "copy")
            self.assertEqual(first.returncode, 0, first.stderr)
            try:
                (repo / "skills/sample/broken").symlink_to(root / "missing")
            except OSError as error:
                if os.name == "nt":
                    self.skipTest(f"symlink creation unavailable: {error}")
                raise
            before = self.file_bytes(target)
            failed = self.run_installer(repo, "--target", str(target), "--mode", "copy", "--force")
            self.assertEqual(failed.returncode, 1)
            self.assertEqual(self.file_bytes(target), before)
            self.assertEqual([p.name for p in target.iterdir()], ["sample"])

    def case_alias(self, path: Path) -> Path:
        alias = path.with_name(path.name.upper())
        if not alias.is_dir() or not alias.samefile(path):
            self.skipTest("temporary filesystem is case-sensitive")
        return alias

    def test_force_skips_target_that_is_source(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            repo = self.make_repo(Path(tmp))
            result = self.run_installer(
                repo, "--target", str(repo / "skills"), "--force", "sample"
            )

            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn("target is source, skipping", result.stderr)
            self.assertEqual(result.stdout, "")
            self.assertTrue((repo / "skills" / "sample" / "SKILL.md").exists())

    def test_force_skips_source_through_case_alias(self) -> None:
        for options in ((), ("--dry-run",)):
            with self.subTest(options=options), tempfile.TemporaryDirectory() as tmp:
                repo = self.make_repo(Path(tmp))
                source = repo / "skills" / "sample"
                original = self.file_bytes(source)
                alias = self.case_alias(source.parent)

                result = self.run_installer(repo, "--target", str(alias), "--force", *options, "sample")

                self.assertFalse(source.is_symlink())
                self.assertEqual(self.file_bytes(source), original)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertIn("target is source, skipping", result.stderr)
                self.assertEqual(result.stdout, "")

    def test_force_rejects_nested_target_through_case_alias(self) -> None:
        for options in ((), ("--dry-run",)):
            with self.subTest(options=options), tempfile.TemporaryDirectory() as tmp:
                repo = self.make_repo(Path(tmp))
                source = repo / "skills" / "sample"
                target = self.case_alias(source.parent) / source.name / "installed"

                result = self.run_installer(repo, "--target", str(target), "--force", *options, "sample")

                self.assertFalse(target.exists())
                self.assertEqual(result.returncode, 1, result.stderr)
                self.assertIn("overlaps source", result.stderr)

    def test_force_rejects_target_containing_source_through_case_alias(self) -> None:
        for options in ((), ("--dry-run",)):
            with self.subTest(options=options), tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp) / "install-root"
                repo = self.make_repo(root, ("alpha", "repo"))
                original = self.file_bytes(repo)
                alias = self.case_alias(root)

                result = self.run_installer(repo, "--target", str(alias), "--force", *options)

                self.assertFalse(os.path.lexists(root / "alpha"))
                self.assertEqual(self.file_bytes(repo), original)
                self.assertEqual(result.returncode, 1, result.stderr)
                self.assertIn("overlaps source", result.stderr)

    def test_force_copy_replaces_existing_symlink(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            repo = self.make_repo(root)
            target = root / "target"
            target.mkdir()
            try:
                os.symlink(repo / "skills" / "sample", target / "sample", target_is_directory=True)
            except OSError as error:
                if os.name == "nt":
                    self.skipTest(f"symlink creation unavailable: {error}")
                raise

            result = self.run_installer(
                repo, "--target", str(target), "--force", "--mode", "copy", "sample"
            )

            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn("copy sample", result.stdout)
            self.assertFalse((target / "sample").is_symlink())
            self.assertTrue((target / "sample" / "SKILL.md").exists())
            self.assertTrue((repo / "skills" / "sample" / "SKILL.md").exists())

    def test_install_rejects_target_inside_source_before_mutating(self) -> None:
        for dry_run in (False, True):
            with self.subTest(dry_run=dry_run), tempfile.TemporaryDirectory() as tmp:
                repo = self.make_repo(Path(tmp))
                source = repo / "skills" / "sample"
                target = source / "installed"
                args = ["--target", str(target), "--force", "sample"]
                if dry_run:
                    args.insert(0, "--dry-run")
                result = self.run_installer(repo, *args)
                self.assertEqual(result.returncode, 1, result.stderr)
                self.assertIn("overlaps source", result.stderr)
                self.assertFalse(target.exists())
                self.assertTrue((source / "SKILL.md").is_file())

    def test_force_rejects_target_containing_source_before_deleting(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            repo = self.make_repo(root, ("repo",))
            result = self.run_installer(repo, "--target", str(root), "--force", "repo")
            self.assertEqual(result.returncode, 1, result.stderr)
            self.assertIn("overlaps source", result.stderr)
            self.assertFalse(repo.is_symlink())
            self.assertTrue((repo / "skills" / "repo" / "SKILL.md").is_file())

    def test_install_checks_all_destinations_before_creating_any(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            repo = self.make_repo(root, ("alpha", "repo"))
            result = self.run_installer(repo, "--target", str(root), "--force")
            self.assertEqual(result.returncode, 1, result.stderr)
            self.assertFalse((root / "alpha").exists())
            self.assertTrue((repo / "skills" / "repo" / "SKILL.md").is_file())

    def test_preview_reports_effective_target_after_link_and_dotdot(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            repo = self.make_repo(root)
            nested = root / "outer/inner"
            nested.mkdir(parents=True)
            alias = root / "alias"
            try:
                alias.symlink_to(nested, target_is_directory=True)
            except OSError as error:
                if os.name == "nt":
                    self.skipTest(f"symlink creation unavailable: {error}")
                raise
            result = self.run_installer(repo, "--target", str(alias / ".." / "out"), "--dry-run")
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(Path(result.stdout.strip().split(" -> ")[1]).resolve(),
                             (alias / ".." / "out/sample").resolve())
            self.assertFalse((nested.parent / "out").exists())

    def test_install_resolves_target_parent_alias(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            repo = self.make_repo(root)
            alias = root / "alias"
            try:
                alias.symlink_to(repo / "skills" / "sample", target_is_directory=True)
            except OSError as error:
                if os.name == "nt":
                    self.skipTest(f"symlink creation unavailable: {error}")
                raise
            result = self.run_installer(repo, "--target", str(alias / "nested"), "sample")
            self.assertEqual(result.returncode, 1, result.stderr)
            self.assertIn("overlaps source", result.stderr)
            self.assertFalse((alias / "nested").exists())

    def test_list_is_sorted(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            repo = self.make_repo(Path(tmp), ("zeta", "alpha"))
            result = self.run_installer(repo, "--list")

            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(result.stdout, "alpha\nzeta\n")

    def test_copy_installs_exact_selected_catalog_files(self) -> None:
        repo = SCRIPT.parents[1]
        selected = ("autoreview", "team-handoff")
        with tempfile.TemporaryDirectory() as tmp:
            for names in ((), selected):
                expected = names or tuple(skill.parent.name for skill in (repo / "skills").glob("*/SKILL.md"))
                self.assertTrue(expected)
                with self.subTest(selected=names):
                    target = Path(tmp) / ("selected skills" if names else "all skills")
                    result = self.run_installer(repo, "--target", str(target), "--mode", "copy", *names)
                    self.assertEqual(result.returncode, 0, result.stderr)
                    self.assertCountEqual([entry.name for entry in target.iterdir()], expected)
                    for name in expected:
                        self.assertEqual(self.file_bytes(target / name), self.file_bytes(repo / "skills" / name), name)

    def test_dry_run_does_not_create_target(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            repo = self.make_repo(root)
            target = root / "missing" / "skills"
            result = self.run_installer(repo, "--target", str(target), "--dry-run", "sample")

            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(result.stdout, f"would symlink sample -> {target / 'sample'}\n")
            self.assertFalse(target.exists())

    def test_unknown_skill_reports_available_names(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            repo = self.make_repo(Path(tmp))
            result = self.run_installer(repo, "missing")

            self.assertEqual(result.returncode, 1)
            self.assertEqual(
                result.stderr,
                "unknown skill(s): missing\navailable: sample\n",
            )

    def test_invalid_mode_exits_two(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            repo = self.make_repo(Path(tmp))
            result = self.run_installer(repo, "--mode", "invalid")

            self.assertEqual(result.returncode, 2)
            self.assertEqual(result.stderr, "invalid --mode: invalid\n")

    def test_copy_upgrade_and_rollback_preserve_external_state(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            first = self.make_repo(root / "release-one")
            second = self.make_repo(root / "release-two")
            for repo, version in ((first, "1"), (second, "2")):
                (repo / ".release-version").write_text(version)
                (repo / "skills/sample/payload").write_text(version)
            (first / "skills/sample/retired").write_text("old source file")
            source_bytes = [self.file_bytes(repo) for repo in (first, second)]
            target = root / "installed skills"
            external = root / "user state"
            external.mkdir()
            for name in ("auth.json", "config.toml", "review.txt"):
                (external / name).write_text("operator-owned fixture")
            external_bytes = self.file_bytes(external)
            sibling = target / "unselected"
            sibling.mkdir(parents=True)
            (sibling / "keep").write_text("unselected skill")

            def install(repo: Path, *options: str) -> subprocess.CompletedProcess[str]:
                result = self.run_installer(
                    repo, "--target", str(target), "--mode", "copy", *options, "sample"
                )
                self.assertEqual(result.returncode, 0, result.stderr)
                return result

            install(first)
            selected = target / "sample"
            self.assertFalse((selected / ".release-version").exists())
            (selected / "local-customization").write_text("replaceable installation state")
            installed = self.file_bytes(target)
            self.assertIn("exists, skipping", install(second).stderr)
            self.assertEqual(self.file_bytes(target), installed)
            preview = install(second, "--force", "--dry-run")
            self.assertIn("would copy sample", preview.stdout)
            self.assertEqual(self.file_bytes(target), installed)

            install(second, "--force")
            self.assertEqual(self.file_bytes(selected), self.file_bytes(second / "skills/sample"))
            self.assertFalse((selected / "retired").exists())
            self.assertFalse((selected / "local-customization").exists())
            install(first, "--force")
            self.assertEqual(self.file_bytes(selected), self.file_bytes(first / "skills/sample"))
            self.assertEqual((sibling / "keep").read_text(), "unselected skill")
            self.assertEqual(self.file_bytes(external), external_bytes)
            self.assertEqual([self.file_bytes(repo) for repo in (first, second)], source_bytes)

    def test_symlink_upgrade_rollback_and_mode_change_preserve_release_sources(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            first = self.make_repo(root / "release-one")
            second = self.make_repo(root / "release-two")
            for repo, version in ((first, "1"), (second, "2")):
                (repo / ".release-version").write_text(version)
                (repo / "skills/sample/payload").write_text(version)
            source_bytes = [self.file_bytes(repo) for repo in (first, second)]
            target = root / "installed skills"
            probe = root / "symlink-probe"
            try:
                probe.symlink_to(first, target_is_directory=True)
                probe.unlink()
            except OSError as error:
                if os.name == "nt":
                    self.skipTest(f"symlink creation unavailable: {error}")
                raise

            def install(repo: Path, *options: str) -> None:
                result = self.run_installer(repo, "--target", str(target), *options, "sample")
                self.assertEqual(result.returncode, 0, result.stderr)

            selected = target / "sample"
            install(first)
            self.assertEqual(selected.resolve(), (first / "skills/sample").resolve())
            install(second, "--force", "--dry-run")
            self.assertEqual(selected.resolve(), (first / "skills/sample").resolve())
            install(second, "--force")
            self.assertEqual(selected.resolve(), (second / "skills/sample").resolve())
            self.assertEqual((selected.resolve().parents[1] / ".release-version").read_text(), "2")
            install(second, "--force", "--mode", "copy")
            self.assertFalse(selected.is_symlink())
            self.assertEqual(self.file_bytes(selected), self.file_bytes(second / "skills/sample"))
            install(first, "--force")
            self.assertEqual(selected.resolve(), (first / "skills/sample").resolve())
            self.assertEqual([self.file_bytes(repo) for repo in (first, second)], source_bytes)

    def test_real_autoreview_copy_preserves_files_and_runs_from_another_directory(self) -> None:
        repo = SCRIPT.parent.parent
        source = repo / "skills/autoreview"
        source_bytes = self.file_bytes(source)
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            target = root / "installed skills"
            result = self.run_installer(repo, "--target", str(target), "--mode", "copy", "autoreview")
            self.assertEqual(result.returncode, 0, result.stderr)
            installed = target / "autoreview"
            self.assertEqual(self.file_bytes(installed), source_bytes)
            self.assertTrue((repo / ".release-version").is_file())
            self.assertFalse((installed / ".release-version").exists())
            self.assertTrue((installed / "scripts/autoreview.ps1").is_file())
            cwd = root / "separate project 雪"
            cwd.mkdir()
            for option, code in (("--help", 0), ("--version", 0), ("--unknown-option", 2)):
                with self.subTest(option=option):
                    result = subprocess.run(
                        [sys.executable, str(installed / "scripts/autoreview"), option],
                        cwd=cwd, capture_output=True, text=True, check=False,
                    )
                    self.assertEqual(result.returncode, code, result.stderr)
                    if option == "--version":
                        digest = hashlib.sha256((installed / "scripts/autoreview").read_bytes()).hexdigest()
                        self.assertEqual(result.stdout, f"autoreview source-sha256:{digest}\n")
                        self.assertEqual(result.stderr, "")
                    else:
                        self.assertIn("usage:", result.stdout + result.stderr)
                        if option == "--unknown-option":
                            self.assertIn("unrecognized arguments: --unknown-option", result.stderr)
            self.assertEqual(list(cwd.iterdir()), [])
            self.assertEqual(self.file_bytes(installed), source_bytes)
            self.assertEqual(self.file_bytes(source), source_bytes)


if __name__ == "__main__":
    unittest.main()
