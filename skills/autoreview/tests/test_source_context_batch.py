"""Committed evidence keeps every live fence without one Git process per path."""
from __future__ import annotations

import argparse
import contextlib
import os
from pathlib import Path
import runpy
import subprocess
import tempfile
import unittest
from unittest import mock


SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "autoreview"
fixture_git = runpy.run_path(str(SCRIPT.with_name("test-review-harness.py")))["fixture_git"]


class SourceContextBatchTests(unittest.TestCase):
    def setUp(self):
        self.helper = runpy.run_path(str(SCRIPT))

    def git(self, repo, *args):
        return fixture_git(repo, *args, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                           text=True, check=True).stdout.strip()

    @contextlib.contextmanager
    def repository(self, count=12, contents=None, object_format=None):
        with tempfile.TemporaryDirectory() as directory:
            repo = Path(directory)
            init = ["init", "-q"]
            if object_format:
                init.append(f"--object-format={object_format}")
            self.git(repo, *init)
            self.git(repo, "config", "user.name", "Autoreview Test")
            self.git(repo, "config", "user.email", "autoreview@example.invalid")
            contents = contents or {f"context-{n:03}.py": f"value = {n}\n".encode() for n in range(count)}
            paths = list(contents)
            for path, data in contents.items():
                (repo / path).parent.mkdir(parents=True, exist_ok=True)
                (repo / path).write_bytes(data)
            self.git(repo, "--literal-pathspecs", "add", "--", *paths)
            self.git(repo, "commit", "-qm", "committed contexts")
            yield repo, paths, self.git(repo, "rev-parse", "HEAD")

    def test_verification_batches_git_but_keeps_each_live_fingerprint(self):
        with self.repository() as (repo, paths, commit):
            records = [self.helper["capture_source_context"](repo, p, commit) for p in paths]
            verify = self.helper["verify_evidence"]
            git = mock.Mock(wraps=self.helper["git_bytes"])
            fingerprint = mock.Mock(wraps=self.helper["source_file_fingerprint"])
            with mock.patch.dict(verify.__globals__, {
                "git_bytes": git, "source_file_fingerprint": fingerprint,
            }):
                verify(repo, records)
            self.assertEqual(fingerprint.call_count, 2 * len(paths))
            self.assertLessEqual(git.call_count, 3,
                                 "one commit, one literal tree query and one blob batch suffice")

    def test_records_match_real_git_fields_with_literal_paths_and_bytes(self):
        contents = {"same.py": b"same\r\n", "copy.py": b"same\r\n", "empty.py": b"",
                    "space name.py": "café 🦊\r\nlast\t".encode(), "bracket[0].py": b"literal\n",
                    "-option.py": b"dash\n"}
        if os.name != "nt":
            contents.update({"line\nname.py": b"newline path\n", "line\r\nname.py": b"CRLF path\n",
                             "tab\tname.py": b"tab path\n",
                             ":(glob)pattern.py": b"colon path\n", "[glob]*.py": b"star\n"})
        with self.repository(contents=contents) as (repo, paths, _):
            self.git(repo, "update-index", "--chmod=+x", "copy.py", "empty.py")
            self.git(repo, "commit", "-qm", "executable modes")
            commit = self.git(repo, "rev-parse", "HEAD")
            expected = []
            for path in paths:
                oid = self.git(repo, "rev-parse", f"{commit}:{path}")
                raw = fixture_git(repo, "cat-file", "blob", oid, stdout=subprocess.PIPE,
                                  stderr=subprocess.PIPE, check=True).stdout
                self.assertEqual(raw, contents[path])
                mode = "100755" if path in {"copy.py", "empty.py"} else "100644"
                expected.append(self.helper["SourceContext"](
                    path, commit, self.helper["SourceVersion"](f"git:{oid}:{mode}", mode, raw.decode()),
                    self.helper["evidence_topology"](repo, path),
                    self.helper["source_file_fingerprint"](repo / path)))
            actual = self.helper["capture_source_contexts"](repo, [(p, commit) for p in paths])
            self.assertEqual(actual, expected)
            self.assertEqual(actual[0].source.content, actual[1].source.content)
            self.assertNotEqual(actual[0].source.identity, actual[1].source.identity)

    def test_sha256_empty_executable_and_multiple_frozen_commits(self):
        with self.repository(contents={"empty.py": b"", "body.py": b"first\n"},
                             object_format="sha256") as (repo, _, first):
            self.git(repo, "update-index", "--chmod=+x", "empty.py")
            (repo / "body.py").write_bytes(b"second\n")
            self.git(repo, "add", "body.py")
            self.git(repo, "commit", "-qm", "later source")
            second = self.git(repo, "rev-parse", "HEAD")
            records = self.helper["capture_source_contexts"](
                repo, [("body.py", first), ("body.py", second), ("empty.py", second)])
            self.assertEqual([r.source.content for r in records], ["first\n", "second\n", ""])
            self.assertTrue(all(len(r.commit) == 64 for r in records))
            self.assertTrue(records[-1].source.identity.endswith(":100755"))
            self.helper["verify_evidence"](repo, records)

    def test_aliases_and_roles_are_validated_before_deduplication(self):
        with self.repository(count=2) as (repo, paths, commit):
            capture = self.helper["capture_source_context_inputs"]
            fingerprint = mock.Mock(wraps=self.helper["source_file_fingerprint"])
            git = mock.Mock(wraps=self.helper["git_bytes"])
            with mock.patch.dict(capture.__globals__, {
                "source_file_fingerprint": fingerprint, "git_bytes": git,
            }):
                result = capture(argparse.Namespace(
                    source_context=[paths[0], "./" + paths[0], paths[1]],
                    source_context_file=[paths[0]]), repo,
                    self.helper["CapturedBundle"]("", set(), commit=commit),
                    self.helper["EvidenceInputs"]("instructions", [], []))
            self.assertEqual(fingerprint.call_count, 8)
            self.assertEqual(git.call_count, 3)
            self.assertEqual(len(result.files), 3)
            self.assertEqual(len(result.datasets), 2)
            self.assertEqual(result.prompt.count("value = 0"), 1)

    def test_large_context_set_chunks_only_literal_tree_arguments(self):
        with self.repository(count=1290) as (repo, paths, commit):
            capture = self.helper["capture_source_contexts"]
            git = mock.Mock(wraps=self.helper["git_bytes"])
            with mock.patch.dict(capture.__globals__, {"git_bytes": git}):
                records = capture(repo, [(p, commit) for p in paths])
            self.assertEqual(len(records), len(paths))
            self.assertLess(git.call_count, 20)
            trees = [c for c in git.call_args_list if "ls-tree" in c.args]
            self.assertGreater(len(trees), 1)
            self.assertTrue(all("--literal-pathspecs" in c.args and "--" in c.args for c in trees))
            self.assertTrue(all("-r" not in c.args and "--batch-all-objects" not in c.args
                                for c in git.call_args_list))

    def test_blob_stream_rejects_missing_reordered_truncated_and_extra_records(self):
        with self.repository(count=2) as (repo, paths, commit):
            oids = [self.git(repo, "rev-parse", f"{commit}:{p}") for p in paths]
            frames = [f"{oid} blob {len((repo / p).read_bytes())}\n".encode()
                      + (repo / p).read_bytes() + b"\n" for p, oid in zip(paths, oids)]
            good = b"".join(frames)
            cases = {"missing": oids[0].encode() + b" missing\n",
                     "reordered": frames[1] + frames[0], "truncated": good[:-2],
                     "trailing": good + b"x", "duplicate": good + frames[0],
                     "nonblob": good.replace(b" blob ", b" tree ", 1),
                     "negative": good.replace(b" blob 10\n", b" blob -1\n", 1),
                     "corrupt": good.replace(b"value = 0", b"value = x", 1)}
            capture = self.helper["capture_source_contexts"]
            original = self.helper["git_bytes"]
            for name, payload in cases.items():
                def git(repo, *args, **kwargs):
                    if args == ("cat-file", "--batch"):
                        return subprocess.CompletedProcess(args, 0, payload, b"")
                    return original(repo, *args, **kwargs)
                with self.subTest(name=name), mock.patch.dict(capture.__globals__, {"git_bytes": git}):
                    with self.assertRaises(SystemExit):
                        capture(repo, [(p, commit) for p in paths])

    def test_tree_results_cannot_expand_paths_or_read_manifest_supplied_objects(self):
        with self.repository(count=2) as (repo, paths, commit):
            capture = self.helper["capture_source_contexts"]
            original = self.helper["git_bytes"]
            unexpected = self.git(repo, "rev-parse", f"{commit}:{paths[1]}")
            payloads = [f"100644 blob {unexpected}\t{paths[1]}\0".encode(),
                        f"100644 blob {commit}\t{paths[0]}\0".encode(),
                        b"100644 blob malformed\tcontext-000.py\0", b"truncated"]
            for payload in payloads:
                def git(repo, *args, **kwargs):
                    if "ls-tree" in args:
                        return subprocess.CompletedProcess(args, 0, payload, b"")
                    return original(repo, *args, **kwargs)
                with self.subTest(payload=payload), mock.patch.dict(capture.__globals__, {"git_bytes": git}):
                    with self.assertRaises(SystemExit):
                        capture(repo, [(paths[0], commit)])

    def test_mutation_during_blob_read_keeps_full_fingerprint_and_topology_fences(self):
        for mutation in ("bytes", "mode", "leaf", "parent"):
            if mutation == "mode" and os.name == "nt":
                continue  # Windows does not expose POSIX executable-mode changes.
            with self.subTest(mutation=mutation), self.repository(contents={"src/body.py": b"first\n"}) as (repo, paths, commit):
                capture = self.helper["capture_source_contexts"]
                original = self.helper["read_source_context_blobs"]
                file = repo / paths[0]
                before = file.stat()
                def read(*args):
                    result = original(*args)
                    if mutation == "bytes":
                        file.write_bytes(b"other\n")
                        os.utime(file, ns=(before.st_atime_ns, before.st_mtime_ns))
                    elif mutation == "mode":
                        file.chmod(before.st_mode ^ 0o100)
                    elif mutation == "leaf":
                        replacement = repo / "replacement.py"
                        replacement.write_bytes(file.read_bytes())
                        replacement.replace(file)
                    else:
                        file.parent.rename(repo / "previous-src")
                        file.parent.mkdir()
                        (repo / "previous-src/body.py").rename(file)
                    return result
                with mock.patch.dict(capture.__globals__, {"read_source_context_blobs": read}):
                    with self.assertRaisesRegex(SystemExit, "changed while being captured"):
                        capture(repo, [(paths[0], commit)])

    def test_revalidation_never_reuses_an_earlier_pass(self):
        with self.repository(count=2) as (repo, paths, commit):
            records = self.helper["capture_source_contexts"](repo, [(p, commit) for p in paths])
            self.helper["verify_evidence"](repo, records)
            file = repo / paths[1]
            before = file.stat()
            file.write_bytes(file.read_bytes().replace(b"1", b"2"))
            os.utime(file, ns=(before.st_atime_ns, before.st_mtime_ns))
            with self.assertRaisesRegex(SystemExit, "evidence changed"):
                self.helper["verify_evidence"](repo, records)

    def test_all_pins_are_validated_before_git_reads(self):
        with self.repository(count=1) as (repo, paths, commit):
            capture = self.helper["capture_source_contexts"]
            for invalid in ("HEAD", commit.upper(), "0" * 39, "x" * 40):
                with self.subTest(pin=invalid), mock.patch.dict(capture.__globals__, {
                    "git_bytes": mock.Mock(side_effect=AssertionError("must not read Git")),
                }):
                    with self.assertRaisesRegex(SystemExit, "frozen reviewed commit"):
                        capture(repo, [(paths[0], commit), (paths[0], invalid)])

    def test_batch_preserves_binary_and_non_utf8_rejection(self):
        for content, message in ((b"binary\0body", "binary file"), (b"invalid\xff", "non-UTF-8")):
            with self.subTest(content=content), self.repository(contents={"body.py": content}) as (repo, paths, commit):
                with self.assertRaisesRegex(SystemExit, message):
                    self.helper["capture_source_contexts"](repo, [(paths[0], commit)])


if __name__ == "__main__":
    unittest.main()
