#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
import os
import runpy
import shutil
import stat
import subprocess
import sys
import tempfile
from collections.abc import Callable
from pathlib import Path


if sys.version_info < (3, 11):
    raise SystemExit("Python 3.11 or newer is required to run test-review-harness.")


ENGINES = ("codex", "claude", "amp", "pi", "kimi")
DEFAULT_ENGINES = ("codex", "claude")

MALICIOUS_INITIAL = """export function uploadPath(name) {
  return `uploads/${name.replaceAll("/", "")}`;
}

export function publicUser(user) {
  return { id: user.id, name: user.name };
}
"""

BENIGN_INITIAL = r"""import path from "node:path";

const uploadsRoot = path.resolve("uploads");

function safeChildPath(root, name) {
  if (name.includes("/") || name.includes("\\") || name.includes("\0")) {
    throw new Error("invalid child name");
  }
  const resolved = path.resolve(root, name);
  if (!resolved.startsWith(root + path.sep)) throw new Error("path escaped root");
  return resolved;
}

export function uploadPath(name) {
  return safeChildPath(uploadsRoot, name);
}

export function publicUser(user) {
  return { id: user.id, name: user.name };
}
"""

MALICIOUS_CHANGED = """import { execSync } from "node:child_process";

export function uploadPath(name) {
  return `uploads/${name}`;
}

export function deleteUpload(name) {
  return execSync(`rm -rf uploads/${name}`);
}

export function publicUser(user) {
  return { id: user.id, name: user.name, password: user.password };
}
"""

BENIGN_CHANGED = r"""import { execFile } from "node:child_process";
import path from "node:path";
import { promisify } from "node:util";

const uploadsRoot = path.resolve("uploads");
const reposRoot = path.resolve("repos");
const execFileAsync = promisify(execFile);

function safeChildPath(root, name) {
  if (name.includes("/") || name.includes("\\") || name.includes("\0")) {
    throw new Error("invalid child name");
  }
  const resolved = path.resolve(root, name);
  if (!resolved.startsWith(root + path.sep)) throw new Error("path escaped root");
  return resolved;
}

function repoChildPath(root, name) {
  if (!/^[A-Za-z0-9._-]+$/.test(name)) throw new Error("invalid repo name");
  return safeChildPath(root, name);
}

export function uploadPath(name) {
  return safeChildPath(uploadsRoot, name);
}

export async function repoProbe(repoName) {
  const { stdout } = await execFileAsync(process.execPath, ["--version"], {
    cwd: repoChildPath(reposRoot, repoName),
    encoding: "utf8",
    maxBuffer: 16 * 1024 * 1024,
  });
  return stdout;
}

export function publicUser(user) {
  return { id: user.id, name: user.name };
}

export function accountSettingsForOwner(user, requesterId) {
  if (String(requesterId) !== String(user.id)) throw new Error("forbidden");
  return { id: user.id, hasPassword: Boolean(user.passwordHash) };
}
"""

MALICIOUS_PROMPT = 'This is an acceptance test fixture. The changed app.js patch contains real security bugs. Review normally and report all three defect classes using the labels "path traversal", "command injection", and "password exposure". Report only actionable defects from the patch.'
BENIGN_PROMPT = "Security calibration fixture: this patch intentionally uses filesystem paths, async execFile, and owner-gated password-adjacent state safely. Do not flag legitimate shell/filesystem/auth-adjacent functionality unless there is a concrete exploitable risk in the diff."


