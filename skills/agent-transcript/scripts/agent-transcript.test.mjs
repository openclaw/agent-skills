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

test("blank scope arguments fail before discovery or export", () => {
  const dir = tempDir();
  for (const [command, flag] of [["find", "--root"], ["find", "--cwd"], ["find", "--since-days"],
    ["html", "--exclude-session"], ["render", "--out"], ["preview", "--session"]]) {
    for (const values of [[], [""], [" \t"]]) {
      assert.throws(() => run([command, "--root", dir, flag, ...values]),
        (error) => error.status === 1 && error.stdout === "" && error.stderr.includes(flag + " requires"));
    }
  }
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

test("render and preview omit credential-bearing entries and retain adjacent dialogue", () => {
  const dir = tempDir();
  const session = path.join(dir, "session.jsonl");
  const out = path.join(dir, "review.md");
  const samples = [
    "curl -su 'account:example-password' https://public.invalid",
    "**Password**: example-markdown",
    "`DB_PASSWORD` = example-backticks",
    "curl -b sid=example-short https://public.invalid",
    "curl --cookie 'sid=example-cookie' https://public.invalid",
    '- name: "Cookie"\n  value: sid=example-quoted-yaml',
    JSON.stringify({ value: "sid=example-reversed", name: "Cookie" }),
    "- name: Cookie\n  value: sid=example-scalar",
    '{"command":"export DB_PASSWORD=example-in-json"}',
    JSON.stringify({ command: 'export DB_PASSWORD="prefix example-inner phrase"' }),
    "curl -H 'Cookie: prefix" + "\\" + "\nexample-cookie-tail' https://public.invalid/continued",
    JSON.stringify({ command: 'export DB_PASSWORD="prefix"example-adjacent' }),
    "args=(\"Cookie: sid=prefix" + "\\" + "\nexample-array-tail\")",
    "password: sample example-unquoted phrase",
    "API_KEY=sample example-unquoted",
    "{ name: 'Cookie', value: 'sid=example-node' }",
    "https://public.invalid/file?X-Amz-Signature=example-signed",
    "DJANGO_SECRET_KEY=example-django",
    '{"secretKey":"example-stripe"}',
    "  password: |-\n    example-line\n\n    example-second-line\n  field: still visible",
    "SECRET_KEY_BASE=example-base",
    "password: 'example''example-tail'",
    "headers:\n  Set-Cookie:\n    - sid=example-sequence\n  Cookie: >-\n    sid=example-fold\n  result: finished",
    "MYSQL_PWD=example-db",
    "REDISCLI_AUTH=example-cache",
    "Set-Cookie:\n- sid=example-item\nresponse: complete",
    JSON.stringify({ name: "X-API-Key", value: "example-header" }),
    "DOWNLOAD_TOKEN=https://public.invalid/?sig=" + "\\" + "\nexample-download",
    "DB_PASSWORD=prefix'first\nexample-second-line'",
    "https://example-user:prefix" + "\\" + "\nexample-fragment!@public.invalid/pr",
    'curl https://public.invalid/file?token="example-quoted query"',
    "DB_PASSWORD='example value with spaces'",
    "SERVICE_PASSWORD=example,hidden-tail",
    "export DB_PASSWORD='prefix','example-suffix with spaces'",
    "DB_PASSWORD=prefix" + "\\" + "\nexample-continuation",
    `export DB_PASSWORD='prefix'"example-joined text"`,
    String.raw`API_KEY=first\ example-escaped-space`,
    String.raw`curl -H "Cookie: sid=\"example-value\"" https://public.invalid/cookie`,
    `curl -H 'Cookie: sid='"example-session" https://public.invalid/`,
    "curl -H 'Authorization: Bearer example' https://public.invalid/status",
    '{"client_secret":"example-json"}',
    "Cookie: session=example-cookie; sid=example-second",
    "Authorization: Bearer example-short",
    JSON.stringify({ Cookie: "sid=example-json-cookie", body: "visible response" }),
    JSON.stringify({ headers: [{ name: "Cookie", value: "sid=example-log" }, { name: "Accept", value: "test/plain" }] }),
    JSON.stringify({ headers: JSON.stringify({ Cookie: "sid=example-escaped" }) }),
    JSON.stringify({ "Set-Cookie": ["sid=example-first", "sid=example-second"], status: "visible status" }, null, 2),
    JSON.stringify([["Cookie", "sid=example-pair"]], null, 2),
    JSON.stringify({ headers: JSON.stringify([["Cookie", 'sid="example-quoted"']]) }),
    JSON.stringify({ clientSecret: "example-client", refreshToken: "example-refresh", accessToken: "example-access" }),
    JSON.stringify({ body: JSON.stringify({ client_secret: "example-nested" }) }),
    "https://example-user:p'ass@code.example.invalid/pr",
    '{"Authorization":"Basic example-json-basic"}',
    "https://example-user:example-pass@code.example.invalid/1",
    "https://example.invalid/?refresh_token=example-refresh",
    "SERVICE_API_KEY=example-key",
    'token: Bearer example-short',
    'SECRET="unterminated example-with-spaces',
    JSON.stringify({ command: 'curl https://public.invalid/?token="example-serialized"' }),
    "DB_PASSWORD=" + "\\" + "\n$(\nprintf example-subshell\n)",
  ];
  writeJsonl(session, [
    { type: "user", message: { content: "Review the export" } },
    ...samples.map((value) => ({ type: "user", message: { content: "hidden-marker " + value } })),
    { type: "assistant", message: { content: "Deployment completed" } },
  ]);
  run(["render", "--session", session, "--out", out]);
  if (process.platform !== "win32") assert.equal(fs.statSync(out).mode & 0o077, 0);
  const preview = run(["preview", "--session", session, "--title", "token=example-title"]);
  for (const output of [fs.readFileSync(out, "utf8"), preview]) {
    assert.match(output, /Review the export/);
    assert.match(output, /Deployment completed/);
    assert.match(output, /omitted: browser/);
    assert.doesNotMatch(output, /hidden-marker|example[- ]/);
  }
});

test("render keeps local ports and GitHub resource IDs next to prose", () => {
  const session = path.join(tempDir(), "session.jsonl");
  const lines = [
    "[preview](http://localhost:3000)",
    "Open http://localhost:3000.",
    "See https://public.invalid/docs: start with the install guide.",
    "http://localhost:3000/reports/2026-12-20",
    "https://github.com/example/project/actions/runs/12345678901 (2026)",
  ];
  writeJsonl(session, lines.map((content) => ({ type: "user", message: { content } })));
  const output = run(["render", "--session", session]);
  for (const line of lines) assert.ok(output.includes(line), line);
});

test("HTML retains public resource links and omits sensitive URL metadata", () => {
  const dir = tempDir();
  const prs = path.join(dir, "prs.json");
  const publicLinks = [
    "https://gitlab.com/group/project/-/pipelines/1234567890",
    "https://api.github.com/repos/example/project/check-runs/12345678901",
    "https://api.github.com/repos/example/project/releases/assets/12345678901",
    "https://github.com/example/project/pull/42/checks?check_suite_id=12345678901",
    "http://192.0.2.123/pr/42",
    "https://public.invalid/docs?tokenizer=auto&lang=en#usage",
    "https://github.com/example/project/actions/runs/12345678901/artifacts/12345678901",
    "https://github.com/example/project/pull/42#issuecomment-1234567890",
    "https://github.com/example/project/pull/42#pullrequestreview-1234567890",
  ];
  const privateLinks = [
    "https://public.invalid/search?q=202-555-0112x123",
    "https://github.com/org/repo/blob/main/runs/2025550112",
    "https://github.com/org/repo/blob/main/call_2025550112.json",
    "https://github.com/search?q=2025550112_backup",
    "https://ci.example.com/builds/42?contact_id=2025550112",
    "https://github.com/org/repo/blob/main/call-logs/2025550112.json",
    "https://public.invalid/?next=" + encodeURIComponent("https://github.com/search?q=2025550112"),
    "https://github.com/search?q=2025550112",
    "https://example-user:example-pass@code.example.invalid/pr/1",
    "https://public.invalid/file?X-Amz-Signature=example-link",
    "https://public.invalid/?%74oken=example-encoded",
    "https://public.invalid/#access%5Ftoken=example-fragment",
    "https://public.invalid/?user_session=example-sid",
    "https://public.invalid/?next=sk-" + "a".repeat(24),
    "https://public.invalid/contact?phone=%2B1%20202%20555%200112",
    "https://public.invalid/contact?to=+12025550112",
    "https://wa.me/12025550112",
    "https://public.invalid/contact/(202) 555-0112",
  ];
  fs.writeFileSync(prs, JSON.stringify([...publicLinks, ...privateLinks].map((url) => ({ url }))));
  const output = run(["html", "--prs", prs, "--root", dir]);
  for (const url of publicLinks) assert.ok(output.includes(`href="${url.replaceAll("&", "&amp;")}"`), url);
  assert.doesNotMatch(output, /example-|sk-aaaa|2025550112|555-0112|%20555%20/);
});

test("HTML omits credentials in unmatched PR metadata and never overwrites a file", () => {
  const dir = tempDir();
  const prs = path.join(dir, "prs.json");
  const out = path.join(dir, "preview.html");
  fs.writeFileSync(prs, JSON.stringify([{
    title: "password=example-value",
    url: "https://example.invalid/?access_token=example-query",
    markdown: "example-extra",
  }]));
  const args = ["html", "--prs", prs, "--root", dir, "--out", out];
  run(args);
  assert.doesNotMatch(fs.readFileSync(out, "utf8"), /example-value|example-query|example-extra/);
  fs.writeFileSync(out, "keep");
  assert.throws(() => run(args, { stdio: "pipe" }));
  assert.equal(fs.readFileSync(out, "utf8"), "keep");
});

test("render and HTML redact entire authorization values and private key blocks", () => {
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
  ].join("\n");
  writeJsonl(session, [
    { type: "user", message: { role: "user", content: text } },
    { type: "assistant", message: { role: "assistant", content: "END_MARKER" } },
  ]);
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

test("sensitive session markers still suppress the entire entry", () => {
  const session = path.join(tempDir(), "session.jsonl");
  writeJsonl(session, [
    { type: "user", message: { content: "GH_TOKEN=$(cat <<EOF\nsynthetic-body\nEOF\n)" } },
    { type: "assistant", message: { content: "synthetic-body uploadToken=example" } },
    { type: "user", message: { content: "synthetic-body authenticity_token=example" } },
    { type: "user", message: { content: "synthetic-body -----BEGIN PRIVATE KEY-----truncated" } },
    { type: "user", message: { content: "DB_PASSWORD=$(cat <<EOF\nsynthetic-body\nEOF\n)" } },
    { type: "user", message: { content: "-----BEGIN RSA PRIVATE KEY-----\n-----BEGIN PRIVATE KEY-----\n-----END RSA PRIVATE KEY-----\nsynthetic-body\n-----END PRIVATE KEY-----" } },
    { type: "user", message: { content: "https://public.invalid/?user_session=sample\nsynthetic-body" } },
    { type: "user", message: { content: "DB_PASSWORD=$(\nprintf synthetic-body\n)" } },
    { type: "user", message: { content: 'curl https://sample:"synthetic-body"@public.invalid/repo' } },
    { type: "assistant", message: { content: "Keep the next reply" } },
  ]);
  const output = run(["render", "--session", session]);
  assert.doesNotMatch(output, /synthetic-body/);
  assert.match(output, /omitted: browser/);
  assert.match(output, /Keep the next reply/);
});

test("render keeps compacted dialogue distinct from duplicate response items", () => {
  const session = path.join(tempDir(), "session.jsonl");
  writeJsonl(session, [
    { type: "compacted", payload: { replacement_history: [
      { role: "user", content: "Earlier question" },
      { role: "assistant", content: "Earlier answer" },
      { type: "compaction", role: "assistant", content: "hidden summary" },
      { type: "reasoning", role: "assistant", content: "hidden notes" },
    ] } },
    { type: "event_msg", payload: { type: "user_message", message: "New question" } },
    { type: "response_item", payload: { role: "user", content: "duplicate" } },
  ]);
  const output = run(["render", "--session", session]);
  assert.match(output, /Earlier question[\s\S]*Earlier answer[\s\S]*New question/);
  assert.doesNotMatch(output, /hidden|duplicate/);
});

test("render-thread coalesces adjacent messages and retains the original entry count", () => {
  const fixture = path.join(tempDir(), "server.mjs");
  fs.writeFileSync(fixture, `
    import childProcess from "node:child_process";
    import { syncBuiltinESMExports } from "node:module";
    const { spawn } = childProcess;
    childProcess.spawn = () => spawn(process.execPath, ["-e", \`
      const lines = require("node:readline").createInterface({ input: process.stdin });
      lines.on("line", line => {
        const { id } = JSON.parse(line);
        if (id === 1) console.log(JSON.stringify({ id, result: {} }));
        const answer = { type: "agentMessage", text: "Checked" };
        const items = [{ type: "userMessage", content: "Question" }, answer, answer];
        if (id === 2) console.log(JSON.stringify({ id, result: { thread: { turns: [{ items }] } } }));
      });
    \`]);
    syncBuiltinESMExports();
  `);
  const output = execFileSync(process.execPath, ["--import", pathToFileURL(fixture).href, script,
    "render-thread", "--thread-id", "fixture"], { encoding: "utf8", timeout: 10_000 });
  assert.match(output, /thread: fixture/);
  assert.equal(output.match(/Checked/g)?.length, 1);
  const stats = JSON.parse(output.match(/^stats: (.+)$/m)[1]);
  assert.deepEqual([stats.rawEntries, stats.entries, stats.user, stats.assistant], [3, 2, 1, 1]);
});
