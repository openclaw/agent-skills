#!/usr/bin/env python3
"""Qualify exact source archives in an isolated Python environment, without inference."""
from __future__ import annotations

import argparse
import hashlib
import io
import json
import os
import platform
import shutil
import stat
import subprocess
import sys
import tarfile
import tempfile
import unittest
import zipfile
from pathlib import Path, PurePosixPath


ROOT = Path(__file__).resolve().parent.parent
_GIT_REPOSITORY_ENV = frozenset({
    # Git's local_repo_env inventory, plus namespace/discovery overrides.
    "GIT_ALTERNATE_OBJECT_DIRECTORIES", "GIT_CONFIG", "GIT_CONFIG_PARAMETERS",
    "GIT_CONFIG_COUNT", "GIT_OBJECT_DIRECTORY", "GIT_DIR", "GIT_WORK_TREE",
    "GIT_IMPLICIT_WORK_TREE", "GIT_GRAFT_FILE", "GIT_INDEX_FILE",
    "GIT_NO_REPLACE_OBJECTS", "GIT_REPLACE_REF_BASE", "GIT_PREFIX",
    "GIT_SHALLOW_FILE", "GIT_COMMON_DIR", "GIT_NAMESPACE",
    "GIT_CEILING_DIRECTORIES", "GIT_DISCOVERY_ACROSS_FILESYSTEM",
})


def _source_git(*arguments: str) -> bytes:
    # Token restriction can remove Git's Administrators ownership exception.
    # Trust only this script's selected checkout, for this command alone.
    environment = {key: value for key, value in os.environ.items()
                   if key.upper() not in _GIT_REPOSITORY_ENV
                   and not key.upper().startswith(("GIT_CONFIG_KEY_", "GIT_CONFIG_VALUE_"))}
    # Archive identity must describe the named commit's actual objects.
    return subprocess.check_output(
        ["git", "--no-replace-objects", "-c", f"safe.directory={ROOT}", *arguments],
        cwd=ROOT, env=environment,
    )


def tree(root: Path) -> dict[str, tuple[str, bytes | str | None]]:
    result = {}
    for path in root.rglob("*"):
        name = path.relative_to(root).as_posix()
        if path.is_symlink():
            result[name] = ("symlink", os.readlink(path))
        elif path.is_dir():
            result[name] = ("directory", None)
        elif path.is_file():
            result[name] = ("file", path.read_bytes())
        else:
            raise AssertionError(f"unexpected fixture entry: {name}")
    return result