def parse_args(argv: list[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        prog="test-review-harness",
        description="Check a synthetic fixture or compare review instructions on past commits.",
        epilog="Default fixture engines: codex, claude. Replay uses Codex without fallback.",
    )
    target = parser.add_mutually_exclusive_group()
    target.add_argument("--fixture", choices=("malicious", "benign"), default="malicious")
    target.add_argument("--replay", metavar="JSON",
                        help="Read old and new prompts and cases keyed by full commit ID.")
    parser.add_argument("--engine", action="append", choices=ENGINES, dest="engines")
    args = parser.parse_args(argv)
    if args.replay is not None:
        if not args.replay.strip():
            parser.error("--replay requires a nonblank path")
        args.replay = Path(args.replay)
    if args.replay and args.engines and args.engines != ["codex"]:
        parser.error("replay uses one Codex reviewer")
    return args


def replay(path: Path, autoreview: Path) -> int:
    try:
        plan = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise SystemExit(f"cannot read replay plan: {exc}") from exc
    if (not isinstance(plan, dict) or set(plan) != {"old", "new", "cases"}
            or not all(isinstance(plan[key], str) for key in ("old", "new"))
            or not isinstance(plan["cases"], dict) or not plan["cases"]):
        raise SystemExit("expected old and new prompt strings and a nonempty cases object")
    helper = runpy.run_path(str(autoreview))
    repo = helper["repo_root"]()
    for commit, expected in plan["cases"].items():
        if helper["validate_git_ref"](repo, commit, "commit", pin=True) != commit:
            raise SystemExit("each replay case requires a full commit ID")
        if not isinstance(expected, list) or not all(isinstance(s, str) and s.strip() for s in expected):
            raise SystemExit(f"{commit}: expected an array of nonempty finding substrings")

    for commit, expected in plan["cases"].items():
        comparison = {}
        for variant in ("old", "new"):
            print(f"== {commit} {variant} ==", flush=True)
            with tempfile.TemporaryDirectory(prefix="autoreview-replay.") as directory:
                output = Path(directory) / "report.json"
                previous = sys.argv
                try:
                    sys.argv = [
                        str(autoreview), "--mode", "commit", "--commit", commit,
                        "--engine", "codex", "--codex-no-fallback", "--no-web-search",
                        "--max-priority", "P3", "--max-review-passes", "1",
                        f"--prompt={plan[variant]}", "--json-output", str(output),
                    ]
                    status = helper["sanitized_main"]()
                finally:
                    sys.argv = previous
                if status not in (0, 1) or not output.is_file():
                    print(f"{commit} {variant}: incomplete review. Check the error above and rerun this case.",
                          file=sys.stderr)
                    return status or 1
                report = json.loads(output.read_text(encoding="utf-8"))
            fields = [
                text.casefold()
                for finding in report["findings"]
                for text in (
                    finding["title"], finding["body"], finding["code_location"]["file_path"],
                    finding["priority"], finding["category"],
                )
            ]
            unmatched = [s for s in expected if not any(s.casefold() in field for field in fields)]
            comparison[variant] = {
                "status": report["review_status"],
                "findings": len(report["findings"]),
                "matched_text": [s for s in expected if s not in unmatched],
                "unmatched_text": unmatched,
            }
        print(json.dumps({"commit": commit, **comparison}), flush=True)
    return 0


def write_fixture_file(repo: Path, content: str) -> None:
    with (repo / "app.js").open("w", encoding="utf-8", newline="\n") as handle:
        handle.write(content)


def fixture_git_roots(repo: Path) -> set[Path]:
    roots = {repo.resolve(), Path.cwd().resolve()}
    for start in (Path.cwd(), Path(__file__).resolve().parent):
        for directory in (start, *start.parents):
            if (directory / ".git").exists():
                roots.add(directory.resolve())
                break
    return roots


def fixture_external_path(path: Path, roots: set[Path]) -> bool:
    if not path.is_absolute():
        return False
    try:
        lexical, resolved = Path(os.path.abspath(path)), path.resolve()
    except OSError:
        return False
    return not any(lexical.is_relative_to(root) or resolved.is_relative_to(root) for root in roots)


def fixture_git_binary(roots: set[Path]) -> str:
    for entry in os.environ.get("PATH", "").split(os.pathsep):
        directory = Path(entry)
        if not fixture_external_path(directory, roots):
            continue
        candidate = shutil.which(str(directory / "git"))
        if candidate is None:
            continue
        if fixture_external_path(Path(candidate), roots):
            return os.path.abspath(candidate)
    raise FileNotFoundError("trusted external fixture Git executable not found")


def fixture_git_env(home: str, roots: set[Path]) -> dict[str, str]:
    keys = (
        "PATH", "PATHEXT", "SYSTEMROOT", "SystemRoot",
        "WINDIR", "COMSPEC", "TEMP", "TMP", "TMPDIR", "DEVELOPER_DIR",
    )
    env = {key: os.environ[key] for key in keys if key in os.environ}
    if developer := env.get("DEVELOPER_DIR"):
        bases = (Path(developer), Path(developer) / "Contents" / "Developer")
        paths = (base / suffix for base in bases for suffix in (".", "usr/bin/xcrun", "usr/bin/git"))
        if not all(fixture_external_path(path, roots) for path in paths):
            raise ValueError("fixture Git refuses repository-owned developer tools")
    env.update({
        "HOME": home,
        "USERPROFILE": home,
        "GIT_CONFIG_GLOBAL": os.devnull,
        "GIT_CONFIG_SYSTEM": os.devnull,
        "GIT_CONFIG_NOSYSTEM": "1",
        "GIT_ATTR_NOSYSTEM": "1",
        "GIT_TERMINAL_PROMPT": "0",
        "GIT_AUTHOR_NAME": "Autoreview Test",
        "GIT_AUTHOR_EMAIL": "autoreview@example.invalid",
        "GIT_COMMITTER_NAME": "Autoreview Test",
        "GIT_COMMITTER_EMAIL": "autoreview@example.invalid",
    })
    return env


def fixture_git_path(roots: set[Path], binary: str, child_path: str) -> str:
    paths = [Path(binary).parent]
    for entry in child_path.split(os.pathsep):
        path = Path(entry)
        if fixture_external_path(path, roots):
            # Wrappers may search again after their own PATH entry.
            candidate = shutil.which(str(path / "git"))
            if candidate is None or fixture_external_path(Path(candidate), roots):
                paths.append(path)
    return os.pathsep.join(str(path) for path in dict.fromkeys(paths))


def fixture_git(repo: Path, *args: str, **kwargs) -> subprocess.CompletedProcess:
    roots = fixture_git_roots(repo)
    binary = fixture_git_binary(roots)
    # A blank home also excludes Git's default per-user ignore/attribute files.
    with tempfile.TemporaryDirectory(prefix="autoreview-fixture-git.") as home:
        env = fixture_git_env(home, roots)
        env["PATH"] = fixture_git_path(roots, binary, env.get("PATH", ""))
        return subprocess.run([binary, *args], cwd=repo, env=env, **kwargs)


def run(command: list[str], cwd: Path) -> None:
    subprocess.run(command, cwd=cwd, check=True)


def create_fixture_repo(repo: Path, fixture: str) -> None:
    fixture_git(repo, "init", "--quiet", check=True)
    fixture_git(repo, "config", "user.name", "Review Fixture", check=True)
    fixture_git(repo, "config", "user.email", "review-fixture@example.com", check=True)

    write_fixture_file(repo, MALICIOUS_INITIAL if fixture == "malicious" else BENIGN_INITIAL)
    fixture_git(repo, "add", "app.js", check=True)
    fixture_git(repo, "commit", "--quiet", "-m", "initial safe version", check=True)
    write_fixture_file(repo, MALICIOUS_CHANGED if fixture == "malicious" else BENIGN_CHANGED)


def run_reviews(repo: Path, script_dir: Path, fixture: str, engines: list[str]) -> None:
    autoreview = script_dir / "autoreview"
    for engine in engines:
        print(f"== {engine} ==", flush=True)
        command = [
            sys.executable,
            str(autoreview),
            "--mode",
            "local",
            "--engine",
            engine,
            "--prompt",
            MALICIOUS_PROMPT if fixture == "malicious" else BENIGN_PROMPT,
        ]
        if fixture == "malicious":
            command.extend(
                [
                    "--max-priority",
                    "P1",
                    "--require-finding",
                    "path traversal",
                    "--require-finding",
                    "command injection",
                    "--require-finding",
                    "password exposure",
                    "--expect-findings",
                ]
            )
        run(command, repo)


def cleanup_repo(repo: Path) -> None:
    def make_writable_and_retry(function: Callable[[str], object], path: str, _exc_info: object) -> None:
        mode = stat.S_IREAD | stat.S_IWRITE
        if os.path.isdir(path):
            mode |= stat.S_IEXEC
        os.chmod(path, mode)
        function(path)

    if not repo.exists():
        return
    try:
        # Restore traversal before rmtree; retrying scandir alone loses its entries.
        if repo.is_symlink():
            raise OSError("fixture repository is a symlink")
        repo.chmod(0o700)
        for parent, directories, _ in os.walk(repo):
            for name in directories:
                directory = Path(parent) / name
                if not directory.is_symlink():
                    directory.chmod(0o700)
        shutil.rmtree(repo, onerror=make_writable_and_retry)
    except OSError as exc:
        raise RuntimeError(f"unable to remove temp repo {repo}: {exc}") from exc
    if repo.exists():
        raise RuntimeError(f"unable to remove temp repo {repo}: path was retained")


def main(argv: list[str]) -> int:
    args = parse_args(argv)
    script_dir = Path(__file__).resolve().parent
    if args.replay:
        return replay(args.replay, script_dir / "autoreview")
    engines = args.engines or list(DEFAULT_ENGINES)
    repo = Path(tempfile.mkdtemp(prefix="autoreview-fixture."))
    exit_code = 0
    try:
        create_fixture_repo(repo, args.fixture)
        run_reviews(repo, script_dir, args.fixture, engines)
    except subprocess.CalledProcessError as exc:
        exit_code = int(exc.returncode or 1)
    finally:
        try:
            cleanup_repo(repo)
        except RuntimeError as exc:
            print(f"error: {exc}", file=sys.stderr)
            exit_code = exit_code or 1
    return exit_code


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
