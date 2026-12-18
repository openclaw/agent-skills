import assert from "node:assert/strict";
import { execFileSync } from "node:child_process";
import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import test, { after } from "node:test";
import { pathToFileURL } from "node:url";

const script = path.resolve("skills/agent-transcript/scripts/agent-transcript");
const tempDirs = [];

after(() => {
  for (const dir of tempDirs) fs.rmSync(dir, { recursive: true, force: true });
});

function tempDir() {
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), "agent-transcript-test-"));
  tempDirs.push(dir);
  return dir;
}

function runWithLimitedReads(args, session, chunkSize, earlyEof = false) {
  const preload = path.join(tempDir(), "limited-reads.mjs");
  fs.writeFileSync(preload, `
import fs from "node:fs";
import path from "node:path";
const open = fs.openSync, read = fs.readSync, close = fs.closeSync;
const owned = new Set();
let calls = 0;
fs.openSync = (file, ...args) => {
  const fd = open(file, ...args);
  if (typeof file === "string" && path.resolve(file) === path.resolve(process.env.TEST_SESSION)) owned.add(fd);
  return fd;
};
fs.closeSync = (fd) => { owned.delete(fd); return close(fd); };
fs.readSync = (fd, buffer, offset, length, position) => {
  if (owned.has(fd)) {
    if (process.env.TEST_EOF === "1" && calls++ > 0) return 0;
    length = Math.min(length, Number(process.env.TEST_CHUNK));
  }
  return read(fd, buffer, offset, length, position);
};
`);
  return execFileSync(process.execPath, ["--import", pathToFileURL(preload).href, script, ...args], {
    encoding: "utf8",
    stdio: ["ignore", "pipe", "pipe"],
    env: { ...process.env, TEST_SESSION: session, TEST_CHUNK: String(chunkSize), TEST_EOF: earlyEof ? "1" : "0" },
  });
}

function writeJsonl(file, rows) {
  fs.writeFileSync(file, `${rows.map((row) => JSON.stringify(row)).join("\n")}\n`);
}

function run(args, options = {}) {
  return execFileSync(process.execPath, [script, ...args], {
    cwd: path.resolve("."),
    encoding: "utf8",
    ...options,
  });
}

test("render redacts common secrets and local identifiers", () => {
  const dir = tempDir();
  const session = path.join(dir, "session.jsonl");
  writeJsonl(session, [
    {
      type: "response_item",
      payload: {
        role: "user",
        content: [
          {
            type: "text",
            text: "Use /Users/ahmed/project, email person@example.com, and header Bearer abcdefghijklmnopqrstuvwxyz123456.",
          },
        ],
      },
    },
    { type: "response_item", payload: { role: "assistant", content: [{ type: "text", text: "Done." }] } },
  ]);

  const output = run(["render", "--session", session]);
  assert.match(output, /\[LOCAL_PATH\]/);
  assert.match(output, /\[REDACTED_EMAIL\]/);
  assert.match(output, /\[REDACTED_AUTH_HEADER\]/);
  assert.doesNotMatch(output, /person@example\.com/);
  assert.doesNotMatch(output, /abcdefghijklmnopqrstuvwxyz123456/);
});

test("render drops raw tool outputs but keeps a compact tool summary", () => {
  const dir = tempDir();
  const session = path.join(dir, "session.jsonl");
  writeJsonl(session, [
    { type: "response_item", payload: { role: "user", content: [{ type: "text", text: "Run tests." }] } },
    { type: "response_item", payload: { type: "function_call", name: "exec_command", arguments: "npm test" } },
    {
      type: "response_item",
      payload: { type: "function_call_output", output: "raw output with sk-abcdefghijklmnopqrstuvwxyz123456" },
    },
  ]);

  const output = run(["render", "--session", session]);
  assert.match(output, /tool summary/);
  assert.match(output, /1 execute/);
  assert.doesNotMatch(output, /raw output/);
  assert.doesNotMatch(output, /sk-abcdefghijklmnopqrstuvwxyz123456/);
});

