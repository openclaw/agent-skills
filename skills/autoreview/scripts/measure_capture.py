#!/usr/bin/env python3
"""Measure synthetic capture and prompt preparation without starting a reviewer."""
from __future__ import annotations

import argparse
import contextlib
import hashlib
import io
import json
import os
from pathlib import Path
import runpy
import subprocess
import sys
import tempfile
import time
import tracemalloc


def measure(size_mib: int) -> dict[str, object]:
    import resource

    helper = Path(__file__).with_name("autoreview")
    namespace = runpy.run_path(str(helper))
    env = {key: value for key, value in os.environ.items() if not key.startswith("GIT_")}
    env.update(GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM="1",
               GIT_AUTHOR_DATE="2026-01-01T00:00:00Z", GIT_COMMITTER_DATE="2026-01-01T00:00:00Z",
               GIT_AUTHOR_NAME="Fixture", GIT_AUTHOR_EMAIL="fixture@example.invalid",
               GIT_COMMITTER_NAME="Fixture", GIT_COMMITTER_EMAIL="fixture@example.invalid")
    with tempfile.TemporaryDirectory(prefix="autoreview-memory-") as directory:
        repo = Path(directory)

        def git(*args: str) -> str:
            return subprocess.check_output(["git", *args], cwd=repo, env=env, text=True).strip()

        def write_source(label: str) -> None:
            with (repo / "source.txt").open("w", encoding="utf-8", newline="") as file:
                line = label + "x" * (127 - len(label)) + "\n"
                for _ in range(size_mib * 1024 * 1024 // 128):
                    file.write(line)

        git("init", "-q")
        write_source("before ")
        (repo / "evidence.txt").write_text("Synthetic contract: preserve every changed source line.\n")
        git("add", ".")
        git("commit", "-qm", "base")
        base = git("rev-parse", "HEAD")
        write_source("after ")
        git("commit", "-qam", "candidate")
        with contextlib.redirect_stdout(io.StringIO()), namespace["capture_storage"](repo):
            previous = sys.argv
            try:
                sys.argv = [str(helper), "--mode", "branch", "--base", base,
                            "--dataset", "evidence.txt"]
                args = namespace["parse_args"]()
            finally:
                sys.argv = previous
            namespace["reviewer_args"](args)
            tracemalloc.start()
            started = time.perf_counter()
            snapshot = namespace["source_tree_snapshot"](repo)
            evidence = namespace["capture_evidence_inputs"](args, repo)
            captured = namespace["build_bundle"](repo, "branch", base, args.commit)
            evidence, prompts = namespace["prepare_selected_review"](
                args, repo, "branch", base, captured, evidence,
            )
            namespace["check_review_plan"](args, prompts)
            digest = hashlib.sha256()
            for prompt in prompts:
                data = namespace["materialize"](prompt).encode()
                digest.update(len(data).to_bytes(8, "big"))
                digest.update(data)
            namespace["verify_evidence"](repo, evidence.files)
            namespace["verify_mixed_sources"](repo, captured.mixed)
            if namespace["source_tree_snapshot"](repo) != snapshot:
                raise RuntimeError("Synthetic source changed during measurement")
            _, peak = tracemalloc.get_traced_memory()
            tracemalloc.stop()
            elapsed = time.perf_counter() - started
        rss = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
        return {
            "helper_sha256": hashlib.sha256(helper.read_bytes()).hexdigest(),
            "source_bytes_per_side": size_mib * 1024 * 1024,
            "bundle_bytes": namespace["utf8_size"](captured.text),
            "passes": len(prompts),
            "prompt_bytes": namespace["review_plan_bytes"](prompts),
            "prompts_sha256": digest.hexdigest(),
            "child_peak_rss_bytes": resource.getrusage(resource.RUSAGE_CHILDREN).ru_maxrss
            * (1 if sys.platform == "darwin" else 1024),
            "python_peak_bytes": peak,
            "process_peak_rss_bytes": rss if sys.platform == "darwin" else rss * 1024,
            "elapsed_seconds": round(elapsed, 3),
            "scope": "capture, evidence, partition, sequential prompt rendering and final revalidation; no reviewer",
        }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--sizes-mib", type=int, nargs="+", default=[1, 4, 8])
    parser.add_argument("--worker", type=int, help=argparse.SUPPRESS)
    args = parser.parse_args()
    if os.name != "posix":
        parser.error("this development measurement requires Linux or macOS resource accounting")
    sizes = [args.worker] if args.worker is not None else args.sizes_mib
    if any(size < 1 or size > 64 for size in sizes):
        parser.error("synthetic measurements are limited to 1-64 MiB per side")
    if args.worker is not None:
        print(json.dumps(measure(args.worker), sort_keys=True))
    else:
        for size in sizes:
            subprocess.run([sys.executable, str(Path(__file__).resolve()), "--worker", str(size)], check=True)


if __name__ == "__main__":
    main()
