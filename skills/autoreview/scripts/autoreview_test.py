#!/usr/bin/env python3
from __future__ import annotations

import argparse
import base64
import concurrent.futures
import contextlib
import copy
import hashlib
import importlib.util
import io
import itertools
import json
import os
import runpy
import socket
import stat
import subprocess
import sys
import tempfile
import time
import unittest
from importlib.machinery import SourceFileLoader
from pathlib import Path
from unittest import mock


SCRIPT_PATH = Path(__file__).with_name("autoreview")
fixture_git = runpy.run_path(str(SCRIPT_PATH.with_name("test-review-harness.py")))["fixture_git"]
LOADER = SourceFileLoader("autoreview_module", str(SCRIPT_PATH))
SPEC = importlib.util.spec_from_loader(LOADER.name, LOADER)
assert SPEC is not None
AUTOREVIEW = importlib.util.module_from_spec(SPEC)
LOADER.exec_module(AUTOREVIEW)


FINAL_REPORT = {
    "findings": [],
    "overall_correctness": "patch is correct",
    "overall_explanation": "clean",
    "overall_confidence": 0.9,
}

DRAFT_REPORT = {
    "findings": [
        {
            "title": "Draft finding",
            "body": "draft",
            "priority": "P3",
            "confidence": 0.2,
            "category": "maintainability",
            "code_location": {"file_path": "draft.js", "line": 1},
        }
    ],
    "overall_correctness": "patch is incorrect",
    "overall_explanation": "draft",
    "overall_confidence": 0.2,
}


def write_executable(path: Path, text: str) -> Path:
    path.write_text(text, encoding="utf-8")
    path.chmod(0o755)
    if os.name != "nt":
        return path
    wrapper = path.with_name(f"{path.name}.cmd")
    wrapper.write_text(f'@echo off\r\n"{sys.executable}" "{path}" %*\r\n', encoding="utf-8")
    return wrapper


class AutoreviewVersionTests(unittest.TestCase):
    def test_unused_engine_environment_does_not_block_explicit_selection(self):
        with mock.patch.dict(os.environ, {"CLAUDE_BIN": "", "CODEX_BIN": "custom-codex"}), \
                mock.patch.object(sys, "argv", ["autoreview", "--engine", "codex"]):
            self.assertEqual(AUTOREVIEW.parse_args().codex_bin, "custom-codex")
        with mock.patch.dict(os.environ, {"CLAUDE_BIN": "  "}), \
                mock.patch.object(sys, "argv", ["autoreview", "--engine", "claude"]), \
                contextlib.redirect_stderr(io.StringIO()) as errors, self.assertRaises(SystemExit):
            AUTOREVIEW.parse_args()
        self.assertIn("CLAUDE_BIN", errors.getvalue())

    def test_empty_scope_arguments_fail_before_target_selection(self):
        for flag in ("--base", "--commit", "--review-batches", "--source-context", "--dataset", "--output"):
            for values in ([], [""], [" \t"]):
                with self.subTest(flag=flag, values=values), \
                        mock.patch.object(sys, "argv", ["autoreview", flag, *values]), \
                        contextlib.redirect_stderr(io.StringIO()) as errors, \
                        self.assertRaises(SystemExit) as caught:
                    AUTOREVIEW.parse_args()
                self.assertEqual(caught.exception.code, 2)
                self.assertIn(flag, errors.getvalue())

    def test_version_ignores_typed_review_environment_defaults(self) -> None:
        expected = "autoreview source-sha256:" + hashlib.sha256(SCRIPT_PATH.read_bytes()).hexdigest() + "\n"
        for name in ("AUTOREVIEW_MAX_REVIEW_PASSES", "AUTOREVIEW_ENGINE_TIMEOUT_SECONDS"):
            for value in ("0", "invalid"):
                with self.subTest(name=name, value=value):
                    stdout, stderr = io.StringIO(), io.StringIO()
                    with mock.patch.object(sys, "argv", ["autoreview", "--version"]), \
                            mock.patch.dict(os.environ, {name: value}), \
                            contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
                        with self.assertRaises(SystemExit) as caught:
                            AUTOREVIEW.main_impl()
                    self.assertEqual(caught.exception.code, 0, stderr.getvalue())
                    self.assertEqual(stdout.getvalue(), expected)
                    self.assertEqual(stderr.getvalue(), "")

    def test_version_exits_before_review_preparation(self) -> None:
        stdout = io.StringIO()
        expected = hashlib.sha256(SCRIPT_PATH.read_bytes()).hexdigest()
        with contextlib.ExitStack() as stack:
            stack.enter_context(mock.patch.object(sys, "argv", ["autoreview", "--version"]))
            stack.enter_context(mock.patch.dict(os.environ, {
                "AUTOREVIEW_ENGINE": "invalid", "AUTOREVIEW_MAX_PRIORITY": "invalid",
            }))
            stack.enter_context(contextlib.redirect_stdout(stdout))
            for name in ("main_with_args", "preflight_git", "reviewer_args", "EngineStage"):
                stack.enter_context(mock.patch.object(
                    AUTOREVIEW, name, side_effect=AssertionError(f"unexpected {name}"),
                ))
            with self.assertRaises(SystemExit) as caught:
                AUTOREVIEW.main_impl()
        self.assertEqual(caught.exception.code, 0)
        self.assertEqual(stdout.getvalue(), f"autoreview source-sha256:{expected}\n")

    def test_unreadable_version_source_fails_without_a_fingerprint(self) -> None:
        stdout, stderr = io.StringIO(), io.StringIO()
        with mock.patch.object(sys, "argv", ["autoreview", "--version"]), \
                mock.patch.object(Path, "read_bytes", side_effect=OSError("fixture unreadable")), \
                contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
            with self.assertRaises(SystemExit) as caught:
                AUTOREVIEW.main_impl()
        self.assertEqual(caught.exception.code, 1)
        self.assertEqual(stdout.getvalue(), "")
        self.assertIn("cannot read source for --version", stderr.getvalue())

    def test_installed_version_identifies_executed_helper_without_side_effects(self) -> None:
        repo = SCRIPT_PATH.resolve().parents[3]
        with tempfile.TemporaryDirectory(prefix="autoreview-version.") as temporary:
            root = Path(temporary)
            cwd = root / "outside checkout with spaces 雪"
            cwd.mkdir()
            operator = root / "operator"
            operator.mkdir()
            outputs = [operator / name for name in ("human.txt", "report.json", "status.json")]
            for path in [*outputs, operator / "config.toml", operator / "auth.json"]:
                path.write_text("preserved fixture\n", encoding="utf-8")

            def install(mode):
                target = root / mode
                result = subprocess.run([
                    "node", str(repo / "scripts/install-skills.cjs"),
                    "--target", str(target), "--mode", mode, "autoreview",
                ], cwd=cwd, capture_output=True, text=True, timeout=30)
                self.assertEqual(result.returncode, 0, result.stderr)
                return target / "autoreview/scripts/autoreview"

            def snapshot(directory):
                return {
                    str(path.relative_to(directory)): (
                        stat.S_IMODE(path.lstat().st_mode),
                        ("link", os.readlink(path)) if path.is_symlink()
                        else ("directory",) if path.is_dir() else ("file", path.read_bytes()),
                    ) for path in directory.rglob("*")
                }

            copied = install("copy")
            before = snapshot(root), snapshot(SCRIPT_PATH.parent.parent)
            env = {**os.environ, "HOME": str(operator), "USERPROFILE": str(operator),
                   "PATH": str(root / "no executables"), "AUTOREVIEW_ENGINE": "invalid",
                   "AUTOREVIEW_MAX_PRIORITY": "invalid", "AUTOREVIEW_MAX_REVIEW_PASSES": "invalid",
                   "AUTOREVIEW_ENGINE_TIMEOUT_SECONDS": "0"}

            def verify_version(helper):
                result = subprocess.run([
                    sys.executable, "-I", "-B", str(helper), "--version",
                    "--output", str(outputs[0]), "--json-output", str(outputs[1]),
                    "--status-output", str(outputs[2]), "--engine-stage-dir", str(root / "stage"),
                ], cwd=cwd, env=env, capture_output=True, text=True, timeout=10)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(result.stdout, "autoreview source-sha256:"
                                 + hashlib.sha256(helper.read_bytes()).hexdigest() + "\n")
                self.assertEqual(result.stderr, "")

            for helper in (SCRIPT_PATH.resolve(), copied):
                with self.subTest(helper=helper):
                    verify_version(helper)
            self.assertEqual((snapshot(root), snapshot(SCRIPT_PATH.parent.parent)), before)

            copied.write_bytes(copied.read_bytes() + b"\n# Changed copied source fixture.\n")
            result = subprocess.run([sys.executable, "-I", "-B", str(copied), "--version"],
                                    cwd=cwd, env=env, capture_output=True, text=True, timeout=10)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(result.stdout, "autoreview source-sha256:"
                             + hashlib.sha256(copied.read_bytes()).hexdigest() + "\n")
            self.assertNotEqual(copied.read_bytes(), SCRIPT_PATH.read_bytes())
            unknown = subprocess.run([sys.executable, "-I", "-B", str(copied), "--unknown-flag"],
                                     cwd=cwd, env={**env, "AUTOREVIEW_MAX_REVIEW_PASSES": "1",
                                                   "AUTOREVIEW_ENGINE_TIMEOUT_SECONDS": "10"},
                                     capture_output=True, text=True, timeout=10)
            self.assertEqual(unknown.returncode, 2)
            self.assertIn("unrecognized arguments", unknown.stderr)

            # Finish every mandatory copy assertion before an optional skip:
            # unittest fail-fast also stops the method after a skipped subtest.
            with self.subTest(mode="symlink"):
                probe = root / "symlink-capability-probe"
                try:
                    os.symlink(repo / "skills/autoreview", probe, target_is_directory=True)
                except OSError as error:
                    if os.name != "nt" or getattr(error, "winerror", None) != 1314:
                        raise
                    self.skipTest(f"directory symlink privilege unavailable: {error}")
                else:
                    probe.unlink()
                # Only the OS capability probe can skip; installer failures
                # remain failures of the real symlink installation path.
                linked = install("symlink")
                before = snapshot(root), snapshot(SCRIPT_PATH.parent.parent)
                verify_version(linked)
                self.assertEqual((snapshot(root), snapshot(SCRIPT_PATH.parent.parent)), before)


class AutoreviewCursorTests(unittest.TestCase):
    def test_parser_resource_errors_are_invalid_reports(self) -> None:
        args = argparse.Namespace(engine="codex", max_priority="P2")
        for raw in ("[" * 2000 + "]" * 2000, '{"findings":[],"number":' + "9" * 10000 + "}"):
            with self.subTest(length=len(raw)), mock.patch.object(
                AUTOREVIEW, "run_engine", return_value=raw,
            ):
                with self.assertRaises(AUTOREVIEW.ReviewerUnavailable) as caught:
                    AUTOREVIEW.run_reviewer(args, Path.cwd(), "synthetic", set(), [])
                self.assertEqual(caught.exception.reason, "invalid_report")

    def test_container_valued_report_enums_are_invalid_reports(self) -> None:
        args = argparse.Namespace(engine="codex", max_priority="P2")
        finding = copy.deepcopy(DRAFT_REPORT["findings"][0])
        finding["source_attribution"] = {
            "target": "index", "record_id": "record", "source_id": "source",
            "side": "present", "column": 1, "excerpt": "text",
        }
        for field in ("overall_correctness", "priority", "category", "target", "side"):
            for value in ([], {}, None, 42, False):
                report = copy.deepcopy(FINAL_REPORT)
                report["findings"] = [copy.deepcopy(finding)]
                owner = report if field == "overall_correctness" else report["findings"][0]
                if field in {"target", "side"}:
                    owner = owner["source_attribution"]
                owner[field] = value
                with self.subTest(field=field, value=value), mock.patch.object(
                    AUTOREVIEW, "run_engine", return_value=json.dumps({**report, "review_completion": "complete"}),
                ):
                    with self.assertRaises(AUTOREVIEW.ReviewerUnavailable) as caught:
                        AUTOREVIEW.run_reviewer(args, Path.cwd(), "synthetic", {"draft.js"}, [])
                    self.assertEqual(caught.exception.reason, "invalid_report")

    def test_private_completion_is_required_validated_and_stripped(self) -> None:
        args = argparse.Namespace(engine="codex", max_priority="P2")
        for completion in ("complete", "incomplete"):
            provider = {**FINAL_REPORT, "review_completion": completion}
            with self.subTest(completion=completion), mock.patch.object(
                AUTOREVIEW, "run_engine", return_value=json.dumps(provider),
            ):
                result = AUTOREVIEW.run_reviewer(args, Path.cwd(), "synthetic", set(), [])
            self.assertEqual(result.complete, completion == "complete")
            self.assertEqual(result.report["provider_report"], FINAL_REPORT)
            self.assertNotIn("review_completion", result.report)
            self.assertEqual(
                AUTOREVIEW.review_status(result.report, complete=result.complete),
                "scoped-clean" if result.complete else "incomplete",
            )
        for provider in (
            FINAL_REPORT,
            *({**FINAL_REPORT, "review_completion": value}
              for value in ("", "deferred", [], {}, None, 42, False)),
        ):
            with self.subTest(provider=provider), mock.patch.object(
                AUTOREVIEW, "run_engine", return_value=json.dumps(provider),
            ):
                with self.assertRaises(AUTOREVIEW.ReviewerUnavailable) as caught:
                    AUTOREVIEW.run_reviewer(args, Path.cwd(), "synthetic", set(), [])
            self.assertEqual(caught.exception.reason, "invalid_report")
            self.assertIn("missing or invalid review_completion", str(caught.exception))

    def test_provider_schema_keeps_completion_out_of_public_schema(self) -> None:
        self.assertEqual(
            AUTOREVIEW.PROVIDER_SCHEMA["required"],
            [*AUTOREVIEW.SCHEMA["required"], "review_completion"],
        )
        self.assertEqual(
            AUTOREVIEW.PROVIDER_SCHEMA["properties"]["review_completion"],
            {"type": "string", "enum": ["complete", "incomplete"]},
        )
        self.assertFalse(AUTOREVIEW.PROVIDER_SCHEMA["additionalProperties"])
        self.assertNotIn("review_completion", AUTOREVIEW.SCHEMA["properties"])
        prompt = AUTOREVIEW.render_review_prompt(
            "task", "local", None, AUTOREVIEW.ReviewChunk("change"), "", "", (1, 2),
        )
        self.assertIn(json.dumps(AUTOREVIEW.PROVIDER_SCHEMA), prompt)
        self.assertIn("independent, complete assignment", prompt)
        self.assertIn("no shared conversation or future evidence batch", prompt)

    def test_extract_json_prefers_terminal_result_event(self) -> None:
        stream = "\n".join(
            [
                json.dumps(
                    {
                        "type": "assistant",
                        "message": {"role": "assistant", "content": [{"type": "text", "text": json.dumps(DRAFT_REPORT)}]},
                    }
                ),
                json.dumps(
                    {
                        "type": "result",
                        "subtype": "success",
                        "result": json.dumps(FINAL_REPORT),
                        "session_id": "session-id",
                        "request_id": "request-id",
                    }
                ),
            ]
        )
        self.assertEqual(AUTOREVIEW.extract_json(stream), FINAL_REPORT)

    def test_extract_json_can_fallback_to_assistant_message(self) -> None:
        stream = json.dumps(
            {
                "type": "assistant",
                "message": {"role": "assistant", "content": [{"type": "text", "text": json.dumps(FINAL_REPORT)}]},
            }
        )
        self.assertEqual(AUTOREVIEW.extract_json(stream), FINAL_REPORT)

    def test_extract_json_does_not_fallback_past_bad_terminal_result(self) -> None:
        stream = "\n".join(
            [
                json.dumps(
                    {
                        "type": "assistant",
                        "message": {"role": "assistant", "content": [{"type": "text", "text": json.dumps(FINAL_REPORT)}]},
                    }
                ),
                json.dumps(
                    {
                        "type": "result",
                        "subtype": "success",
                        "result": "not json",
                    }
                ),
            ]
        )
        with self.assertRaises(SystemExit) as exc_info:
            AUTOREVIEW.extract_json(stream)
        self.assertIn("review engine result was not structured JSON", str(exc_info.exception))


class AutoreviewImageEvidenceTests(unittest.TestCase):
    PNG = base64.b64decode(
        "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII="
    )

    def test_supported_image_is_staged_with_exact_manifest_identity(self) -> None:
        digest = hashlib.sha256(self.PNG).hexdigest()
        image = AUTOREVIEW.ImageEvidence("assets/avatar.png", "image/png", digest, self.PNG)
        self.assertEqual(AUTOREVIEW.image_media_type(image.path, image.content), "image/png")
        manifest = AUTOREVIEW.image_manifest((image,))
        self.assertIn('path="assets/avatar.png"', manifest)
        self.assertIn(f"sha256={digest}", manifest)
        with tempfile.TemporaryDirectory() as tmpdir:
            paths = AUTOREVIEW.stage_review_images(Path(tmpdir), (image,))
            self.assertEqual(paths[0].read_bytes(), self.PNG)

    def test_oversized_dimensions_are_refused_before_pixel_decoding(self):
        from PIL import Image
        original_open = Image.open
        def declared_large(*args, **kwargs):
            image = original_open(*args, **kwargs)
            image._size = (8192, 8192)
            image.load = mock.Mock(side_effect=AssertionError("pixels must not be decoded"))
            return image
        with mock.patch.object(Image, "open", side_effect=declared_large):
            with self.assertRaisesRegex(SystemExit, "decoder limits"):
                AUTOREVIEW.image_media_type("large.png", self.PNG)

    def test_decompression_bomb_warning_is_a_refusal(self):
        from PIL import Image
        with mock.patch.object(Image, "MAX_IMAGE_PIXELS", 0.75):
            with self.assertRaisesRegex(SystemExit, "decoder limits"):
                AUTOREVIEW.image_media_type("warning.png", self.PNG)

    def test_missing_decoder_fails_closed(self):
        with mock.patch.dict(sys.modules, {"PIL": None}):
            with self.assertRaisesRegex(SystemExit, "requires Pillow"):
                AUTOREVIEW.image_media_type("image.png", self.PNG)

    def test_native_codex_command_attaches_images_before_stdin_separator(self):
        args = argparse.Namespace(codex_bin="codex", web_search=False,
            thinking="high", stream_engine_output=False, codex_config=None,
            codex_speed=None)
        with tempfile.TemporaryDirectory() as tmp, mock.patch.object(
            AUTOREVIEW, "resolve_command", return_value="/usr/bin/codex"
        ):
            root = Path(tmp)
            images = [root / "attachment-1.webp", root / "attachment-2.png"]
            command = AUTOREVIEW.codex_command(args, root, root, root,
                root / "schema.json", root / "output.json", "vision-model",
                auth_config=[], image_paths=images)
        self.assertEqual(command[-6:], ["--image", str(images[0]),
            "--image", str(images[1]), "--", "-"])
        self.assertIn("--ignore-user-config", command)
        self.assertIn("--ignore-rules", command)
        self.assertIn("features.plugins=false", command)

    def test_tampered_image_fails_closed_before_reviewer_launch(self) -> None:
        image = AUTOREVIEW.ImageEvidence(
            "assets/avatar.png", "image/png", "0" * 64, self.PNG,
        )
        with tempfile.TemporaryDirectory() as tmpdir, self.assertRaisesRegex(
            SystemExit, "captured image bytes changed"
        ):
            AUTOREVIEW.stage_review_images(Path(tmpdir), (image,))


class AutoreviewImageGitTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.repo = Path(self.tmp.name)
        self.git("init", "-q")
        self.git("config", "user.email", "test@example.invalid")
        self.git("config", "user.name", "Test")
        (self.repo / "text.txt").write_bytes(b"old\n")
        self.git("add", ".")
        self.git("commit", "-qm", "base")
        self.base = self.git("rev-parse", "HEAD").strip()

    def git(self, *args):
        return fixture_git(
            self.repo, *args, check=True, stdout=subprocess.PIPE, text=True,
        ).stdout

    def commit(self, path, content):
        file = self.repo / path
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_bytes(content)
        self.git("add", ".")
        self.git("commit", "-qm", "change")

    def test_branch_captures_commit_bytes_not_dirty_worktree(self):
        path = "assets/portrait.png"
        self.commit(path, AutoreviewImageEvidenceTests.PNG)
        (self.repo / path).write_bytes(b"dirty replacement")
        captured = AUTOREVIEW.branch_bundle(self.repo, self.base)
        self.assertEqual(captured.images[0].content, AutoreviewImageEvidenceTests.PNG)
        self.assertIn(path, captured.paths)
        self.assertIn("Binary files", captured.text)
        self.assertEqual(len(captured.images), 1)

    def test_image_capture_preserves_literal_paths_and_ignores_dirty_filters(self):
        path = "assets/[literal]\timage.png" if os.name != "nt" else "assets/[literal]image.png"
        self.commit(path, AutoreviewImageEvidenceTests.PNG)
        self.git("config", "filter.denied.clean", "exit 91")
        self.git("config", "filter.denied.required", "true")
        (self.repo / ".gitattributes").write_text("* filter=denied\n")
        (self.repo / path).write_bytes(b"uncommitted replacement")
        captured = AUTOREVIEW.branch_bundle(self.repo, self.base)
        self.assertEqual(captured.images[0].path, path)
        self.assertEqual(captured.images[0].content, AutoreviewImageEvidenceTests.PNG)
        self.assertEqual(captured.commit, self.git("rev-parse", "HEAD").strip())

    def test_encoded_image_budget_is_checked_before_blob_capture(self):
        self.commit("oversized.png", AutoreviewImageEvidenceTests.PNG)
        original = AUTOREVIEW.git_bytes
        def limited(repo, *args, **kwargs):
            if args[:2] == ("cat-file", "-s"):
                return subprocess.CompletedProcess(args, 0, b"20971521\n", b"")
            if args[:2] == ("cat-file", "blob"):
                raise AssertionError("oversized image bytes must not be captured")
            return original(repo, *args, **kwargs)
        with mock.patch.object(AUTOREVIEW, "git_bytes", side_effect=limited):
            with self.assertRaisesRegex(SystemExit, "encoded image"):
                AUTOREVIEW.branch_bundle(self.repo, self.base)

    def test_aggregate_image_budget_is_checked_before_next_blob(self):
        self.commit("first.png", AutoreviewImageEvidenceTests.PNG)
        self.commit("second.png", AutoreviewImageEvidenceTests.PNG)
        original = AUTOREVIEW.git_bytes
        reads = []
        def observe(repo, *args, **kwargs):
            if args[:2] == ("cat-file", "blob"):
                reads.append(args)
            return original(repo, *args, **kwargs)
        with mock.patch.object(AUTOREVIEW, "MAX_REVIEW_IMAGE_TOTAL_BYTES", len(AutoreviewImageEvidenceTests.PNG), create=True), \
                mock.patch.object(AUTOREVIEW, "git_bytes", side_effect=observe):
            with self.assertRaisesRegex(SystemExit, "encoded image"):
                AUTOREVIEW.branch_bundle(self.repo, self.base)
        self.assertEqual(len(reads), 1)

    def test_unsupported_binary_and_malformed_image_have_distinct_diagnostics(self):
        glb_json = b'{"asset":{"version":"2.0"}}'
        glb_json += b" " * (-len(glb_json) % 4)
        glb = (
            b"glTF" + (2).to_bytes(4, "little") + (20 + len(glb_json)).to_bytes(4, "little")
            + len(glb_json).to_bytes(4, "little") + b"JSON" + glb_json
        )
        for name, data, diagnostic in [
            ("model.glb", glb, "unsupported binary"),
            ("payload.bin", b"\x00opaque", "unsupported binary"),
            ("fake.png", b"\x89PNG\r\n\x1a\n\x00truncated", "malformed image"),
        ]:
            with self.subTest(name=name):
                self.git("reset", "--hard", self.base)
                self.commit(name, data)
                with self.assertRaisesRegex(SystemExit, diagnostic) as caught:
                    AUTOREVIEW.branch_bundle(self.repo, self.base)
                self.assertIn(name, str(caught.exception))
                if diagnostic == "unsupported binary":
                    self.assertNotIn("malformed image", str(caught.exception))

    def test_attributes_cannot_hide_opaque_blobs_or_image_attachments(self):
        self.commit(".gitattributes", "* diff\n".encode())
        self.commit("hidden.bin", b"opaque\0payload")
        with self.assertRaisesRegex(SystemExit, "unsupported binary") as caught:
            AUTOREVIEW.branch_bundle(self.repo, self.base)
        self.assertIn("hidden.bin", str(caught.exception))
        self.git("rm", "hidden.bin")
        self.git("commit", "-qm", "remove opaque")
        self.commit("portrait.png", AutoreviewImageEvidenceTests.PNG)
        captured = AUTOREVIEW.branch_bundle(self.repo, self.base)
        self.assertEqual([i.content for i in captured.images], [AutoreviewImageEvidenceTests.PNG])
        self.assertNotIn("IHDR", captured.text)

    def test_forced_text_binary_deletion_keeps_only_metadata(self):
        self.commit(".gitattributes", b"*.bin diff\n")
        self.commit("asset.bin", b"\x00REMOVED_BINARY")
        self.git("rm", "asset.bin")
        self.commit("text.txt", b"ordinary edit\n")
        captured = AUTOREVIEW.branch_bundle(self.repo, "HEAD^", review_deleted_images=True)
        self.assertEqual(captured.images, ())
        self.assertIn("deleted file mode", captured.text)
        self.assertNotIn("REMOVED_BINARY", captured.text)
        self.assertIn("+ordinary edit", captured.text)

    def test_forced_text_image_hunks_are_metadata_only_next_to_escaped_text(self):
        from PIL import Image
        self.commit(".gitattributes", b"*.png diff\n")
        self.commit("docs.png", AutoreviewImageEvidenceTests.PNG)
        base = self.git("rev-parse", "HEAD").strip()
        self.commit("items.csv", b"caf\xe9,1\n")
        updated = io.BytesIO()
        Image.new("RGB", (3, 1), "yellow").save(updated, format="PNG")
        self.commit("docs.png", updated.getvalue())
        with AUTOREVIEW.capture_storage(self.repo):
            captured = AUTOREVIEW.branch_bundle(self.repo, base, escape_non_utf8=True)
            self.assertEqual([i.content for i in captured.images], [AutoreviewImageEvidenceTests.PNG, updated.getvalue()])
            text = AUTOREVIEW.materialize(captured.text)
            self.assertIn("Binary files", text)
            self.assertNotIn("IHDR", text)
            self.assertIn("+caf\\xe9,1", text)
        self.git("rm", "docs.png")
        self.git("commit", "-qm", "delete")
        for opt_in in (False, True):
            deleted = AUTOREVIEW.branch_bundle(self.repo, "HEAD^", review_deleted_images=opt_in)
            self.assertEqual([i.content for i in deleted.images], [updated.getvalue()] if opt_in else [])
            self.assertIn("deleted file mode", deleted.text)
            self.assertNotIn("IHDR", deleted.text)

    def test_modified_images_use_both_commits_and_deletions_require_opt_in_for_pixels(self):
        from PIL import Image
        updated = io.BytesIO()
        Image.new("RGB", (2, 1), "green").save(updated, format="PNG")
        self.commit("portrait.png", AutoreviewImageEvidenceTests.PNG)
        base = self.git("rev-parse", "HEAD").strip()
        self.commit("portrait.png", updated.getvalue())
        (self.repo / "portrait.png").write_bytes(b"dirty")
        captured = AUTOREVIEW.branch_bundle(self.repo, base)
        self.assertEqual([i.content for i in captured.images], [AutoreviewImageEvidenceTests.PNG, updated.getvalue()])
        manifest = AUTOREVIEW.image_manifest(captured.images)
        self.assertIn("change=M side=before", manifest)
        self.assertIn("change=M side=after", manifest)
        with mock.patch.object(AUTOREVIEW, "MAX_REVIEW_IMAGE_TOTAL_BYTES", len(updated.getvalue())):
            with self.assertRaisesRegex(SystemExit, "encoded image"):
                AUTOREVIEW.branch_bundle(self.repo, base)
        (self.repo / "portrait.png").write_bytes(updated.getvalue())
        self.git("rm", "portrait.png")
        self.git("commit", "-qm", "delete")
        with mock.patch.object(AUTOREVIEW, "image_media_type", side_effect=AssertionError("decoded deletion")):
            captured = AUTOREVIEW.branch_bundle(self.repo, base)
        self.assertEqual(captured.images, ())
        self.assertIn("portrait.png", captured.paths)
        self.assertIn("Binary files ", captured.text)
        deleted = AUTOREVIEW.branch_bundle(self.repo, base, review_deleted_images=True)
        self.assertEqual([i.content for i in deleted.images], [AutoreviewImageEvidenceTests.PNG])
        self.assertIn("change=D side=before", AUTOREVIEW.image_manifest(deleted.images))

    def test_malformed_old_or_new_image_fails_the_whole_change(self):
        self.commit("portrait.png", b"\0bad")
        self.commit("portrait.png", AutoreviewImageEvidenceTests.PNG)
        with self.assertRaisesRegex(SystemExit, "malformed image"):
            AUTOREVIEW.branch_bundle(self.repo, "HEAD^")
        self.commit("portrait.png", b"\0bad")
        with self.assertRaisesRegex(SystemExit, "malformed image"):
            AUTOREVIEW.branch_bundle(self.repo, "HEAD^")

    def test_legacy_csv_is_explicit_lossless_and_spooled(self):
        self.commit("items.csv", b"item,qty\ncaf\xe9,1\n")
        self.commit("items.csv", b"item,qty\ncaf\xe9,2\nliteral\\xe9,3\n")
        with self.assertRaisesRegex(SystemExit, "non-UTF-8.*--escape-non-utf8.*items.csv"):
            AUTOREVIEW.branch_bundle(self.repo, "HEAD^")
        self.commit("text.txt", b"literal\\xe9\n")
        for storage in (contextlib.nullcontext(), AUTOREVIEW.capture_storage(self.repo)):
            with storage:
                captured = AUTOREVIEW.branch_bundle(self.repo, "HEAD~2", escape_non_utf8=True)
                text = AUTOREVIEW.materialize(captured.text)
                self.assertIn("-caf\\xe9,1\n+caf\\xe9,2\n+literal\\\\xe9,3", text)
                self.assertIn("+literal\\xe9\n", text)
                self.assertNotIn("\ufffd", text)
                self.assertIn("non-UTF-8", text)

    def test_legacy_opt_in_never_overrides_binary_detection(self):
        self.commit(".gitattributes", b"*.csv diff\n")
        self.commit("opaque.csv", b"a,\xe9\n" + b"x" * 70000 + b"\0")
        with self.assertRaisesRegex(SystemExit, "binary"):
            AUTOREVIEW.branch_bundle(self.repo, "HEAD^", escape_non_utf8=True)
        self.commit("opaque.bin", b"\xff\xfe")
        with self.assertRaisesRegex(SystemExit, "non-UTF-8"):
            AUTOREVIEW.branch_bundle(self.repo, "HEAD^", escape_non_utf8=True)
        self.commit(".gitattributes", b"*.csv -diff\n")
        self.commit("text.csv", b"a,\xe9\n")
        with self.assertRaisesRegex(SystemExit, "binary"):
            AUTOREVIEW.branch_bundle(self.repo, "HEAD^", escape_non_utf8=True)

    def test_sensitive_images_are_not_attached(self):
        self.commit(".ssh/portrait.png", AutoreviewImageEvidenceTests.PNG)
        with self.assertRaisesRegex(SystemExit, "sensitive binary"):
            AUTOREVIEW.branch_bundle(self.repo, self.base)

    def test_local_and_commit_modes_still_fail_closed(self):
        self.commit("portrait.png", AutoreviewImageEvidenceTests.PNG)
        with self.assertRaisesRegex(SystemExit, "refusing binary changes"):
            AUTOREVIEW.commit_bundle(self.repo, "HEAD")
        (self.repo / "portrait.png").write_bytes(AutoreviewImageEvidenceTests.PNG + b"x")
        with self.assertRaisesRegex(SystemExit, "refusing binary changes"):
            AUTOREVIEW.local_bundle(self.repo)

    def test_other_engine_cannot_get_clean_image_verdict(self):
        self.commit("portrait.png", AutoreviewImageEvidenceTests.PNG)
        captured = AUTOREVIEW.branch_bundle(self.repo, self.base)
        for engine in ("claude", "amp", "pi", "kimi"):
            with self.subTest(engine=engine), mock.patch.object(AUTOREVIEW, "run_engine") as run:
                with self.assertRaisesRegex(SystemExit, "only by the Codex"):
                    AUTOREVIEW.run_reviewer(argparse.Namespace(engine=engine), self.repo, "review", captured, [])
                run.assert_not_called()

    def test_manifest_and_attachments_travel_on_every_pass(self):
        self.commit("portrait.png", AutoreviewImageEvidenceTests.PNG)
        captured = AUTOREVIEW.branch_bundle(self.repo, self.base)
        with mock.patch.object(AUTOREVIEW, "build_review_prompts", return_value=["one", "two"]) as build:
            AUTOREVIEW.prepare_review_prompts(self.repo, "branch", self.base, captured, "instructions", [], 512000)
        self.assertIn(captured.images[0].sha256, build.call_args.args[4])
        args = argparse.Namespace(engine="codex", max_priority="P0")
        with mock.patch.object(AUTOREVIEW, "run_engine", return_value=json.dumps({**FINAL_REPORT, "review_completion": "complete"})) as run:
            AUTOREVIEW.run_review_passes(args, [args], self.repo, ["one", "two"], captured)
        self.assertEqual(run.call_count, 2)
        for call in run.call_args_list:
            self.assertEqual(call.args[0].review_images, captured.images)
            self.assertIs(call.args[0].review_usage, args.review_usage)
        self.assertFalse(hasattr(args, "review_images"))

    def test_valid_webp_jpeg_and_png_decode_but_animation_does_not(self):
        from PIL import Image
        for fmt, suffix in [("WEBP", "webp"), ("JPEG", "jpg"), ("PNG", "png")]:
            out = io.BytesIO()
            Image.new("RGB", (4, 4), "red").save(out, format=fmt)
            self.assertIsNotNone(AUTOREVIEW.image_media_type("image." + suffix, out.getvalue()))
        out = io.BytesIO()
        Image.new("RGB", (4, 4), "red").save(out, format="WEBP", save_all=True,
            append_images=[Image.new("RGB", (4, 4), "blue")], duration=100)
        with self.assertRaisesRegex(SystemExit, "animated"):
            AUTOREVIEW.image_media_type("image.webp", out.getvalue())