test("append-body replaces an existing transcript section", () => {
  const dir = tempDir();
  const session = path.join(dir, "session.jsonl");
  const body = path.join(dir, "body.md");
  writeJsonl(session, [
    { type: "response_item", payload: { role: "user", content: [{ type: "text", text: "New scoped work." }] } },
    { type: "response_item", payload: { role: "assistant", content: [{ type: "text", text: "Implemented." }] } },
  ]);
  fs.writeFileSync(
    body,
    "# PR\n\n<!-- agent-transcript:start -->\nold transcript\n<!-- agent-transcript:end -->\n"
  );

  const output = run(["append-body", "--body", body, "--session", session]);
  assert.match(output, /# PR/);
  assert.match(output, /New scoped work/);
  assert.doesNotMatch(output, /old transcript/);
  assert.equal((output.match(/agent-transcript:start/g) || []).length, 1);
});

test("find scans CLAUDE_CONFIG_DIR projects and labels them as Claude", () => {
  const dir = tempDir();
  const home = tempDir();
  const projectDir = path.join(dir, "projects", "-tmp-agent-transcript");
  fs.mkdirSync(projectDir, { recursive: true });
  const session = path.join(projectDir, "11111111-2222-4333-8444-555555555555.jsonl");
  writeJsonl(session, [
    { type: "user", message: { role: "user", content: "claude-config-dir-marker" } },
    { type: "assistant", message: { role: "assistant", content: "Done." } },
  ]);

  const output = run(["find", "--query", "claude-config-dir-marker", "--since-days", "1", "--max-files", "20"], {
    env: { ...process.env, HOME: home, CLAUDE_CONFIG_DIR: `${dir}${path.sep}` },
  });
  const matches = JSON.parse(output);

  assert.equal(matches.length, 1);
  assert.equal(matches[0].file, session);
  assert.equal(matches[0].agent, "claude");
});

test("find labels explicit roots under trailing-slash CLAUDE_CONFIG_DIR as Claude", () => {
  const dir = tempDir();
  const home = tempDir();
  const projectRoot = path.join(dir, "projects");
  const projectDir = path.join(projectRoot, "-tmp-agent-transcript");
  fs.mkdirSync(projectDir, { recursive: true });
  const session = path.join(projectDir, "22222222-3333-4444-8555-666666666666.jsonl");
  writeJsonl(session, [
    { type: "user", message: { role: "user", content: "claude-config-dir-explicit-root-marker" } },
    { type: "assistant", message: { role: "assistant", content: "Done." } },
  ]);

  const output = run(
    [
      "find",
      "--query",
      "claude-config-dir-explicit-root-marker",
      "--since-days",
      "1",
      "--max-files",
      "20",
      "--root",
      projectRoot,
    ],
    { env: { ...process.env, HOME: home, CLAUDE_CONFIG_DIR: `${dir}${path.sep}` } }
  );
  const matches = JSON.parse(output);

  assert.equal(matches.length, 1);
  assert.equal(matches[0].file, session);
  assert.equal(matches[0].agent, "claude");
});

function oversizedSession(dir) {
  const session = path.join(dir, "session.jsonl");
  const pad = JSON.stringify({
    type: "user",
    message: { role: "user", content: `pad-${"x".repeat(80)}` },
  });
  const lines = [
    JSON.stringify({ type: "user", message: { role: "user", content: "HEAD_READ_BOUND_MARKER" } }),
    ...Array.from({ length: 40 }, () => pad),
    JSON.stringify({ type: "user", message: { role: "user", content: "MIDDLE_READ_BOUND_MARKER" } }),
    ...Array.from({ length: 40 }, () => pad),
    JSON.stringify({ type: "user", message: { role: "user", content: "TAIL_READ_BOUND_MARKER" } }),
  ];
  fs.writeFileSync(session, `${lines.join("\n")}\n`);
  return session;
}

test("render bounds oversized JSONL reads before parse", () => {
  const dir = tempDir();
  const session = oversizedSession(dir);

  const output = run(["render", "--session", session, "--max-read-bytes", "400"]);
  assert.match(output, /HEAD_READ_BOUND_MARKER/);
  assert.match(output, /TAIL_READ_BOUND_MARKER/);
  assert.doesNotMatch(output, /MIDDLE_READ_BOUND_MARKER/);
  assert.match(output, /source truncated:/);
  assert.match(output, /"sourceTruncated":true/);
});

test("html bounds oversized JSONL reads before parse", () => {
  const dir = tempDir();
  const home = tempDir();
  oversizedSession(dir);
  const prs = path.join(dir, "prs.json");
  fs.writeFileSync(prs, JSON.stringify([{ title: "HEAD_READ_BOUND_MARKER", url: "https://example.com/pr/1" }]));

  const output = run(
    ["html", "--prs", prs, "--root", dir, "--since-days", "1", "--min-score", "1", "--max-read-bytes", "400"],
    { env: { ...process.env, HOME: home } },
  );
  assert.match(output, /HEAD_READ_BOUND_MARKER/);
  assert.match(output, /TAIL_READ_BOUND_MARKER/);
  assert.doesNotMatch(output, /MIDDLE_READ_BOUND_MARKER/);
  assert.match(output, /source truncated:/);
  assert.match(output, /&quot;sourceTruncated&quot;:true/);
});

test("preview and append-body retain source truncation notices even when output is shortened", () => {
  const dir = tempDir();
  const session = oversizedSession(dir);
  const body = path.join(dir, "body.md");
  fs.writeFileSync(body, "# Synthetic PR\n");
  for (const command of [["render"], ["preview"], ["append-body", "--body", body]]) {
    const output = run([...command, "--session", session, "--max-read-bytes", "400", "--max-chars", "1"]);
    assert.match(output, /source truncated:/);
    assert.match(output, /this transcript is partial/);
  }
});

test("default read cap discloses omitted content in a file larger than eight MiB", () => {
  const dir = tempDir();
  const session = path.join(dir, "large.jsonl");
  const row = (content) => ({ type: "user", message: { role: "user", content } });
  writeJsonl(session, [row("HEAD_DEFAULT_MARKER"), row("x".repeat(5 * 1024 * 1024)), row("MIDDLE_DEFAULT_MARKER"), row("y".repeat(5 * 1024 * 1024)), row("TAIL_DEFAULT_MARKER")]);
  const output = run(["render", "--session", session]);
  assert.match(output, /HEAD_DEFAULT_MARKER/);
  assert.match(output, /TAIL_DEFAULT_MARKER/);
  assert.doesNotMatch(output, /MIDDLE_DEFAULT_MARKER/);
  assert.match(output, /source truncated:/);
});

test("exact byte limit and small sessions remain complete", () => {
  const dir = tempDir();
  const session = path.join(dir, "small.jsonl");
  writeJsonl(session, [{ type: "user", message: { role: "user", content: "complete-session-marker" } }]);
  for (const options of [[], ["--max-read-bytes", String(fs.statSync(session).size)]]) {
    const output = run(["render", "--session", session, ...options]);
    assert.match(output, /complete-session-marker/);
    assert.match(output, /"sourceTruncated":false/);
    assert.doesNotMatch(output, /source truncated:/);
  }
});

test("line-limited sessions disclose omitted source content", () => {
  const dir = tempDir();
  const session = path.join(dir, "many-lines.jsonl");
  const row = { type: "user", message: { role: "user", content: "line-cap-marker" } };
  writeJsonl(session, Array.from({ length: 12001 }, () => row));
  const output = run(["render", "--session", session]);
  assert.match(output, /source truncated:/);
  assert.match(output, /"sourceTruncated":true/);
});

test("invalid character limits fail without replacing the output", () => {
  const dir = tempDir();
  const session = path.join(dir, "session.jsonl");
  const out = path.join(dir, "preview.md");
  writeJsonl(session, [{ type: "user", message: { role: "user", content: "Sample dialogue" } }]);
  fs.writeFileSync(out, "original");
  for (const limit of [
    ["--max-chars", "NaN"], ["--maxChars", "-1"], ["--max-chars", "1.5"],
    ["--max-chars", "9007199254740992"], ["--max-chars", "1e3"], ["--max-chars"],
    ["--max-chars", "2", "--max-chars", "3"], ["--entry-max-chars", "Infinity"], ["--entryMaxChars"], ["--max-chars", "1", "--maxChars", "2"],
  ]) {
    assert.throws(
      () => run(["render", "--session", session, "--out", out, ...limit]),
      (error) => error.status === 1 && error.stdout === "" && /requires a nonnegative integer supplied only once/.test(error.stderr),
    );
    assert.equal(fs.readFileSync(out, "utf8"), "original");
  }
});

test("zero and positive character limits trim the dialogue", () => {
  const session = path.join(tempDir(), "session.jsonl");
  writeJsonl(session, [{ type: "user", message: { role: "user", content: "Sample dialogue" } }]);
  const args = ["render", "--session", session];
  assert.match(run(args), /Sample dialogue/);
  const empty = run([...args, "--max-chars", "0"]);
  assert.doesNotMatch(empty, /Sample dialogue/);
  assert.match(empty, /transcript truncated to 0 chars/);
  assert.match(run([...args, "--entryMaxChars", "6"]), /Sample\n\.\.\.\[truncated 9 chars\]/);
});

test("render rejects invalid and missing byte limits", () => {
  const dir = tempDir();
  const session = path.join(dir, "small.jsonl");
  writeJsonl(session, []);
  for (const value of ["1.5", "0", "-1", "NaN", "Infinity", "9007199254740992", null]) {
    assert.throws(
      () => run(["render", "--session", session, "--max-read-bytes", ...(value === null ? [] : [value])]),
      (error) => /--max-read-bytes must be a positive integer/.test(String(error.stderr)),
    );
  }
});

test("find fails closed when session discovery exceeds the walk cap", () => {
  const dir = tempDir();
  const home = tempDir();
  writeJsonl(path.join(dir, "a.jsonl"), [
    { type: "user", message: { role: "user", content: "walk-cap-find-marker" } },
  ]);
  writeJsonl(path.join(dir, "b.jsonl"), [
    { type: "user", message: { role: "user", content: "walk-cap-find-marker" } },
  ]);

  assert.throws(
    () =>
      run(
        [
          "find",
          "--query",
          "walk-cap-find-marker",
          "--root",
          dir,
          "--since-days",
          "1",
          "--max-files",
          "20",
          "--max-discovery-files",
          "1",
        ],
        { env: { ...process.env, HOME: home } },
      ),
    (error) => {
      assert.match(String(error.stderr || ""), /session discovery exceeded its file limit/);
      return true;
    },
  );
});

test("html fails closed when session discovery exceeds the walk cap", () => {
  const dir = tempDir();
  const home = tempDir();
  writeJsonl(path.join(dir, "a.jsonl"), [
    { type: "user", message: { role: "user", content: "walk-cap-html-marker" } },
  ]);
  writeJsonl(path.join(dir, "b.jsonl"), [
    { type: "user", message: { role: "user", content: "walk-cap-html-marker" } },
  ]);
  const prs = path.join(dir, "prs.json");
  fs.writeFileSync(prs, JSON.stringify([{ title: "walk-cap-html-marker", url: "https://example.com/pr/1" }]));

  assert.throws(
    () =>
      run(["html", "--prs", prs, "--root", dir, "--since-days", "1", "--max-discovery-files", "1"], {
        env: { ...process.env, HOME: home },
      }),
    (error) => {
      assert.match(String(error.stderr || ""), /session discovery exceeded its file limit/);
      return true;
    },
  );
});

test("discovery accepts exactly the cap across roots and ignores trailing non-session entries", () => {
  const dir = tempDir();
  const empty = tempDir();
  writeJsonl(path.join(dir, "a.jsonl"), [
    { type: "user", message: { role: "user", content: "exact-cap-marker" } },
  ]);
  fs.mkdirSync(path.join(dir, "z-empty"));
  fs.writeFileSync(path.join(dir, "z-not-session.txt"), "ignored");
  const prs = path.join(empty, "prs.json");
  fs.writeFileSync(prs, JSON.stringify([{ title: "exact-cap-marker", url: "https://example.com/pr/1" }]));
  for (const root of [dir, path.join(dir, "a.jsonl")]) {
    const options = ["--root", root, "--root", empty, "--max-discovery-files", "1"];
    const matches = JSON.parse(run(["find", "--query", "exact-cap-marker", ...options]));
    assert.equal(matches.length, 1);
    assert.match(run(["html", "--prs", prs, "--min-score", "1", ...options]), /exact-cap-marker/);
  }
});

test("discovery shares its cap across roots and counts old JSONL files", () => {
  const dir = tempDir();
  const roots = ["a.jsonl", "b.jsonl"].map((name) => path.join(dir, name));
  for (const file of roots) {
    writeJsonl(file, [{ type: "user", message: { role: "user", content: "old-marker" } }]);
    fs.utimesSync(file, new Date(0), new Date(0));
  }
  assert.throws(
    () => run(["find", "--query", "old-marker", "--root", roots[0], "--root", roots[1], "--since-days", "1", "--max-discovery-files", "1"]),
    (error) => /session discovery exceeded its file limit/.test(String(error.stderr)),
  );
});

test("discovery rejects invalid and missing file limits", () => {
  const dir = tempDir();
  const prs = path.join(dir, "prs.json");
  fs.writeFileSync(prs, "[]");
  for (const value of ["1.5", "0", "-1", "NaN", "Infinity", "9007199254740992", null]) {
    for (const command of [["find", "--query", "marker"], ["html", "--prs", prs]]) {
      assert.throws(
        () => run([...command, "--root", dir, "--max-discovery-files", ...(value === null ? [] : [value])]),
        (error) => /--max-discovery-files must be a positive integer/.test(String(error.stderr)),
      );
    }
  }
});

test("render retries short reads without losing complete source messages", () => {
  const session = path.join(tempDir(), "session.jsonl");
  writeJsonl(session, [
    { type: "user", message: { role: "user", content: "First complete message" } },
    { type: "assistant", message: { role: "assistant", content: "Second complete message" } },
  ]);
  const output = runWithLimitedReads(["render", "--session", session], session, 13);
  assert.match(output, /First complete message/);
  assert.match(output, /Second complete message/);
  assert.match(output, /"sourceTruncated":false/);
});

test("bounded rendering retries both head and tail reads", () => {
  const session = path.join(tempDir(), "session.jsonl");
  const row = (content) => JSON.stringify({ type: "user", message: { role: "user", content } });
  fs.writeFileSync(session, `${row("First complete message")}\n${"x".repeat(2048)}\n${row("Last complete message")}\n`);
  const output = runWithLimitedReads(["render", "--session", session, "--max-read-bytes", "256"], session, 13);
  assert.match(output, /First complete message/);
  assert.match(output, /Last complete message/);
  assert.match(output, /"sourceTruncated":true/);
});

test("find retries short reads before scoring a session", () => {
  const root = tempDir();
  const session = path.join(root, "session.jsonl");
  writeJsonl(session, [{ type: "user", message: { role: "user", content: "tail-search-marker" } }]);
  const output = runWithLimitedReads(["find", "--root", root, "--query", "tail-search-marker"], session, 13);
  assert.equal(JSON.parse(output)[0]?.file, session);
});

test("render and discovery fail instead of treating unexpected EOF as complete input", () => {
  const root = tempDir();
  const session = path.join(root, "session.jsonl");
  const first = JSON.stringify({ type: "user", message: { role: "user", content: "First complete message" } }) + "\n";
  fs.writeFileSync(session, first + JSON.stringify({ type: "assistant", message: { role: "assistant", content: "Last complete message" } }) + "\n");
  for (const args of [["render", "--session", session], ["find", "--root", root, "--query", "First complete message"]]) {
    assert.throws(
      () => runWithLimitedReads(args, session, Buffer.byteLength(first), true),
      (error) => error.status === 1 && error.stdout === "" && /ended before the expected read/.test(error.stderr),
    );
  }
});

test("copied agent-transcript runs inside a CommonJS project without dependencies", () => {
  const root = tempDir();
  fs.writeFileSync(path.join(root, "package.json"), JSON.stringify({ type: "commonjs" }));
  const installed = path.join(root, "installed-transcript");
  fs.cpSync(path.dirname(path.dirname(script)), installed, { recursive: true });
  const output = execFileSync(process.execPath, [path.join(installed, "scripts", "agent-transcript"), "--help"], {
    cwd: root, encoding: "utf8", stdio: "pipe",
    env: { ...process.env, NODE_OPTIONS: "", NODE_NO_WARNINGS: "" },
  });
  assert.match(output, /Usage:/);
});

test("render keeps credential values out of the preview and creates private exports", () => {
  const dir = tempDir();
  const session = path.join(dir, "session.jsonl");
  const out = path.join(dir, "review.md");
  const text = [
    "Review the export",
    "DB_PASSWORD='example value with spaces'",
    '{"client_secret":"example-json"}',
    "Cookie: session=example-cookie; sid=example-second",
    "Authorization: Bearer example-short",
    "https://example.invalid/?refresh_token=example-refresh",
    "SERVICE_API_KEY=example-key",
  ].join("\n");
  writeJsonl(session, [{ type: "user", message: { role: "user", content: text } }]);
  run(["render", "--session", session, "--out", out]);
  const result = fs.readFileSync(out, "utf8");
  assert.match(result, /Review the export/);
  assert.doesNotMatch(result, /example[- ]/);
  if (process.platform !== "win32") assert.equal(fs.statSync(out).mode & 0o077, 0);
});

test("HTML omits credentials in unmatched PR metadata and never overwrites a file", () => {
  const dir = tempDir();
  const prs = path.join(dir, "prs.json");
  const out = path.join(dir, "preview.html");
  fs.writeFileSync(prs, JSON.stringify([{ title: "password=example-value", url: "https://example.invalid/?access_token=example-query" }]));
  const args = ["html", "--prs", prs, "--root", dir, "--out", out];
  run(args);
  assert.doesNotMatch(fs.readFileSync(out, "utf8"), /example-value|example-query/);
  fs.writeFileSync(out, "keep");
  assert.throws(() => run(args, { stdio: "pipe" }));
  assert.equal(fs.readFileSync(out, "utf8"), "keep");
});

test("whole credentials survive assignment matching only as redactions in both exports", () => {
  const dir = tempDir();
  const session = path.join(dir, "session.jsonl");
  const prs = path.join(dir, "prs.json");
  const text = [
    "CHECK_EXPORT",
    "token: Bearer abcdefghijklmnop",
    "secret: Basic qrstuvwxyzABCDEFG",
    "secret: -----BEGIN PRIVATE KEY-----",
    "SYNTHETIC_KEY_BODY",
    "-----END PRIVATE KEY-----",
    "END_MARKER",
  ].join("\n");
  writeJsonl(session, [{ type: "user", message: { role: "user", content: text } }]);
  fs.writeFileSync(prs, JSON.stringify([{ title: "CHECK_EXPORT", url: "https://example.invalid/pr/1" }]));
  const html = ["html", "--prs", prs, "--root", dir, "--min-score", "1"];
  for (const args of [["render", "--session", session], html]) {
    const output = run(args, { env: { ...process.env, HOME: dir, CODEX_HOME: dir, CLAUDE_CONFIG_DIR: dir } });
    assert.match(output, /END_MARKER/);
    assert.doesNotMatch(output, /abcdefghijklmnop|qrstuvwxyzABCDEFG|SYNTHETIC_KEY_BODY/);
  }
  assert.throws(() => run([...html, "--max-read-bytes", "nope"]),
    (error) => /--max-read-bytes must be a positive integer/.test(String(error.stderr)));
});