class InstalledAutoreviewTests(unittest.TestCase):
    def test_source_commit_identity_keeps_its_raw_tree_with_replacement_refs(self) -> None:
        environment = {key: value for key, value in os.environ.items()
                       if not key.upper().startswith("GIT_")}
        environment.update(GIT_CONFIG_SYSTEM=os.devnull, GIT_CONFIG_NOSYSTEM="1",
                           GIT_CONFIG_GLOBAL=os.devnull, LC_ALL="C", LANG="C")
        with tempfile.TemporaryDirectory() as directory:
            repository = Path(directory) / "replacement source"
            repository.mkdir()

            def git(*arguments: str) -> bytes:
                return subprocess.check_output(["git", *arguments], cwd=repository,
                                               env=environment, stderr=subprocess.PIPE)

            git("init", "--quiet")
            source = repository / "source.txt"
            for content in ("original source\n", "replacement source\n"):
                source.write_text(content, encoding="utf-8")
                git("add", "source.txt")
                git("-c", "user.name=Fixture", "-c", "user.email=fixture@example.invalid",
                    "commit", "--quiet", "--no-gpg-sign", "--no-verify", "-m", content.strip())
                if content == "original source\n":
                    original = git("rev-parse", "HEAD").decode("ascii").strip()
                    original_tree = git("ls-tree", "-rz", original)
            replacement = git("rev-parse", "HEAD").decode("ascii").strip()
            replacement_tree = git("ls-tree", "-rz", replacement)
            self.assertNotEqual(original_tree, replacement_tree)
            git("update-ref", "HEAD", original)
            git("replace", original, replacement)
            # Replacements change object lookup, while HEAD still names A.
            self.assertEqual(git("rev-parse", "HEAD").decode("ascii").strip(), original)
            self.assertEqual(git("ls-tree", "-rz", original), replacement_tree)
            scripts = repository / "scripts"
            scripts.mkdir()
            copied = scripts / Path(__file__).name
            shutil.copyfile(__file__, copied)
            probe = (
                "import json, runpy, sys\n"
                "module = runpy.run_path(sys.argv[1])\n"
                "head = module['_source_git']('rev-parse', 'HEAD').decode('ascii').strip()\n"
                "entries = module['_source_git']('ls-tree', '-rz', head)\n"
                "print(json.dumps(dict(head=head, tree=entries.hex())))\n"
            )
            for inherited in ({}, {"GIT_NO_REPLACE_OBJECTS": "1"}):
                with self.subTest(caller_disables_replacement=bool(inherited)):
                    result = subprocess.run(
                        [sys.executable, "-I", "-S", "-B", "-X", "utf8=1", "-c", probe, str(copied)],
                        cwd=directory, env={**environment, **inherited},
                        capture_output=True, encoding="utf-8",
                    )
                    self.assertEqual(result.returncode, 0, result.stderr)
                    observed = json.loads(result.stdout)
                    self.assertEqual(observed["head"], original)
                    self.assertEqual(bytes.fromhex(observed["tree"]), original_tree)
            self.assertEqual(git("rev-parse", f"refs/replace/{original}").decode("ascii").strip(), replacement)

    def test_source_reads_ignore_another_repositorys_environment(self) -> None:
        environment = {key: value for key, value in os.environ.items()
                       if not key.upper().startswith("GIT_")}
        environment.update(GIT_CONFIG_SYSTEM=os.devnull, GIT_CONFIG_NOSYSTEM="1",
                           GIT_CONFIG_GLOBAL=os.devnull, LC_ALL="C", LANG="C")
        with tempfile.TemporaryDirectory() as directory:
            scratch = Path(directory)
            other = scratch / "other repository"
            other.mkdir()
            config = scratch / "external.gitconfig"
            config.write_text("[fixture]\n\tmarker = unchanged\n", encoding="utf-8")
            environment["GIT_CONFIG_GLOBAL"] = str(config)

            def git(*arguments: str) -> bytes:
                return subprocess.check_output(["git", *arguments], cwd=other, env=environment,
                                               stderr=subprocess.PIPE)

            git("init", "--quiet")
            (other / "foreign.txt").write_text("other source\n", encoding="utf-8")
            git("add", "foreign.txt")
            git("-c", "user.name=Fixture", "-c", "user.email=fixture@example.invalid",
                "commit", "--quiet", "--no-gpg-sign", "--no-verify", "-m", "foreign source")
            foreign_head = git("rev-parse", "HEAD")
            config_before = config.read_bytes()
            repo_config_before = (other / ".git/config").read_bytes()
            selected = ["git", "--no-replace-objects", "-c", f"safe.directory={ROOT}"]
            head = subprocess.check_output([*selected, "rev-parse", "HEAD"], cwd=ROOT,
                                           env=environment)
            self.assertNotEqual(head, foreign_head)
            probe = (
                "import runpy, sys\n"
                "module = runpy.run_path(sys.argv[1])\n"
                "sys.stdout.buffer.write(module['_source_git'](*sys.argv[2:]))\n"
            )
            conflicting = {**environment, "GIT_DIR": str(other / ".git"),
                           "GIT_WORK_TREE": str(other), "GIT_COMMON_DIR": str(other / ".git"),
                           "GIT_OBJECT_DIRECTORY": str(other / ".git/objects"),
                           "GIT_INDEX_FILE": str(other / ".git/index")}
            # Establish that the inherited overrides really select the foreign
            # source before checking the two supported metadata reads.
            self.assertEqual(subprocess.check_output(["git", "rev-parse", "HEAD"],
                                                     cwd=ROOT, env=conflicting), foreign_head)
            for arguments in (("rev-parse", "HEAD"), ("ls-tree", "-rz", head.decode("ascii").strip())):
                with self.subTest(command=arguments[0]):
                    expected = subprocess.check_output([*selected, *arguments], cwd=ROOT,
                                                       env=environment)
                    result = subprocess.run(
                        [sys.executable, "-I", "-S", "-B", "-c", probe,
                         str(Path(__file__).resolve()), *arguments],
                        cwd=other, env=conflicting, capture_output=True,
                    )
                    self.assertEqual(result.returncode, 0, result.stderr.decode("utf-8", "replace"))
                    self.assertEqual(result.stdout, expected)
            self.assertEqual(config.read_bytes(), config_before)
            self.assertEqual((other / ".git/config").read_bytes(), repo_config_before)
            self.assertEqual(git("rev-parse", "HEAD"), foreign_head)

    def test_source_reads_remain_scoped_when_git_rejects_ownership(self) -> None:
        # Git's own ownership regression facility exercises its real rejection
        # path without changing checkout ownership or the operator's config.
        environment = {key: value for key, value in os.environ.items()
                       if not key.upper().startswith("GIT_")}
        environment.update(GIT_CONFIG_SYSTEM=os.devnull, GIT_CONFIG_GLOBAL=os.devnull,
                           GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_COUNT="0",
                           GIT_TEST_ASSUME_DIFFERENT_OWNER="1", LC_ALL="C", LANG="C")
        command = ["git", "rev-parse", "HEAD"]
        rejected = subprocess.run(command, cwd=ROOT, env=environment, capture_output=True)
        if rejected.returncode == 0:
            self.skipTest("installed Git lacks the forced ownership rejection facility")
        self.assertIn(b"dubious ownership", rejected.stderr)
        probe = (
            "import runpy, sys\n"
            "module = runpy.run_path(sys.argv[1])\n"
            "sys.stdout.buffer.write(module['_source_git'](*sys.argv[2:]))\n"
        )
        head = _source_git("rev-parse", "HEAD").decode("ascii").strip()
        for arguments in (("rev-parse", "HEAD"), ("ls-tree", "-rz", head)):
            with self.subTest(command=arguments[0]):
                result = subprocess.run(
                    [sys.executable, "-I", "-S", "-B", "-c", probe,
                     str(Path(__file__).resolve()), *arguments],
                    cwd=ROOT, env=environment, capture_output=True,
                )
                self.assertEqual(result.returncode, 0, result.stderr.decode("utf-8", "replace"))
                self.assertEqual(result.stdout, _source_git(*arguments))
        # The two reads must not persist an exception for subsequent commands.
        rejected = subprocess.run(command, cwd=ROOT, env=environment, capture_output=True)
        self.assertNotEqual(rejected.returncode, 0)
        self.assertIn(b"dubious ownership", rejected.stderr)

    def test_exact_archives_and_installed_entrypoints(self) -> None:
        head = _source_git("rev-parse", "HEAD").decode("ascii").strip()
        entries = _source_git("ls-tree", "-rz", head)
        expected = {}
        for entry in entries.split(b"\0"):
            if entry:
                metadata, path = entry.split(b"\t", 1)
                mode, kind, oid = metadata.split()
                self.assertEqual(kind, b"blob")
                self.assertIn(mode, (b"100644", b"100755", b"120000"))
                expected[path.decode()] = (mode == b"120000", oid.decode())

        for filename in ("source.tar.gz", "source.zip"):
            with (self.subTest(archive=filename), tempfile.TemporaryDirectory() as tmp,
                  tempfile.TemporaryDirectory() as runtime_tmp):
                scratch = Path(tmp).resolve()
                source = scratch / "source"
                archive_path = OPTIONS.archives / filename
                archive_bytes = archive_path.read_bytes()
                if filename.endswith(".zip"):
                    with zipfile.ZipFile(io.BytesIO(archive_bytes)) as archive:
                        members = [(m.filename, stat.S_ISLNK(m.external_attr >> 16), archive.read(m))
                                   for m in archive.infolist()
                                   if not m.is_dir()]
                else:
                    with tarfile.open(fileobj=io.BytesIO(archive_bytes)) as archive:
                        members = []
                        for member in archive:
                            if member.isdir():
                                continue
                            if member.issym():
                                members.append((member.name, True, member.linkname.encode("utf-8")))
                            else:
                                self.assertTrue(member.isfile(), member.name)
                                members.append((member.name, False, archive.extractfile(member).read()))
                content = {}
                links = set()
                prefixes = set()
                for name, linked, data in members:
                    path = PurePosixPath(name)
                    self.assertFalse(path.is_absolute())
                    self.assertNotIn("..", path.parts)
                    self.assertGreater(len(path.parts), 1)
                    prefixes.add(path.parts[0])
                    relative = PurePosixPath(*path.parts[1:]).as_posix()
                    self.assertNotIn(relative, content)
                    self.assertNotIn("\\", relative)
                    content[relative] = data
                    if linked:
                        links.add(relative)
                self.assertEqual(len(prefixes), 1)
                self.assertEqual(set(content), set(expected))
                skill_dirs = {path.parent for name in content if (path := PurePosixPath(name)).name == "SKILL.md"
                              and len(path.parts) == 3 and path.parts[0] == "skills"}
                self.assertEqual(links, {str(skill / "assets/openclaw.png") for skill in skill_dirs})
                required_marketplace_files = {
                    ".agents/plugins/marketplace.json",
                    ".claude-plugin/marketplace.json",
                    ".claude-plugin/plugin.json",
                    "assets/openclaw.png",
                    "plugin.json",
                }
                self.assertFalse(required_marketplace_files - content.keys())
                for skill in skill_dirs:
                    self.assertEqual(content[str(skill / "assets/openclaw.png")], b"icon.png")
                    self.assertEqual(content[str(skill / "assets/icon.png")], content["assets/openclaw.png"])
                for name, data in content.items():
                    oid = hashlib.sha1(b"blob " + str(len(data)).encode() + b"\0" + data).hexdigest()
                    self.assertEqual((name in links, oid), expected[name], name)
                    destination = source / name
                    destination.parent.mkdir(parents=True, exist_ok=True)
                    destination.write_bytes(data)

                user = scratch / "user"
                user.mkdir()
                for name in ("auth.json", "config.toml", "report.json"):
                    (user / name).write_text("external fixture\n", encoding="utf-8")
                cwd = scratch / "target with spaces 雪"
                cwd.mkdir()
                env = {name: value for name, value in os.environ.items()
                       if name.upper() in {"PATH", "SYSTEMROOT", "WINDIR", "COMSPEC", "PATHEXT", "TEMP", "TMP", "LANG"}}
                env.update(HOME=str(user), USERPROFILE=str(user), CODEX_HOME=str(user),
                           PYTHONDONTWRITEBYTECODE="1")
                if os.name == "nt":
                    # PowerShell owns writable profile/cache state separately from
                    # the source, install, target, and operator-state proof trees.
                    profile = Path(runtime_tmp).resolve()
                    roaming = profile / "AppData/Roaming"
                    local = profile / "AppData/Local"
                    roaming.mkdir(parents=True)
                    local.mkdir(parents=True)
                    env.update(HOME=str(profile), USERPROFILE=str(profile),
                               APPDATA=str(roaming), LOCALAPPDATA=str(local))
                env.pop("PYTHONPATH", None)

                def run(args: list[str], status: int = 0, stage: str = "install") -> subprocess.CompletedProcess[str]:
                    print(f"installed-source {filename}: {stage}", flush=True)
                    try:
                        result = subprocess.run(args, cwd=cwd, env=env, text=True,
                                                stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                                stderr=subprocess.PIPE, timeout=30)
                    except subprocess.TimeoutExpired as error:
                        self.fail(f"{stage} timed out: stdout={error.stdout!r}; stderr={error.stderr!r}")
                    self.assertEqual(result.returncode, status, result.stdout + result.stderr)
                    return result

                installed_root = scratch / "shared skills"
                run(["node", str(source / "scripts/install-skills.cjs"),
                     "--target", str(installed_root),
                     "--mode", "copy", "autoreview"])
                installed = installed_root / "autoreview"
                self.assertEqual(tree(installed), tree(source / "skills/autoreview"))
                before = tree(scratch)
                helper = installed / "scripts/autoreview"
                if os.name == "nt":
                    powershell = shutil.which("powershell") or shutil.which("pwsh")
                    self.assertIsNotNone(powershell, "native PowerShell is required for this platform proof")
                    # The real launcher must choose the isolated proof interpreter,
                    # not a host py.exe that silently escapes the dependency matrix.
                    env["PATH"] = str(Path(sys.executable).parent)
                    for candidate in ("py", "python3"):
                        self.assertIsNone(shutil.which(candidate, path=env["PATH"]))
                    selected = run([powershell, "-NoProfile", "-NonInteractive", "-Command",
                                    "[Console]::Error.WriteLine('python-discovery'); "
                                    "$python = (Get-Command python -CommandType Application).Source; "
                                    "[Console]::Error.WriteLine('python-invocation'); "
                                    "& $python -c 'import sys; print(sys.executable)'"
                                    ], stage="PowerShell interpreter witness").stdout.strip()
                    self.assertEqual(Path(selected).resolve(), Path(sys.executable).resolve())
                    launch = [powershell, "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-File",
                              str(helper.with_suffix(".ps1"))]
                else:
                    launch = [sys.executable, "-B", str(helper)]
                self.assertIn("usage:", run([*launch, "--help"], stage="installed help").stdout.lower())
                version = run([*launch, "--version"], stage="installed helper identity")
                digest = hashlib.sha256(helper.read_bytes()).hexdigest()
                self.assertEqual(version.stdout, f"autoreview source-sha256:{digest}\n")
                self.assertEqual(version.stderr, "")
                self.assertIn("unrecognized arguments: --unknown-option",
                              run([*launch, "--unknown-option"], 2, stage="installed unknown option").stderr)
                self.assertEqual(tree(scratch), before)

                # Import the copied helper in a fresh interpreter: exercise real optional
                # imports and decoders, never the model runner or an import mock.
                probe = r'''
import base64, importlib.util, json, runpy, sys
from pathlib import Path
helper, config, extras = sys.argv[1:]
assert (importlib.util.find_spec("PIL") is not None) == (extras == "present")
native = runpy.run_path(helper)
Path(config).write_text('[route]\nname = "fixture 雪"\nretries = 2\n', encoding="utf-8")
result = native["load_codex_auth_config"](Path(config), strict=True)
assert result == {"route": {"name": "fixture 雪", "retries": 2}}, result
assert "tomllib" in sys.modules
png = base64.b64decode("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII=")
try:
    media_type = native["image_media_type"]("fixture.png", png)
except SystemExit as error:
    assert extras == "absent", str(error)
    assert "requires Pillow" in str(error)
    image = "unavailable"
else:
    assert extras == "present" and media_type == "image/png", media_type
    image = media_type
print(json.dumps({"parser": "tomllib", "image": image}))
'''
                config = scratch / "operator-fixture.toml"
                result = run([sys.executable, "-I", "-B", "-c", probe,
                              str(helper), str(config), OPTIONS.extras], stage="installed optional dependencies")
                config.unlink()
                self.assertEqual(tree(scratch), before)
                print(json.dumps({"archive": filename, "sha256": hashlib.sha256(archive_bytes).hexdigest(),
                                  "head": head, "files": len(content), "python": platform.python_version(),
                                  "os": platform.system(), "arch": platform.machine(),
                                  "extras": OPTIONS.extras, "optional": json.loads(result.stdout)}), flush=True)


if __name__ == "__main__":
    import runpy

    scripts = Path(__file__).resolve().parent
    bootstrap = runpy.run_path(str(scripts / "windows_test_process.py"))
    status = bootstrap["ensure_windows_test_process"](
        sys.argv[0], sys.argv[1:], parent_check=[
            sys.executable, "-u", "-I", "-S", "-B", "-X", "utf8=1",
            str(scripts / "windows-test-process.test.py"), "--native-parent",
        ],
    )
    if status is not None:
        bootstrap["exit_test_process"](status)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--archives", required=True)
    parser.add_argument("--extras", choices=("absent", "present"), required=True)
    OPTIONS = parser.parse_args()
    if not OPTIONS.archives.strip():
        parser.error("--archives requires a nonblank directory")
    OPTIONS.archives = Path(OPTIONS.archives)
    unittest.main(argv=[sys.argv[0]], verbosity=2)