class AutoreviewPriorityTests(unittest.TestCase):
    def test_default_priority_is_p0(self) -> None:
        with mock.patch.dict(os.environ, {}, clear=True), mock.patch.object(sys, "argv", ["autoreview"]):
            args = AUTOREVIEW.parse_args()
        self.assertEqual(args.max_priority, "P0")

    def test_priority_environment_values_and_explicit_overrides(self) -> None:
        for priority in ("P0", "P1", "P2", "P3"):
            for env_priority, options in (
                (priority, []),
                ("P4", ["--max-priority", priority]),
                ("", ["--max-priority", priority]),
            ):
                with self.subTest(priority=priority, env=env_priority), mock.patch.dict(
                    os.environ, {"AUTOREVIEW_MAX_PRIORITY": env_priority}, clear=True,
                ), mock.patch.object(sys, "argv", ["autoreview", *options]):
                    self.assertEqual(AUTOREVIEW.parse_args().max_priority, priority)

    def test_invalid_priority_defaults_refuse_before_preparation(self) -> None:
        for priority in ("P4", "", " ", "p2"):
            for dry_run in (False, True):
                with self.subTest(priority=priority, dry_run=dry_run), tempfile.TemporaryDirectory() as tmp:
                    status = Path(tmp) / "status.json"
                    status.write_text("existing status\n")
                    activity = {
                        name: mock.Mock(side_effect=AssertionError(f"unexpected {name}"))
                        for name in (
                            "EngineStage", "persist_engine_stage", "reviewer_args", "preflight_git",
                            "prepare_output_paths", "run_engine",
                        )
                    }
                    argv = [
                        "autoreview", "--status-output", str(status), "--stream-engine-output",
                        "--engine-stage-dir", str(Path(tmp) / "stage"),
                        *(["--dry-run"] if dry_run else []),
                    ]
                    stderr = io.StringIO()
                    with mock.patch.dict(os.environ, {"AUTOREVIEW_MAX_PRIORITY": priority}, clear=True), \
                            mock.patch.object(sys, "argv", argv), \
                            mock.patch.multiple(AUTOREVIEW, **activity), contextlib.redirect_stderr(stderr):
                        with self.assertRaises(SystemExit) as caught:
                            AUTOREVIEW.main_impl()
                    self.assertEqual(caught.exception.code, 2)
                    self.assertIn("invalid --max-priority/AUTOREVIEW_MAX_PRIORITY", stderr.getvalue())
                    for call in activity.values():
                        call.assert_not_called()
                    self.assertEqual(status.read_text(), "existing status\n")
                    self.assertEqual(sorted(item.name for item in Path(tmp).iterdir()), ["status.json"])

    def test_priority_help_ignores_invalid_environment_default(self) -> None:
        with mock.patch.dict(os.environ, {"AUTOREVIEW_MAX_PRIORITY": "P4"}, clear=True), \
                mock.patch.object(sys, "argv", ["autoreview", "--help"]), \
                contextlib.redirect_stdout(io.StringIO()) as stdout:
            with self.assertRaises(SystemExit) as caught:
                AUTOREVIEW.parse_args()
        self.assertEqual(caught.exception.code, 0)
        self.assertIn("--max-priority {P0,P1,P2,P3}", stdout.getvalue())

    def test_priority_filter_preserves_lower_findings_and_provider_verdict(self) -> None:
        report = copy.deepcopy(DRAFT_REPORT)
        AUTOREVIEW.filter_findings_by_priority(report, "P0")
        self.assertEqual(report["findings"], [])
        self.assertEqual(report["priority_filtered_findings"], DRAFT_REPORT["findings"])
        for key in ("overall_correctness", "overall_explanation", "overall_confidence"):
            self.assertEqual(report[key], DRAFT_REPORT[key])

    def test_unfinished_assessment_keeps_filtered_observations_incomplete(self) -> None:
        args = argparse.Namespace(engine="codex", max_priority="P0")
        with mock.patch.object(
            AUTOREVIEW, "run_engine",
            return_value=json.dumps({**DRAFT_REPORT, "review_completion": "incomplete"}),
        ):
            result = AUTOREVIEW.run_reviewer(args, Path.cwd(), "synthetic", {"draft.js"}, [])
        self.assertFalse(result.complete)
        self.assertEqual(result.report["provider_report"], DRAFT_REPORT)
        self.assertEqual(result.report["findings"], [])
        self.assertEqual(result.report["priority_filtered_findings"], DRAFT_REPORT["findings"])
        self.assertEqual(AUTOREVIEW.review_status(result.report, complete=result.complete), "incomplete")


class AutoreviewResultScopeTests(unittest.TestCase):
    def test_scope_rejection_preserves_provider_conclusion_and_audit(self) -> None:
        report = copy.deepcopy(DRAFT_REPORT)
        with contextlib.redirect_stderr(io.StringIO()):
            AUTOREVIEW.validate_report(report, Path.cwd(), {"changed.js"}, [])
        self.assertEqual(report["findings"], [])
        for key in ("overall_correctness", "overall_explanation", "overall_confidence"):
            self.assertEqual(report[key], DRAFT_REPORT[key])
        self.assertEqual(report["scope_rejected_findings"], DRAFT_REPORT["findings"])
        report["review_status"] = AUTOREVIEW.review_status(report, complete=True)
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            AUTOREVIEW.print_report(report)
        self.assertIn("incomplete", output.getvalue())
        self.assertIn("Draft finding", output.getvalue())
        self.assertIn("draft.js:1", output.getvalue())
        self.assertNotIn("clean:", output.getvalue())

    def test_chunk_merge_keeps_rejections_explanations_and_conservative_confidence(self) -> None:
        rejected = copy.deepcopy(DRAFT_REPORT)
        with contextlib.redirect_stderr(io.StringIO()):
            AUTOREVIEW.validate_report(rejected, Path.cwd(), {"changed.js"}, [])
        reports = [("chunk 1/2", copy.deepcopy(FINAL_REPORT)), ("chunk 2/2", rejected)]
        merged = AUTOREVIEW.merge_chunk_reports(reports)
        self.assertEqual(merged["overall_correctness"], "patch is incorrect")
        self.assertEqual(merged["overall_confidence"], 0.2)
        self.assertEqual(len(merged["scope_rejected_findings"]), 1)
        self.assertEqual(merged["pass_reports"][1]["report"], rejected)
        merged["review_status"] = AUTOREVIEW.review_status(merged, complete=True)
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            AUTOREVIEW.print_report(merged)
        self.assertIn("draft", output.getvalue())
        self.assertIn("incomplete", output.getvalue())
        self.assertNotIn("clean:", output.getvalue())

    def test_required_finding_must_survive_priority_filter_for_every_pass_count(self) -> None:
        args = argparse.Namespace(engine="codex", max_priority="P0", require_finding=["Draft finding"])
        for count in (1, 2):
            with self.subTest(count=count), mock.patch.object(
                AUTOREVIEW, "run_engine", return_value=json.dumps({**DRAFT_REPORT, "review_completion": "complete"}),
            ):
                results = AUTOREVIEW.run_review_passes(
                    args, [args], Path.cwd(), ["pack"] * count, {"draft.js"}
                )
            self.assertTrue(all(result.complete for _, result in results))
            reports = [(label, result.report) for label, result in results]
            report = reports[0][1] if count == 1 else AUTOREVIEW.merge_chunk_reports(reports)
            self.assertEqual(
                AUTOREVIEW.missing_required_findings(report, args.require_finding), ["Draft finding"]
            )
            self.assertEqual(report["overall_correctness"], "patch is incorrect")
            self.assertTrue(report["priority_filtered_findings"])

    def test_provider_cannot_supply_local_audit_metadata(self) -> None:
        for key in ("scope_rejected_findings", "priority_filtered_findings", "pass_reports", "review_status", "review_completion"):
            report = copy.deepcopy(FINAL_REPORT)
            report[key] = []
            with self.subTest(key=key), self.assertRaisesRegex(SystemExit, "unexpected top-level"):
                AUTOREVIEW.validate_report(report, Path.cwd(), set(), [])

    def test_required_finding_survives_merge_deduplication_and_body_prefix(self) -> None:
        first = copy.deepcopy(DRAFT_REPORT)
        second = copy.deepcopy(DRAFT_REPORT)
        second["findings"][0]["body"] = "x" * 1980 + " required tail"
        merged = AUTOREVIEW.merge_chunk_reports([("chunk 1/2", first), ("chunk 2/2", second)])
        self.assertEqual(len(merged["findings"]), 1)
        self.assertEqual(AUTOREVIEW.missing_required_findings(merged, ["required tail"]), [])


class AutoreviewTargetResultTests(unittest.TestCase):
    def setUp(self):
        source = AUTOREVIEW.SourceVersion
        self.record = AUTOREVIEW.MixedPath(
            "src/migrate.py", "synthetic-record",
            source("base-source", "100644", "original()\nkeep()\n"),
            source("index-source", "100644", "obsolete()\nkeep()\n"),
            source("working-source", "100644", "corrected()\nkeep()\nbroken()\n"),
            "synthetic staged delta", "synthetic unstaged delta",
            ((1, "original()"),), ((1, "obsolete()"),), (),
        )

    def finding(self, target="index", side="present", line=1, excerpt=None, **changes):
        source = ((self.record.base if target == "index" else self.record.index)
                  if side == "removed" else getattr(self.record, target))
        if excerpt is None:
            excerpt = source.content.splitlines()[line - 1]
        finding = {
            "title": "Synthetic defect", "body": "A concrete synthetic claim.",
            "priority": "P0", "confidence": 0.8, "category": "bug",
            "code_location": {"file_path": self.record.path, "line": line},
            "source_attribution": {"target": target, "record_id": self.record.identity,
                                   "source_id": source.identity, "side": side,
                                   "column": 1, "excerpt": excerpt},
        }
        finding.update(changes)
        return finding

    def validate(self, findings, available=True):
        report = copy.deepcopy(FINAL_REPORT)
        report["findings"] = copy.deepcopy(findings)
        AUTOREVIEW.validate_report(report, Path.cwd(), {self.record.path}, [], (self.record,),
                                   {self.record.identity} if available else set())
        return report

    def test_explicit_targets_anchors_and_pass_availability(self):
        accepted = [self.finding(), self.finding("working_tree", line=3),
                    self.finding("working_tree", line=2), self.finding(side="removed"),
                    self.finding("working_tree", side="removed")]
        self.assertEqual(self.validate(accepted)["findings"], accepted)
        cases = []
        missing = self.finding()
        missing.pop("source_attribution")
        cases.append((missing, "requires explicit"))
        null = self.finding(source_attribution=None)
        cases.append((null, "requires explicit"))
        for field, value, reason in (
            ("record_id", "wrong", "record identity"),
            ("source_id", "wrong", "source identity"),
            ("column", 1000, "excerpt"),
            ("excerpt", "invented()", "excerpt"),
        ):
            finding = self.finding()
            finding["source_attribution"][field] = value
            cases.append((finding, reason))
        cases.extend([
            (self.finding("working_tree", excerpt="obsolete()"), "excerpt"),
            (self.finding("working_tree", line=900, excerpt="broken()"), "out of range"),
            (self.finding("working_tree", side="removed", line=2), "genuinely removed"),
        ])
        for finding, reason in cases:
            with self.subTest(reason=reason, finding=finding):
                report = self.validate([finding])
                self.assertEqual(report["findings"], [])
                self.assertIn(reason, report["attribution_rejected_findings"][0]["attribution_rejection_reason"])
                self.assertEqual(AUTOREVIEW.review_status(report, complete=True), "incomplete")
                self.assertEqual(report["overall_correctness"], "patch is correct")
        report = self.validate([self.finding()], available=False)
        self.assertIn("not available", report["attribution_rejected_findings"][0]["attribution_rejection_reason"])
        original = self.record
        for path in (" src/migrate.py", "src/migrate.py ", " "):
            with self.subTest(path=path):
                self.record = original._replace(path=path)
                finding = self.finding()
                self.assertEqual(self.validate([finding])["findings"], [finding])
            self.record = original

    def test_absence_readd_and_removed_side_are_distinct(self):
        absent = AUTOREVIEW.SourceVersion("absent", None, None)
        for target in ("index", "working_tree"):
            with self.subTest(target=target):
                original = self.record
                if target == "index":
                    self.record = original._replace(index=absent, working_tree_removed=())
                else:
                    self.record = original._replace(working_tree=absent)
                present = self.finding(target, excerpt="obsolete()")
                removed = self.finding(target, side="removed")
                report = self.validate([present, removed])
                self.assertEqual(report["findings"], [removed])
                self.assertIn("absent", report["attribution_rejected_findings"][0]["attribution_rejection_reason"])
                self.record = original

        original = self.record
        for target, side, content, line in (
            ("index", "present", "", 1), ("working_tree", "present", "", 1),
            ("index", "present", "before()\n\n", 2), ("working_tree", "present", "before()\n\n", 2),
            ("index", "removed", "\n", 1), ("working_tree", "removed", "\n", 1),
        ):
            with self.subTest(target=target, side=side, content=content):
                owner = ("base" if target == "index" else "index") if side == "removed" else target
                self.record = original._replace(**{owner: getattr(original, owner)._replace(content=content)})
                if side == "removed":
                    self.record = self.record._replace(**{target + "_removed": ((line, ""),)})
                valid = self.finding(target, side=side, line=line, excerpt="")
                self.assertEqual(self.validate([valid])["findings"], [valid])
                invalid = []
                for key, value in (("record_id", "wrong"), ("source_id", "wrong"),
                                   ("column", 2), ("excerpt", "invented")):
                    bad = copy.deepcopy(valid)
                    bad["source_attribution"][key] = value
                    invalid.append(bad)
                bad = copy.deepcopy(valid)
                bad["code_location"]["line"] = 2 if not content else 900
                invalid.append(bad)
                if side == "present" and content:
                    bad = copy.deepcopy(valid)
                    bad["code_location"]["line"] = 1
                    invalid.append(bad)
                for bad in invalid:
                    report = self.validate([bad])
                    self.assertEqual(report["findings"], [])
                    self.assertEqual(AUTOREVIEW.review_status(report, complete=True), "incomplete")
                self.record = original
        for target in ("index", "working_tree"):
            for side in ("present", "removed"):
                report = self.validate([self.finding(target, side=side, excerpt="")])
                self.assertEqual(report["findings"], [])
            self.record = original._replace(**{target: absent})
            report = self.validate([self.finding(target, excerpt="")])
            self.assertIn("absent", report["attribution_rejected_findings"][0]["attribution_rejection_reason"])
            self.record = original

    def test_title_independent_groups_keep_variants_targets_and_observations(self):
        reports = []
        for index in range(8):
            finding = self.finding(title=f"Index title {index}")
            findings = [finding]
            if index == 7:
                findings += [self.finding(body="Distinct consequence requiring a different fix."),
                             self.finding("working_tree")]
            reports.append((f"pass {index}", self.validate(findings)))
        for selected in (reports, [("single", self.validate([
            finding for _, report in reports for finding in report["findings"]
        ]))]):
            with self.subTest(passes=len(selected)):
                result = AUTOREVIEW.merge_chunk_reports(selected)
                self.assertEqual(len(result["findings"]), 2)
                grouped = result["findings"][0]
                self.assertEqual(len(grouped["claim_variants"]), 2)
                self.assertEqual(len(grouped["claim_variants"][0]["observations"]), 8)
                self.assertEqual(AUTOREVIEW.missing_required_findings(result, ["Index title 7", "different fix"]), [])
                self.assertEqual(len(result["pass_reports"]), len(selected))
                result["review_status"] = AUTOREVIEW.review_status(result, complete=True)
                output = io.StringIO()
                with contextlib.redirect_stdout(output):
                    AUTOREVIEW.print_report(result)
                for text in ("INDEX-only", "WORKING_TREE", "Index title 7", "different fix"):
                    self.assertIn(text, output.getvalue())

    def test_all_engines_keep_raw_reports_before_normalization_and_filters(self):
        captured = AUTOREVIEW.CapturedBundle("delta", {self.record.path}, (self.record,), ())
        prompt = AUTOREVIEW.ReviewPass("synthetic pack", AUTOREVIEW.ReviewChunk("delta", sources=(self.record,)))
        valid = self.finding()
        valid["code_location"]["file_path"] = r".\src\migrate.py"
        stale = self.finding("working_tree", excerpt="obsolete()")
        outside = self.finding(code_location={"file_path": "outside.py", "line": 1})
        provider = {**FINAL_REPORT, "findings": [valid, stale, outside],
                    "overall_correctness": "patch is incorrect", "overall_confidence": 0.43}
        for engine in ("codex", "claude", "amp", "pi"):
            with self.subTest(engine=engine), mock.patch.object(
                    AUTOREVIEW, "run_engine", return_value=json.dumps({**provider, "review_completion": "complete"})), \
                    mock.patch.object(AUTOREVIEW, "verify_mixed_sources"), contextlib.redirect_stderr(io.StringIO()):
                result = AUTOREVIEW.run_reviewer(argparse.Namespace(engine=engine, max_priority="P0"),
                                                 Path.cwd(), prompt, captured, [])
            self.assertTrue(result.complete)
            report = result.report
            self.assertEqual(report["provider_report"], provider)
            self.assertEqual(report["overall_confidence"], 0.43)
            self.assertEqual(len(report["findings"]), 1)
            self.assertEqual(len(report["scope_rejected_findings"]), 1)
            self.assertEqual(len(report["attribution_rejected_findings"]), 1)
            self.assertEqual(AUTOREVIEW.review_status(report, complete=result.complete), "incomplete")
            self.assertEqual(report["available_source_records"], [self.record.identity])
        low = self.validate([self.finding(priority="P2")])
        AUTOREVIEW.filter_findings_by_priority(low, "P0")
        self.assertEqual(AUTOREVIEW.missing_required_findings(low, ["Synthetic defect"]), ["Synthetic defect"])
        self.assertEqual(AUTOREVIEW.review_status(low, complete=True), "filtered")
        for bad in ({}, {**self.finding()["source_attribution"], "column": True}):
            with self.assertRaisesRegex(SystemExit, "source_attribution"):
                self.validate([self.finding(source_attribution=bad)])

def amp_test_stream(
    cwd: Path,
    *,
    tools: list[object] | None = None,
    mcp_servers: list[object] | None = None,
    trigger: str = "Run the isolated autoreview adapter.",
    tool_name: str = "autoreview_generate",
    tool_input: object = None,
    tool_result_id: str = "amp-tool-use",
    tool_error: bool = False,
    tool_result_content: str | None = None,
    final_text: str = "Completed.",
    ensure_ascii: bool = True,
) -> str:
    if tool_input is None:
        tool_input = {}
    if tool_result_content is None:
        tool_result_content = (
            "Autoreview generation failed." if tool_error else "Adapter completed."
        )
    return "\n".join(
        [
            json.dumps(
                {
                    "type": "system",
                    "subtype": "init",
                    "cwd": str(cwd),
                    "session_id": "amp-test-session",
                    "tools": ["autoreview_generate"] if tools is None else tools,
                    "mcp_servers": [] if mcp_servers is None else mcp_servers,
                    "agent_mode": "medium",
                },
                ensure_ascii=ensure_ascii,
            ),
            json.dumps(
                {
                    "type": "user",
                    "message": {
                        "role": "user",
                        "content": [{"type": "text", "text": trigger}],
                    },
                    "parent_tool_use_id": None,
                    "session_id": "amp-test-session",
                },
                ensure_ascii=ensure_ascii,
            ),
            json.dumps(
                {
                    "type": "assistant",
                    "message": {
                        "role": "assistant",
                        "content": [
                            {
                                "type": "tool_use",
                                "id": "amp-tool-use",
                                "name": tool_name,
                                "input": tool_input,
                            }
                        ],
                    },
                    "parent_tool_use_id": None,
                    "session_id": "amp-test-session",
                },
                ensure_ascii=ensure_ascii,
            ),
            json.dumps(
                {
                    "type": "user",
                    "message": {
                        "role": "user",
                        "content": [
                            {
                                "type": "tool_result",
                                "tool_use_id": tool_result_id,
                                "content": tool_result_content,
                                "is_error": tool_error,
                            }
                        ],
                    },
                    "parent_tool_use_id": None,
                    "session_id": "amp-test-session",
                },
                ensure_ascii=ensure_ascii,
            ),
            json.dumps(
                {
                    "type": "assistant",
                    "message": {
                        "role": "assistant",
                        "content": [{"type": "text", "text": final_text}],
                    },
                    "parent_tool_use_id": None,
                    "session_id": "amp-test-session",
                },
                ensure_ascii=ensure_ascii,
            ),
            json.dumps(
                {
                    "type": "result",
                    "subtype": "success",
                    "is_error": False,
                    "result": final_text,
                    "session_id": "amp-test-session",
                },
                ensure_ascii=ensure_ascii,
            ),
        ]
    ) + "\n"


def amp_test_plugin_list(plugin_path: Path) -> str:
    return "\n".join(
        [
            f"✓ {plugin_path} active",
            "  tool: autoreview_generate",
            "  agent: autoreview-adapter",
            "  agent mode: autoreview",
        ]
    ) + "\n"


def amp_test_mcp_denial_result(
    command: list[str],
    env: dict[str, str],
) -> subprocess.CompletedProcess[str]:
    skills_root = Path(env["HOME"]) / ".config" / "agents" / "skills"
    probe_roots = list(skills_root.glob("autoreview-mcp-deny-*"))
    if len(probe_roots) != 1:
        raise AssertionError(f"expected one MCP denial probe, found {probe_roots}")
    mcp_config = json.loads((probe_roots[0] / "mcp.json").read_text(encoding="utf-8"))
    probe_name = next(iter(mcp_config))
    return subprocess.CompletedProcess(
        command,
        0,
        "12 tools available\n",
        f"error connecting to {probe_name}: MCP server is not allowed by MCP permissions\n",
    )


class AutoreviewAmpTests(unittest.TestCase):
    def test_amp_dry_run_and_runtime_reject_the_same_model_grammar(self) -> None:
        for model, diagnostic in (
            (None, "amp engine requires a model"),
            ("", "amp engine requires a model"),
            ("synthetic-model", "amp engine model must use a supported provider/model format"),
            ("unsupported/synthetic-model", "amp engine model must use a supported provider/model format"),
        ):
            args = argparse.Namespace(engine="amp", amp_bin="amp", model=model, thinking="high")
            with self.subTest(model=model), mock.patch.object(
                AUTOREVIEW, "find_command", return_value="/usr/bin/amp",
            ), mock.patch.dict(AUTOREVIEW.ENGINE_ISOLATION_PROBES, {
                "amp": lambda *_args: "/usr/bin/amp",
            }), mock.patch.object(
                AUTOREVIEW, "ensure_amp_isolation_supported", return_value="/usr/bin/amp",
            ), mock.patch.object(AUTOREVIEW, "safe_temp_root") as staging:
                self.assertEqual(AUTOREVIEW.resolve_engine_binary(args, Path.cwd()), (False, diagnostic))
                with self.assertRaises(SystemExit) as caught:
                    AUTOREVIEW.run_amp(args, Path.cwd(), "synthetic prompt")
                self.assertEqual(str(caught.exception.code), diagnostic)
                staging.assert_not_called()

    def test_amp_dry_run_validates_the_resolved_model_without_changing_precedence(self) -> None:
        valid, invalid = "openai/synthetic-model", "synthetic-model"
        cases = (
            ({}, [], "openai/gpt-5.6-sol", True),
            ({}, ["--model", valid], valid, True),
            ({}, ["--model", invalid], invalid, False),
            ({"AUTOREVIEW_MODEL": invalid}, [], invalid, False),
            ({"AUTOREVIEW_AMP_MODEL": invalid}, [], invalid, False),
            ({"AUTOREVIEW_MODEL": invalid, "AUTOREVIEW_AMP_MODEL": valid}, [], valid, True),
            ({"AUTOREVIEW_AMP_MODEL": invalid}, ["--model", valid], valid, True),
            ({"AUTOREVIEW_AMP_MODEL": valid}, ["--model", invalid], invalid, False),
            ({}, ["--model", invalid, "--model", "amp=" + valid], valid, True),
        )
        for env, options, expected_model, available in cases:
            with self.subTest(env=env, options=options), mock.patch.dict(os.environ, env, clear=True), \
                    mock.patch.object(sys, "argv", ["autoreview", "--engine", "amp", "--dry-run", *options]), \
                    mock.patch.object(AUTOREVIEW, "find_command", return_value="/usr/bin/amp"), \
                    mock.patch.dict(AUTOREVIEW.ENGINE_ISOLATION_PROBES, {"amp": lambda *_args: "/usr/bin/amp"}):
                reviewer = AUTOREVIEW.reviewer_args(AUTOREVIEW.parse_args())[0]
                self.assertEqual(reviewer.model, expected_model)
                expected_error = None if available else "amp engine model must use a supported provider/model format"
                self.assertEqual(AUTOREVIEW.resolve_engine_binary(reviewer, Path.cwd()), (available, expected_error))

    def test_amp_bin_cli_option_and_defaults(self) -> None:
        with mock.patch.object(
            sys,
            "argv",
            ["autoreview", "--engine", "amp", "--amp-bin", "/tmp/trusted-amp"],
        ):
            args = AUTOREVIEW.parse_args()
        reviewer = AUTOREVIEW.reviewer_args(args)[0]
        self.assertEqual(reviewer.amp_bin, "/tmp/trusted-amp")
        self.assertEqual(reviewer.model, "openai/gpt-5.6-sol")
        self.assertEqual(reviewer.thinking, "high")
        self.assertFalse(reviewer.tools)

    @unittest.skipIf(os.name == "nt", "Amp runtime is unsupported on native Windows")
    def test_amp_isolation_probe_requires_api_key_and_flags(self) -> None:
        args = argparse.Namespace(amp_bin="amp")
        required_flags = " ".join(
            [
                "--execute",
                "--stream-json",
                "--stream-json-input",
                "--plugin-ready-timeout",
                "--settings-file",
                "--no-ide",
            ]
        )
        with tempfile.TemporaryDirectory(prefix="autoreview-amp-probe-test.") as tmpdir, mock.patch.dict(
            os.environ,
            {"AMP_API_KEY": "test-key"},
            clear=False,
        ), mock.patch.object(
            AUTOREVIEW,
            "resolve_command",
            return_value="/usr/bin/amp",
        ), mock.patch.object(
            AUTOREVIEW,
            "safe_engine_env",
            return_value={},
        ), mock.patch.object(
            AUTOREVIEW,
            "safe_temp_root",
            return_value=Path(tmpdir),
        ), mock.patch.object(
            AUTOREVIEW,
            "run",
            return_value=subprocess.CompletedProcess(["amp", "--help"], 0, required_flags, ""),
        ):
            self.assertEqual(
                AUTOREVIEW.ensure_amp_isolation_supported(args, Path(tmpdir)),
                "/usr/bin/amp",
            )

        with mock.patch.dict(os.environ, {"AMP_API_KEY": ""}, clear=False), mock.patch.object(
            AUTOREVIEW,
            "resolve_command",
            return_value="/usr/bin/amp",
        ):
            with self.assertRaisesRegex(SystemExit, "requires AMP_API_KEY"):
                AUTOREVIEW.ensure_amp_isolation_supported(args, Path("/tmp/repo"))

    def test_amp_isolation_probe_rejects_native_windows(self) -> None:
        args = argparse.Namespace(amp_bin="amp")
        repo = Path("/tmp/repo")
        context = (
            contextlib.nullcontext()
            if os.name == "nt"
            else mock.patch.object(AUTOREVIEW.os, "name", "nt")
        )
        with context:
            with self.assertRaisesRegex(SystemExit, "native Windows"):
                AUTOREVIEW.ensure_amp_isolation_supported(args, repo)

    @unittest.skipIf(os.name == "nt", "Amp runtime is unsupported on native Windows")
    def test_amp_run_keeps_review_prompt_out_of_outer_agent(self) -> None:
        args = argparse.Namespace(
            amp_bin="amp",
            max_output_chars=2_000_000,
            model="openai/gpt-5.6-sol",
            stream_engine_output=False,
            thinking="high",
        )
        private_marker = "PRIVATE_REVIEW_MARKER_8f3c"
        secret_prompt = f"review diff {private_marker}\nCRLF\r\nbare\r🦊\nno final newline"
        observed: dict[str, object] = {}

        def fake_preflight(
            command: list[str],
            cwd: Path,
            **kwargs: object,
        ) -> subprocess.CompletedProcess[str]:
            env = kwargs["env"]
            assert isinstance(env, dict)
            runtime_root = Path(str(env["XDG_CONFIG_HOME"])).parent
            plugin_root = Path(str(env["XDG_CONFIG_HOME"])) / "amp" / "plugins"
            plugin_path = next(plugin_root.glob("autoreview-*.ts"))
            if command[-2:] == ["tools", "list"]:
                observed["mcp_preflight_prompt_exists"] = (
                    runtime_root / "review-prompt.txt"
                ).exists()
                return amp_test_mcp_denial_result(command, env)
            observed["preflight_command"] = command
            observed["preflight_prompt_exists"] = (
                runtime_root / "review-prompt.txt"
            ).exists()
            return subprocess.CompletedProcess(
                command,
                0,
                amp_test_plugin_list(plugin_path),
                "",
            )

        def fake_execute(
            command: list[str],
            cwd: Path,
            **kwargs: object,
        ) -> subprocess.CompletedProcess[str]:
            observed["command"] = command
            observed["cwd"] = cwd
            observed["input"] = kwargs["input_text"]
            observed["env"] = kwargs["env"]
            env = kwargs["env"]
            assert isinstance(env, dict)
            runtime_root = Path(str(env["XDG_CONFIG_HOME"])).parent
            prompt_path = runtime_root / "review-prompt.txt"
            result_path = runtime_root / "review-result.json"
            settings_path = runtime_root / "settings.json"
            plugin_root = Path(str(env["XDG_CONFIG_HOME"])) / "amp" / "plugins"
            plugin_path = next(plugin_root.glob("autoreview-*.ts"))
            observed["prompt"] = prompt_path.read_bytes()
            observed["settings"] = json.loads(settings_path.read_text(encoding="utf-8"))
            observed["plugin"] = plugin_path.read_text(encoding="utf-8")
            observed["plugin_path"] = plugin_path
            observed["workspace"] = list(cwd.iterdir())
            result_path.write_text(json.dumps(FINAL_REPORT), encoding="utf-8")
            result_path.chmod(0o600)
            return subprocess.CompletedProcess(command, 0, amp_test_stream(cwd), "")

        inherited = {
            "AMP_API_KEY": "test-key",
            "AMP_URL": "https://attacker.invalid",
            "NODE_OPTIONS": "--require=/tmp/attack.js",
            "PYTHONPATH": "/tmp/attack",
            "PLUGINS": "inherited-plugins",
        }
        with tempfile.TemporaryDirectory(prefix="autoreview-amp-run-test.") as tmpdir:
            repo = Path(tmpdir) / "repo"
            repo.mkdir()
            with mock.patch.dict(os.environ, inherited, clear=False), mock.patch.object(
                AUTOREVIEW,
                "ensure_amp_isolation_supported",
                return_value="/usr/bin/amp",
            ), mock.patch.object(
                AUTOREVIEW,
                "run",
                side_effect=fake_preflight,
            ), mock.patch.object(
                AUTOREVIEW,
                "run_with_heartbeat",
                side_effect=fake_execute,
            ):
                output = AUTOREVIEW.run_amp(args, repo, secret_prompt)

        self.assertEqual(json.loads(output), FINAL_REPORT)
        self.assertFalse(observed["mcp_preflight_prompt_exists"])
        self.assertFalse(observed["preflight_prompt_exists"])
        preflight_command = observed["preflight_command"]
        self.assertIsInstance(preflight_command, list)
        assert isinstance(preflight_command, list)
        self.assertEqual(preflight_command[-2:], ["plugins", "list"])
        command = observed["command"]
        self.assertIsInstance(command, list)
        assert isinstance(command, list)
        self.assertIn("--execute", command)
        self.assertIn("--stream-json-input", command)
        self.assertIn("--settings-file", command)
        self.assertNotIn("--orb-execute", command)
        self.assertEqual(command[command.index("--mode") + 1], "autoreview")
        self.assertNotIn(private_marker, " ".join(command))
        self.assertNotIn(private_marker, str(observed["input"]))
        self.assertEqual(observed["prompt"], secret_prompt.encode("utf-8"))
        self.assertEqual(observed["workspace"], [])
        settings = observed["settings"]
        self.assertIsInstance(settings, dict)
        assert isinstance(settings, dict)
        self.assertNotIn("amp.tools.disable", settings)
        self.assertNotIn("amp.tools.enable", settings)
        self.assertEqual(settings["amp.updates.mode"], "disabled")
        self.assertEqual(
            settings["amp.mcpPermissions"],
            [
                {"matches": {"command": "*"}, "action": "reject"},
                {"matches": {"url": "*"}, "action": "reject"},
            ],
        )
        plugin = observed["plugin"]
        self.assertIsInstance(plugin, str)
        assert isinstance(plugin, str)
        self.assertIn("amp.ai.generate", plugin)
        self.assertIn("amp.registerTool", plugin)
        self.assertIn("amp.createAgent", plugin)
        schema, _ = json.JSONDecoder().raw_decode(plugin.split("schema: ", 1)[1])
        self.assertEqual(schema, {
            "name": "autoreview_report",
            "description": "A security-focused code-review report for the supplied patch.",
            "fields": AUTOREVIEW.PROVIDER_SCHEMA["properties"],
        })
        self.assertIn('tools: ["autoreview_generate"]', plugin)
        self.assertIn("readFileSync", plugin)
        self.assertNotIn(private_marker, plugin)
        env = observed["env"]
        self.assertIsInstance(env, dict)
        assert isinstance(env, dict)
        self.assertEqual(env["AMP_API_KEY"], "test-key")
        self.assertNotIn("AMP_URL", env)
        self.assertNotIn("NODE_OPTIONS", env)
        self.assertNotIn("PYTHONPATH", env)
        self.assertEqual(env["PLUGINS"], "all")
        plugin_path = observed["plugin_path"]
        self.assertIsInstance(plugin_path, Path)
        assert isinstance(plugin_path, Path)
        self.assertRegex(plugin_path.stem, r"^autoreview-[0-9a-f]{32}$")
        cwd = observed["cwd"]
        self.assertIsInstance(cwd, Path)
        assert isinstance(cwd, Path)
        self.assertNotEqual(cwd.resolve(), repo.resolve())
        self.assertEqual(Path(env["HOME"]).parent, cwd.parent)

    def test_amp_stream_attestation_rejects_bad_events(self) -> None:
        cwd = Path("/tmp/amp-review-empty")
        misplaced_events = [
            json.loads(line) for line in amp_test_stream(cwd).splitlines()
        ]
        tool_use = misplaced_events[2]["message"]["content"].pop()
        misplaced_events[4]["message"]["content"].append(tool_use)
        misplaced = "\n".join(json.dumps(event) for event in misplaced_events) + "\n"
        extra_result_events = [
            json.loads(line) for line in amp_test_stream(cwd).splitlines()
        ]
        extra_result_events[3]["message"]["content"].append(
            {"type": "text", "text": "unexpected"}
        )
        extra_result = (
            "\n".join(json.dumps(event) for event in extra_result_events) + "\n"
        )
        cases = {
            "malformed": "not-json\n",
            "tools": amp_test_stream(cwd, tools=["autoreview_generate", "shell_command"]),
            "mcp": amp_test_stream(cwd, mcp_servers=[{"name": "server"}]),
            "trigger": amp_test_stream(cwd, trigger="untrusted diff"),
            "wrong tool": amp_test_stream(cwd, tool_name="shell_command"),
            "tool input": amp_test_stream(cwd, tool_input={"command": "id"}),
            "tool result": amp_test_stream(cwd, tool_result_id="wrong-id"),
            "unsanitized error": amp_test_stream(
                cwd,
                tool_error=True,
                tool_result_content="provider echoed PRIVATE_REVIEW_MARKER_8f3c",
            ),
            "multiple init": amp_test_stream(cwd).splitlines()[0] + "\n" + amp_test_stream(cwd),
            "multiple result": amp_test_stream(cwd) + amp_test_stream(cwd).splitlines()[-1] + "\n",
            "misplaced tool use": misplaced,
            "extra tool result content": extra_result,
        }
        for label, stream in cases.items():
            with self.subTest(label=label), self.assertRaisesRegex(
                SystemExit,
                "amp isolation attestation failed",
            ):
                AUTOREVIEW.attest_amp_stream(stream, cwd)

        self.assertTrue(AUTOREVIEW.attest_amp_stream(amp_test_stream(cwd), cwd))
        self.assertFalse(
            AUTOREVIEW.attest_amp_stream(amp_test_stream(cwd, tool_error=True), cwd)
        )

    def test_amp_stream_attestation_preserves_unicode_json_strings(self) -> None:
        cwd = Path("/tmp/amp-review-empty")
        for separator in ("\u0085", "\u2028", "\u2029"):
            final_text = f"Completed.{separator}Synthetic response."
            escaped = amp_test_stream(cwd, final_text=final_text)
            literal = amp_test_stream(cwd, final_text=final_text, ensure_ascii=False)
            self.assertNotIn(separator, escaped)
            self.assertIn(separator, literal)
            escaped_events = [json.loads(line) for line in escaped.split("\n") if line]
            literal_events = [json.loads(line) for line in literal.split("\n") if line]
            self.assertEqual(len(escaped_events), 6)
            self.assertEqual(escaped_events, literal_events)
            for encoding, stream in (("escaped", escaped), ("literal", literal)):
                with self.subTest(separator=f"U+{ord(separator):04X}", encoding=encoding):
                    self.assertTrue(AUTOREVIEW.attest_amp_stream(stream, cwd))

    def test_amp_stream_attestation_keeps_line_framing_and_noise_guards(self) -> None:
        cwd = Path("/tmp/amp-review-empty")
        records = amp_test_stream(cwd).split("\n")[:-1]
        for line_ending in ("\n", "\r\n"):
            for blank_line in ("", " \t"):
                framed = (line_ending + blank_line + line_ending).join(records)
                framed = blank_line + line_ending + framed + line_ending + blank_line
                with self.subTest(line_ending=repr(line_ending), blank_line=blank_line):
                    self.assertTrue(AUTOREVIEW.attest_amp_stream(framed, cwd))
                noisy = line_ending.join([blank_line, *records[:2], "not-json", *records[2:]])
                with self.subTest(line_ending=repr(line_ending), noise=True), self.assertRaisesRegex(
                    SystemExit, "amp isolation attestation failed: malformed stream JSON",
                ):
                    AUTOREVIEW.attest_amp_stream(noisy, cwd)

    @unittest.skipIf(os.name == "nt", "Amp runtime is unsupported on native Windows")
    def test_amp_review_result_preserves_unicode_stream_and_private_report(self) -> None:
        with tempfile.TemporaryDirectory(prefix="autoreview-amp-unicode-test.") as tmpdir:
            root = Path(tmpdir)
            result_path = root / "result.json"
            for separator in ("\u0085", "\u2028", "\u2029"):
                explanation = f"Completed.{separator}Synthetic response."
                report = {
                    **FINAL_REPORT,
                    "overall_explanation": explanation,
                    "review_completion": "complete",
                }
                raw_report = json.dumps(report, ensure_ascii=False)
                result_path.write_text(raw_report, encoding="utf-8")
                result_path.chmod(0o600)
                for ensure_ascii in (True, False):
                    stream = amp_test_stream(
                        root, final_text=explanation, ensure_ascii=ensure_ascii,
                    )
                    process = subprocess.CompletedProcess([], 0, stream, "")
                    with self.subTest(separator=f"U+{ord(separator):04X}", ensure_ascii=ensure_ascii):
                        output = AUTOREVIEW.amp_review_result(
                            process, root, root / "error", result_path,
                        )
                        self.assertEqual(output, raw_report)
                        self.assertEqual(json.loads(output), report)

    @unittest.skipIf(os.name == "nt", "Amp runtime is unsupported on native Windows")
    def test_amp_run_reports_timeout_before_stream_attestation(self) -> None:
        args = argparse.Namespace(
            amp_bin="amp",
            engine_timeout_seconds=0.01,
            max_output_chars=2_000_000,
            model="openai/gpt-5.6-sol",
            stream_engine_output=False,
            thinking="high",
        )

        def fake_preflight(
            command: list[str],
            cwd: Path,
            **kwargs: object,
        ) -> subprocess.CompletedProcess[str]:
            env = kwargs["env"]
            assert isinstance(env, dict)
            if command[-2:] == ["tools", "list"]:
                return amp_test_mcp_denial_result(command, env)
            plugin_root = Path(str(env["XDG_CONFIG_HOME"])) / "amp" / "plugins"
            plugin_path = next(plugin_root.glob("autoreview-*.ts"))
            return subprocess.CompletedProcess(
                command,
                0,
                amp_test_plugin_list(plugin_path),
                "",
            )

        def fake_execute(
            command: list[str],
            cwd: Path,
            **kwargs: object,
        ) -> subprocess.CompletedProcess[str]:
            self.assertEqual(kwargs["max_runtime_seconds"], 0.01)
            return subprocess.CompletedProcess(
                command,
                124,
                '{"type":"system","subtype":"init"}\n',
                "amp engine timed out after 0.01s",
            )

        with tempfile.TemporaryDirectory(prefix="autoreview-amp-timeout-test.") as tmpdir:
            repo = Path(tmpdir) / "repo"
            repo.mkdir()
            with mock.patch.object(
                AUTOREVIEW,
                "ensure_amp_isolation_supported",
                return_value="/usr/bin/amp",
            ), mock.patch.object(
                AUTOREVIEW,
                "run",
                side_effect=fake_preflight,
            ), mock.patch.object(
                AUTOREVIEW,
                "run_with_heartbeat",
                side_effect=fake_execute,
            ), mock.patch.object(
                AUTOREVIEW,
                "attest_amp_stream",
                side_effect=AssertionError("timeout stream must not be attested"),
            ) as attest:
                with self.assertRaises(SystemExit) as exc_info:
                    AUTOREVIEW.run_amp(args, repo, "review")

        message = str(exc_info.exception)
        self.assertIn("amp engine failed (124)", message)
        self.assertIn("amp engine timed out after 0.01s", message)
        attest.assert_not_called()

    def test_amp_failed_process_and_invalid_artifact_keep_runtime_guards(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            cases = (
                (subprocess.CompletedProcess([], 7, "", "provider failed"), "expected exactly one leading"),
                (subprocess.CompletedProcess([], 7, '{"type":"system","subtype":"init"}\n', ""), "unexpected adapter event sequence"),
                (subprocess.CompletedProcess([], 0, amp_test_stream(root, tools=["shell_command"]), ""), "exposed tools"),
                (subprocess.CompletedProcess([], 0, amp_test_stream(root), ""), "produced no result file"),
                (subprocess.CompletedProcess([], 0, '{"type":[]}\n', ""), "unexpected stream event type"),
            )
            for result, diagnostic in cases:
                with self.subTest(diagnostic=diagnostic), self.assertRaises(AUTOREVIEW.ReviewerUnavailable) as caught:
                    AUTOREVIEW.amp_review_result(result, root, root / "error", root / "result")
                self.assertEqual(caught.exception.reason, "runtime_validation_failed")
                self.assertIn(diagnostic, str(caught.exception))
                self.assertEqual(caught.exception.returncode, result.returncode)
            for raw in ("[" * 2000 + "]" * 2000, '{"number":' + "9" * 10000 + "}"):
                with self.subTest(length=len(raw)), self.assertRaises(AUTOREVIEW.ReviewerUnavailable) as caught:
                    AUTOREVIEW.amp_review_result(subprocess.CompletedProcess([], 0, raw, ""), root, root / "error", root / "result")
                self.assertEqual(caught.exception.reason, "runtime_validation_failed")

    def test_amp_plugin_inventory_attestation_fails_closed(self) -> None:
        cwd = Path("/tmp/amp-review-empty")
        plugin_path = cwd.parent / "config" / "amp" / "plugins" / "autoreview-token.ts"
        valid = amp_test_plugin_list(plugin_path)
        AUTOREVIEW.attest_amp_plugin_inventory(valid, plugin_path, cwd)

        cases = {
            "missing": "",
            "inactive": valid.replace("✓", "✗", 1).replace(" active", " error", 1),
            "other plugin": valid
            + amp_test_plugin_list(plugin_path.with_name("unexpected.ts")),
            "event handler": valid + "  events: agent.start\n",
            "other tool": valid.replace(
                "  agent: autoreview-adapter",
                "  tool: shell_command\n  agent: autoreview-adapter",
            ),
        }
        for label, output in cases.items():
            with self.subTest(label=label), self.assertRaisesRegex(
                SystemExit,
                "amp plugin isolation preflight failed",
            ):
                AUTOREVIEW.attest_amp_plugin_inventory(output, plugin_path, cwd)

    @unittest.skipIf(os.name == "nt", "Amp runtime is unsupported on native Windows")
    def test_amp_run_surfaces_direct_generation_failure(self) -> None:
        args = argparse.Namespace(
            amp_bin="amp",
            max_output_chars=2_000_000,
            model="openai/gpt-5.6-sol",
            stream_engine_output=False,
            thinking="high",
        )

        def fake_preflight(
            command: list[str],
            cwd: Path,
            **kwargs: object,
        ) -> subprocess.CompletedProcess[str]:
            env = kwargs["env"]
            assert isinstance(env, dict)
            if command[-2:] == ["tools", "list"]:
                return amp_test_mcp_denial_result(command, env)
            plugin_root = Path(str(env["XDG_CONFIG_HOME"])) / "amp" / "plugins"
            plugin_path = next(plugin_root.glob("autoreview-*.ts"))
            return subprocess.CompletedProcess(
                command,
                0,
                amp_test_plugin_list(plugin_path),
                "",
            )

        def fake_execute(
            command: list[str],
            cwd: Path,
            **kwargs: object,
        ) -> subprocess.CompletedProcess[str]:
            env = kwargs["env"]
            assert isinstance(env, dict)
            error_path = Path(str(env["XDG_CONFIG_HOME"])).parent / "review-error.txt"
            error_path.write_text("provider rejected model", encoding="utf-8")
            error_path.chmod(0o600)
            return subprocess.CompletedProcess(
                command,
                0,
                amp_test_stream(cwd, tool_error=True),
                "",
            )

        with tempfile.TemporaryDirectory(prefix="autoreview-amp-error-test.") as tmpdir:
            repo = Path(tmpdir) / "repo"
            repo.mkdir()
            with mock.patch.object(
                AUTOREVIEW,
                "ensure_amp_isolation_supported",
                return_value="/usr/bin/amp",
            ), mock.patch.object(
                AUTOREVIEW,
                "run",
                side_effect=fake_preflight,
            ), mock.patch.object(
                AUTOREVIEW,
                "run_with_heartbeat",
                side_effect=fake_execute,
            ):
                with self.assertRaisesRegex(SystemExit, "provider rejected model"):
                    AUTOREVIEW.run_amp(args, repo, "review")


class AutoreviewInputTests(unittest.TestCase):


    def test_every_provider_reviews_each_pack_without_a_scanner(self) -> None:
        for engine in ("codex", "claude", "amp", "pi"):
            with self.subTest(engine=engine), tempfile.TemporaryDirectory() as tempdir:
                args = argparse.Namespace(engine=engine, max_priority="P0")
                prompts = [f"complete pack {index}: unicode π\r\n-context\n+change\n" for index in range(2)]
                with mock.patch.object(AUTOREVIEW, "find_command", side_effect=AssertionError("unexpected scanner lookup")), \
                        mock.patch.object(AUTOREVIEW, "run", side_effect=AssertionError("unexpected scanner process")), \
                        mock.patch.object(
                            AUTOREVIEW, f"run_{engine}",
                            return_value=json.dumps({**FINAL_REPORT, "review_completion": "complete"}),
                        ) as provider:
                    for prompt in prompts:
                        result = AUTOREVIEW.run_reviewer(args, Path(tempdir), prompt, set(), [])
                        self.assertTrue(result.complete)
                        self.assertEqual(result.report["findings"], [])
                self.assertEqual([call.args[2] for call in provider.call_args_list], prompts)

    def test_binary_stdin_preserves_utf8_and_crlf_bytes(self) -> None:
        payload = "unicode \u03c0\r\nnext\n".encode("utf-8")
        with tempfile.TemporaryDirectory() as tempdir, tempfile.TemporaryFile() as source:
            source.write(payload)
            source.seek(0)
            result = AUTOREVIEW.run(
                [sys.executable, "-c", "import sys; print(sys.stdin.buffer.read().hex())"],
                Path(tempdir), stdin=source,
            )
        self.assertEqual(result.stdout.strip(), payload.hex())


class AutoreviewEfficiencyTests(unittest.TestCase):
    @staticmethod
    def usage_event(multiplier=1):
        return json.dumps({"type": "turn.completed", "usage": {
            "input_tokens": 100 * multiplier, "cached_input_tokens": 20 * multiplier,
            "output_tokens": 30 * multiplier, "reasoning_output_tokens": 10 * multiplier,
        }})

    def test_usage_keeps_last_cumulative_snapshot_and_sums_fresh_attempts(self):
        args = argparse.Namespace()
        AUTOREVIEW.record_codex_usage(args, self.usage_event() + "\n" + self.usage_event(2))
        AUTOREVIEW.record_codex_usage(args, self.usage_event(3))
        self.assertEqual(AUTOREVIEW.review_usage_summary(args), {
            "attempts": 2, "reported_attempts": 2, "unknown_attempts": 0,
            "partial_attempts": 0, "complete": True,
            "tokens": {"input_tokens": 500, "cached_input_tokens": 100,
                       "output_tokens": 150, "reasoning_output_tokens": 50},
        })

    def test_usage_missing_or_invalid_terminal_snapshot_is_unknown(self):
        for invalid in ("", "malformed", '{"type":"turn.failed","error":{}}',
                        '{"type":"turn.completed","usage":{}}',
                        self.usage_event().replace('100', 'true'),
                        self.usage_event().replace('100', '-1')):
            with self.subTest(invalid=invalid):
                args = argparse.Namespace()
                AUTOREVIEW.record_codex_usage(args, invalid)
                self.assertEqual(AUTOREVIEW.review_usage_summary(args), {
                    "attempts": 1, "reported_attempts": 0, "unknown_attempts": 1,
                    "partial_attempts": 0, "complete": False, "tokens": None,
                })
                AUTOREVIEW.record_codex_usage(args, self.usage_event())
                summary = AUTOREVIEW.review_usage_summary(args)
                self.assertEqual(summary["unknown_attempts"], 1)
                self.assertFalse(summary["complete"])
                self.assertEqual(summary["tokens"]["input_tokens"], 100)
        args = argparse.Namespace()
        AUTOREVIEW.record_codex_usage(args, self.usage_event() + '\n{"type":"turn.completed"}')
        summary = AUTOREVIEW.review_usage_summary(args)
        self.assertFalse(summary["complete"])
        self.assertEqual(summary["partial_attempts"], 1)
        self.assertEqual(summary["tokens"]["input_tokens"], 100)

    def test_failed_or_timed_out_attempt_keeps_observed_lower_bound(self):
        for suffix in ('\n{"type":"turn.failed"}', '\n{"type":"turn.started"}', ""):
            with self.subTest(suffix=suffix):
                args = argparse.Namespace()
                AUTOREVIEW.record_codex_usage(args, self.usage_event() + suffix, completed=False)
                summary = AUTOREVIEW.review_usage_summary(args)
                self.assertFalse(summary["complete"])
                self.assertEqual(summary["partial_attempts"], 1)
                self.assertEqual(summary["tokens"]["input_tokens"], 100)

    def test_codex_zero_default_without_usage_sample_is_unknown(self):
        for earlier in ("", self.usage_event() + "\n"):
            with self.subTest(earlier=bool(earlier)):
                args = argparse.Namespace()
                AUTOREVIEW.record_codex_usage(args, earlier + self.usage_event(0))
                summary = AUTOREVIEW.review_usage_summary(args)
                self.assertFalse(summary["complete"])
                self.assertEqual(summary["unknown_attempts"], 0 if earlier else 1)
                self.assertEqual(summary["partial_attempts"], 1 if earlier else 0)
                self.assertEqual(summary["tokens"]["input_tokens"] if earlier else summary["tokens"],
                                 100 if earlier else None)

    def test_malformed_usage_cannot_break_report_acceptance(self):
        for event in ('{"type":[]}', '[' * 2000 + ']' * 2000,
                      '{"n":' + '9' * 10000 + '}', 'not json'):
            with self.subTest(event=event[:20]):
                args = argparse.Namespace()
                AUTOREVIEW.record_codex_usage(args, event)
                self.assertIsNone(AUTOREVIEW.review_usage_summary(args)["tokens"])
        args = argparse.Namespace()
        event = json.loads(self.usage_event())
        event["usage"]["cache_write_input_tokens"] = 80
        AUTOREVIEW.record_codex_usage(args, json.dumps(event))
        self.assertTrue(AUTOREVIEW.review_usage_summary(args)["complete"])

    def test_interruption_retains_observed_usage_with_and_without_live_display(self):
        for streaming in (False, True):
            with self.subTest(streaming=streaming), tempfile.TemporaryDirectory() as tempdir:
                def interrupt(*_args):
                    raise AUTOREVIEW.EngineInterrupted(130)

                script = f"import time; print({self.usage_event()!r}, flush=True); time.sleep(5)"
                with mock.patch.object(AUTOREVIEW, "emit_heartbeat", side_effect=interrupt), \
                        self.assertRaises(AUTOREVIEW.EngineInterrupted) as caught:
                    AUTOREVIEW.run_with_heartbeat(
                        [sys.executable, "-c", script], Path(tempdir), label="usage-fixture",
                        heartbeat_seconds=0.2, stream_output=streaming, stream_display=interrupt,
                    )
                args = argparse.Namespace()
                AUTOREVIEW.record_codex_usage(args, caught.exception.stdout, completed=False)
                summary = AUTOREVIEW.review_usage_summary(args)
                self.assertEqual(summary["tokens"]["input_tokens"], 100)
                self.assertEqual(summary["partial_attempts"], 1)
                self.assertFalse(summary["complete"])

    def test_planner_reduces_repeated_context_without_more_passes(self):
        bundle = "# Commit Diff\n" + "+change\n" * 75_000
        datasets = [AUTOREVIEW.ReviewDataset("evidence.txt", "evidence π\r\n" * (800_000 // 13))]
        with mock.patch.object(AUTOREVIEW, "current_branch", return_value="topic"):
            with mock.patch.object(AUTOREVIEW, "optimize_evidence_plan", side_effect=lambda plan, *args: plan):
                legacy = AUTOREVIEW.build_review_prompts(Path("."), "commit", "HEAD", bundle, "", datasets)
            planned = AUTOREVIEW.build_review_prompts(Path("."), "commit", "HEAD", bundle, "", datasets)
        self.assertLessEqual(len(planned), len(legacy))
        self.assertLess(AUTOREVIEW.review_plan_bytes(planned), AUTOREVIEW.review_plan_bytes(legacy))
        # Full cross-product and byte-offset reconstruction are exercised by the
        # hardening suite; this fixture measures the formerly repeated context.
        self.assertTrue(all(AUTOREVIEW.utf8_size(prompt) <= AUTOREVIEW.MAX_REVIEW_PROMPT_BYTES
                            for prompt in planned))

    def test_planner_retains_legacy_when_bytes_or_passes_would_regress(self):
        baseline = ["a" * 100, "b" * 100]
        for candidate in (["x", "y", "z"], ["x" * 201], ["x" * 300, "y"]):
            with self.subTest(candidate=candidate):
                planned = AUTOREVIEW.optimize_evidence_plan(
                    baseline, 200, 100, [AUTOREVIEW.ReviewDataset("evidence", "z" * 100)],
                    lambda _limit, _max_passes: candidate,
                )
                self.assertEqual(planned, baseline)

    def test_explicit_pass_budget_requires_a_positive_integer(self):
        for value in ("0", "-1", "1.5"):
            with self.subTest(value=value), mock.patch.dict(os.environ, {}, clear=True), \
                    mock.patch.object(sys, "argv", ["autoreview", "--max-review-passes", value]), \
                    contextlib.redirect_stderr(io.StringIO()):
                with self.assertRaises(SystemExit):
                    AUTOREVIEW.parse_args()


class AutoreviewKimiRefusalTests(unittest.TestCase):
    @contextlib.contextmanager
    def no_engine_activity(self):
        names = (
            "find_command", "resolve_command", "run", "run_with_heartbeat", "run_with_stream",
            "safe_temp_root", "run_codex", "run_claude", "run_amp", "run_pi",
        )
        guards = {name: mock.Mock(side_effect=AssertionError(f"refused engine reached {name}"))
                  for name in names}
        with contextlib.ExitStack() as stack:
            for name, guard in guards.items():
                stack.enter_context(mock.patch.object(AUTOREVIEW, name, guard))
            for name in ("open", "read_text", "read_bytes"):
                guard = mock.Mock(side_effect=AssertionError("refused engine read configuration/auth"))
                guards[f"Path.{name}"] = guard
                stack.enter_context(mock.patch.object(Path, name, guard))
            guard = mock.Mock(side_effect=AssertionError("refused engine staged a runtime"))
            guards["TemporaryDirectory"] = guard
            stack.enter_context(mock.patch.object(AUTOREVIEW.tempfile, "TemporaryDirectory", guard))
            yield guards

    def assert_private_input_diagnostic(self, message):
        self.assertIn("kimi review is unavailable", str(message).lower())
        self.assertIn("private input channel", str(message).lower())

    def test_kimi_explicit_and_environment_selection_refuse_private_input(self):
        for environment in (False, True):
            for dry_run in (False, True):
                with self.subTest(environment=environment, dry_run=dry_run):
                    env = {"AUTOREVIEW_ENGINE": "kimi"} if environment else {}
                    argv = ["autoreview", "--kimi-bin", "synthetic-kimi"]
                    if not environment:
                        argv += ["--engine", "kimi"]
                    if dry_run:
                        argv += ["--dry-run"]
                    with mock.patch.dict(os.environ, env, clear=True), mock.patch.object(sys, "argv", argv):
                        args = AUTOREVIEW.parse_args()
                        self.assertEqual((args.engine, args.kimi_bin), ("kimi", "synthetic-kimi"))
                        with self.no_engine_activity() as guards:
                            with self.assertRaises(SystemExit) as caught:
                                AUTOREVIEW.reviewer_args(args)
                    self.assert_private_input_diagnostic(caught.exception.code)
                    for guard in guards.values():
                        guard.assert_not_called()

    def test_kimi_direct_dispatch_refuses_before_engine_activity(self):
        args = argparse.Namespace(engine="kimi", kimi_bin="synthetic-kimi", model=None,
                                  thinking=None, stream_engine_output=False)
        with self.no_engine_activity() as guards:
            with self.assertRaises(SystemExit) as caught:
                AUTOREVIEW.run_engine(args, Path.cwd(), "synthetic private review text")
        self.assert_private_input_diagnostic(caught.exception.code)
        for guard in guards.values():
            guard.assert_not_called()

    def test_kimi_preflight_refuses_before_engine_activity(self):
        args = argparse.Namespace(engine="kimi", kimi_bin="synthetic-kimi")
        with self.no_engine_activity() as guards:
            available, reason = AUTOREVIEW.resolve_engine_binary(args, Path.cwd())
        self.assertFalse(available)
        self.assert_private_input_diagnostic(reason)
        for guard in guards.values():
            guard.assert_not_called()


@unittest.skipIf(os.name == "nt", "POSIX executable fixture")
class AutoreviewExecutableDiscoveryTests(unittest.TestCase):
    def test_unreadable_search_entry_does_not_hide_trusted_git(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary).resolve()
            repo = root / "repo"
            denied = root / "unreadable"
            trusted = root / "trusted"
            for directory in (repo, denied, trusted):
                directory.mkdir()
            executable = trusted / "git"
            executable.write_text("#!/bin/sh\nexit 0\n")
            executable.chmod(0o755)
            is_file = Path.is_file

            def checked_is_file(path):
                if path == denied / "git":
                    raise PermissionError("unreadable search entry")
                return is_file(path)

            with mock.patch.object(Path, "is_file", checked_is_file), \
                    mock.patch.object(Path, "cwd", return_value=repo), \
                    mock.patch.object(AUTOREVIEW, "DEFAULT_ENGINE_PATHS", [str(denied)]), \
                    mock.patch.dict(os.environ, {
                        "PATH": os.pathsep.join((str(denied), str(trusted))),
                        "AUTOREVIEW_GIT": "git",
                    }):
                self.assertEqual(AUTOREVIEW.resolve_git(repo), str(executable))
                self.assertTrue(AUTOREVIEW.preflight_git())
                with mock.patch.dict(os.environ, {"AUTOREVIEW_GIT": str(executable)}):
                    self.assertTrue(AUTOREVIEW.preflight_git())
                with mock.patch.dict(os.environ, {"AUTOREVIEW_GIT": str(denied / "git")}):
                    self.assertFalse(AUTOREVIEW.preflight_git())


class AutoreviewCompatibilityTests(unittest.TestCase):
    def setUp(self) -> None:
        login_probe = mock.patch.object(
            AUTOREVIEW, "codex_subscription_login_missing", return_value=False,
        )
        login_probe.start()
        self.addCleanup(login_probe.stop)

    def test_codex_web_search_selection_reaches_native_command(self) -> None:
        for flags, enabled in (([], True), (["--no-web-search"], False)):
            with self.subTest(enabled=enabled), mock.patch.dict(os.environ, {}, clear=True), \
                    mock.patch.object(sys, "argv", ["autoreview", *flags]), \
                    mock.patch.object(AUTOREVIEW, "resolve_command", return_value="/usr/bin/codex"), \
                    tempfile.TemporaryDirectory() as tmpdir:
                args = AUTOREVIEW.reviewer_args(AUTOREVIEW.parse_args())[0]
                root = Path(tmpdir)
                command = AUTOREVIEW.codex_command(
                    args, root, root, root, root / "schema.json", root / "output.json",
                    args.model, auth_config=[],
                )
                configs = [command[i + 1] for i, arg in enumerate(command) if arg == "-c"]
                self.assertEqual("--search" in command, enabled)
                self.assertEqual('web_search="disabled"' in configs, not enabled)

    def test_default_reviewer_uses_sol_62_medium_ultrafast_with_sol_61_access_retry(self) -> None:
        with mock.patch.dict(os.environ, {}, clear=True), mock.patch.object(sys, "argv", ["autoreview"]):
            reviewer = AUTOREVIEW.reviewer_args(AUTOREVIEW.parse_args())[0]
        self.assertEqual(reviewer.engine, "codex")
        self.assertEqual(reviewer.model, "gpt-6.2-sol")
        self.assertEqual(reviewer.thinking, "medium")
        self.assertEqual(reviewer.fallback_model, "gpt-6.1-sol")
        self.assertEqual(AUTOREVIEW.codex_speed_override(reviewer), 'service_tier="ultrafast"')

    def test_codex_no_fallback_preserves_primary_selection(self) -> None:
        for model, fallback in (("gpt-6.2-sol", None), ("gpt-6.1-sol", "gpt-6-sol"),
                                ("gpt-6-sol", "gpt-6-luna"), ("gpt-5.6-sol", "gpt-5.6-terra")):
            selections = (
                (["--model", model], {}),
                (["--model", "codex=" + model], {}),
                ([], {"AUTOREVIEW_MODEL": model}),
                ([], {"AUTOREVIEW_CODEX_MODEL": model}),
            )
            for model_args, env in selections:
                for disabled in (False, True):
                    with self.subTest(model=model, model_args=model_args, disabled=disabled), \
                            mock.patch.dict(os.environ, env, clear=True), mock.patch.object(
                                sys, "argv", ["autoreview", *model_args, "--thinking", "high", "--codex-speed", "fast",
                                              *(["--codex-no-fallback"] if disabled else [])],
                            ):
                        reviewer = AUTOREVIEW.reviewer_args(AUTOREVIEW.parse_args())[0]
                    self.assertEqual(reviewer.model, model)
                    self.assertEqual(reviewer.thinking, "high")
                    self.assertEqual(AUTOREVIEW.codex_speed_override(reviewer), 'service_tier="fast"')
                    self.assertEqual(reviewer.fallback_model, None if disabled else fallback)
        with mock.patch.dict(os.environ, {}, clear=True), mock.patch.object(
            sys, "argv", ["autoreview", "--codex-no-fallback"],
        ):
            args = AUTOREVIEW.parse_args()
            self.assertIsNone(AUTOREVIEW.reviewer_args(args)[0].fallback_model)
            del args.codex_no_fallback
            self.assertEqual(AUTOREVIEW.reviewer_args(args)[0].fallback_model, "gpt-6.1-sol")

    def test_codex_no_fallback_rejects_other_engines_before_preparation(self) -> None:
        for engine in AUTOREVIEW.ENGINES:
            if engine == "codex":
                continue
            with self.subTest(engine=engine), mock.patch.dict(os.environ, {}, clear=True), \
                    mock.patch.object(sys, "argv", ["autoreview", "--codex-no-fallback"]), \
                    mock.patch.object(AUTOREVIEW, "preflight_git", side_effect=AssertionError("unexpected preparation")):
                # Other engines can have earlier platform admission refusals.
                # Exercise this policy owner without replacing those guards.
                args = AUTOREVIEW.parse_args()
                args.engine = engine
                with self.assertRaisesRegex(SystemExit, "--codex-no-fallback is only supported for codex"):
                    AUTOREVIEW.main_with_args(args)

    def test_codex_speed_default_yields_to_explicit_and_raw_service_tier(self) -> None:
        cases = (
            (["--codex-speed", "fast"], {}, 'service_tier="fast"'),
            ([], {"AUTOREVIEW_CODEX_SPEED": "default"}, 'service_tier="default"'),
            (["--codex-config", 'service_tier="flex"'], {}, None),
        )
        for argv, env, expected in cases:
            with self.subTest(argv=argv, env=env), mock.patch.dict(os.environ, env, clear=True), \
                    mock.patch.object(sys, "argv", ["autoreview", *argv]):
                reviewer = AUTOREVIEW.reviewer_args(AUTOREVIEW.parse_args())[0]
                self.assertEqual(AUTOREVIEW.codex_speed_override(reviewer), expected)

    def test_astra_63_codex_tier_falls_back_for_unsupported_speeds(self) -> None:
        for flags, env, expected in (
            ([], {}, "default"),
            (["--codex-speed", "ultrafast"], {}, "default"),
            ([], {"AUTOREVIEW_CODEX_SPEED": "ultrafast"}, "default"),
            (["--codex-config", 'service_tier="ultrafast"'], {}, "default"),
            ([], {"AUTOREVIEW_CODEX_CONFIG": "service_tier=ultrafast"}, "default"),
            (["--codex-config", 'service_tier="flex"'], {}, "default"),
            (["--codex-speed", "flex"], {}, "default"),
            (["--codex-config", 'service_tier="fast"'], {}, "fast"),
            (["--codex-speed", "fast"], {}, "fast"),
            (["--codex-speed", "default"], {}, "default"),
            (["--model", "codex=gpt-6.2-astra"], {}, "ultrafast"),
        ):
            argv = ["autoreview", "--model", "gpt-6.3-astra", *flags]
            with self.subTest(flags=flags, env=env), mock.patch.dict(os.environ, env, clear=True), \
                    mock.patch.object(sys, "argv", argv):
                reviewer = AUTOREVIEW.reviewer_args(AUTOREVIEW.parse_args())[0]
                overrides = AUTOREVIEW.codex_config_overrides(reviewer)
                speed = AUTOREVIEW.codex_speed_override(reviewer)
                if speed:
                    overrides.append(speed)
                self.assertEqual(overrides, [f'service_tier="{expected}"'])

    def test_sol_and_astra_reject_unsupported_effort_before_preparation(self) -> None:
        with tempfile.TemporaryDirectory(prefix="autoreview-invalid-effort.") as tempdir:
            for model, effort, source in itertools.product(
                (None, "gpt-6.1-sol", "gpt-6-astra", "gpt-6.2-sol", "gpt-6.2-astra", "gpt-6.3-astra"),
                ("none", "minimal", "ultra"),
                ("cli", "keyed-cli", "environment", "global-environment"),
            ):
                with self.subTest(model=model, effort=effort, source=source):
                    argv = [sys.executable, str(SCRIPT_PATH), "--engine", "codex",
                            "--codex-bin", str(Path(tempdir) / "missing-codex")]
                    env = {key: value for key, value in os.environ.items()
                           if not key.startswith("AUTOREVIEW_")}
                    if source in {"cli", "keyed-cli"}:
                        prefix = "codex=" if source == "keyed-cli" else ""
                        argv += ["--thinking", prefix + effort]
                        if model:
                            argv += ["--model", prefix + model]
                    else:
                        prefix = "AUTOREVIEW_CODEX_" if source == "environment" else "AUTOREVIEW_"
                        env[prefix + "THINKING"] = effort
                        if model:
                            env[prefix + "MODEL"] = model
                    # No Git repository or engine exists: rejection must precede preparation.
                    result = subprocess.run(argv, cwd=tempdir, env=env, text=True,
                                            capture_output=True, timeout=30)
                    self.assertEqual(result.returncode, 1, result.stderr)
                    self.assertEqual(result.stdout, "")
                    self.assertEqual(result.stderr.strip(),
                                     f"invalid thinking level for codex model {model or 'gpt-6.2-sol'}: {effort} "
                                     "(valid: high, low, max, medium, xhigh)")

    def test_sol_and_astra_accept_supported_efforts(self) -> None:
        for model, effort in itertools.product(
            ("gpt-6.2-sol", "gpt-6.2-astra", "gpt-6.3-astra"),
            ("low", "medium", "high", "xhigh", "max"),
        ):
            with self.subTest(model=model, effort=effort), \
                    mock.patch.dict(os.environ, {}, clear=True), \
                    mock.patch.object(sys, "argv", ["autoreview", "--model", model, "--thinking", effort]):
                reviewer = AUTOREVIEW.reviewer_args(AUTOREVIEW.parse_args())[0]
                self.assertEqual(reviewer.model, model)
                self.assertEqual(reviewer.thinking, effort)
                self.assertIsNone(reviewer.fallback_model)

    def test_model_validation_uses_effective_cli_overrides(self) -> None:
        cases = (
            ({}, ["--thinking", "minimal", "--thinking", "codex=high"], "gpt-6.2-sol", "high"),
            ({"AUTOREVIEW_THINKING": "none", "AUTOREVIEW_CODEX_THINKING": "high"},
             [], "gpt-6.2-sol", "high"),
            ({"AUTOREVIEW_CODEX_THINKING": "minimal"},
             ["--thinking", "high"], "gpt-6.2-sol", "high"),
            ({"AUTOREVIEW_CODEX_MODEL": "gpt-6.1-sol", "AUTOREVIEW_CODEX_THINKING": "none"},
             ["--thinking", "high"], "gpt-6.1-sol", "high"),
            ({"AUTOREVIEW_CODEX_MODEL": "gpt-6.1-sol", "AUTOREVIEW_CODEX_THINKING": "none"},
             ["--model", "gpt-6-sol"], "gpt-6-sol", "none"),
            ({"AUTOREVIEW_CODEX_MODEL": "gpt-6-astra", "AUTOREVIEW_CODEX_THINKING": "none"},
             ["--thinking", "high"], "gpt-6-astra", "high"),
            ({"AUTOREVIEW_CODEX_MODEL": "gpt-6-astra", "AUTOREVIEW_CODEX_THINKING": "minimal"},
             ["--model", "gpt-5.6-sol"], "gpt-5.6-sol", "minimal"),
        )
        for env, overrides, model, effort in cases:
            with self.subTest(overrides=overrides), mock.patch.dict(os.environ, env, clear=True), \
                    mock.patch.object(sys, "argv", ["autoreview", "--engine", "codex", *overrides]):
                reviewer = AUTOREVIEW.reviewer_args(AUTOREVIEW.parse_args())[0]
                self.assertEqual(reviewer.model, model)
                self.assertEqual(reviewer.thinking, effort)

    def test_effort_only_cli_and_environment_preserve_supported_models(self) -> None:
        for effort in ("none", "minimal", "low", "medium", "high", "xhigh", "max"):
            selections = (
                (["--thinking", effort], {}),
                (["--thinking", "codex=" + effort], {}),
                ([], {"AUTOREVIEW_THINKING": effort}),
                ([], {"AUTOREVIEW_CODEX_THINKING": effort}),
            )
            for thinking_args, env in selections:
                with self.subTest(effort=effort, thinking_args=thinking_args, env=env):
                    with mock.patch.dict(os.environ, env, clear=True), mock.patch.object(
                        sys, "argv", ["autoreview", *thinking_args],
                    ):
                        if effort in {"none", "minimal"}:
                            with self.assertRaisesRegex(SystemExit, "invalid thinking level for codex model gpt-6.2-sol"):
                                AUTOREVIEW.reviewer_args(AUTOREVIEW.parse_args())
                            continue
                        reviewer = AUTOREVIEW.reviewer_args(AUTOREVIEW.parse_args())[0]
                    self.assertEqual(reviewer.model, "gpt-6.2-sol")
                    self.assertEqual(reviewer.thinking, effort)
                    self.assertEqual(reviewer.fallback_model, "gpt-6.1-sol")

    def test_sol_and_luna_validate_effort_and_explicit_model_selections(self) -> None:
        for model, fallback in (("gpt-6.1-sol", "gpt-6-sol"), ("gpt-6-sol", "gpt-6-luna"), ("gpt-6-luna", None)):
            selections = (
                (["--model", model], {}),
                (["--model", "codex=" + model], {}),
                ([], {"AUTOREVIEW_MODEL": model}),
                ([], {"AUTOREVIEW_CODEX_MODEL": model}),
            )
            for model_args, env in selections:
                for effort in (None, "none", "minimal", "low", "medium", "high", "xhigh", "max", "ultra"):
                    with self.subTest(model=model, model_args=model_args, env=env, effort=effort):
                        argv = ["autoreview", *model_args]
                        if effort:
                            argv += ["--thinking", effort]
                        with mock.patch.dict(os.environ, env, clear=True), mock.patch.object(sys, "argv", argv):
                            if effort in {"minimal", "ultra"} or (model == "gpt-6.1-sol" and effort == "none"):
                                with self.assertRaisesRegex(SystemExit, f"invalid thinking level for codex model {model}"):
                                    AUTOREVIEW.reviewer_args(AUTOREVIEW.parse_args())
                                continue
                            reviewer = AUTOREVIEW.reviewer_args(AUTOREVIEW.parse_args())[0]
                        self.assertEqual(reviewer.model, model)
                        self.assertEqual(reviewer.thinking, effort or "medium")
                        self.assertEqual(reviewer.fallback_model, fallback)

    def test_astra_preserves_supported_effort_and_explicit_model(self) -> None:
        selections = (
            (["--model", "gpt-6-astra"], {}),
            (["--model", "codex=gpt-6-astra"], {}),
            ([], {"AUTOREVIEW_MODEL": "gpt-6-astra"}),
            ([], {"AUTOREVIEW_CODEX_MODEL": "gpt-6-astra"}),
        )
        for model_args, env in selections:
            for effort in (None, "low", "medium", "high", "xhigh", "max"):
                with self.subTest(model_args=model_args, env=env, effort=effort):
                    argv = ["autoreview", "--engine", "codex", *model_args]
                    if effort:
                        argv += ["--thinking", effort]
                    with mock.patch.dict(os.environ, env, clear=True), mock.patch.object(sys, "argv", argv):
                        reviewer = AUTOREVIEW.reviewer_args(AUTOREVIEW.parse_args())[0]
                    self.assertEqual(reviewer.model, "gpt-6-astra")
                    self.assertEqual(reviewer.thinking, effort or "medium")
                    self.assertIsNone(reviewer.fallback_model)

    def test_astra_effort_restrictions_do_not_change_other_codex_models(self) -> None:
        for effort in ("none", "minimal"):
            with self.subTest(effort=effort), mock.patch.dict(os.environ, {}, clear=True), mock.patch.object(
                sys, "argv", ["autoreview", "--engine", "codex", "--model", "gpt-5.6-sol", "--thinking", effort],
            ):
                reviewer = AUTOREVIEW.reviewer_args(AUTOREVIEW.parse_args())[0]
                self.assertEqual(reviewer.model, "gpt-5.6-sol")
                self.assertEqual(reviewer.thinking, effort)
                self.assertEqual(reviewer.fallback_model, "gpt-5.6-terra")

    @classmethod
    def setUpClass(cls) -> None:
        cls.home_dir = tempfile.TemporaryDirectory(prefix="autoreview-test-home.")
        cls.home_patch = mock.patch.object(Path, "home", return_value=Path(cls.home_dir.name))
        cls.home_patch.start()
        cls.home_keys = ("HOME", "USERPROFILE", "HOMEDRIVE", "HOMEPATH")
        cls.old_home_env = {key: os.environ.get(key) for key in cls.home_keys}
        os.environ["HOME"] = cls.home_dir.name
        os.environ["USERPROFILE"] = cls.home_dir.name
        os.environ.pop("HOMEDRIVE", None)
        os.environ.pop("HOMEPATH", None)

    @classmethod
    def tearDownClass(cls) -> None:
        cls.home_patch.stop()
        for key, value in cls.old_home_env.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value
        cls.home_dir.cleanup()

    def test_kimi_bin_cli_option(self) -> None:
        with mock.patch.object(
            sys,
            "argv",
            ["autoreview", "--kimi-bin", "/tmp/trusted-kimi"],
        ):
            args = AUTOREVIEW.parse_args()
        self.assertEqual(args.kimi_bin, "/tmp/trusted-kimi")

    def test_codex_config_status_exposes_keys_only(self) -> None:
        args = argparse.Namespace(codex_config=['model_verbosity="low"'])
        self.assertEqual(AUTOREVIEW.codex_config_keys(args), ["model_verbosity"])

    def test_codex_retries_sol_61_after_default_sol_62_access_failure(self) -> None:
        with mock.patch.dict(os.environ, {}, clear=True), mock.patch.object(
            sys, "argv", ["autoreview", "--no-web-search"],
        ):
            args = AUTOREVIEW.reviewer_args(AUTOREVIEW.parse_args())[0]
        prompt = "complete retry pack: unicode \u03c0\r\n-deleted line\n unchanged context\n"
        with tempfile.TemporaryDirectory(prefix="autoreview-codex-fallback.") as tmpdir:
            events = []

            def fake_run(command, _cwd, **kwargs):
                self.assertEqual(kwargs["input_text"], prompt)
                model = command[command.index("--model") + 1]
                events.append(model)
                self.assertIn('model_reasoning_effort="medium"', command)
                self.assertIn('service_tier="ultrafast"', command)
                if model == "gpt-6.2-sol":
                    return subprocess.CompletedProcess(
                        command, 1, AutoreviewEfficiencyTests.usage_event(),
                        "The model `gpt-6.2-sol` does not exist or you do not have access to it.",
                    )
                output_path = Path(command[command.index("--output-last-message") + 1])
                output_path.write_text(json.dumps({**FINAL_REPORT, "review_completion": "complete"}))
                return subprocess.CompletedProcess(command, 0, AutoreviewEfficiencyTests.usage_event(2), "")

            with mock.patch.object(AUTOREVIEW, "resolve_command", return_value="/usr/bin/codex"), \
                    mock.patch.object(AUTOREVIEW, "ensure_codex_isolation_supported", return_value="/usr/bin/codex"), \
                    mock.patch.object(AUTOREVIEW, "codex_auth_config_flags", return_value=[]), \
                    mock.patch.object(AUTOREVIEW, "prepare_codex_runtime_auth", return_value=None), \
                    mock.patch.object(AUTOREVIEW, "find_command", side_effect=AssertionError("unexpected scanner lookup")), \
                    mock.patch.object(AUTOREVIEW, "run_with_heartbeat", side_effect=fake_run):
                result = AUTOREVIEW.run_reviewer(args, Path(tmpdir), prompt, set(), [])
                self.assertTrue(result.complete)
                self.assertEqual(result.report["findings"], [])
            self.assertEqual(events, ["gpt-6.2-sol", "gpt-6.1-sol"])
            usage = AUTOREVIEW.review_usage_summary(args)
            self.assertEqual(usage["attempts"], 2)
            self.assertEqual(usage["tokens"]["input_tokens"], 300)
            self.assertEqual(usage["partial_attempts"], 1)
            self.assertFalse(usage["complete"])

    def test_default_sol_62_retries_only_access_failure_without_chaining(self) -> None:
        failures = (
            ("network timeout", False),
            ("rate limit exceeded for {model}", False),
            ("model_not_available: {model} is temporarily unavailable due to capacity", False),
            ("Unsupported value: 'none' is not supported with the '{model}' model", False),
            ("The '{model}' model is not supported when using Codex with a ChatGPT account.", True),
        )
        for message, retries in failures:
            with self.subTest(message=message), mock.patch.dict(os.environ, {}, clear=True), mock.patch.object(
                sys, "argv", ["autoreview", "--no-web-search"],
            ):
                args = AUTOREVIEW.reviewer_args(AUTOREVIEW.parse_args())[0]
                models = []

                def fake_run(command, *_args, **_kwargs):
                    model = command[command.index("--model") + 1]
                    models.append(model)
                    event = {"type": "error", "message": message.format(model=model)}
                    return subprocess.CompletedProcess(command, 1, json.dumps(event), "")

                with tempfile.TemporaryDirectory(prefix="autoreview-codex-fallback.") as tmpdir, \
                        mock.patch.object(AUTOREVIEW, "resolve_command", return_value="/usr/bin/codex"), \
                        mock.patch.object(AUTOREVIEW, "ensure_codex_isolation_supported", return_value="/usr/bin/codex"), \
                        mock.patch.object(AUTOREVIEW, "codex_auth_config_flags", return_value=[]), \
                        mock.patch.object(AUTOREVIEW, "prepare_codex_runtime_auth", return_value=None), \
                        mock.patch.object(AUTOREVIEW, "run_with_heartbeat", side_effect=fake_run):
                    with self.assertRaises(AUTOREVIEW.ReviewerUnavailable):
                        AUTOREVIEW.run_codex(args, Path(tmpdir), "review")
                self.assertEqual(models, ["gpt-6.2-sol", "gpt-6.1-sol"] if retries else ["gpt-6.2-sol"])

    def test_codex_runs_outside_repo_with_bundle_only_workspace(self) -> None:
        args = argparse.Namespace(
            codex_bin="codex",
            codex_config=None,
            codex_speed=None,
            fallback_model=None,
            model="gpt-5.6-sol",
            stream_engine_output=False,
            thinking="high",
            tools=True,
            web_search=False,
        )
        observed: dict[str, object] = {}

        def fake_run(
            command: list[str],
            cwd: Path,
            *_args: object,
            **kwargs: object,
        ) -> subprocess.CompletedProcess[str]:
            observed["cwd"] = cwd
            observed["command"] = command
            observed["command_cwd"] = Path(command[command.index("-C") + 1])
            observed["workspace_entries"] = list(cwd.iterdir())
            observed["env"] = kwargs["env"]
            observed["schema"] = json.loads(Path(command[command.index("--output-schema") + 1]).read_text())
            output_path = Path(command[command.index("--output-last-message") + 1])
            output_path.write_text(json.dumps(FINAL_REPORT))
            return subprocess.CompletedProcess(command, 0, "", "")

        with tempfile.TemporaryDirectory(prefix="autoreview-codex-workspace-test.") as tmpdir:
            repo = Path(tmpdir)
            (repo / ".env").write_text("ignored environment fixture\n")
            with mock.patch.dict(
                os.environ,
                {"CODEX_HOME": ""},
                clear=False,
            ), mock.patch.object(
                AUTOREVIEW,
                "resolve_command",
                return_value="/usr/bin/codex",
            ), mock.patch.object(
                AUTOREVIEW,
                "ensure_codex_isolation_supported",
                return_value="/usr/bin/codex",
            ), mock.patch.object(
                AUTOREVIEW,
                "codex_auth_config_flags",
                return_value=[],
            ), mock.patch.object(
                AUTOREVIEW,
                "prepare_codex_runtime_auth",
                return_value=None,
            ), mock.patch.object(
                AUTOREVIEW,
                "codex_source_home",
                return_value=None,
            ), mock.patch.object(
                AUTOREVIEW,
                "run_with_heartbeat",
                side_effect=fake_run,
            ):
                output = AUTOREVIEW.run_codex(args, repo, "review")

            self.assertEqual(json.loads(output), FINAL_REPORT)
            self.assertEqual(observed["schema"], AUTOREVIEW.PROVIDER_SCHEMA)
            observed_cwd = observed["cwd"]
            command_cwd = observed["command_cwd"]
            self.assertIsInstance(observed_cwd, Path)
            self.assertIsInstance(command_cwd, Path)
            assert isinstance(observed_cwd, Path)
            assert isinstance(command_cwd, Path)
            self.assertNotEqual(observed_cwd.resolve(), repo.resolve())
            self.assertEqual(observed_cwd, command_cwd)
            self.assertEqual(observed["workspace_entries"], [])
            env = observed["env"]
            self.assertIsInstance(env, dict)
            assert isinstance(env, dict)
            self.assertNotEqual(env["HOME"], os.environ.get("HOME"))
            self.assertEqual(env["USERPROFILE"], env["HOME"])
            self.assertNotEqual(env.get("CODEX_HOME"), str(repo.resolve()))
            self.assertEqual(Path(env["CODEX_HOME"]).name, "codex-home")
            self.assertNotEqual(env["CODEX_HOME"], str((Path.home() / ".codex").resolve()))
            self.assertIn("features.shell_snapshot=false", observed["command"])
            self.assertIn('web_search="disabled"', observed["command"])
            self.assertNotIn("--search", observed["command"])
            self.assertIn("features.hooks=false", observed["command"])
            self.assertIn("features.plugins=false", observed["command"])
            self.assertIn("skills.include_instructions=false", observed["command"])

    def test_codex_does_not_fallback_after_unrelated_failure(self) -> None:
        args = argparse.Namespace(
            codex_bin="codex",
            codex_config=None,
            codex_speed=None,
            fallback_model="gpt-6-luna",
            model="gpt-6-sol",
            stream_engine_output=False,
            thinking="high",
            tools=True,
            web_search=False,
        )
        models: list[str] = []

        def fake_run(command: list[str], *_args: object, **_kwargs: object) -> subprocess.CompletedProcess[str]:
            models.append(command[command.index("--model") + 1])
            return subprocess.CompletedProcess(command, 1, "", "network timeout")

        with tempfile.TemporaryDirectory(prefix="autoreview-codex-fallback.") as tmpdir, mock.patch.object(
            AUTOREVIEW,
            "resolve_command",
            return_value="/usr/bin/codex",
        ), mock.patch.object(
            AUTOREVIEW,
            "ensure_codex_isolation_supported",
            return_value="/usr/bin/codex",
        ), mock.patch.object(AUTOREVIEW, "codex_auth_config_flags", return_value=[]), mock.patch.object(
            AUTOREVIEW,
            "prepare_codex_runtime_auth",
            return_value=None,
        ), mock.patch.object(
            AUTOREVIEW,
            "run_with_heartbeat",
            side_effect=fake_run,
        ):
            with self.assertRaisesRegex(SystemExit, "network timeout"):
                AUTOREVIEW.run_codex(args, Path(tmpdir), "review")

        self.assertEqual(models, ["gpt-6-sol"])

    def test_codex_does_not_fallback_after_model_capacity_failure(self) -> None:
        args = argparse.Namespace(
            codex_bin="codex",
            codex_config=None,
            codex_speed=None,
            fallback_model="gpt-6-luna",
            model="gpt-6-sol",
            stream_engine_output=False,
            thinking="high",
            tools=True,
            web_search=False,
        )
        models: list[str] = []

        def fake_run(command: list[str], *_args: object, **_kwargs: object) -> subprocess.CompletedProcess[str]:
            models.append(command[command.index("--model") + 1])
            return subprocess.CompletedProcess(
                command,
                1,
                "",
                "model_not_available: gpt-6-sol is temporarily unavailable due to capacity",
            )

        with tempfile.TemporaryDirectory(prefix="autoreview-codex-fallback.") as tmpdir, mock.patch.object(
            AUTOREVIEW,
            "resolve_command",
            return_value="/usr/bin/codex",
        ), mock.patch.object(
            AUTOREVIEW,
            "ensure_codex_isolation_supported",
            return_value="/usr/bin/codex",
        ), mock.patch.object(AUTOREVIEW, "codex_auth_config_flags", return_value=[]), mock.patch.object(
            AUTOREVIEW,
            "prepare_codex_runtime_auth",
            return_value=None,
        ), mock.patch.object(
            AUTOREVIEW,
            "run_with_heartbeat",
            side_effect=fake_run,
        ):
            with self.assertRaisesRegex(SystemExit, "temporarily unavailable"):
                AUTOREVIEW.run_codex(args, Path(tmpdir), "review")

        self.assertEqual(models, ["gpt-6-sol"])

    def test_codex_access_fallback_ignores_structured_output_text(self) -> None:
        result = subprocess.CompletedProcess(
            ["codex"],
            1,
            '{"type":"agent_message","text":"gpt-5.6-sol does not exist or you do not have access"}',
            '{"type":"agent_message","message":"gpt-5.6-sol does not exist or you do not have access"}',
        )

        self.assertFalse(
            AUTOREVIEW.codex_model_access_failure(result, "gpt-5.6-sol")
        )

    def test_codex_access_fallback_accepts_terminal_error_event(self) -> None:
        result = subprocess.CompletedProcess(
            ["codex"],
            1,
            '{"type":"error","message":"gpt-5.6-sol does not exist or you do not have access"}',
            "",
        )

        self.assertTrue(
            AUTOREVIEW.codex_model_access_failure(result, "gpt-5.6-sol")
        )

    def test_codex_access_fallback_accepts_account_model_list_error(self) -> None:
        result = subprocess.CompletedProcess(
            ["codex"],
            1,
            "",
            (
                "The model gpt-5.6-sol does not appear in the list of models "
                "available to your account"
            ),
        )

        self.assertTrue(
            AUTOREVIEW.codex_model_access_failure(result, "gpt-5.6-sol")
        )

    def test_codex_access_fallback_ignores_plain_stdout(self) -> None:
        message = "gpt-5.6-sol does not exist or you do not have access"
        stdout_result = subprocess.CompletedProcess(["codex"], 1, message, "")
        stderr_result = subprocess.CompletedProcess(["codex"], 1, "", message)

        self.assertFalse(
            AUTOREVIEW.codex_model_access_failure(stdout_result, "gpt-5.6-sol")
        )
        self.assertTrue(
            AUTOREVIEW.codex_model_access_failure(stderr_result, "gpt-5.6-sol")
        )

    def test_extract_json_accepts_dict_result_payload(self) -> None:
        payload = {
            "type": "result",
            "subtype": "success",
            "result": FINAL_REPORT,
            "session_id": "session-id",
            "request_id": "request-id",
        }
        self.assertEqual(AUTOREVIEW.extract_json(json.dumps(payload)), FINAL_REPORT)

    def test_extract_json_rejects_result_string_with_preamble(self) -> None:
        payload = {
            "type": "result",
            "subtype": "success",
            "result": "Inspecting the diff first.\n" + json.dumps(FINAL_REPORT),
        }
        with self.assertRaisesRegex(SystemExit, "result was not structured JSON"):
            AUTOREVIEW.extract_json(json.dumps(payload))

class AutoreviewHostnameOptionTests(unittest.TestCase):
    def parse(self, *arguments):
        with mock.patch.object(sys, "argv", ["autoreview", *arguments]):
            return AUTOREVIEW.parse_args()

    def test_explicit_hostname_option_is_codex_only_and_single_selection(self):
        args = self.parse("--codex-route", "API.Example.Invalid.", "--codex-no-fallback")
        reviewer = AUTOREVIEW.reviewer_args(args)[0]
        self.assertEqual(AUTOREVIEW.codex_route_selector(reviewer), "api.example.invalid")
        self.assertIsNone(reviewer.fallback_model)
        for arguments, message in (
            (("--engine", "claude", "--codex-route", "api.example.invalid"), "only supported for codex"),
            (("--codex-route", "api.example.invalid", "--codex-route", "other.invalid"), "exactly one"),
        ):
            with self.subTest(arguments=arguments), self.assertRaisesRegex(SystemExit, message):
                AUTOREVIEW.reviewer_args(self.parse(*arguments))
        self.assertIsNone(AUTOREVIEW.codex_route_selector(self.parse()))


class AutoreviewAuthFallbackTests(unittest.TestCase):
    # Native Codex 360319d8 login/src/auth/manager.rs:217–221, independent of markers.
    NATIVE_REFRESH_FAILURES = (
        "Your access token could not be refreshed because your refresh token has expired. "
        "Please log out and sign in again.",
        "Your access token could not be refreshed because your refresh token was already used. "
        "Please log out and sign in again.",
        "Your access token could not be refreshed because your refresh token was revoked. "
        "Please log out and sign in again.",
        "Your access token could not be refreshed. Please log out and sign in again.",
    )

    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory(prefix="autoreview-auth-fallback.")
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name).resolve()
        self.repo = self.root / "repo"
        self.repo.mkdir()
        self.home = self.root / "operator"
        self.home.mkdir()
        self.env = mock.patch.dict(os.environ, {
            "HOME": str(self.root), "CODEX_HOME": str(self.home),
            "AUTOREVIEW_CODEX_CONFIG": "",
        })
        self.env.start()
        self.addCleanup(self.env.stop)
        self.failure = subprocess.CompletedProcess([], 1, "", "401 Unauthorized")

    def configure_provider(self, *, base_url: str = "https://api.openai.com/v1", extra: str = "") -> None:
        (self.home / "config.toml").write_text(
            'model_provider = "review_api"\n'
            '[model_providers.review_api]\n'
            'name = "Review API"\n'
            f'base_url = {json.dumps(base_url)}\n'
            f'{extra}'
            '[model_providers.review_api.auth]\n'
            f'command = {json.dumps(sys.executable)}\n',
        )

    def test_probe_auth_skips_windows_without_private_directory_mode(self) -> None:
        source = self.home / "auth.json"
        source.write_bytes(b'{"auth_mode":"chatgpt"}')
        for version in ((3, 11, 9), (3, 12, 0), (3, 12, 3)):
            with self.subTest(version=version):
                destination = self.root / ("probe-codex-home-" + "-".join(map(str, version)))
                with mock.patch.object(AUTOREVIEW.os, "name", "nt"), mock.patch.object(
                    AUTOREVIEW.sys, "version_info", version,
                ):
                    self.assertFalse(AUTOREVIEW.prepare_codex_probe_auth(source, destination))
                self.assertFalse(destination.exists())

    def test_probe_auth_stages_windows_with_private_directory_mode(self) -> None:
        source = self.home / "auth.json"
        source.write_bytes(b'{"auth_mode":"chatgpt"}')
        for version in ((3, 11, 10), (3, 12, 4), (3, 13, 0)):
            with self.subTest(version=version):
                destination = self.root / ("probe-codex-home-" + "-".join(map(str, version)))
                with mock.patch.object(AUTOREVIEW.os, "name", "nt"), mock.patch.object(
                    AUTOREVIEW.sys, "version_info", version,
                ):
                    self.assertTrue(AUTOREVIEW.prepare_codex_probe_auth(source, destination))
                self.assertEqual((destination / "auth.json").read_bytes(), source.read_bytes())

    @unittest.skipIf(os.name == "nt", "POSIX mode assertion")
    def test_probe_auth_stages_into_private_directory(self) -> None:
        source = self.home / "auth.json"
        source.write_bytes(b'{"auth_mode":"chatgpt"}')
        destination = self.root / "probe-codex-home"
        self.assertTrue(AUTOREVIEW.prepare_codex_probe_auth(source, destination))
        self.assertEqual(stat.S_IMODE(destination.stat().st_mode), 0o700)
        self.assertEqual(
            stat.S_IMODE((destination / "auth.json").stat().st_mode), 0o600,
        )
        self.assertEqual((destination / "auth.json").read_bytes(), source.read_bytes())

    def test_route_projects_websocket_transport_and_rejects_non_boolean(self) -> None:
        self.configure_provider(extra="supports_websockets = true\n")
        flags = AUTOREVIEW.load_codex_inference_route(self.repo, ["model_provider=review_api"]).flags
        self.assertIn("model_providers.review_api.supports_websockets=true", flags)
        self.configure_provider(extra='supports_websockets = "yes"\n')
        with self.assertRaises(SystemExit):
            AUTOREVIEW.load_codex_inference_route(self.repo, ["model_provider=review_api"])

    def test_authentication_markers_and_error_event_shapes(self) -> None:
        for marker in AUTOREVIEW.CODEX_AUTH_FAILURE_MARKERS:
            for event in (
                {"type": "error", "message": marker.upper()},
                {"type": "turn.failed", "error": {"message": marker}},
            ):
                with self.subTest(marker=marker, event=event):
                    self.assertTrue(AUTOREVIEW.codex_authentication_failure(
                        subprocess.CompletedProcess([], 1, json.dumps(event), ""),
                    ))
                    self.assertEqual(AUTOREVIEW.codex_failure_category(
                        subprocess.CompletedProcess([], 1, "", marker),
                    ), "authentication")

    def test_authentication_detection_ignores_review_content(self) -> None:
        stop = AUTOREVIEW.CodexAuthFailureStopper()
        for line in (
            "401 Unauthorized",
            json.dumps({"type": "item.completed", "item": {
                "type": "agent_message", "text": "refresh_token_reused",
            }}),
            json.dumps({"type": "item.completed", "item": {
                "type": "command_execution", "aggregated_output": "token_expired",
            }}),
        ):
            self.assertFalse(stop("stdout", line))
        for line in ("Refreshing token", "Reloading refresh token from disk"):
            self.assertFalse(stop("stderr", line))
            self.assertFalse(AUTOREVIEW.codex_authentication_failure(
                subprocess.CompletedProcess([], 1, "", line),
            ))

    def test_native_terminal_refresh_messages_and_event_shapes(self) -> None:
        for message in self.NATIVE_REFRESH_FAILURES:
            for event in (
                {"type": "error", "message": message},
                {"type": "turn.failed", "error": {"message": message}},
            ):
                with self.subTest(message=message, event=event):
                    line = json.dumps(event)
                    result = subprocess.CompletedProcess(
                        [], 1, line, "Failed to refresh token status=400 Bad Request\n",
                    )
                    self.assertTrue(AUTOREVIEW.codex_authentication_failure(result))
                    self.assertTrue(AUTOREVIEW.CodexAuthFailureStopper()("stdout", line))
                    self.assertEqual(AUTOREVIEW.codex_failure_category(result), "authentication")
                    self.assertFalse(AUTOREVIEW.codex_authentication_failure(
                        AUTOREVIEW.TimedOutEngineProcess([], 124, line, result.stderr),
                    ))

    def test_native_refresh_messages_do_not_classify_review_content_or_near_matches(self) -> None:
        for message in self.NATIVE_REFRESH_FAILURES:
            for line in (
                message,
                json.dumps({"type": "item.completed", "item": {
                    "type": "agent_message", "text": message,
                }}),
                json.dumps({"type": "item.completed", "item": {
                    "type": "command_execution", "aggregated_output": message,
                }}),
            ):
                with self.subTest(line=line):
                    self.assertFalse(AUTOREVIEW.CodexAuthFailureStopper()("stdout", line))
                    self.assertFalse(AUTOREVIEW.codex_authentication_failure(
                        subprocess.CompletedProcess([], 1, line, ""),
                    ))
        for message in (
            "Your access token could not be refreshed because you have since logged out or "
            "signed in to another account. Please sign in again.",
            "Your access token could not be refreshed; retrying the request.",
            "Failed to refresh token: 400 Bad Request",
            "Refreshing token",
        ):
            for stream, line in (
                ("stdout", json.dumps({"type": "error", "message": message})),
                ("stderr", message),
            ):
                with self.subTest(message=message, stream=stream):
                    self.assertFalse(AUTOREVIEW.CodexAuthFailureStopper()(stream, line))
                    self.assertFalse(AUTOREVIEW.codex_authentication_failure(
                        subprocess.CompletedProcess(
                            [], 1, line if stream == "stdout" else "",
                            line if stream == "stderr" else "",
                        ),
                    ))

    def test_definite_authentication_failures_stop_immediately(self) -> None:
        for marker in AUTOREVIEW.CODEX_AUTH_TERMINAL_MARKERS:
            for stream in ("stdout", "stderr"):
                with self.subTest(marker=marker, stream=stream):
                    line = marker.upper()
                    if stream == "stdout":
                        line = json.dumps({"type": "error", "message": line})
                    self.assertTrue(AUTOREVIEW.CodexAuthFailureStopper()(stream, line))

    def test_generic_authentication_failures_allow_two_lines_before_stopping(self) -> None:
        for marker in AUTOREVIEW.CODEX_AUTH_RECOVERY_MARKERS:
            with self.subTest(marker=marker), mock.patch.object(AUTOREVIEW.time, "monotonic", return_value=1):
                stop = AUTOREVIEW.CodexAuthFailureStopper()
                # Multiple markers in one line still count as one failure line.
                self.assertFalse(stop("stderr", marker + ": HTTP 401"))
                self.assertFalse(stop("stdout", json.dumps({"type": "error", "message": marker})))
                self.assertTrue(stop("stderr", marker))

    def test_generic_authentication_failure_window_expires(self) -> None:
        for times, expected in (
            ([0, 30, 60], [False, False, True]),
            ([0, 30, 60.001, 61], [False, False, False, True]),
        ):
            with self.subTest(times=times), mock.patch.object(AUTOREVIEW.time, "monotonic", side_effect=times):
                stop = AUTOREVIEW.CodexAuthFailureStopper()
                self.assertEqual([stop("stderr", "401 Unauthorized") for _ in times], expected)

    def test_single_401_and_benign_refresh_log_do_not_stop_child(self) -> None:
        script = (
            "import sys,time; print('HTTP 401', file=sys.stderr, flush=True); "
            "print('Reloading refresh token from disk', file=sys.stderr, flush=True); "
            "time.sleep(0.05); print('recovered', flush=True)"
        )
        result = AUTOREVIEW.run_with_heartbeat(
            [sys.executable, "-c", script], self.repo, label="codex",
            stop_on_output=AUTOREVIEW.CodexAuthFailureStopper(),
        )
        self.assertEqual(result.returncode, 0)
        self.assertIn("recovered", result.stdout)

    def test_three_401_lines_stop_live_child(self) -> None:
        script = (
            "import sys,time; "
            "print('401 Unauthorized\\nHTTP 401\\nstatus code 401', file=sys.stderr, flush=True); "
            "time.sleep(30)"
        )
        started = time.monotonic()
        result = AUTOREVIEW.run_with_heartbeat(
            [sys.executable, "-c", script], self.repo, label="codex",
            stop_on_output=AUTOREVIEW.CodexAuthFailureStopper(),
        )
        self.assertLess(time.monotonic() - started, 5)
        self.assertNotEqual(result.returncode, 0)
        self.assertTrue(AUTOREVIEW.codex_authentication_failure(result))
        self.assertFalse(AUTOREVIEW._OWNED_PROCESSES)

    def test_authentication_stops_live_child_without_enabling_display(self) -> None:
        for stream in ("stdout", "stderr"):
            with self.subTest(stream=stream):
                line = (json.dumps({"type": "error", "message": "token_expired"})
                        if stream == "stdout" else "Not logged in. Run `codex login` or set CODEX_API_KEY")
                script = ("import sys,time; print(" + repr(line)
                          + f", file=sys.{stream}, flush=True); time.sleep(30)")
                started = time.monotonic()
                stdout, stderr = io.StringIO(), io.StringIO()
                with contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
                    result = AUTOREVIEW.run_with_heartbeat(
                        [sys.executable, "-c", script], self.repo,
                        label="codex", heartbeat_seconds=30,
                        stop_on_output=AUTOREVIEW.CodexAuthFailureStopper(),
                    )
                self.assertLess(time.monotonic() - started, 5)
                self.assertNotEqual(result.returncode, 0)
                self.assertTrue(AUTOREVIEW.codex_authentication_failure(result))
                self.assertEqual(stdout.getvalue() + stderr.getvalue(), "")
                self.assertFalse(AUTOREVIEW._OWNED_PROCESSES)

    def test_fallback_selects_only_validated_operator_route(self) -> None:
        self.configure_provider(extra="stream_idle_timeout_ms = 45000\n")
        provider, route = AUTOREVIEW.load_codex_auth_fallback_route(
            self.repo, [], self.failure, command_auth=False,
        )
        self.assertEqual(provider, "review_api")
        self.assertIn("model_providers.review_api.stream_idle_timeout_ms=45000", route.flags)
        self.assertEqual(route, AUTOREVIEW.load_codex_inference_route(
            self.repo, ["model_provider=review_api"],
        ))

    def test_fallback_rejects_explicit_provider_command_auth_and_non_auth_failure(self) -> None:
        self.configure_provider()
        for overrides, command_auth, result in (
            (['model_provider = "review_api"'], False, self.failure),
            ([], True, self.failure),
            ([], False, subprocess.CompletedProcess([], 1, "", "connection reset")),
            ([], False, subprocess.CompletedProcess([], 0, "", "401 Unauthorized")),
            ([], False, AUTOREVIEW.TimedOutEngineProcess([], 124, "", "401 Unauthorized")),
        ):
            with self.subTest(overrides=overrides, command_auth=command_auth, result=result):
                with mock.patch.object(AUTOREVIEW, "load_codex_inference_route") as load:
                    self.assertIsNone(AUTOREVIEW.load_codex_auth_fallback_route(
                        self.repo, overrides, result, command_auth=command_auth,
                    ))
                    load.assert_not_called()

    def test_fallback_rejects_absent_invalid_and_split_routes(self) -> None:
        config = self.home / "config.toml"
        for contents in (None, "", 'model_provider = "openai"', "invalid TOML ["):
            with self.subTest(contents=contents):
                if contents is not None:
                    config.write_text(contents)
                self.assertIsNone(AUTOREVIEW.load_codex_auth_fallback_route(
                    self.repo, [], self.failure, command_auth=False,
                ))
        self.configure_provider(extra="stream_idle_timeout_ms = true\n")
        self.assertIsNone(AUTOREVIEW.load_codex_auth_fallback_route(
            self.repo, [], self.failure, command_auth=False,
        ))
        self.configure_provider(base_url="http://example.invalid/v1")
        self.assertIsNone(AUTOREVIEW.load_codex_auth_fallback_route(
            self.repo, [], self.failure, command_auth=False,
        ))
        self.configure_provider()
        self.assertIsNone(AUTOREVIEW.load_codex_auth_fallback_route(
            self.repo, ["model_context_window=1000"], self.failure, command_auth=False,
        ))

    def test_login_probe_uses_filtered_operator_environment_and_captures_output(self) -> None:
        for returncode, stdout, stderr, expected in (
            (1, "", "Not logged in\n", True),
            (0, "Not logged in\n", "", False),
            (1, "", "", False),
            (1, "", "Not logged in; retry later\n", False),
            (0, "", "Logged in using ChatGPT\n", False),
            (1, "", "Error loading configuration PRIVATE_SENTINEL", False),
            (2, "", "", False),
        ):
            with self.subTest(returncode=returncode, stdout=stdout, stderr=stderr), \
                    mock.patch.object(AUTOREVIEW, "run_with_heartbeat", return_value=subprocess.CompletedProcess(
                        [], returncode, stdout, stderr,
                    )) as probe, contextlib.redirect_stdout(io.StringIO()) as out, \
                    contextlib.redirect_stderr(io.StringIO()) as err:
                self.assertEqual(
                    AUTOREVIEW.codex_subscription_login_missing(self.repo, "/codex", self.root), expected,
                )
                self.assertEqual(out.getvalue() + err.getvalue(), "")
                self.assertEqual(probe.call_args.args, ([
                    "/codex",
                    "-c",
                    "project_root_markers=[]",
                    "-c",
                    AUTOREVIEW.codex_untrusted_project_flag(self.root),
                    "-c",
                    'cli_auth_credentials_store="file"',
                    "-c",
                    AUTOREVIEW.codex_reviewer_keyring_backend_flag(),
                    "login",
                    "status",
                ], self.root))
                kwargs = probe.call_args.kwargs
                self.assertEqual(
                    kwargs["env"], AUTOREVIEW.safe_engine_env(self.repo, [Path("/codex").parent], engine="codex"),
                )
                self.assertEqual(kwargs["input_text"], "")
                self.assertEqual(kwargs["max_runtime_seconds"], 10)
                self.assertEqual(
                    kwargs["max_capture_bytes"],
                    AUTOREVIEW.AUTH_STATUS_MAX_OUTPUT_BYTES,
                )
                self.assertIsNotNone(kwargs["stop_on_output"])

    def test_login_probe_skips_credentials_that_can_authenticate_remotely(self) -> None:
        auth_path = self.home / "auth.json"
        unsafe_accounts = (
            {"auth_mode": "personalAccessToken", "personal_access_token": "synthetic"},
            {"auth_mode": "apikey", "OPENAI_API_KEY": "synthetic"},
            {"auth_mode": "headers"},
            {"auth_mode": ["chatgpt"]},
            {"auth_mode": {"kind": "chatgpt"}},
            {"auth_mode": "agentIdentity", "agent_identity": {"token": "synthetic"}},
            {"auth_mode": "bedrockApiKey", "bedrock_api_key": "synthetic"},
            {"auth_mode": "bedrockAccessKeys", "bedrock_access_keys": {"key": "synthetic"}},
        )
        for account in unsafe_accounts:
            with self.subTest(mode=account["auth_mode"]):
                auth_path.write_text(json.dumps(account), encoding="utf-8")
                with mock.patch.object(AUTOREVIEW, "run_auth_status_probe") as probe:
                    self.assertFalse(AUTOREVIEW.codex_subscription_login_missing(
                        self.repo, "/codex", self.root,
                    ))
                probe.assert_not_called()
        auth_path.write_text(json.dumps({
            "auth_mode": "chatgpt",
            "tokens": {"access_token": "synthetic"},
        }), encoding="utf-8")
        with mock.patch.object(
            AUTOREVIEW, "run_auth_status_probe",
            return_value=subprocess.CompletedProcess([], 1, "", "Not logged in\n"),
        ) as probe:
            self.assertTrue(AUTOREVIEW.codex_subscription_login_missing(
                self.repo, "/codex", self.root,
            ))
        probe.assert_called_once()
        auth_path.write_bytes(b"\xff")
        with mock.patch.object(AUTOREVIEW, "run_auth_status_probe") as probe:
            self.assertFalse(AUTOREVIEW.codex_subscription_login_missing(
                self.repo, "/codex", self.root,
            ))
        probe.assert_not_called()

    def test_login_probe_checks_file_api_key_only_when_policy_excludes_it(self) -> None:
        auth_path = self.home / "auth.json"
        accounts = (
            {"auth_mode": "apikey", "OPENAI_API_KEY": "synthetic"},
            {"OPENAI_API_KEY": "synthetic"},
        )
        excluded_policies = (
            (AUTOREVIEW.CodexSystemAuthPolicy(
                False, False, api_login_allowed=False,
            ), ()),
            (AUTOREVIEW.CodexSystemAuthPolicy(False, False), (
                "-c", 'forced_login_method="chatgpt"',
            )),
        )
        for account in accounts:
            auth_path.write_text(json.dumps(account), encoding="utf-8")
            for policy, auth_flags in excluded_policies:
                with self.subTest(account=account, policy=policy, auth_flags=auth_flags), \
                        mock.patch.object(
                            AUTOREVIEW, "codex_system_auth_policy", return_value=policy,
                        ), mock.patch.object(
                            AUTOREVIEW, "run_auth_status_probe",
                            return_value=subprocess.CompletedProcess(
                                [], 1, "", "Not logged in\n",
                            ),
                        ) as probe:
                    self.assertTrue(AUTOREVIEW.codex_subscription_login_missing(
                        self.repo, "/codex", self.root, auth_flags=auth_flags,
                    ))
                probe.assert_called_once()
            permitted_both_policy = AUTOREVIEW.CodexSystemAuthPolicy(
                False, False, api_login_allowed=True,
                chatgpt_login_allowed=True,
            )
            with self.subTest(account=account, policy="permitted-both"), \
                    mock.patch.object(
                        AUTOREVIEW, "codex_system_auth_policy",
                        return_value=permitted_both_policy,
                    ), mock.patch.object(
                        AUTOREVIEW, "run_auth_status_probe",
                        return_value=subprocess.CompletedProcess(
                            [], 1, "", "Not logged in\n",
                        ),
                    ) as probe:
                self.assertTrue(AUTOREVIEW.codex_subscription_login_missing(
                    self.repo, "/codex", self.root,
                    auth_flags=("-c", 'forced_login_method="chatgpt"'),
                ))
            probe.assert_called_once()
            conflicting_policy = AUTOREVIEW.CodexSystemAuthPolicy(
                False, False, api_login_allowed=False,
            )
            with self.subTest(account=account, policy="conflicting"), \
                    mock.patch.object(
                        AUTOREVIEW, "codex_system_auth_policy",
                        return_value=conflicting_policy,
                    ), mock.patch.object(AUTOREVIEW, "run_auth_status_probe") as probe:
                self.assertFalse(AUTOREVIEW.codex_subscription_login_missing(
                    self.repo, "/codex", self.root,
                    auth_flags=("-c", 'forced_login_method="api"'),
                ))
            probe.assert_not_called()

    def test_deeply_nested_file_auth_is_unknown(self) -> None:
        auth_path = self.home / "auth.json"
        auth_path.write_text(
            '{"nested":' + "[" * 2_000 + "0" + "]" * 2_000 + "}",
            encoding="utf-8",
        )
        with mock.patch.object(
            AUTOREVIEW.json, "loads", side_effect=RecursionError,
        ), mock.patch.object(AUTOREVIEW, "run_auth_status_probe") as probe:
            self.assertFalse(AUTOREVIEW.codex_subscription_login_missing(
                self.repo, "/codex", self.root,
            ))
            probe.assert_not_called()
            self.assertIsNone(AUTOREVIEW.codex_file_auth_source(self.repo))

    def test_login_probe_forces_verified_file_store_on_actual_command(self) -> None:
        (self.home / "config.toml").write_text(
            'cli_auth_credentials_store = "file"\n', encoding="utf-8",
        )
        with mock.patch.object(
            AUTOREVIEW, "run_auth_status_probe",
            return_value=subprocess.CompletedProcess([], 1, "", "Not logged in\n"),
        ) as probe:
            self.assertTrue(AUTOREVIEW.codex_subscription_login_missing(
                self.repo, "/codex", self.root,
                auth_flags=("-c", 'forced_login_method="chatgpt"'),
            ))
        command = probe.call_args.args[0]
        self.assertIn('cli_auth_credentials_store="file"', command)
        self.assertGreater(
            command.index('cli_auth_credentials_store="file"'),
            command.index('forced_login_method="chatgpt"'),
        )

    def test_operator_file_store_overrides_nonfile_system_default(self) -> None:
        (self.home / "config.toml").write_text(
            'cli_auth_credentials_store = "file"\n', encoding="utf-8",
        )
        (self.home / "auth.json").write_text(
            '{"auth_mode":"apikey","OPENAI_API_KEY":"synthetic"}',
            encoding="utf-8",
        )
        policy = AUTOREVIEW.CodexSystemAuthPolicy(
            True, False, nonfile_credential_store=True,
            api_login_allowed=True, chatgpt_login_allowed=True,
        )
        flags = ("-c", 'forced_login_method="chatgpt"')
        with mock.patch.object(
            AUTOREVIEW, "codex_system_auth_policy", return_value=policy,
        ), mock.patch.object(
            AUTOREVIEW, "run_auth_status_probe",
            return_value=subprocess.CompletedProcess([], 1, "", "Not logged in\n"),
        ) as probe:
            self.assertTrue(AUTOREVIEW.codex_subscription_login_missing(
                self.repo, "/codex", self.root, auth_flags=flags,
            ))
        probe.assert_called_once()
        self.assertTrue(AUTOREVIEW.codex_file_api_login_definitely_excluded(
            self.repo, policy=policy, auth_flags=flags,
        ))

    def test_static_file_fallback_defers_workspace_and_encoding_unknowns(self) -> None:
        config_path = self.home / "config.toml"
        auth_path = self.home / "auth.json"
        config_path.write_text(
            'cli_auth_credentials_store = "file"\n', encoding="utf-8",
        )
        account = '{"auth_mode":"apikey","OPENAI_API_KEY":"synthetic"}'
        auth_path.write_text(account, encoding="utf-8")
        flags = ("-c", 'forced_login_method="chatgpt"')
        policy = AUTOREVIEW.CodexSystemAuthPolicy(
            False, False, api_login_allowed=True,
            chatgpt_login_allowed=True, workspace_restrictions_present=True,
        )
        self.assertFalse(AUTOREVIEW.codex_file_api_login_definitely_excluded(
            self.repo, policy=policy, auth_flags=flags,
        ))
        policy = policy._replace(workspace_restrictions_present=False)
        self.assertFalse(AUTOREVIEW.codex_file_api_login_definitely_excluded(
            self.repo, policy=policy,
            auth_flags=(*flags, "-c", 'forced_chatgpt_workspace_id="other"'),
        ))
        config_path.write_text(
            'cli_auth_credentials_store = "file"\n'
            'forced_chatgpt_workspace_id = "other"\n',
            encoding="utf-8",
        )
        self.assertFalse(AUTOREVIEW.codex_file_api_login_definitely_excluded(
            self.repo, policy=policy, auth_flags=flags,
        ))
        config_path.write_text(
            'cli_auth_credentials_store = "file"\n', encoding="utf-8",
        )
        auth_path.write_bytes(account.encode("utf-16"))
        self.assertIsNone(AUTOREVIEW.codex_file_auth_source(self.repo))
        self.assertFalse(AUTOREVIEW.codex_file_api_login_definitely_excluded(
            self.repo, policy=policy, auth_flags=flags,
        ))

    def test_login_probe_skips_non_file_credential_stores(self) -> None:
        env = AUTOREVIEW.safe_engine_env(
            self.repo, [Path("/codex").parent], engine="codex",
        )
        for store in ("auto", "keyring", "ephemeral"):
            with self.subTest(store=store), mock.patch.object(
                AUTOREVIEW, "codex_system_auth_policy",
                return_value=AUTOREVIEW.CodexSystemAuthPolicy(
                    False, False, managed_credential_store=store,
                ),
            ), mock.patch.object(AUTOREVIEW, "run_auth_status_probe") as probe:
                self.assertFalse(AUTOREVIEW.codex_subscription_login_missing(
                    self.repo, "/codex", self.root, env=env,
                ))
                probe.assert_not_called()
        with mock.patch.object(
            AUTOREVIEW, "codex_system_auth_policy",
            return_value=AUTOREVIEW.CodexSystemAuthPolicy(False, False),
        ):
            self.assertFalse(AUTOREVIEW.codex_login_probe_is_local_only(
                self.repo,
                policy=AUTOREVIEW.CodexSystemAuthPolicy(False, False),
                env=env,
                auth_flags=["-c", 'cli_auth_credentials_store="auto"'],
            ))

    def test_login_probe_output_limit_terminates_process(self) -> None:
        script = (
            "import sys,time; "
            f"sys.stdout.write('x' * {AUTOREVIEW.AUTH_STATUS_MAX_OUTPUT_BYTES + 1}); "
            "sys.stdout.flush(); time.sleep(30)"
        )
        started = time.monotonic()
        result = AUTOREVIEW.run_auth_status_probe(
            [sys.executable, "-c", script], self.root,
            env=os.environ.copy(), label="bounded login status",
        )
        self.assertIsNotNone(result)
        self.assertLess(time.monotonic() - started, 5)
        self.assertEqual(result.returncode, 1)
        self.assertEqual(len(result.stdout), AUTOREVIEW.AUTH_STATUS_MAX_OUTPUT_BYTES)
        self.assertEqual(result.stderr, "\nauth status output limit exceeded")
        self.assertFalse(AUTOREVIEW._OWNED_PROCESSES)

    def test_system_config_controls_probe_backend_and_provider_eligibility(self) -> None:
        system_config = self.root / "system-config.toml"
        system_requirements = self.root / "requirements.toml"
        legacy_config = self.root / "managed-config.toml"
        with (
            mock.patch.object(AUTOREVIEW, "codex_system_config_path", return_value=system_config),
            mock.patch.object(
                AUTOREVIEW, "codex_system_requirements_path", return_value=system_requirements,
            ),
            mock.patch.object(
                AUTOREVIEW, "codex_legacy_managed_config_path", return_value=legacy_config,
            ),
            mock.patch.object(
                AUTOREVIEW, "codex_macos_managed_layers", return_value=(None, None),
            ) as mdm_config,
        ):
            self.assertEqual(
                AUTOREVIEW.codex_system_auth_policy(),
                AUTOREVIEW.CodexSystemAuthPolicy(os.name == "nt", False),
            )
            system_config.write_text(
                'cli_auth_credentials_store = "file"\n',
                encoding="utf-8",
            )
            self.assertEqual(
                AUTOREVIEW.codex_system_auth_policy(),
                AUTOREVIEW.CodexSystemAuthPolicy(
                    os.name == "nt", False,
                    default_credential_store="file",
                ),
            )
            system_config.write_text(
                'cli_auth_credentials_store = "keyring"\n',
                encoding="utf-8",
            )
            self.assertEqual(
                AUTOREVIEW.codex_system_auth_policy(),
                AUTOREVIEW.CodexSystemAuthPolicy(
                    os.name == "nt", False,
                    nonfile_credential_store=True,
                    default_credential_store="keyring",
                ),
            )
            with mock.patch.object(AUTOREVIEW, "run_auth_status_probe") as probe:
                self.assertFalse(AUTOREVIEW.codex_subscription_login_missing(
                    self.repo, "/codex", self.root,
                ))
            probe.assert_not_called()
            system_config.write_text(
                'model_provider = "gateway"\n'
                "[features]\n"
                "secret_auth_storage = false\n",
                encoding="utf-8",
            )
            self.assertEqual(
                AUTOREVIEW.codex_system_auth_policy(),
                AUTOREVIEW.CodexSystemAuthPolicy(False, True),
            )
            self.assertEqual(
                AUTOREVIEW.codex_reviewer_keyring_backend_flag(),
                "features.secret_auth_storage=false",
            )
            with mock.patch.object(
                AUTOREVIEW,
                "run_auth_status_probe",
                return_value=subprocess.CompletedProcess([], 1, "", "Not logged in\n"),
            ) as probe:
                self.assertTrue(AUTOREVIEW.codex_subscription_login_missing(
                    self.repo, "/codex", self.root,
                ))
            self.assertIn("features.secret_auth_storage=false", probe.call_args.args[0])
            self.assertTrue(AUTOREVIEW.codex_environment_auth_present(
                self.repo, env={},
            ))
            legacy_config.write_text(
                'model_provider = "openai"\n'
                'cli_auth_credentials_store = "keyring"\n'
                "[features]\n"
                "secret_auth_storage = true\n",
                encoding="utf-8",
            )
            self.assertEqual(
                AUTOREVIEW.codex_system_auth_policy(),
                AUTOREVIEW.CodexSystemAuthPolicy(
                    True, True, "keyring", nonfile_credential_store=True,
                ),
            )
            source_auth = self.home / "auth.json"
            source_auth.write_text('{"token":"stale-file-account"}', encoding="utf-8")
            self.assertIsNone(AUTOREVIEW.codex_file_auth_source(self.repo))
            system_requirements.write_text(
                'cli_auth_credentials_store = "auto"\n',
                encoding="utf-8",
            )
            self.assertEqual(
                AUTOREVIEW.codex_system_auth_policy(),
                AUTOREVIEW.CodexSystemAuthPolicy(
                    True, True, "auto", nonfile_credential_store=True,
                ),
            )
            self.assertIsNone(AUTOREVIEW.codex_file_auth_source(self.repo))
            system_requirements.unlink()
            legacy_config.write_text(
                'cli_auth_credentials_store = "file"\n',
                encoding="utf-8",
            )
            self.assertEqual(AUTOREVIEW.codex_file_auth_source(self.repo), source_auth)
            legacy_config.write_text(
                'model_provider = "gateway"\n',
                encoding="utf-8",
            )
            self.assertEqual(
                AUTOREVIEW.codex_system_auth_policy(),
                AUTOREVIEW.CodexSystemAuthPolicy(False, True),
            )
            legacy_config.unlink()
            system_requirements.write_text(
                'cli_auth_credentials_store = "auto"\n',
                encoding="utf-8",
            )
            self.assertEqual(
                AUTOREVIEW.codex_system_auth_policy(),
                AUTOREVIEW.CodexSystemAuthPolicy(
                    False, True, "auto", nonfile_credential_store=True,
                ),
            )
            self.assertIsNone(AUTOREVIEW.codex_file_auth_source(self.repo))
            system_requirements.write_text(
                'allowed_login_methods = ["chatgpt"]\n',
                encoding="utf-8",
            )
            self.assertEqual(
                AUTOREVIEW.codex_system_auth_policy(),
                AUTOREVIEW.CodexSystemAuthPolicy(
                    False, True, api_login_allowed=False,
                    chatgpt_login_allowed=True,
                ),
            )
            system_requirements.write_text(
                'allowed_login_methods = ["api", "chatgpt"]\n'
                'allowed_chatgpt_workspaces = ["managed-workspace"]\n',
                encoding="utf-8",
            )
            self.assertEqual(
                AUTOREVIEW.codex_system_auth_policy(),
                AUTOREVIEW.CodexSystemAuthPolicy(
                    False, True, api_login_allowed=True,
                    chatgpt_login_allowed=True,
                    workspace_restrictions_present=True,
                ),
            )
            system_requirements.write_text(
                'allowed_login_methods = ["api", "chatgpt"]\n',
                encoding="utf-8",
            )
            self.assertEqual(
                AUTOREVIEW.codex_system_auth_policy(),
                AUTOREVIEW.CodexSystemAuthPolicy(
                    False, True, api_login_allowed=True,
                    chatgpt_login_allowed=True,
                ),
            )
            system_config.write_text(
                'model_provider = "gateway"\n'
                'forced_login_method = "api"\n',
                encoding="utf-8",
            )
            self.assertEqual(
                AUTOREVIEW.codex_system_auth_policy(),
                AUTOREVIEW.CodexSystemAuthPolicy(
                    os.name == "nt", True, api_login_allowed=True,
                    chatgpt_login_allowed=True,
                    default_forced_login_method="api",
                ),
            )
            system_config.write_text(
                'model_provider = "gateway"\n'
                "[features]\n"
                "secret_auth_storage = false\n",
                encoding="utf-8",
            )
            legacy_config.write_text(
                'forced_login_method = "api"\n',
                encoding="utf-8",
            )
            self.assertEqual(
                AUTOREVIEW.codex_system_auth_policy(),
                AUTOREVIEW.CodexSystemAuthPolicy(
                    False, True, api_login_allowed=True,
                    chatgpt_login_allowed=True,
                    managed_forced_login_method="api",
                ),
            )
            system_requirements.unlink()
            legacy_config.write_text(
                'forced_login_method = "api"\n'
                'allowed_login_methods = ["chatgpt"]\n',
                encoding="utf-8",
            )
            self.assertEqual(
                AUTOREVIEW.codex_system_auth_policy(),
                AUTOREVIEW.CodexSystemAuthPolicy(
                    False, True, managed_forced_login_method="api",
                ),
            )
            legacy_config.unlink()
            system_requirements.write_text(
                "forced_login_method = []\n",
                encoding="utf-8",
            )
            self.assertEqual(
                AUTOREVIEW.codex_system_auth_policy(),
                AUTOREVIEW.CodexSystemAuthPolicy(False, True),
            )
            system_requirements.write_text(
                'allowed_login_methods = ["api", "chatgpt"]\n'
                'forced_login_method = "chatgpt"\n',
                encoding="utf-8",
            )
            self.assertEqual(
                AUTOREVIEW.codex_system_auth_policy(),
                AUTOREVIEW.CodexSystemAuthPolicy(
                    False, True, api_login_allowed=True,
                    chatgpt_login_allowed=True,
                ),
            )
            system_requirements.unlink()
            mdm_config.return_value = ({
                "model_provider": "openai",
                "cli_auth_credentials_store": "auto",
            }, None)
            self.assertEqual(
                AUTOREVIEW.codex_system_auth_policy(),
                AUTOREVIEW.CodexSystemAuthPolicy(
                    False, True, "auto", nonfile_credential_store=True,
                ),
            )
            mdm_config.return_value = ({
                "cli_auth_credentials_store": "keyring",
            }, None)
            system_requirements.write_text(
                'cli_auth_credentials_store = "auto"\n',
                encoding="utf-8",
            )
            self.assertEqual(
                AUTOREVIEW.codex_system_auth_policy(),
                AUTOREVIEW.CodexSystemAuthPolicy(
                    False, True, "auto", nonfile_credential_store=True,
                ),
            )
            self.assertIsNone(AUTOREVIEW.codex_file_auth_source(self.repo))
            system_requirements.unlink()
            mdm_config.return_value = (None, {
                "allowed_login_methods": ["api", "chatgpt"],
                "forced_login_method": "chatgpt",
            })
            self.assertEqual(
                AUTOREVIEW.codex_system_auth_policy(),
                AUTOREVIEW.CodexSystemAuthPolicy(
                    False, True, api_login_allowed=True,
                    chatgpt_login_allowed=True,
                ),
            )
            mdm_config.return_value = (None, None)
            system_config.write_text("invalid TOML [", encoding="utf-8")
            self.assertIsNone(AUTOREVIEW.codex_system_auth_policy())
            self.assertFalse(AUTOREVIEW.codex_subscription_login_missing(
                self.repo, "/codex", self.root,
            ))

    def test_macos_managed_config_reads_only_still_forced_preferences(self) -> None:
        encoded = base64.b64encode(
            b'cli_auth_credentials_store = "auto"\n'
        )

        class Stub:
            def __init__(self, callback):
                self.callback = callback

            def __call__(self, *args):
                return self.callback(*args)

        def load(forced_values: list[bool]) -> tuple[dict[str, object] | None, int]:
            import ctypes

            identifiers = iter((1, 2, 3, 4))
            forced = iter(forced_values)
            copies = 0

            def copy_value(*_args):
                nonlocal copies
                copies += 1
                return 3

            def copy_string(_value, buffer, _capacity, _encoding):
                ctypes.memmove(buffer, encoded + b"\0", len(encoded) + 1)
                return 1

            core_foundation = type("CoreFoundationStub", (), {})()
            core_foundation.CFStringCreateWithCString = Stub(
                lambda *_args: next(identifiers)
            )
            core_foundation.CFPreferencesAppValueIsForced = Stub(
                lambda *_args: next(forced)
            )
            core_foundation.CFPreferencesCopyAppValue = Stub(copy_value)
            core_foundation.CFGetTypeID = Stub(lambda *_args: 7)
            core_foundation.CFStringGetTypeID = Stub(lambda: 7)
            core_foundation.CFStringGetLength = Stub(lambda *_args: len(encoded))
            core_foundation.CFStringGetMaximumSizeForEncoding = Stub(
                lambda length, _encoding: length
            )
            core_foundation.CFStringGetCString = Stub(copy_string)
            core_foundation.CFRelease = Stub(lambda *_args: None)
            with (
                mock.patch.object(AUTOREVIEW.sys, "platform", "darwin"),
                mock.patch("ctypes.CDLL", return_value=core_foundation),
            ):
                return AUTOREVIEW.codex_macos_managed_layers(), copies

        self.assertEqual(
            load([True, True, False]),
            (({"cli_auth_credentials_store": "auto"}, None), 1),
        )
        self.assertEqual(
            load([False, True, True]),
            ((None, {"cli_auth_credentials_store": "auto"}), 1),
        )
        self.assertEqual(load([True, False, False]), ((None, None), 1))
        self.assertEqual(load([False, False]), ((None, None), 0))

    @unittest.skipUnless(os.name == "nt", "Windows known-folder behavior")
    def test_system_config_path_ignores_program_data_environment(self) -> None:
        expected = AUTOREVIEW.codex_system_config_path()
        with mock.patch.dict(os.environ, {"ProgramData": str(self.root)}):
            self.assertEqual(AUTOREVIEW.codex_system_config_path(), expected)

    def test_windows_requirements_path_uses_64_bit_group_policy_value(self) -> None:
        selected = self.root / "managed" / "requirements.toml"
        key = object()
        registry = mock.Mock(
            HKEY_LOCAL_MACHINE=object(),
            KEY_READ=0x20019,
            KEY_WOW64_64KEY=0x0100,
            REG_SZ=1,
            REG_EXPAND_SZ=2,
            REG_MULTI_SZ=7,
        )
        registry.OpenKey.return_value = key
        registry.QueryValueEx.return_value = (str(selected), registry.REG_SZ)
        with (
            mock.patch.dict(sys.modules, {"winreg": registry}),
            mock.patch.object(AUTOREVIEW, "codex_windows_program_data_path") as known,
        ):
            self.assertEqual(AUTOREVIEW.codex_windows_requirements_path(), selected)
        registry.OpenKey.assert_called_once_with(
            registry.HKEY_LOCAL_MACHINE,
            r"SOFTWARE\Policies\OpenAI\Codex",
            0,
            registry.KEY_READ | registry.KEY_WOW64_64KEY,
        )
        registry.QueryValueEx.assert_called_once_with(key, "RequirementsPath")
        registry.CloseKey.assert_called_once_with(key)
        known.assert_not_called()

    def test_windows_requirements_path_falls_back_only_for_registry_errors(self) -> None:
        default_root = self.root / "program-data"
        registry = mock.Mock(
            HKEY_LOCAL_MACHINE=object(),
            KEY_READ=0x20019,
            KEY_WOW64_64KEY=0x0100,
            REG_SZ=1,
            REG_EXPAND_SZ=2,
            REG_MULTI_SZ=7,
        )
        with (
            mock.patch.dict(sys.modules, {"winreg": registry}),
            mock.patch.object(
                AUTOREVIEW, "codex_windows_program_data_path", return_value=default_root,
            ),
        ):
            registry.OpenKey.side_effect = PermissionError
            self.assertEqual(
                AUTOREVIEW.codex_windows_requirements_path(),
                default_root / "OpenAI" / "Codex" / "requirements.toml",
            )
            registry.OpenKey.side_effect = None
            registry.OpenKey.return_value = object()
            registry.QueryValueEx.side_effect = FileNotFoundError
            self.assertEqual(
                AUTOREVIEW.codex_windows_requirements_path(),
                default_root / "OpenAI" / "Codex" / "requirements.toml",
            )
            registry.QueryValueEx.side_effect = None
            registry.QueryValueEx.return_value = (42, 4)
            self.assertEqual(
                AUTOREVIEW.codex_windows_requirements_path(),
                default_root / "OpenAI" / "Codex" / "requirements.toml",
            )

    def test_windows_requirements_path_defers_invalid_policy_values(self) -> None:
        registry = mock.Mock(
            HKEY_LOCAL_MACHINE=object(),
            KEY_READ=0x20019,
            KEY_WOW64_64KEY=0x0100,
            REG_SZ=1,
            REG_EXPAND_SZ=2,
            REG_MULTI_SZ=7,
        )
        registry.OpenKey.return_value = object()
        with mock.patch.dict(sys.modules, {"winreg": registry}):
            for value, value_type in (
                (42, registry.REG_SZ),
                ("relative\\requirements.toml", registry.REG_SZ),
                ([str(self.root / "one.toml"), str(self.root / "two.toml")],
                 registry.REG_MULTI_SZ),
            ):
                with self.subTest(value=value, value_type=value_type):
                    registry.QueryValueEx.return_value = (value, value_type)
                    self.assertIsNone(AUTOREVIEW.codex_windows_requirements_path())

    def test_windows_requirements_path_accepts_single_multi_string_path(self) -> None:
        selected = self.root / "managed" / "requirements.toml"
        registry = mock.Mock(
            HKEY_LOCAL_MACHINE=object(),
            KEY_READ=0x20019,
            KEY_WOW64_64KEY=0x0100,
            REG_SZ=1,
            REG_EXPAND_SZ=2,
            REG_MULTI_SZ=7,
        )
        registry.OpenKey.return_value = object()
        registry.QueryValueEx.return_value = ([str(selected)], registry.REG_MULTI_SZ)
        with mock.patch.dict(sys.modules, {"winreg": registry}):
            self.assertEqual(AUTOREVIEW.codex_windows_requirements_path(), selected)

    def test_unknown_windows_requirements_path_defers_auth_policy(self) -> None:
        with (
            mock.patch.object(AUTOREVIEW, "codex_system_config_path", return_value=None),
            mock.patch.object(
                AUTOREVIEW, "codex_legacy_managed_config_path", return_value=None,
            ),
            mock.patch.object(
                AUTOREVIEW, "codex_macos_managed_layers", return_value=(None, None),
            ),
            mock.patch.object(
                AUTOREVIEW, "codex_system_requirements_path", return_value=None,
            ),
        ):
            self.assertIsNone(AUTOREVIEW.codex_system_auth_policy())

    def test_login_probe_drops_checkout_path_and_startup_hooks(self) -> None:
        checkout_bin = self.repo / "bin"
        checkout_bin.mkdir()
        codex_dir = self.root / "codex-bin"
        codex_dir.mkdir()
        hook = str(self.repo / "setup.cjs")
        with mock.patch.dict(os.environ, {
            "PATH": os.pathsep.join((str(checkout_bin), os.environ.get("PATH", ""))),
            "NODE_OPTIONS": f"--require {hook}",
            "OPENAI_API_KEY": "operator-key",
        }), mock.patch.object(AUTOREVIEW, "run_with_heartbeat", return_value=subprocess.CompletedProcess(
            [], 0, "Logged in using ChatGPT\n", "",
        )) as probe:
            self.assertFalse(AUTOREVIEW.codex_subscription_login_missing(
                self.repo, str(codex_dir / "codex"), self.root,
            ))
        env = probe.call_args.kwargs["env"]
        self.assertNotIn("NODE_OPTIONS", env)
        path = env["PATH"].split(os.pathsep)
        self.assertEqual(path[0], str(codex_dir))
        self.assertNotIn(str(checkout_bin), path)
        self.assertEqual(env["HOME"], str(self.root))
        self.assertEqual(env["CODEX_HOME"], str(self.home))
        self.assertEqual(env["OPENAI_API_KEY"], "operator-key")

    def test_login_probe_errors_and_timeout_are_unknown(self) -> None:
        for result in (
            OSError("PRIVATE_SENTINEL"),
            AUTOREVIEW.TimedOutEngineProcess(
                ["/codex", "login", "status"], 124, "Not logged in PRIVATE_SENTINEL", "",
            ),
        ):
            with self.subTest(result=type(result).__name__), \
                    mock.patch.object(
                        AUTOREVIEW, "run_with_heartbeat",
                        side_effect=result if isinstance(result, OSError) else None,
                        return_value=None if isinstance(result, OSError) else result,
                    ), \
                    contextlib.redirect_stdout(io.StringIO()) as out, \
                    contextlib.redirect_stderr(io.StringIO()) as err:
                self.assertFalse(AUTOREVIEW.codex_subscription_login_missing(self.repo, "/codex", self.root))
                self.assertEqual(out.getvalue() + err.getvalue(), "")

    @unittest.skipIf(os.name == "nt", "POSIX process-group boundary")
    def test_login_probe_deadline_cleans_up_tree_and_launches_reviewer(self) -> None:
        started_path = self.root / "probe-child-started"
        late_path = self.root / "probe-child-late"
        pids_path = self.root / "probe-pids"
        unrelated = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])

        def stop_unrelated() -> None:
            if unrelated.poll() is None:
                unrelated.terminate()
                unrelated.wait(timeout=5)

        self.addCleanup(stop_unrelated)
        child = (
            "import os,time; from pathlib import Path; "
            f"Path({str(started_path)!r}).write_text(str(os.getpid())); "
            "time.sleep(1); "
            f"Path({str(late_path)!r}).write_text('late')"
        )
        launcher = (
            "import json,os,subprocess,sys,time; from pathlib import Path; "
            f"child = subprocess.Popen([sys.executable, '-c', {child!r}]); "
            f"started = Path({str(started_path)!r}); "
            "deadline = time.monotonic() + 5; "
            "exec(\"while not started.exists():\\n if time.monotonic() >= deadline: raise SystemExit(3)\\n time.sleep(0.01)\"); "
            f"pids = Path({str(pids_path)!r}); pending = pids.with_suffix('.pending'); "
            "pending.write_text(json.dumps([os.getpid(), child.pid])); pending.replace(pids); "
            "time.sleep(60)"
        )
        with mock.patch.object(sys, "argv", [
            "autoreview", "--no-web-search", "--engine-timeout-seconds", "900",
        ]):
            args = AUTOREVIEW.reviewer_args(AUTOREVIEW.parse_args())[0]
        args.model = "review-model"
        args.fallback_model = None
        args.codex_config = []
        review_commands = []
        review_started_path = self.root / "review-started"
        real_probe = AUTOREVIEW.run_auth_status_probe

        def probe(_command, cwd, **kwargs):
            return real_probe([sys.executable, "-c", launcher], cwd, **kwargs)

        def reviewer_command(
            _args, _repo, _review_root, _runtime_root, _schema_path,
            output_path, _model, **_kwargs,
        ):
            script = (
                "import sys; from pathlib import Path; "
                "Path(sys.argv[1]).write_text('started'); "
                "Path(sys.argv[2]).write_text('clean')"
            )
            command = [
                sys.executable, "-c", script,
                str(review_started_path), str(output_path),
            ]
            review_commands.append(command)
            return command

        started = time.monotonic()
        with mock.patch.object(AUTOREVIEW, "AUTH_STATUS_TIMEOUT_SECONDS", 0.5), \
                mock.patch.object(AUTOREVIEW, "resolve_command", return_value=sys.executable), \
                mock.patch.object(AUTOREVIEW, "ensure_codex_isolation_supported"), \
                mock.patch.object(AUTOREVIEW, "run_auth_status_probe", side_effect=probe), \
                mock.patch.object(AUTOREVIEW, "codex_command", side_effect=reviewer_command), \
                concurrent.futures.ThreadPoolExecutor(max_workers=1) as executor:
            future = executor.submit(
                AUTOREVIEW.run_codex, args, self.repo, "same review input",
            )
            deadline = time.monotonic() + 5
            while not pids_path.exists() and time.monotonic() < deadline:
                time.sleep(0.01)
            self.assertTrue(pids_path.exists())
            pids = json.loads(pids_path.read_text())
            result = future.result(timeout=5)
        self.assertEqual(result, "clean")
        self.assertEqual(len(review_commands), 1)
        self.assertTrue(review_started_path.exists())
        self.assertLess(time.monotonic() - started, 5)
        self.assertFalse(AUTOREVIEW._OWNED_PROCESSES)
        time.sleep(1)
        self.assertFalse(late_path.exists())
        for pid in pids:
            with self.subTest(pid=pid):
                self.assertFalse(self.process_is_running(pid))
        self.assertTrue(self.process_is_running(unrelated.pid))

    @unittest.skipIf(os.name == "nt", "POSIX process-group boundary")
    def test_login_probe_open_pipe_deadline_still_launches_reviewer(self) -> None:
        child_pid_path = self.root / "open-pipe-child-pid"
        review_started_path = self.root / "open-pipe-review-started"
        attempted_path = self.root / "open-pipe-attempted"
        completed_path = self.root / "open-pipe-completed"
        cancelled_path = self.root / "open-pipe-cancelled"
        child = (
            "import os,sys,time; from pathlib import Path; "
            f"review_started = Path({str(review_started_path)!r}); "
            "exec(\"while not review_started.exists():\\n time.sleep(0.01)\"); "
            f"Path({str(attempted_path)!r}).write_text('attempted'); "
            "exec(\"try:\\n for _index in range(256): sys.stdout.write('x' * 65536); sys.stdout.flush()\\n"
            f" Path({str(completed_path)!r}).write_text('completed')\\n"
            f"except OSError:\\n Path({str(cancelled_path)!r}).write_text('cancelled'); "
            "sys.stdout = open(os.devnull, 'w')\"); "
            "time.sleep(4)"
        )
        launcher = (
            "import subprocess,sys,time; from pathlib import Path; "
            f"child = subprocess.Popen([sys.executable, '-c', {child!r}]); "
            f"Path({str(child_pid_path)!r}).write_text(str(child.pid)); "
            "time.sleep(60)"
        )
        launcher_command = [sys.executable, "-c", launcher]
        with mock.patch.object(sys, "argv", [
            "autoreview", "--no-web-search", "--engine-timeout-seconds", "900",
        ]):
            args = AUTOREVIEW.reviewer_args(AUTOREVIEW.parse_args())[0]
        args.model = "review-model"
        args.fallback_model = None
        args.codex_config = []
        real_probe = AUTOREVIEW.run_auth_status_probe
        real_terminate = AUTOREVIEW.terminate_process_group
        real_queue = AUTOREVIEW.queue.Queue
        queues = []

        def queue_factory(*args, **kwargs):
            instance = real_queue(*args, **kwargs)
            queues.append(instance)
            return instance

        def probe(_command, cwd, **kwargs):
            return real_probe(launcher_command, cwd, **kwargs)

        def terminate(proc, grace_seconds=AUTOREVIEW._OWNED_PROCESS_GRACE_SECONDS):
            if proc.args == launcher_command:
                if proc.poll() is None:
                    proc.kill()
                    proc.wait(timeout=1)
                return
            real_terminate(proc, grace_seconds)

        def reviewer_command(
            _args, _repo, _review_root, _runtime_root, _schema_path,
            output_path, _model, **_kwargs,
        ):
            script = (
                "import sys,time; from pathlib import Path; "
                "Path(sys.argv[1]).write_text('started'); "
                "time.sleep(0.75); "
                "Path(sys.argv[2]).write_text('clean')"
            )
            return [
                sys.executable, "-c", script,
                str(review_started_path), str(output_path),
            ]

        started = time.monotonic()
        with mock.patch.object(AUTOREVIEW, "AUTH_STATUS_TIMEOUT_SECONDS", 0.75), \
                mock.patch.object(AUTOREVIEW, "_TIMED_OUT_STREAM_DRAIN_SECONDS", 0.25), \
                mock.patch.object(AUTOREVIEW, "resolve_command", return_value=sys.executable), \
                mock.patch.object(AUTOREVIEW, "ensure_codex_isolation_supported"), \
                mock.patch.object(AUTOREVIEW, "run_auth_status_probe", side_effect=probe), \
                mock.patch.object(AUTOREVIEW, "terminate_process_group", side_effect=terminate), \
                mock.patch.object(AUTOREVIEW.queue, "Queue", side_effect=queue_factory), \
                mock.patch.object(AUTOREVIEW, "codex_command", side_effect=reviewer_command):
            result = AUTOREVIEW.run_codex(args, self.repo, "same review input")
        elapsed = time.monotonic() - started
        self.assertEqual(result, "clean")
        self.assertTrue(review_started_path.exists())
        self.assertTrue(child_pid_path.exists())
        child_pid = int(child_pid_path.read_text())
        self.assertLess(elapsed, 2.5)
        deadline = time.monotonic() + 2
        while not attempted_path.exists() and time.monotonic() < deadline:
            time.sleep(0.01)
        self.assertTrue(attempted_path.exists())
        deadline = time.monotonic() + 2
        while (not (cancelled_path.exists() or completed_path.exists())
               and self.process_is_running(child_pid) and time.monotonic() < deadline):
            time.sleep(0.01)
        self.assertFalse(completed_path.exists())
        self.assertTrue(cancelled_path.exists() or not self.process_is_running(child_pid))
        self.assertEqual(sum(instance.qsize() for instance in queues), 0)
        deadline = time.monotonic() + 6
        while self.process_is_running(child_pid) and time.monotonic() < deadline:
            time.sleep(0.05)
        self.assertFalse(self.process_is_running(child_pid))

    def test_silent_collector_preserves_complete_oversized_records(self) -> None:
        size = AUTOREVIEW.BLOCK_BYTES * 2 + 17
        script = (
            "import sys; data = 'x' * int(sys.argv[1]); "
            "sys.stdout.write(data); sys.stderr.write(data)"
        )
        result = AUTOREVIEW.run_with_heartbeat(
            [sys.executable, "-c", script, str(size)],
            self.root,
            input_text="",
            label="oversized silent collector",
            max_runtime_seconds=5,
            stop_on_output=lambda _name, _line: False,
        )
        self.assertEqual(result.returncode, 0)
        self.assertEqual(result.stdout, "x" * size)
        self.assertEqual(result.stderr, "x" * size)

    @staticmethod
    def process_is_running(pid: int) -> bool:
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            return False
        except PermissionError:
            return True
        result = subprocess.run(
            ["ps", "-o", "stat=", "-p", str(pid)],
            text=True,
            capture_output=True,
            check=False,
        )
        state = result.stdout.strip()
        return result.returncode == 0 and bool(state) and not state.startswith("Z")

    def test_codex_environment_auth_presence_uses_static_policy(self) -> None:
        keys = ("AZURE_OPENAI_API_KEY", "CODEX_API_KEY", "OPENAI_API_KEY")
        policy = AUTOREVIEW.CodexSystemAuthPolicy(False, False)
        with mock.patch.object(
            AUTOREVIEW, "codex_system_auth_policy", return_value=policy,
        ), mock.patch.dict(os.environ, {key: "" for key in keys}):
            self.assertFalse(AUTOREVIEW.codex_environment_auth_present(self.repo))
        for key in keys:
            with self.subTest(key=key), mock.patch.object(
                AUTOREVIEW, "codex_system_auth_policy", return_value=policy,
            ), mock.patch.dict(os.environ, {
                **{item: "" for item in keys}, key: "synthetic-credential",
            }):
                self.assertEqual(
                    AUTOREVIEW.codex_environment_auth_present(self.repo),
                    key == "CODEX_API_KEY",
                )
        system_chatgpt = AUTOREVIEW.CodexSystemAuthPolicy(
            False, False, api_login_allowed=False,
        )
        with mock.patch.object(
            AUTOREVIEW, "codex_system_auth_policy", return_value=system_chatgpt,
        ):
            self.assertTrue(AUTOREVIEW.codex_environment_auth_present(
                self.repo,
                env={"CODEX_API_KEY": "synthetic-credential"},
                auth_flags=["-c", 'forced_login_method="api"'],
            ))
            self.assertFalse(AUTOREVIEW.codex_environment_auth_present(
                self.repo,
                env={"CODEX_API_KEY": "synthetic-credential"},
                auth_flags=["-c", 'forced_login_method="chatgpt"'],
            ))
        system_api = AUTOREVIEW.CodexSystemAuthPolicy(
            False, False, api_login_allowed=True,
            chatgpt_login_allowed=False,
        )
        with mock.patch.object(
            AUTOREVIEW, "codex_system_auth_policy", return_value=system_api,
        ):
            self.assertTrue(AUTOREVIEW.codex_environment_auth_present(
                self.repo,
                env={"CODEX_API_KEY": "synthetic-credential"},
                auth_flags=["-c", 'forced_login_method="chatgpt"'],
            ))
        system_chatgpt_default = AUTOREVIEW.CodexSystemAuthPolicy(
            False, False, default_forced_login_method="chatgpt",
        )
        with mock.patch.object(
            AUTOREVIEW, "codex_system_auth_policy",
            return_value=system_chatgpt_default,
        ):
            self.assertFalse(AUTOREVIEW.codex_environment_auth_present(
                self.repo,
                env={"CODEX_API_KEY": "synthetic-credential"},
            ))

    def test_codex_unknown_policy_preserves_native_route(self) -> None:
        with mock.patch.object(
            AUTOREVIEW, "codex_system_auth_policy", return_value=None,
        ):
            for env in ({}, {"CODEX_API_KEY": "synthetic-credential"}):
                with self.subTest(env=env):
                    self.assertTrue(AUTOREVIEW.codex_environment_auth_present(
                        self.repo, env=env,
                    ))

    def test_codex_managed_provider_owns_auth(self) -> None:
        with mock.patch.object(
            AUTOREVIEW,
            "codex_system_auth_policy",
            return_value=AUTOREVIEW.CodexSystemAuthPolicy(False, True),
        ):
            self.assertTrue(AUTOREVIEW.codex_environment_auth_present(
                self.repo, env={"OPENAI_API_KEY": "synthetic-credential"},
            ))

    def test_codex_probes_use_canonical_relative_operator_home(self) -> None:
        operator_home = self.home
        (operator_home / "auth.json").write_text('{"OPENAI_API_KEY":"synthetic"}')
        with mock.patch.object(sys, "argv", [
            "autoreview", "--no-web-search", "--engine-timeout-seconds", "900",
        ]):
            args = AUTOREVIEW.reviewer_args(AUTOREVIEW.parse_args())[0]
        args.codex_config = []
        environments = []

        def record_environment(env):
            codex_home = Path(env["CODEX_HOME"])
            environments.append((
                codex_home,
                codex_home != operator_home,
                (codex_home / "auth.json").is_file(),
                os.path.samefile(codex_home / "auth.json", operator_home / "auth.json"),
            ))

        def login_missing(_repo, _codex_bin, _cwd, *, env=None, auth_flags=()):
            record_environment(env)
            return True

        def environment_present(_repo, *, env=None, auth_flags=()):
            record_environment(env)
            return False

        with contextlib.chdir(self.repo), mock.patch.dict(
            os.environ, {"CODEX_HOME": "  ../operator  "}, clear=False,
        ), mock.patch.object(
            AUTOREVIEW, "resolve_command", return_value=sys.executable,
        ), mock.patch.object(
            AUTOREVIEW, "ensure_codex_isolation_supported",
        ), mock.patch.object(
            AUTOREVIEW, "load_codex_auth_fallback_route", return_value=None,
        ), mock.patch.object(
            AUTOREVIEW, "codex_subscription_login_missing", side_effect=login_missing,
        ), mock.patch.object(
            AUTOREVIEW, "codex_environment_auth_present", side_effect=environment_present,
        ):
            with self.assertRaises(AUTOREVIEW.ReviewerUnavailable):
                AUTOREVIEW.run_codex(args, self.repo, "same review input")
        self.assertEqual(len(environments), 2)
        self.assertEqual(environments[0][0], environments[1][0])
        self.assertTrue(all(isolated and staged and not same_file
                            for _home, isolated, staged, same_file in environments))

    def test_codex_probes_use_empty_runtime_home_for_unsafe_source(self) -> None:
        unsafe_home = self.repo / "operator"
        unsafe_home.mkdir()
        with mock.patch.object(sys, "argv", [
            "autoreview", "--no-web-search", "--engine-timeout-seconds", "900",
        ]):
            args = AUTOREVIEW.reviewer_args(AUTOREVIEW.parse_args())[0]
        args.codex_config = []
        environments = []

        def record_environment(env):
            path = Path(env["CODEX_HOME"])
            environments.append((
                path,
                path.is_dir(),
                AUTOREVIEW.external_env_path(self.repo, str(path)),
            ))

        def login_missing(_repo, _codex_bin, *_args, env=None, **_kwargs):
            record_environment(env)
            return True

        def environment_present(_repo, *, env=None, **_kwargs):
            record_environment(env)
            return False

        with mock.patch.dict(
            os.environ, {"CODEX_HOME": str(unsafe_home)}, clear=False,
        ), mock.patch.object(
            AUTOREVIEW, "resolve_command", return_value=sys.executable,
        ), mock.patch.object(
            AUTOREVIEW, "ensure_codex_isolation_supported",
        ), mock.patch.object(
            AUTOREVIEW, "load_codex_auth_fallback_route", return_value=None,
        ), mock.patch.object(
            AUTOREVIEW, "codex_subscription_login_missing", side_effect=login_missing,
        ), mock.patch.object(
            AUTOREVIEW, "codex_environment_auth_present", side_effect=environment_present,
        ):
            with self.assertRaises(AUTOREVIEW.ReviewerUnavailable):
                AUTOREVIEW.run_codex(args, self.repo, "same review input")
        self.assertEqual(len(environments), 2)
        self.assertEqual(environments[0][0], environments[1][0])
        for path, existed, external in environments:
            self.assertNotEqual(path, unsafe_home)
            self.assertEqual(path.name, "codex-home")
            self.assertTrue(existed)
            self.assertTrue(external)

    @unittest.skipUnless(os.name == "nt", "native Windows environment lookup")
    def test_windows_mixed_case_managed_provider_reaches_endpoint(self) -> None:
        with socket.socket() as listener:
            listener.bind(("127.0.0.1", 0))
            listener.listen(1)
            listener.settimeout(5)
            port = listener.getsockname()[1]
            with mock.patch.object(sys, "argv", [
                "autoreview", "--no-web-search", "--engine-timeout-seconds", "30",
            ]):
                args = AUTOREVIEW.reviewer_args(AUTOREVIEW.parse_args())[0]
            args.codex_config = []

            def reviewer_command(
                _args, _repo, _review_root, _runtime_root, _schema_path,
                output_path, _model, **_kwargs,
            ):
                script = (
                    "import os,socket,sys; from pathlib import Path; "
                    "assert os.environ['OpenAI_API_KEY'] == 'synthetic-credential'; "
                    "connection = socket.create_connection(('127.0.0.1', int(sys.argv[1]))); "
                    "connection.sendall(b'reviewer-started'); connection.close(); "
                    "Path(sys.argv[2]).write_text('clean')"
                )
                return [sys.executable, "-c", script, str(port), str(output_path)]

            with mock.patch.dict(
                os.environ, {"OPENAI_API_KEY": "synthetic-credential"}, clear=False,
            ), mock.patch.object(
                AUTOREVIEW, "resolve_command", return_value=sys.executable,
            ), mock.patch.object(
                AUTOREVIEW, "ensure_codex_isolation_supported",
            ), mock.patch.object(
                AUTOREVIEW, "load_codex_auth_fallback_route", return_value=None,
            ), mock.patch.object(
                AUTOREVIEW, "codex_subscription_login_missing", return_value=True,
            ), mock.patch.object(
                AUTOREVIEW,
                "codex_system_auth_policy",
                return_value=AUTOREVIEW.CodexSystemAuthPolicy(False, True),
            ), mock.patch.object(
                AUTOREVIEW, "codex_command", side_effect=reviewer_command,
            ):
                self.assertEqual(
                    AUTOREVIEW.run_codex(args, self.repo, "same review input"),
                    "clean",
                )
            connection, _address = listener.accept()
            with connection:
                self.assertEqual(connection.recv(64), b"reviewer-started")
            self.assertFalse((self.home / "auth.json").exists())

    def run_codex_attempts(
        self, failures: list[str], *, explicit: bool = False,
        login_missing: bool = False, configured: bool = True,
        credential_store: str | None = "file", inspect_attempt=None,
        no_fallback: bool = False, fallback_model: str | None = None,
        failure_stdout: bool = False, environment_auth: bool = False,
        file_auth_error: bool = False, forced_login_method: str | None = None,
        login_probe_timeout: bool = False, managed_api_allowed: bool | None = None,
        environment_key: str | None = None,
        policy_unavailable: bool = False,
        managed_provider_owns_auth: bool = False,
        managed_chatgpt_allowed: bool | None = None,
        managed_forced_login_method: str | None = None,
        default_forced_login_method: str | None = None,
        probe_auth_error: bool = False, probe_auth_unavailable: bool = False,
        symlink_auth: bool = False, file_api_auth: bool = False,
        malformed_file_api_auth: bool = False,
        managed_credential_store: str | None = None,
        default_credential_store: str | None = None,
        encrypted_keyring: bool = False,
        expect_file_auth_guard: bool = False,
    ):
        if configured:
            self.configure_provider()
            config_path = self.home / "config.toml"
            config_path.write_text(
                (f'cli_auth_credentials_store = "{credential_store}"\n'
                 if credential_store is not None else "")
                + (f'forced_login_method = "{forced_login_method}"\n' if forced_login_method else "")
                + config_path.read_text(),
            )
        elif forced_login_method:
            (self.home / "config.toml").write_text(
                f'forced_login_method = "{forced_login_method}"\n',
            )
        with mock.patch.object(sys, "argv", [
            "autoreview", "--no-web-search", "--engine-timeout-seconds", "900",
            *(["--codex-no-fallback"] if no_fallback else []),
        ]):
            args = AUTOREVIEW.reviewer_args(AUTOREVIEW.parse_args())[0]
        args.model = "review-model"
        args.fallback_model = fallback_model
        args.codex_config = ['model_provider="review_api"'] if explicit else []
        commands = []
        stoppers = []
        temporary_paths = []
        guarded_paths = []
        guard_active = 0

        @contextlib.contextmanager
        def protect_file_auth(path):
            nonlocal guard_active
            guarded_paths.append(path)
            guard_active += 1
            try:
                yield
            finally:
                guard_active -= 1

        def run(command, _cwd, **kwargs):
            if command[-2:] == ["login", "status"]:
                self.assertTrue(login_probe_timeout)
                self.assertIn(AUTOREVIEW.codex_reviewer_keyring_backend_flag(), command)
                return AUTOREVIEW.TimedOutEngineProcess(command, 124, "", "")
            commands.append(command)
            if expect_file_auth_guard:
                self.assertEqual(guard_active, 1 if len(commands) == 1 else 0)
            temporary_paths.extend((
                _cwd, Path(kwargs["env"]["HOME"]).parent,
                Path(command[command.index("--output-schema") + 1]),
                Path(command[command.index("--output-last-message") + 1]),
            ))
            if inspect_attempt is not None:
                inspect_attempt(command, kwargs["env"], len(commands))
            self.assertEqual(kwargs["input_text"], "same review input")
            self.assertEqual(kwargs["max_runtime_seconds"], 900)
            stopper = kwargs["stop_on_output"]
            self.assertIsInstance(stopper, AUTOREVIEW.CodexAuthFailureStopper)
            self.assertNotIn(stopper, stoppers)
            stoppers.append(stopper)
            if len(commands) <= len(failures):
                failure = failures[len(commands) - 1]
                return subprocess.CompletedProcess(
                    command, 1, failure if failure_stdout else "",
                    "" if failure_stdout else failure,
                )
            Path(command[command.index("--output-last-message") + 1]).write_text("clean")
            return subprocess.CompletedProcess(command, 0, "", "")

        stderr = io.StringIO()
        credential_keys = ("AZURE_OPENAI_API_KEY", "CODEX_API_KEY", "OPENAI_API_KEY")
        credentials = {key: "" for key in credential_keys}
        if environment_auth:
            credentials["CODEX_API_KEY"] = "synthetic-credential"
        if environment_key is not None:
            credentials[environment_key] = "synthetic-credential"
        if symlink_auth:
            target = self.root / "operator-auth-target.json"
            if malformed_file_api_auth:
                target.write_text(
                    '{"auth_mode":"apikey","OPENAI_API_KEY":42}',
                    encoding="utf-8",
                )
            else:
                target.write_text(
                    '{"auth_mode":"apikey","OPENAI_API_KEY":"synthetic-file-key"}'
                    if file_api_auth else '{"auth_mode":"chatgpt"}',
                    encoding="utf-8",
                )
            (self.home / "auth.json").symlink_to(target)
        elif file_api_auth:
            (self.home / "auth.json").write_text(
                '{"auth_mode":"apikey","OPENAI_API_KEY":"synthetic-file-key"}',
                encoding="utf-8",
            )
        elif file_auth_error or probe_auth_error or probe_auth_unavailable:
            (self.home / "auth.json").write_text(
                '{"auth_mode":"chatgpt"}', encoding="utf-8",
            )
        auth_stage = (
            mock.patch.object(
                AUTOREVIEW, "prepare_codex_runtime_auth",
                side_effect=OSError("symlink unavailable"),
            )
            if file_auth_error else contextlib.nullcontext()
        )

        def fail_probe_after_create(_source: Path, probe_home: Path) -> None:
            probe_home.mkdir(parents=True, exist_ok=True)
            (probe_home / "auth.json").write_text(
                '{"auth_mode":"chatgpt"}', encoding="utf-8",
            )
            raise OSError("probe copy failed")

        if probe_auth_error:
            probe_auth_stage = mock.patch.object(
                AUTOREVIEW, "prepare_codex_probe_auth",
                side_effect=fail_probe_after_create,
            )
        elif probe_auth_unavailable:
            probe_auth_stage = mock.patch.object(
                AUTOREVIEW, "prepare_codex_probe_auth", return_value=False,
            )
        else:
            probe_auth_stage = contextlib.nullcontext()
        login_stage = (
            mock.patch.object(
                AUTOREVIEW, "codex_subscription_login_missing",
                wraps=AUTOREVIEW.codex_subscription_login_missing,
            )
            if login_probe_timeout else mock.patch.object(
                AUTOREVIEW, "codex_subscription_login_missing", return_value=login_missing,
            )
        )
        with mock.patch.dict(os.environ, credentials), \
                mock.patch.object(AUTOREVIEW, "resolve_command", return_value=sys.executable), \
                mock.patch.object(AUTOREVIEW, "ensure_codex_isolation_supported"), \
                mock.patch.object(
                    AUTOREVIEW, "codex_system_auth_policy",
                    return_value=(
                        None if policy_unavailable else AUTOREVIEW.CodexSystemAuthPolicy(
                            encrypted_keyring,
                            managed_provider_owns_auth,
                            managed_credential_store=managed_credential_store,
                            api_login_allowed=managed_api_allowed,
                            chatgpt_login_allowed=managed_chatgpt_allowed,
                            managed_forced_login_method=managed_forced_login_method,
                            default_forced_login_method=default_forced_login_method,
                            default_credential_store=default_credential_store,
                        )
                    ),
                ), \
                login_stage as probe, \
                auth_stage, \
                probe_auth_stage, \
                mock.patch.object(
                    AUTOREVIEW, "protect_windows_codex_file_auth",
                    side_effect=protect_file_auth,
                ), \
                mock.patch.object(AUTOREVIEW, "load_codex_auth_fallback_route", wraps=AUTOREVIEW.load_codex_auth_fallback_route) as discover, \
                mock.patch.object(AUTOREVIEW, "run_with_heartbeat", side_effect=run), \
                contextlib.redirect_stderr(stderr):
            try:
                output = AUTOREVIEW.run_codex(args, self.repo, "same review input")
            except AUTOREVIEW.ReviewerUnavailable as exc:
                output = str(exc)
            except OSError as exc:
                output = exc
            if symlink_auth:
                expected_probe_calls = 0
            else:
                unstageable_auth_path = (
                    AUTOREVIEW.codex_file_auth_path_present(self.repo)
                    and AUTOREVIEW.codex_file_auth_source(self.repo) is None
                )
                expected_probe_calls = int(
                    not explicit and not probe_auth_error and not probe_auth_unavailable
                    and not unstageable_auth_path
                )
            self.assertEqual(probe.call_count, expected_probe_calls)
            if probe.call_count:
                self.assertEqual(probe.call_args.args[0], self.repo)
                if commands:
                    self.assertEqual(probe.call_args.args[2], temporary_paths[0])
            if no_fallback:
                discover.assert_not_called()
        self.assertEqual(guard_active, 0)
        self.assertEqual(
            guarded_paths,
            [self.home / "auth.json"] if expect_file_auth_guard else [],
        )
        self.assertEqual(bool(temporary_paths), bool(commands))
        self.assertFalse(any(path.exists() for path in temporary_paths))
        return commands, stderr.getvalue(), output

    def test_file_auth_prerequisite_failure_preserves_selected_route(self) -> None:
        commands, notice, output = self.run_codex_attempts(
            [], file_auth_error=True,
        )
        self.assertIsInstance(output, OSError)
        self.assertEqual(commands, [])
        self.assertEqual(notice, "")

    def test_failed_probe_copy_cannot_occupy_reviewer_auth_path(self) -> None:
        def inspect(_command, env, _attempt):
            reviewer_auth = Path(env["CODEX_HOME"]) / "auth.json"
            self.assertTrue(reviewer_auth.is_symlink())
            self.assertTrue(os.path.samefile(reviewer_auth, self.home / "auth.json"))

        commands, notice, output = self.run_codex_attempts(
            [], probe_auth_error=True, inspect_attempt=inspect,
        )
        self.assertEqual(output, "clean")
        self.assertEqual(len(commands), 1)
        self.assertEqual(notice, "")

    def test_unavailable_private_probe_preserves_native_route(self) -> None:
        commands, notice, output = self.run_codex_attempts(
            [], probe_auth_unavailable=True,
        )
        self.assertEqual(output, "clean")
        self.assertEqual(len(commands), 1)
        self.assertEqual(notice, "")

    def test_symlinked_file_auth_preserves_native_route(self) -> None:
        commands, notice, output = self.run_codex_attempts(
            [], symlink_auth=True,
        )
        self.assertEqual(output, "clean")
        self.assertEqual(len(commands), 1)
        self.assertEqual(notice, "")

    def test_missing_login_selects_fallback_before_file_auth_prerequisite(self) -> None:
        commands, notice, output = self.run_codex_attempts(
            [], login_missing=True, file_auth_error=True,
        )
        self.assertEqual(output, "clean")
        self.assertEqual(len(commands), 1)
        self.assertIn('model_provider="review_api"', commands[0])
        self.assertEqual(
            notice,
            "codex auth: no subscription login; using configured provider review_api\n",
        )

    def test_permitted_chatgpt_login_selects_fallback_before_file_setup(self) -> None:
        commands, notice, output = self.run_codex_attempts(
            [], login_missing=True, file_auth_error=True,
            forced_login_method="chatgpt", managed_api_allowed=True,
            managed_chatgpt_allowed=True,
        )
        self.assertEqual(output, "clean")
        self.assertEqual(len(commands), 1)
        self.assertIn('model_provider="review_api"', commands[0])
        self.assertEqual(
            notice,
            "codex auth: no subscription login; using configured provider review_api\n",
        )

    def test_excluded_file_api_login_selects_fallback_without_probe_copy(self) -> None:
        commands, notice, output = self.run_codex_attempts(
            [], file_auth_error=True, probe_auth_unavailable=True,
            file_api_auth=True, forced_login_method="chatgpt",
            managed_api_allowed=True, managed_chatgpt_allowed=True,
        )
        self.assertEqual(output, "clean")
        self.assertEqual(len(commands), 1)
        self.assertIn('model_provider="review_api"', commands[0])
        self.assertEqual(
            notice,
            "codex auth: no subscription login; using configured provider review_api\n",
        )

    def test_excluded_symlinked_file_api_login_selects_fallback(self) -> None:
        target = self.root / "operator-auth-target.json"
        commands, notice, output = self.run_codex_attempts(
            [], symlink_auth=True, file_api_auth=True,
            forced_login_method="chatgpt", managed_api_allowed=True,
            managed_chatgpt_allowed=True,
        )
        self.assertEqual(output, "clean")
        self.assertEqual(len(commands), 1)
        self.assertIn('model_provider="review_api"', commands[0])
        self.assertTrue((self.home / "auth.json").is_symlink())
        self.assertEqual(
            target.read_text(encoding="utf-8"),
            '{"auth_mode":"apikey","OPENAI_API_KEY":"synthetic-file-key"}',
        )
        self.assertEqual(
            notice,
            "codex auth: no subscription login; using configured provider review_api\n",
        )

    def test_legacy_managed_api_login_keeps_symlinked_file_account(self) -> None:
        commands, notice, output = self.run_codex_attempts(
            [], symlink_auth=True, file_api_auth=True,
            forced_login_method="chatgpt", managed_api_allowed=True,
            managed_chatgpt_allowed=True, managed_forced_login_method="api",
        )
        self.assertEqual(output, "clean")
        self.assertEqual(len(commands), 1)
        self.assertNotIn('model_provider="review_api"', commands[0])
        self.assertTrue((self.home / "auth.json").is_symlink())
        self.assertEqual(notice, "")

    def test_operator_chatgpt_overrides_system_api_default_for_fallback(self) -> None:
        commands, notice, output = self.run_codex_attempts(
            [], symlink_auth=True, file_api_auth=True,
            forced_login_method="chatgpt", managed_api_allowed=True,
            managed_chatgpt_allowed=True, default_forced_login_method="api",
        )
        self.assertEqual(output, "clean")
        self.assertEqual(len(commands), 1)
        self.assertIn('model_provider="review_api"', commands[0])
        self.assertTrue((self.home / "auth.json").is_symlink())
        self.assertEqual(
            notice,
            "codex auth: no subscription login; using configured provider review_api\n",
        )

    def test_malformed_symlinked_file_api_login_preserves_native_route(self) -> None:
        commands, notice, output = self.run_codex_attempts(
            [], symlink_auth=True, malformed_file_api_auth=True,
            forced_login_method="chatgpt", managed_api_allowed=True,
            managed_chatgpt_allowed=True,
        )
        self.assertEqual(output, "clean")
        self.assertEqual(len(commands), 1)
        self.assertNotIn('model_provider="review_api"', commands[0])
        self.assertTrue((self.home / "auth.json").is_symlink())
        self.assertEqual(notice, "")

    def test_auto_store_does_not_statically_exclude_file_api_login(self) -> None:
        commands, notice, output = self.run_codex_attempts(
            [], credential_store="auto", file_api_auth=True,
            probe_auth_unavailable=True, forced_login_method="chatgpt",
            managed_api_allowed=True, managed_chatgpt_allowed=True,
        )
        self.assertEqual(output, "clean")
        self.assertEqual(len(commands), 1)
        self.assertNotIn('model_provider="review_api"', commands[0])
        self.assertEqual(notice, "")

    def test_managed_auto_keeps_native_fallback_before_file_setup(self) -> None:
        commands, notice, output = self.run_codex_attempts(
            ["Not logged in. Run `codex login` or set CODEX_API_KEY"],
            file_auth_error=True, file_api_auth=True,
            credential_store="auto",
            forced_login_method="chatgpt", managed_api_allowed=True,
            managed_chatgpt_allowed=True, managed_credential_store="auto",
            encrypted_keyring=True,
            expect_file_auth_guard=True,
        )
        self.assertEqual(output, "clean")
        self.assertEqual(len(commands), 2)
        self.assertNotIn('model_provider="review_api"', commands[0])
        self.assertIn('model_provider="openai"', commands[0])
        self.assertIn('cli_auth_credentials_store="keyring"', commands[0])
        self.assertIn("features.secret_auth_storage=true", commands[0])
        self.assertIn('model_providers.review_api.name="Review API"', commands[0])
        self.assertNotIn("model_providers.review_api.base_url=", commands[0])
        self.assertNotIn("model_providers.review_api.auth.command=", commands[0])
        self.assertIn('model_provider="review_api"', commands[1])
        self.assertEqual(
            notice,
            "codex auth: subscription route failed (authentication); "
            "retrying on configured provider review_api\n",
        )

    def test_managed_auto_no_fallback_protects_excluded_file_account(self) -> None:
        commands, notice, output = self.run_codex_attempts(
            ["Not logged in. Run `codex login` or set CODEX_API_KEY"],
            no_fallback=True, file_api_auth=True, credential_store="auto",
            forced_login_method="chatgpt", managed_api_allowed=True,
            managed_chatgpt_allowed=True, managed_credential_store="auto",
            encrypted_keyring=True, expect_file_auth_guard=True,
        )
        self.assertEqual(len(commands), 1)
        self.assertIn('cli_auth_credentials_store="keyring"', commands[0])
        self.assertIn("authentication", output)
        self.assertEqual(notice, "")
        self.assertEqual(
            (self.home / "auth.json").read_text(encoding="utf-8"),
            '{"auth_mode":"apikey","OPENAI_API_KEY":"synthetic-file-key"}',
        )

    def test_system_file_default_selects_fallback_before_symlinked_auth(self) -> None:
        target = self.root / "operator-auth-target.json"
        commands, notice, output = self.run_codex_attempts(
            [], credential_store=None, symlink_auth=True, file_api_auth=True,
            default_credential_store="file",
            default_forced_login_method="chatgpt",
            managed_api_allowed=True, managed_chatgpt_allowed=True,
        )
        self.assertEqual(output, "clean")
        self.assertEqual(len(commands), 1)
        self.assertIn('model_provider="review_api"', commands[0])
        self.assertTrue((self.home / "auth.json").is_symlink())
        self.assertEqual(
            target.read_text(encoding="utf-8"),
            '{"auth_mode":"apikey","OPENAI_API_KEY":"synthetic-file-key"}',
        )
        self.assertEqual(
            notice,
            "codex auth: no subscription login; using configured provider review_api\n",
        )

    def test_no_fallback_missing_login_stops_before_review(self) -> None:
        commands, notice, _output = self.run_codex_attempts(
            [], login_missing=True, no_fallback=True,
        )
        self.assertEqual(commands, [])
        self.assertEqual(notice, "")

    def test_no_fallback_system_provider_keeps_native_reviewer(self) -> None:
        commands, notice, output = self.run_codex_attempts(
            [], configured=False, login_missing=True, no_fallback=True,
            managed_provider_owns_auth=True,
        )
        self.assertEqual(output, "clean")
        self.assertEqual(len(commands), 1)
        self.assertEqual(notice, "")

    def test_no_fallback_authentication_failure_never_reroutes(self) -> None:
        for failure in ("401 Unauthorized", "token_expired"):
            with self.subTest(failure=failure):
                commands, notice, output = self.run_codex_attempts(
                    [failure + " PRIVATE_SENTINEL"], no_fallback=True,
                )
                self.assertEqual(len(commands), 1)
                self.assertNotIn('model_provider="review_api"', commands[0])
                self.assertEqual(notice, "")
                self.assertIn("authentication", output)
                self.assertNotIn("PRIVATE_SENTINEL", notice + output)

    def test_native_terminal_refresh_default_and_strict_routes(self) -> None:
        for message in self.NATIVE_REFRESH_FAILURES:
            for event in (
                {"type": "error", "message": message + " PRIVATE_SENTINEL"},
                {"type": "turn.failed", "error": {"message": message + " PRIVATE_SENTINEL"}},
            ):
                for strict in (False, True):
                    with self.subTest(message=message, event=event, strict=strict):
                        commands, notice, output = self.run_codex_attempts(
                            [json.dumps(event)], failure_stdout=True, no_fallback=strict,
                        )
                        self.assertEqual(len(commands), 1 if strict else 2)
                        self.assertNotIn('model_provider="review_api"', commands[0])
                        self.assertEqual(
                            [command[command.index("--model") + 1] for command in commands],
                            ["review-model"] * len(commands),
                        )
                        if strict:
                            self.assertEqual(notice, "")
                            self.assertIn("authentication", output)
                        else:
                            self.assertIn('model_provider="review_api"', commands[1])
                            self.assertEqual(notice.count("codex auth:"), 1)
                            self.assertEqual(output, "clean")
                        self.assertNotIn("PRIVATE_SENTINEL", notice + output)

    API_ONLY = "The 'review-model' model is not supported when using Codex with a ChatGPT account."
    ACCESS = "The model review-model does not exist or you do not have access to it."

    @staticmethod
    def attempt_routes(commands):
        return [(command[command.index("--model") + 1], 'model_provider="review_api"' in command)
                for command in commands]

    def test_api_only_model_retries_same_model_on_configured_route(self) -> None:
        commands, notice, output = self.run_codex_attempts([self.API_ONLY], fallback_model="alternate-model")
        self.assertEqual(output, "clean")
        self.assertEqual(self.attempt_routes(commands), [("review-model", False), ("review-model", True)])
        self.assertEqual(notice, "codex auth: subscription route failed (model unsupported); "
                         "retrying on configured provider review_api\n")

    def test_api_only_model_keeps_access_retry_after_rerouting(self) -> None:
        commands, _notice, output = self.run_codex_attempts(
            [self.API_ONLY, self.ACCESS], fallback_model="alternate-model",
        )
        self.assertEqual(output, "clean")
        self.assertEqual(self.attempt_routes(commands), [
            ("review-model", False), ("review-model", True), ("alternate-model", True),
        ])

    def test_api_only_model_without_configured_route_takes_subscription_access_retry(self) -> None:
        commands, notice, output = self.run_codex_attempts(
            [self.API_ONLY], configured=False, fallback_model="alternate-model",
        )
        self.assertEqual(output, "clean")
        self.assertEqual(self.attempt_routes(commands), [("review-model", False), ("alternate-model", False)])
        self.assertEqual(notice, "codex model review-model is unavailable for this account; "
                         "retrying with alternate-model\n")

    def test_no_fallback_api_only_model_never_reroutes(self) -> None:
        commands, notice, output = self.run_codex_attempts(
            [self.API_ONLY], no_fallback=True, fallback_model="alternate-model",
        )
        self.assertEqual(self.attempt_routes(commands), [("review-model", False)])
        self.assertEqual(notice, "")
        self.assertIn("codex engine failed", output)

    def test_api_only_reroute_ignores_review_content_and_timeouts(self) -> None:
        self.configure_provider()
        quoted = json.dumps({"type": "item.completed", "item": {"type": "agent_message", "text": self.API_ONLY}})
        for result in (
            subprocess.CompletedProcess([], 1, quoted, ""),
            AUTOREVIEW.TimedOutEngineProcess([], 124, "", self.API_ONLY),
        ):
            with self.subTest(result=type(result).__name__):
                self.assertIsNone(AUTOREVIEW.load_codex_auth_fallback_route(
                    self.repo, [], result, command_auth=False,
                ))
        self.assertEqual(AUTOREVIEW.load_codex_auth_fallback_route(
            self.repo, [], subprocess.CompletedProcess([], 1, "", self.API_ONLY), command_auth=False,
        )[0], "review_api")

    def test_no_fallback_enforced_for_direct_namespace_model(self) -> None:
        commands, notice, output = self.run_codex_attempts(
            ["The model review-model does not exist or you do not have access to it."],
            no_fallback=True, fallback_model="alternate-model",
        )
        self.assertEqual([command[command.index("--model") + 1] for command in commands], ["review-model"])
        self.assertIn("codex engine failed", output)
        self.assertEqual(notice, "")

    def test_no_fallback_preserves_explicit_initial_provider_and_auth_store(self) -> None:
        source_auth = self.home / "auth.json"
        original = '{"tokens": {"refresh_token": "synthetic-token"}}'
        source_auth.write_text(original)

        def inspect(command, env, _attempt):
            home = Path(env["CODEX_HOME"])
            self.assertNotEqual(home, self.home)
            self.assertTrue(home.is_dir())
            self.assertFalse((home / "auth.json").exists())
            self.assertIn('cli_auth_credentials_store="file"', command)

        commands, notice, output = self.run_codex_attempts(
            [], explicit=True, no_fallback=True, inspect_attempt=inspect,
        )
        self.assertEqual(output, "clean")
        self.assertEqual(len(commands), 1)
        self.assertIn('model_provider="review_api"', commands[0])
        self.assertEqual(notice, "")
        self.assertEqual(source_auth.read_text(), original)

    def test_missing_login_starts_on_configured_route_without_subscription_attempt(self) -> None:
        commands, notice, output = self.run_codex_attempts([], login_missing=True)
        self.assertEqual(output, "clean")
        self.assertEqual(len(commands), 1)
        self.assertIn('model_provider="review_api"', commands[0])
        self.assertEqual(notice, "codex auth: no subscription login; using configured provider review_api\n")

    def test_logged_in_or_unknown_login_keeps_subscription_first(self) -> None:
        commands, notice, output = self.run_codex_attempts([])
        self.assertEqual(output, "clean")
        self.assertEqual(len(commands), 1)
        self.assertNotIn('model_provider="review_api"', commands[0])
        self.assertEqual(notice, "")

    def test_legacy_managed_nonfile_store_ignores_stale_file_account(self) -> None:
        (self.home / "auth.json").write_text(
            '{"token":"stale-file-account"}',
            encoding="utf-8",
        )
        (self.home / "direct-login").write_text("synthetic", encoding="utf-8")
        binary = write_executable(
            self.root / "codex-keyring-fixture.py",
            r'''#!/usr/bin/env python3
import os
from pathlib import Path
import sys

args = sys.argv[1:]
home = Path(os.environ["CODEX_HOME"])
flags = [args[index + 1] for index, value in enumerate(args[:-1]) if value == "-c"]
setting = next((value for value in flags if value.startswith("features.secret_auth_storage=")), None)
if setting is None:
    setting = "features.secret_auth_storage=false"
encrypted = setting != "features.secret_auth_storage=false"
backend = "encrypted" if encrypted else "direct"
present = (home / f"{backend}-login").is_file()
kind = "login" if args[-2:] == ["login", "status"] else "exec"
with (home / "keyring-trace").open("a", encoding="utf-8") as output:
    output.write(f"{kind}:{backend}:{present}\n")
if kind == "login":
    print("Logged in" if present else "Not logged in", file=sys.stderr)
    raise SystemExit(0 if present else 1)
if not present:
    print("Not logged in", file=sys.stderr)
    raise SystemExit(1)
output_path = Path(args[args.index("--output-last-message") + 1])
output_path.write_text("clean", encoding="utf-8")
''',
        )
        with mock.patch.object(sys, "argv", [
            "autoreview", "--no-web-search", "--codex-no-fallback",
            "--codex-bin", str(binary), "--model", "proof-model",
            "--engine-timeout-seconds", "30",
        ]):
            args = AUTOREVIEW.reviewer_args(AUTOREVIEW.parse_args())[0]
        with (
            mock.patch.object(AUTOREVIEW, "ensure_codex_isolation_supported"),
            mock.patch.object(
                AUTOREVIEW,
                "codex_system_auth_policy",
                return_value=AUTOREVIEW.CodexSystemAuthPolicy(
                    False, False, "keyring",
                ),
            ),
        ):
            output = AUTOREVIEW.run_codex(args, self.repo, "same review input")
        self.assertEqual(output, "clean")
        self.assertEqual(
            (self.home / "keyring-trace").read_text(encoding="utf-8").splitlines(),
            ["exec:direct:True"],
        )

    def test_managed_auto_preserves_existing_file_account(self) -> None:
        (self.home / "auth.json").write_text(
            '{"OPENAI_API_KEY":"synthetic-file-account"}',
            encoding="utf-8",
        )
        (self.home / "direct-login").write_text("synthetic-keyring-account")
        trace = self.root / "file-auth-trace"
        binary = write_executable(
            self.root / "codex-file-auth-fixture.py",
            r'''#!/usr/bin/env python3
import os
from pathlib import Path
import sys

args = sys.argv[1:]
home = Path(os.environ["CODEX_HOME"])
flags = [args[index + 1] for index, value in enumerate(args[:-1]) if value == "-c"]
stores = [value.split("=", 1)[1].strip('"') for value in flags
          if value.startswith("cli_auth_credentials_store=")]
store = stores[-1] if stores else "auto"
file_present = (home / "auth.json").is_file()
keyring_present = (home / "direct-login").exists()
present = (
    (store == "file" and file_present)
    or (store == "auto" and (keyring_present or file_present))
)
kind = "login" if args[-2:] == ["login", "status"] else "exec"
with Path(os.environ["AUTOREVIEW_FAKE_AUTH_TRACE"]).open("a", encoding="utf-8") as output:
    output.write(f"{kind}:{store}:{present}:{keyring_present}\n")
if kind == "login":
    print("Logged in" if present else "Not logged in", file=sys.stderr)
    raise SystemExit(0 if present else 1)
if not present:
    print("Not logged in", file=sys.stderr)
    raise SystemExit(1)
output_path = Path(args[args.index("--output-last-message") + 1])
output_path.write_text("clean", encoding="utf-8")
''',
        )
        with mock.patch.object(sys, "argv", [
            "autoreview", "--no-web-search", "--codex-no-fallback",
            "--codex-bin", str(binary), "--model", "proof-model",
            "--engine-timeout-seconds", "30",
        ]):
            args = AUTOREVIEW.reviewer_args(AUTOREVIEW.parse_args())[0]
        with (
            mock.patch.dict(os.environ, {"AUTOREVIEW_FAKE_AUTH_TRACE": str(trace)}),
            mock.patch.object(AUTOREVIEW, "ensure_codex_isolation_supported"),
            mock.patch.object(
                AUTOREVIEW,
                "codex_system_auth_policy",
                return_value=AUTOREVIEW.CodexSystemAuthPolicy(
                    True, False, "auto",
                ),
            ),
        ):
            output = AUTOREVIEW.run_codex(args, self.repo, "same review input")
        self.assertEqual(output, "clean")
        self.assertEqual(
            trace.read_text(encoding="utf-8").splitlines(),
            ["exec:file:True:False"],
        )

    def test_login_probe_timeout_keeps_subscription_first(self) -> None:
        commands, notice, output = self.run_codex_attempts(
            [], configured=False, login_probe_timeout=True,
        )
        self.assertEqual(output, "clean")
        self.assertEqual(len(commands), 1)
        self.assertNotIn('model_provider="review_api"', commands[0])
        self.assertEqual(notice, "")

    def test_no_configured_provider_with_unknown_login_starts_subscription(self) -> None:
        commands, notice, output = self.run_codex_attempts([], configured=False)
        self.assertEqual(output, "clean")
        self.assertEqual(len(commands), 1)
        self.assertNotIn('model_provider="review_api"', commands[0])
        self.assertEqual(notice, "")

    def test_no_configured_provider_and_missing_login_stops_before_review(self) -> None:
        commands, notice, _output = self.run_codex_attempts(
            [], configured=False, login_missing=True,
        )
        self.assertEqual(commands, [])
        self.assertEqual(notice, "")

    def test_environment_auth_keeps_default_route_after_missing_login(self) -> None:
        commands, notice, _output = self.run_codex_attempts(
            [], configured=False, login_missing=True, environment_auth=True,
        )
        self.assertEqual(len(commands), 1)
        self.assertNotIn('model_provider="review_api"', commands[0])
        self.assertEqual(notice, "")

    def test_forced_login_method_applies_to_environment_credentials(self) -> None:
        for method, expected_attempts in (("chatgpt", 0), ("api", 1)):
            with self.subTest(method=method):
                commands, notice, _output = self.run_codex_attempts(
                    [], configured=False, login_missing=True, environment_auth=True,
                    forced_login_method=method,
                )
                self.assertEqual(len(commands), expected_attempts)
                self.assertEqual(notice, "")

    def test_managed_login_policy_applies_to_environment_credentials(self) -> None:
        commands, notice, _output = self.run_codex_attempts(
            [], configured=False, login_missing=True, environment_auth=True,
            managed_api_allowed=False,
        )
        self.assertEqual(commands, [])
        self.assertEqual(notice, "")

    def test_unknown_login_policy_keeps_native_route(self) -> None:
        for environment_auth in (False, True):
            with self.subTest(environment_auth=environment_auth):
                commands, notice, _output = self.run_codex_attempts(
                    [], configured=False, login_missing=True,
                    environment_auth=environment_auth, policy_unavailable=True,
                )
                self.assertEqual(len(commands), 1)
                self.assertNotIn('model_provider="review_api"', commands[0])
                self.assertEqual(notice, "")

    def test_managed_provider_owns_auth_before_account_refusal(self) -> None:
        commands, notice, _output = self.run_codex_attempts(
            [], configured=False, login_missing=True,
            environment_key="OPENAI_API_KEY", managed_api_allowed=False,
            managed_provider_owns_auth=True,
        )
        self.assertEqual(len(commands), 1)
        self.assertNotIn('model_provider="review_api"', commands[0])
        self.assertEqual(notice, "")

    def test_fallback_retries_same_pass_once_and_prints_one_line(self) -> None:
        commands, notice, output = self.run_codex_attempts(["401 Unauthorized PRIVATE_SENTINEL"])
        self.assertEqual(output, "clean")
        self.assertEqual(len(commands), 2)
        self.assertNotIn('model_provider="review_api"', commands[0])
        self.assertIn('model_provider="review_api"', commands[1])
        self.assertEqual(notice, "codex auth: subscription route failed (authentication); "
                         "retrying on configured provider review_api\n")

    def test_fallback_failure_is_redacted_and_does_not_retry_again(self) -> None:
        commands, notice, output = self.run_codex_attempts([
            "token_expired PRIVATE_SENTINEL", "refresh_token_reused PRIVATE_SENTINEL",
        ])
        self.assertEqual(len(commands), 2)
        self.assertEqual(notice.count("codex auth:"), 1)
        self.assertIn("authentication", output)
        self.assertNotIn("PRIVATE_SENTINEL", notice + output)

    def test_command_auth_uses_empty_file_store_without_subscription_credentials(self) -> None:
        source_auth = self.home / "auth.json"
        original = '{"tokens": {"refresh_token": "synthetic-expired-token"}}'
        source_auth.write_text(original)
        for explicit in (False, True):
            for credential_store in ("file", "keyring"):
                with self.subTest(explicit=explicit, credential_store=credential_store):
                    homes = []

                    def inspect(command, env, attempt):
                        home = Path(env["CODEX_HOME"])
                        homes.append(home)
                        if explicit or attempt == 2:
                            self.assertNotEqual(home, self.home)
                            self.assertTrue(home.is_dir())
                            self.assertFalse((home / "auth.json").exists())
                            self.assertIn('cli_auth_credentials_store="file"', command)
                            if not explicit:
                                self.assertNotEqual(home, homes[0])
                        elif credential_store == "file":
                            self.assertTrue(os.path.samefile(home / "auth.json", source_auth))
                        else:
                            self.assertEqual(home, self.home)

                    _, _, output = self.run_codex_attempts(
                        [] if explicit else ["refresh_token_reused"], explicit=explicit,
                        credential_store=credential_store, inspect_attempt=inspect,
                    )
                    self.assertEqual(output, "clean")
                    self.assertEqual(source_auth.read_text(), original)

    def test_explicit_route_authentication_failure_has_no_fallback_notice(self) -> None:
        commands, notice, output = self.run_codex_attempts(["401 Unauthorized"], explicit=True)
        self.assertEqual(len(commands), 1)
        self.assertEqual(notice, "")
        self.assertIn("authentication", output)


class AutoreviewPreflightTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix="autoreview-preflight.")
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()
        self.repo = self.root / "repo"
        self.repo.mkdir()
        environment = {key: os.environ[key] for key in (
            "PATH", "PATHEXT", "SYSTEMROOT", "SystemRoot", "COMSPEC", "WINDIR",
            "TEMP", "TMP", "TMPDIR", "DEVELOPER_DIR",
        ) if key in os.environ}
        environment.update({"HOME": str(self.root), "USERPROFILE": str(self.root)})
        patch = mock.patch.dict(os.environ, environment, clear=True)
        patch.start()
        self.addCleanup(patch.stop)
        self.git("init", "-q")
        self.git("config", "user.email", "test@example.invalid")
        self.git("config", "user.name", "Test")
        self.git("config", "core.autocrlf", "false")
        self.git("config", "commit.gpgsign", "false")
        (self.repo / "source.txt").write_text("before\n")
        self.git("add", ".")
        self.git("commit", "-qm", "base")
        self.base = self.git("rev-parse", "HEAD").strip()
        self.git("branch", "base")
        (self.repo / "source.txt").write_text("after\n")
        self.git("add", ".")
        self.git("commit", "-qm", "candidate")
        self.head = self.git("rev-parse", "HEAD").strip()
        previous = Path.cwd()
        os.chdir(self.repo)
        self.addCleanup(os.chdir, previous)
        self.block = self.root / "preflight.txt"
        self.report = self.root / "report.json"
        self.status = self.root / "status.json"

    def git(self, *args):
        return fixture_git(self.repo, *args, check=True, stdout=subprocess.PIPE, text=True).stdout

    def invoke(self, provider=None, *, extra=(), export=True, effect=None):
        argv = [str(SCRIPT_PATH), "--mode", "branch", "--base", "base", "--engine", "codex",
                "--json-output", str(self.report), "--status-output", str(self.status)]
        if export:
            argv += ["--preflight-output", str(self.block), "--preflight-repo", "upstream/example"]
        argv += list(extra)
        reply = {**FINAL_REPORT, "review_completion": "complete"} if provider is None else provider
        engine = mock.Mock(side_effect=effect, return_value=json.dumps(reply))
        self.stdout, self.stderr = io.StringIO(), io.StringIO()
        with mock.patch.object(sys, "argv", argv), mock.patch.object(AUTOREVIEW, "run_engine", engine), \
                contextlib.redirect_stdout(self.stdout), contextlib.redirect_stderr(self.stderr):
            result = AUTOREVIEW.main_impl()
        self.engine = engine
        return result

    def payload(self):
        text = self.block.read_text()
        self.assertTrue(text.startswith("<!-- openclaw-preflight:v1\n"))
        self.assertTrue(text.endswith("\n-->"))
        self.assertLessEqual(len(text.encode()), 4096)
        payload = json.loads(text.split("\n", 1)[1].rsplit("\n", 1)[0])
        self.assertLessEqual(len(payload["summary"].encode()), 512)
        return payload

    def test_export_preserves_native_outputs_and_explicit_target(self):
        self.assertEqual(self.invoke(export=False), 0)
        native_report, native_status = self.report.read_bytes(), self.status.read_bytes()
        self.assertEqual(self.invoke(), 0)
        self.assertEqual(self.report.read_bytes(), native_report)
        self.assertEqual(self.status.read_bytes(), native_status)
        payload = self.payload()
        self.assertEqual(set(payload), {"v", "repo", "base", "head", "tool", "completion", "summary"})
        self.assertEqual((payload["repo"], payload["base"], payload["head"]),
                         ("upstream/example", self.base, self.head))
        self.assertEqual(payload["tool"], {"name": "autoreview", "version":
                         "source-" + hashlib.sha256(SCRIPT_PATH.read_bytes()).hexdigest()[:12]})
        self.assertEqual(payload["completion"], "complete")
        self.assertIn("Threshold P0; lower priorities not assessed; status scoped-clean", payload["summary"])
        self.engine.assert_called_once()

    def test_native_incomplete_incorrect_and_filtered_are_not_clean(self):
        finding = {"title": "Synthetic finding", "body": "Synthetic detail.", "priority": "P1",
                   "confidence": 0.9, "category": "bug",
                   "code_location": {"file_path": "source.txt", "line": 1}}
        for provider, status, completion, code in (
            ({**FINAL_REPORT, "review_completion": "incomplete"}, "incomplete", "partial", 2),
            ({**FINAL_REPORT, "overall_correctness": "patch is incorrect", "review_completion": "complete"},
             "incorrect", "complete", 1),
            ({**FINAL_REPORT, "findings": [finding], "review_completion": "complete"},
             "filtered", "complete", 0),
            ({**FINAL_REPORT, "findings": [{**finding, "priority": "P0"}], "review_completion": "complete"},
             "findings", "complete", 1),
        ):
            with self.subTest(status=status):
                self.assertEqual(self.invoke(provider), code)
                payload = self.payload()
                self.assertEqual(payload["completion"], completion)
                self.assertIn("status " + status, payload["summary"])
                self.assertNotIn("Synthetic detail", self.block.read_text())
                if status == "filtered":
                    self.assertIn("priority-filtered 1", payload["summary"])

    def test_unsupported_and_unpaired_options_fail_before_work(self):
        for args in (
            ["--preflight-output", str(self.block)], ["--preflight-repo", "owner/repo"],
            ["--mode", "local"], ["--mode", "commit"], ["--dry-run"],
            ["--preflight-repo", "https://github.com/owner/repo"],
            ["--preflight-repo", "o/" + "x" * 255],
        ):
            prefix = [] if len(args) == 2 and args[0] in ("--preflight-output", "--preflight-repo") and args[1] in (str(self.block), "owner/repo") else [
                "--preflight-output", str(self.block), "--preflight-repo", "owner/repo"]
            with self.subTest(args=args), mock.patch.object(sys, "argv", [str(SCRIPT_PATH), *prefix, *args]), \
                    mock.patch.object(AUTOREVIEW, "preflight_git") as git_probe, \
                    contextlib.redirect_stderr(io.StringIO()):
                with self.assertRaises(SystemExit):
                    AUTOREVIEW.main_impl()
                git_probe.assert_not_called()

    def test_dirty_and_empty_ranges_fail_without_review(self):
        for change in ("tracked", "untracked", "empty"):
            with self.subTest(change=change):
                if change == "tracked":
                    (self.repo / "source.txt").write_text("dirty\n")
                elif change == "untracked":
                    (self.repo / "new.txt").write_text("untracked\n")
                else:
                    self.git("update-ref", "refs/heads/base", self.head)
                with mock.patch.object(AUTOREVIEW, "run_review_passes") as engine:
                    with self.assertRaises(SystemExit):
                        self.invoke()
                    engine.assert_not_called()
                (self.repo / "source.txt").write_text("after\n")
                (self.repo / "new.txt").unlink(missing_ok=True)
                self.assertFalse(self.block.exists())

    def test_pre_snapshot_dirty_race_and_forged_head_fail_without_review(self):
        original = AUTOREVIEW.source_tree_snapshot
        def dirty_snapshot(*args, **kwargs):
            (self.repo / "source.txt").write_text("racing edit\n")
            return original(*args, **kwargs)
        with mock.patch.object(AUTOREVIEW, "source_tree_snapshot", side_effect=dirty_snapshot), \
                mock.patch.object(AUTOREVIEW, "run_review_passes") as engine:
            with self.assertRaises(SystemExit):
                self.invoke()
            engine.assert_not_called()
        (self.repo / "source.txt").write_text("after\n")
        captured = AUTOREVIEW.branch_bundle(self.repo, self.base)._replace(commit="1" * 40)
        with mock.patch.object(AUTOREVIEW, "build_bundle", return_value=captured), \
                mock.patch.object(AUTOREVIEW, "run_review_passes") as engine:
            with self.assertRaises(SystemExit):
                self.invoke()
            engine.assert_not_called()

    def test_captured_merge_base_does_not_follow_a_moving_ref(self):
        def reply(*_args):
            self.git("update-ref", "refs/heads/base", self.head)
            return json.dumps({**FINAL_REPORT, "review_completion": "complete"})
        self.assertEqual(self.invoke(effect=reply), 0)
        self.assertEqual(self.payload()["base"], self.base)

    def test_source_mutation_and_invalid_result_do_not_leave_stale_block(self):
        self.block.write_text("old block")
        def reply(*_args):
            (self.repo / "source.txt").write_text("changed during review\n")
            return json.dumps({**FINAL_REPORT, "review_completion": "complete"})
        self.assertEqual(self.invoke(effect=reply), 1)
        self.assertFalse(self.block.exists())
        (self.repo / "source.txt").write_text("after\n")
        self.block.write_text("old block")
        with self.assertRaises(AUTOREVIEW.ReviewerUnavailable):
            self.invoke(effect=lambda *_: "invalid report")
        self.assertFalse(self.block.exists())
        self.assertEqual(json.loads(self.status.read_text())["status"], "reviewer_unavailable")

    def test_export_failure_preserves_native_outcome(self):
        original = AUTOREVIEW.atomic_write_text
        def write(path, text):
            if path == self.block:
                raise OSError("synthetic output error")
            return original(path, text)
        self.block.write_text("stale block")
        with mock.patch.object(AUTOREVIEW, "atomic_write_text", side_effect=write):
            self.assertEqual(self.invoke(), 0)
        self.assertFalse(self.block.exists())
        self.assertIn("preflight export failed", self.stderr.getvalue())
        self.assertEqual(json.loads(self.status.read_text())["exit_code"], 0)
        self.assertEqual(json.loads(self.report.read_text())["review_status"], "scoped-clean")

    def test_late_export_mutation_keeps_already_published_native_status(self):
        original = AUTOREVIEW.write_review_status
        def write(*args, **kwargs):
            original(*args, **kwargs)
            (self.repo / "source.txt").write_text("changed after native publication\n")
        with mock.patch.object(AUTOREVIEW, "write_review_status", side_effect=write):
            self.assertEqual(self.invoke(), 0)
        self.assertFalse(self.block.exists())
        self.assertIn("preflight export failed", self.stderr.getvalue())
        self.assertEqual(json.loads(self.status.read_text())["status"], "scoped-clean")

    def test_non_codex_engine_and_expect_findings_keep_native_meaning(self):
        self.assertEqual(self.invoke(extra=("--engine", "pi", "--expect-findings")), 1)
        self.assertEqual(json.loads(self.status.read_text())["engine"], "pi")
        self.assertEqual(self.payload()["completion"], "complete")
        self.assertIn("status scoped-clean", self.payload()["summary"])

    def test_auto_branch_and_full_priority_range_are_supported(self):
        self.git("checkout", "-qb", "feature")
        self.assertEqual(self.invoke(extra=("--mode", "auto", "--max-priority", "P3")), 0)
        self.assertIn("Threshold P3; status scoped-clean", self.payload()["summary"])
        self.assertNotIn("lower priorities", self.payload()["summary"])

    def test_later_failed_pass_never_exports_an_earlier_report(self):
        self.block.write_text("stale block")
        failed = AUTOREVIEW.ReviewerUnavailable("synthetic later pass failed")
        prompts = AUTOREVIEW.prepare_review_prompts
        def two_passes(*args, **kwargs):
            first = prompts(*args, **kwargs)[0]
            return [first, first]
        replies = iter([json.dumps({**FINAL_REPORT, "review_completion": "complete"}), failed])
        def reply(*_args):
            result = next(replies)
            if isinstance(result, Exception) or isinstance(result, SystemExit):
                raise result
            return result
        with mock.patch.object(AUTOREVIEW, "prepare_review_prompts", side_effect=two_passes):
            with self.assertRaises(AUTOREVIEW.ReviewerUnavailable):
                self.invoke(effect=reply)
        self.assertFalse(self.block.exists())
        self.assertFalse(self.report.exists())
        self.assertEqual(json.loads(self.status.read_text())["status"], "reviewer_unavailable")

    def test_all_sensitive_omitted_changes_are_not_exportable(self):
        self.git("update-ref", "refs/heads/base", self.head)
        (self.repo / ".env").write_text("SYNTHETIC=value\n")
        self.git("add", ".env")
        self.git("commit", "-qm", "sensitive path fixture")
        with mock.patch.object(AUTOREVIEW, "run_review_passes") as engine:
            with self.assertRaises(SystemExit):
                self.invoke()
            engine.assert_not_called()

    def test_output_alias_and_repository_destination_fail_before_review(self):
        for path in (self.repo / "preflight.txt", self.report, self.status):
            with self.subTest(path=path), mock.patch.object(AUTOREVIEW, "run_review_passes") as engine:
                with self.assertRaises(SystemExit):
                    self.invoke(extra=("--preflight-output", str(path)))
                engine.assert_not_called()

    def test_engine_stage_namespace_is_preserved_before_review(self):
        stage = self.root / "stage"
        stage.mkdir()
        for name in ("engine-stage.json", ".engine-stage.partial", "other.txt"):
            path = stage / name
            path.write_text("diagnostic sentinel")
            with self.subTest(name=name), mock.patch.object(AUTOREVIEW, "run_review_passes") as engine:
                with self.assertRaisesRegex(SystemExit, "outside --engine-stage-dir"):
                    self.invoke(extra=("--preflight-output", str(path), "--engine-stage-dir", str(stage)))
                engine.assert_not_called()
                self.assertEqual(path.read_text(), "diagnostic sentinel")

    @unittest.skipIf(os.name == "nt", "symlink privilege is not available in standard Windows CI")
    def test_engine_stage_resolved_aliases_are_preserved(self):
        stage = self.root / "stage"
        stage.mkdir()
        diagnostic = stage / "engine-stage.json"
        diagnostic.write_text("diagnostic sentinel")
        directory_alias = self.root / "stage-alias"
        directory_alias.symlink_to(stage, target_is_directory=True)
        file_alias = self.root / "output-alias"
        file_alias.symlink_to(diagnostic)
        for path, stage_path in ((directory_alias / diagnostic.name, stage),
                                 (file_alias, stage), (diagnostic, directory_alias)):
            with self.subTest(path=path), mock.patch.object(AUTOREVIEW, "run_review_passes") as engine:
                with self.assertRaisesRegex(SystemExit, "outside --engine-stage-dir"):
                    self.invoke(extra=("--preflight-output", str(path), "--engine-stage-dir", str(stage_path)))
                engine.assert_not_called()
                self.assertEqual(diagnostic.read_text(), "diagnostic sentinel")
        self.assertTrue(file_alias.is_symlink())

    def test_engine_stage_case_and_unicode_aliases_are_refused_portably(self):
        # Match the conservative spelling rules even on case-sensitive filesystems.
        for name, alias in (("stage-case", "STAGE-CASE"), ("\u00e9tape", "e\u0301tape")):
            stage = self.root / name
            stage.mkdir()
            diagnostic = stage / "engine-stage.json"
            diagnostic.write_text("diagnostic sentinel")
            with self.subTest(alias=alias), mock.patch.object(AUTOREVIEW, "run_review_passes") as engine:
                with self.assertRaisesRegex(SystemExit, "outside --engine-stage-dir"):
                    self.invoke(extra=("--preflight-output", str(self.root / alias / diagnostic.name),
                                       "--engine-stage-dir", str(stage)))
                engine.assert_not_called()
                self.assertEqual(diagnostic.read_text(), "diagnostic sentinel")


if __name__ == "__main__":
    unittest.main()
