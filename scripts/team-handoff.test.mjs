import assert from "node:assert/strict";
import { spawnSync } from "node:child_process";
import { createHash } from "node:crypto";
import {
  copyFileSync, existsSync, mkdirSync, mkdtempSync, readFileSync, realpathSync, renameSync, rmSync,
  statSync, symlinkSync, unlinkSync, writeFileSync,
} from "node:fs";
import { tmpdir } from "node:os";
import { basename, dirname, join, relative } from "node:path";
import test from "node:test";
import { fileURLToPath, pathToFileURL } from "node:url";

import { decodeBig5 } from "../skills/team-handoff/scripts/big5.mjs";

const installer = fileURLToPath(new URL("./install-skills.cjs", import.meta.url));
const reference = process.env.TEAM_HANDOFF_TEST_REFERENCE;
const tracks = reference ? ["candidate", "released"] : ["candidate"];
const target = "https://handoff.example.invalid";
const key = "agent:main:ff00-4100";
const message = "first\r\n" + "🦊".repeat(76) + "\rsecond\n";
const expectedMessage = message.replace(/\r\n?/g, "\n");

function run(program, args, options) {
  const result = spawnSync(program, args, { encoding: "utf8", timeout: 15000, ...options });
  if (result.error) throw result.error;
  assert.equal(result.signal, null);
  return { status: result.status, stdout: result.stdout, stderr: result.stderr };
}

function fixture(t, track, mode = "copy") {
  const root = mkdtempSync(join(tmpdir(), "team-handoff-test-"));
  t.after(() => rmSync(root, { force: true, recursive: true }));
  const bin = join(root, "bin");
  const work = join(root, "caller");
  const home = join(root, "home");
  for (const dir of [bin, work, home]) mkdirSync(dir);
  symlinkSync(process.execPath, join(bin, "node"));
  for (const file of ["/bin/bash", "/bin/cat", "/bin/mkdir", "/usr/bin/env", "/usr/bin/dirname",
    "/usr/bin/sed", "/usr/bin/locale", "/usr/bin/iconv"]) {
    const tool = basename(file);
    const fallback = join("/bin", tool);
    symlinkSync(existsSync(file) ? file : fallback, join(bin, tool));
  }
  let install = installer;
  if (track === "released") {
    const source = join(root, "released");
    const skill = join(source, "skills", "team-handoff");
    mkdirSync(join(source, "scripts"), { recursive: true });
    mkdirSync(join(skill, "scripts"), { recursive: true });
    install = join(source, "scripts", "install-skills.cjs");
    copyFileSync(installer, install);
    copyFileSync(join(dirname(installer), "../skills/team-handoff/SKILL.md"), join(skill, "SKILL.md"));
    copyFileSync(reference, join(skill, "scripts", "team-handoff.sh"));
    const python = run("python3", ["-c", "import sys; print(sys.executable)"], { cwd: work });
    assert.equal(python.status, 0, python.stderr);
    symlinkSync(python.stdout.trim(), join(bin, "python3"));
  }
  const installed = join(root, "installed");
  const setup = run(process.execPath, [install, "--target", installed, "--mode", mode, "team-handoff"],
    { cwd: work, env: { PATH: bin, HOME: home } });
  assert.equal(setup.status, 0, setup.stderr);
  const launcher = join(installed, "team-handoff", "scripts", "team-handoff.sh");
  const cli = join(bin, "openclaw fixture");
  const record = join(root, "call.jsonl");
  writeFileSync(cli, [
    "#!/usr/bin/env node",
    "const fs = require('node:fs');",
    "const viaSsh = process.argv[1].endsWith('/ssh');",
    "const { OPENCLAW_STATE_DIR, OPENCLAW_CONFIG_PATH, OPENCLAW_GATEWAY_URL, OPENCLAW_GATEWAY_TOKEN, OPENCLAW_GATEWAY_PASSWORD } = process.env;",
    "const entry = { args: process.argv.slice(2), input: viaSsh ? fs.readFileSync(0, 'utf8') : null,",
    "  state: OPENCLAW_STATE_DIR, config: OPENCLAW_CONFIG_PATH,",
    "  overrides: [OPENCLAW_GATEWAY_URL, OPENCLAW_GATEWAY_TOKEN, OPENCLAW_GATEWAY_PASSWORD].filter(Boolean) };",
    "fs.appendFileSync(process.env.FIXTURE_RECORD, JSON.stringify(entry) + '\\n');",
    "if (viaSsh && process.env.FIXTURE_PARSE_SSH) {",
    "  const result = require('node:child_process').spawnSync('/bin/sh', ['-c', entry.args.at(-1)],",
    "    { input: entry.input, encoding: 'utf8', env: process.env, timeout: 5000 });",
    "  process.stdout.write(result.stdout); process.stderr.write(result.stderr); process.exit(result.status ?? 1);",
    "}",
    "console.log(process.env.FIXTURE_RESPONSE);",
    "process.exitCode = Number(process.env.FIXTURE_EXIT);",
  ].join("\n"), { mode: 0o700 });
  symlinkSync(cli, join(bin, "ssh"));
  symlinkSync(cli, join(bin, "sudo"));
  const binary = join(bin, "cloudflared fixture");
  writeFileSync(binary, "#!/bin/sh\nexit 99\n", { mode: 0o700 });
  symlinkSync(binary, join(bin, "cloudflared"));
  const profile = join(home, "team profile");
  const config = join(profile, "openclaw.json");
  const envFile = join(root, "operator.env");
  writeFileSync(envFile, [
    "OPENCLAW_HANDOFF_URL=" + target + "   # configured origin",
    "OPENCLAW_HANDOFF_PROJECT=from-file",
    "OPENCLAW_HANDOFF_PROFILE_DIR=~/team profile",
    "OPENCLAW_HANDOFF_CLI=" + cli,
  ].join("\n"));
  writeFileSync(join(work, "handoff notes.md"), message);
  function invoke(args, response = {}, extra = {}, bashArgs = [launcher, ...args]) {
    return run("/bin/bash", bashArgs, {
      cwd: work, env: {
        HOME: home, PATH: bin, LC_ALL: "C", OPENCLAW_HANDOFF_ENV: envFile,
        OPENCLAW_HANDOFF_PROJECT: "from-env", OPENCLAW_HANDOFF_SSH_HOST: "fixture.invalid",
        OPENCLAW_GATEWAY_URL: "unused", OPENCLAW_GATEWAY_TOKEN: "unused", OPENCLAW_GATEWAY_PASSWORD: "unused",
        FIXTURE_RECORD: record, FIXTURE_RESPONSE: typeof response === "string" ? response : JSON.stringify(response),
        FIXTURE_EXIT: "0", ...extra,
      },
    });
  }
  function calls() {
    return existsSync(record) ? readFileSync(record, "utf8").trimEnd().split("\n").map(line => JSON.parse(line)) : [];
  }
  return { root, home, bin, work, launcher, binary: realpathSync(binary), profile, config, invoke, calls };
}

const latin1 = { suffix: /\.(?:iso-?8859-?1|latin1)$/i, charmap: /^ISO-?8859-?1$/i, base: "en_US", encoding: "ISO-8859-1" };
const big5 = { suffix: /\.big5$/i, charmap: /^big5$/i, base: "zh_TW", encoding: "BIG5" };

const hkscs = { suffix: /(?:\.big5-?hkscs|^zh_HK)$/i, charmap: /^big5-?hkscs$/i, base: "zh_HK", encoding: "BIG5-HKSCS" };

function installedLocale(root, { suffix, charmap, base, encoding }) {
  const locales = run("/usr/bin/locale", ["-a"]).stdout.split(/\s+/);
  let locale = { LC_ALL: locales.find(name => suffix.test(name) &&
    charmap.test(run("/usr/bin/locale", ["charmap"], { env: { LC_ALL: name } }).stdout.trim())) };
  if (!locale.LC_ALL) {
    if (!existsSync("/usr/share/i18n/locales/" + base) || !existsSync("/usr/bin/localedef")) return;
    const directory = join(root, "locales");
    mkdirSync(directory);
    const name = base + "." + encoding;
    const built = run("/usr/bin/localedef", ["-i", base, "-f", encoding, join(directory, name)]);
    assert.equal(built.status, 0, built.stderr);
    locale = { LOCPATH: directory, LC_ALL: name };
  }
  const probe = run("/usr/bin/locale", ["charmap"], { env: locale });
  assert.match(probe.stdout.trim(), charmap, probe.stderr);
  return locale;
}

for (const [codec, expected] of [
  ["big5", "f9d8960c724a7288aaa42c530e81c56dfb10fbbcabc91ef9ba15894a47d69887"],
  ["big5hkscs", "94837aeeaf58623e73f4e1aa9c8b49adbc68b04a8bffb995906f0cd2d6f9710a"],
]) {
  test(codec + " file decoder matches the released Python repertoire and strict errors", () => {
    const digest = createHash("sha256");
    function observe(bytes) {
      const decoded = decodeBig5(bytes, codec);
      if (decoded === undefined) {
        digest.update(Buffer.from([255]));
      } else {
        const utf8 = Buffer.from(decoded);
        digest.update(Buffer.from([utf8.length])).update(utf8);
      }
    }
    for (let byte = 0; byte < 256; byte++) observe(Buffer.from([byte]));
    for (let pair = 0; pair < 65536; pair++) observe(Buffer.from([pair >> 8, pair & 255]));
    const mixed = ["", "616263", "00a14500", "61a14562", "a140a145a440", "a14581", "a145ff", "a145a1",
      "61a17f62", "a130a145", "ffffa145", "a145ff80", "a145a145a145", "80a14500", "00a145a17f61",
      "a140a145a440ff", "fea140", "a1a1a1a1", "81408140"];
    for (const hex of mixed) observe(Buffer.from(hex, "hex"));
    const result = digest.digest("hex");
    assert.equal(result, expected);
    if (reference) {
      const oracle = run("python3", ["-c", [
        "import hashlib, itertools, sys", "digest = hashlib.sha256()",
        "singles = (bytes([i]) for i in range(256))", "pairs = (i.to_bytes(2, 'big') for i in range(65536))",
        "for data in itertools.chain(singles, pairs, map(bytes.fromhex, sys.argv[2:])):",
        "    try: text = data.decode(sys.argv[1], 'strict').encode('utf8')",
        "    except UnicodeDecodeError: digest.update(bytes([255]))",
        "    else: digest.update(bytes([len(text)]) + text)", "print(digest.hexdigest())",
      ].join("\n"), codec, ...mixed]);
      assert.equal(oracle.status, 0, oracle.stderr);
      assert.equal(oracle.stdout.trim(), result);
    }
  });
}

const create = ["create", "--label", "Tést / Fix!", "--message-file", "handoff notes.md"];
const accepted = { ok: true, key, runId: "run-1", status: "running" };
const utf8Locale = process.platform === "darwin" ? "en_US.UTF-8" : "C.UTF-8";

for (const track of tracks) {
  test(track + " installed launcher", { skip: process.platform === "win32" }, async t => {
    for (const mode of ["copy", "symlink"]) {
      await t.test(mode + " supports help and dry-run outside the installed directory", t => {
        const { bin, work, profile, launcher, invoke, calls } = fixture(t, track, mode);
        for (const argv of [["--help"], ["probe", "--help"], ["status", "--help"]]) {
          const help = invoke(argv);
          assert.equal(help.status, 0, help.stderr);
          assert.match(help.stdout, /^Usage:/);
          assert.equal(help.stderr, "");
        }
        assert.equal(invoke(["create", "--base", " \t"]).status, 2);
        const args = [...create, "--name", "tree", "--dry-run"];
        const { status, stdout, stderr } = invoke(args);
        assert.equal(status, 0, stderr);
        assert.equal(stderr, "");
        const directory = join(work, "operator's commands");
        mkdirSync(directory);
        symlinkSync(relative(directory, launcher), join(directory, "handoff link"));
        symlinkSync(join(basename(directory), "handoff link"), join(work, "handoff shortcut"));
        for (const link of [join(directory, "handoff link"), "./handoff shortcut"]) {
          assert.deepEqual(invoke(args, {}, {}, [link, ...args]), { status, stdout, stderr });
        }
        symlinkSync(relative(work, dirname(launcher)), join(work, "-ops"));
        const hyphenated = invoke(args, {}, {}, ["--", "-ops/team-handoff.sh", ...args]);
        assert.deepEqual(hyphenated, { status, stdout, stderr });
        unlinkSync(join(directory, "handoff link"));
        const dangling = invoke(args, {}, {}, ["./handoff shortcut", ...args]);
        assert.notEqual(dangling.status, 0);
        assert.equal(dangling.stdout, "");
        assert.match(stdout, /\\ud83e\\udd8a/);
        assert.deepEqual(JSON.parse(stdout), {
          agentId: "main", label: "Tést / Fix!", message: "first\n" + "🦊".repeat(74) + "…",
          projectId: "from-env", worktree: true, worktreeBaseRef: "origin/main", worktreeName: "tree",
        });
        assert.equal(existsSync(profile), false);
        assert.equal(existsSync(join(bin, "python3")), track === "released");
        assert.deepEqual(calls(), []);
      });
    }

    await t.test("pinned Access profile, successful request and first-turn refusal", t => {
      const { binary, profile, config, invoke, calls } = fixture(t, track);
      const healthy = invoke(["probe"]);
      assert.deepEqual(healthy, { status: 0, stdout: "ok\n", stderr: "wrote " + config + "\n" });
      assert.equal(statSync(config).mode & 0o777, 0o600);
      const saved = JSON.parse(readFileSync(config, "utf8"));
      assert.deepEqual(saved.secrets.providers["cloudflare-access"], {
        source: "exec", command: binary, args: ["access", "token", "-app=" + target], jsonOnly: false,
        passEnv: ["HOME"], trustedDirs: [dirname(binary)],
      });
      assert.deepEqual(saved.gateway, { mode: "remote", remote: {
        url: target.replace("https:", "wss:"),
        edgeAuth: { "Cf-Access-Token": { source: "exec", provider: "cloudflare-access", id: "token" } },
      } });
      assert.deepEqual(calls()[0], { args: ["gateway", "call", "health", "--json", "--timeout", "120000", "--params", "{}"],
        input: null, state: profile, config, overrides: [] });
      const prefix = "url: " + target + "/chat/main/t-st-fix-ff004100\nkey: " + key + "\n";
      assert.deepEqual(invoke(create, accepted), {
        status: 0, stdout: prefix + "runId: run-1 | status: running | identity: operator via Access\n", stderr: "",
      });
      const req = calls().at(-1).args;
      assert.equal(req[2], "sessions.create");
      assert.deepEqual(JSON.parse(req.at(-1)), { agentId: "main", label: "Tést / Fix!", message: expectedMessage,
        projectId: "from-env", worktree: true, worktreeBaseRef: "origin/main" });
      assert.deepEqual(invoke(create, { ...accepted, runStarted: false, runError: { code: "paused" } }), {
        status: 1, stdout: prefix,
        stderr: 'runStarted: false | runError: {"code": "paused"} | the session exists but the handoff turn did not start\n',
      });
      const wrong = invoke(["probe"], {}, { OPENCLAW_HANDOFF_URL: "https://other.example.invalid" });
      assert.equal(wrong.status, 1);
      assert.match(wrong.stderr, /move it aside/);
      assert.equal(calls().length, 3);
      saved.secrets.providers["cloudflare-access"].args = ["access", "token", "-app=https://other.example.invalid"];
      writeFileSync(config, JSON.stringify(saved));
      assert.match(invoke(["probe"]).stderr, /move it aside/);
      assert.equal(calls().length, 3);
    });

    await t.test("explicit SSH uses stdin and one call per command", t => {
      const { profile, invoke, calls } = fixture(t, track);
      const ssh = ["--via", "ssh"];
      const created = invoke([...create, ...ssh], accepted);
      assert.equal(created.status, 0, created.stderr);
      assert.match(created.stdout, /identity: Gateway operator \(ssh fallback\)/);
      const first = calls()[0];
      assert.ok(first.args.includes("fixture.invalid"));
      assert.match(first.args.at(-1), /gateway call sessions\.create/);
      assert.ok(!first.args.join("\n").includes("first"));
      assert.equal(JSON.parse(first.input).message, expectedMessage);
      const result = invoke(["status", key, ...ssh], { sessionInfo: { status: "running", worktree: null }, messages: [
        { role: "user", content: "oldest" }, { role: "user", content: [{ text: "a" }, { text: "b\nc" }] },
        { role: "assistant", content: "🦊".repeat(201) },
      ] });
      assert.deepEqual(result, { status: 0, stderr: "",
        stdout: "status: running | worktree: null | messages: 3\n- user : a b c\n- assistant : " + "🦊".repeat(200) + "\n" });
      assert.deepEqual(JSON.parse(calls()[1].input), { sessionKey: key, limit: 3 });
      const archive = ["archive", key, "session-1", ...ssh];
      assert.deepEqual(invoke(archive, { ok: true }), { status: 0, stdout: "archived\n", stderr: "" });
      assert.deepEqual(JSON.parse(calls()[2].input), { key, expectedSessionId: "session-1", archived: true });
      assert.deepEqual(invoke(archive, { ok: false, error: { code: "stale" } }),
        { status: 0, stdout: '{"code": "stale"}\n', stderr: "" });
      assert.equal(calls().length, 4);
      assert.equal(existsSync(profile), false);
    });

    await t.test("rejects transport errors, missing keys and malformed create replies", t => {
      const { invoke, calls } = fixture(t, track);
      const ssh = ["--via", "ssh"];
      assert.deepEqual(invoke(["probe", ...ssh], { error: "offline" }),
        { status: 1, stdout: '"offline"\n', stderr: "" });
      assert.deepEqual(invoke(["status", key, ...ssh], { ok: false, error: "offline" }),
        { status: 1, stdout: '"offline"\n', stderr: "" });
      assert.deepEqual(invoke([...create, ...ssh], "bad data"), { status: 1, stdout: "", stderr: "bad data\n" });
      assert.deepEqual(invoke([...create, ...ssh], { ok: true }), { status: 1, stdout: "", stderr: '{"ok":true}\n' });
      assert.deepEqual(invoke(["probe", ...ssh], "failure", { FIXTURE_EXIT: "3" }),
        { status: 1, stdout: "", stderr: "failure\n" });
      assert.equal(calls().length, 5);
    });

    if (process.platform === "linux") {
      await t.test("creates and reuses the exact legacy-encoded profile path from the caller's directory", t => {
        const { root, work, bin, launcher, binary, invoke, calls } = fixture(t, track);
        const locale = installedLocale(root, latin1);
        if (!locale) return t.skip("no installed or buildable Latin-1 locale");
        const bytesFile = join(root, "config-path.bytes");
        const env = { ...locale, PYTHONUTF8: "0", OPENCLAW_HANDOFF_CLOUDFLARED: "./cloudflared link",
          OPENCLAW_HANDOFF_CLI: "./openclaw", FIXTURE_CLI: join(bin, "openclaw fixture"), FIXTURE_CONFIG_BYTES: bytesFile };
        symlinkSync(binary, join(work, "cloudflared link"));
        writeFileSync(join(work, "openclaw"), [
          "#!/bin/bash", "set -eu", 'test -f "$OPENCLAW_CONFIG_PATH"',
          'printf "%s" "$OPENCLAW_CONFIG_PATH" > "$FIXTURE_CONFIG_BYTES"', 'exec "$FIXTURE_CLI" "$@"',
        ].join("\n"), { mode: 0o700 });
        const args = ["-c", "export OPENCLAW_HANDOFF_PROFILE_DIR=$(printf 'caf\\351'); exec /bin/bash \"$1\" probe",
          "profile", relative(work, launcher)];
        const raw = Buffer.concat([Buffer.from("caf"), Buffer.from([0xe9]), Buffer.from("/openclaw.json")]);
        const path = Buffer.concat([Buffer.from(work + "/"), raw]);
        const created = invoke([], {}, env, args);
        assert.equal(created.status, 0, created.stderr);
        assert.deepEqual(readFileSync(bytesFile), raw);
        const before = readFileSync(path);
        assert.equal(JSON.parse(before).secrets.providers["cloudflare-access"].command, binary);
        assert.equal(statSync(path).mode & 0o777, 0o600);
        const reused = invoke([], {}, { ...env, OPENCLAW_HANDOFF_CLOUDFLARED: "/missing" }, args);
        assert.deepEqual(reused, { status: 0, stdout: "ok\n", stderr: "" });
        assert.deepEqual(readFileSync(bytesFile), raw);
        assert.deepEqual(readFileSync(path), before);
        assert.equal(existsSync(join(work, "caf\ufffd")), false);
        assert.equal(calls().length, 2);
      });
    }

    await t.test("locale-selected message files keep released text and reject invalid bytes", async t => {
      const cases = [
        { encoding: "GB18030", base: "zh_CN", bytes: "8135f437a8bc90309032", text: "\u1e3f\ue7c7\u{10098}", bad: "8135f4", argv: ["8135f437", "\ue7c7"] },
        { encoding: "EUC-KR", base: "ko_KR", bytes: "a4d4a4a8a4c7a4b1", text: "\ub620", bad: "a4d4a4", argv: ["a4d4a4a8a4c7a4b1", "\u3164\u3138\u3157\u3141"] },
        { encoding: "EUC-JP", base: "ja_JP", bytes: "8fa2b7a1bd", text: "~\u2015", bad: "8e21" },
        { encoding: "GBK", base: "zh_CN", bytes: "8140", text: "\u4e02", bad: "80" },
        { encoding: "GB2312", base: "zh_CN", bytes: "a3b1", text: "\uff11", bad: "a121" },
      ];
      if (process.platform === "darwin") cases.push(
        { encoding: "SJIS", base: "ja_JP", bytes: "5c", text: "\\", bad: "81" },
        { encoding: "CP949", base: "ko_KR", bytes: "b0a1", text: "\uac00", bad: "a2e8" },
      );
      if (process.platform === "linux") cases.push(
        { encoding: "TIS-620", base: "th_TH", bytes: "80a1", text: "\u0080\u0e01", bad: "a0" },
        { encoding: "CP1252", base: "en_US", bytes: "80", text: "\u20ac", bad: "81" },
      );
      for (const sample of cases) await t.test(sample.encoding, t => {
        const { root, work, bin, launcher, invoke, calls } = fixture(t, track);
        const spelling = sample.encoding.replaceAll("-", "-?");
        const locale = installedLocale(root, { ...sample, suffix: new RegExp("\\." + spelling + "$", "i"),
          charmap: new RegExp("^" + spelling + "$", "i") });
        if (!locale) return t.skip("locale unavailable on this host");
        const env = { ...locale, PYTHONUTF8: "0", PYTHONCOERCECLOCALE: "0" };
        const args = ["create", "--label", "ordinary", "--message-file", "handoff notes.md"];
        const nativeArg = process.platform === "linux" && sample.argv;
        const bashArgs = nativeArg ? ["-c", 'label=$(printf "$2"); exec /bin/bash "$1" create --label "$label" --message-file "handoff notes.md"',
          "file-codec", launcher, "label-" + nativeArg[0].match(/../g).map(hex => "\\x" + hex).join("")] : [launcher, ...args];
        const path = join(work, "handoff notes.md");
        writeFileSync(path, Buffer.from("41" + sample.bytes + "0d0a42", "hex"));
        const result = invoke(args, accepted, env, bashArgs);
        assert.equal(result.status, 0, result.stderr);
        assert.equal(calls().length, 1);
        const command = calls()[0].args;
        assert.deepEqual(command.slice(0, 3), ["gateway", "call", "sessions.create"]);
        const params = JSON.parse(command.at(-1));
        assert.equal(params.message, "A" + sample.text + "\nB");
        assert.equal(params.label, nativeArg ? "label-" + nativeArg[1] : "ordinary");
        writeFileSync(path, Buffer.from(sample.bad, "hex"));
        assert.equal(invoke(args, accepted, env, bashArgs).status, 1);
        assert.equal(calls().length, 1);
        if (track === "candidate" && sample.encoding === "GB18030") {
          writeFileSync(path, Buffer.from(sample.bytes, "hex"));
          for (const filename of ["file-codecs.json", "file-codecs.bin"]) {
            const map = join(dirname(launcher), filename);
            const original = readFileSync(map);
            const damaged = Buffer.from(original);
            damaged[0] ^= 1;
            writeFileSync(map, damaged);
            const result = invoke(args, accepted, env, bashArgs);
            assert.equal(result.status, 1);
            assert.match(result.stderr, /Invalid file codec data.*Reinstall/);
            assert.equal(calls().length, 1);
            writeFileSync(map, original);
          }
        }
        if (sample.encoding === "GB18030") {
          unlinkSync(join(bin, "locale"));
          writeFileSync(path, Buffer.from("41" + sample.bytes + "0d0a42", "hex"));
          const recovered = invoke(args, accepted, env, bashArgs);
          assert.equal(recovered.status, 0, recovered.stderr);
          assert.equal(calls().length, 2);
          assert.deepEqual(calls()[1].args, command);
        }
      });
      await t.test("an installed charmap without a released text codec refuses ASCII", t => {
        const { root, work, bin, invoke, calls } = fixture(t, track);
        const locale = installedLocale(root, { suffix: /\.armscii-?8$/i, charmap: /^armscii-?8$/i,
          base: "hy_AM", encoding: "ARMSCII-8" });
        if (!locale) return t.skip("locale unavailable on this host");
        writeFileSync(join(work, "handoff notes.md"), "handoff");
        const args = ["create", "--label", "ordinary", "--message-file", "handoff notes.md"];
        const env = { ...locale, PYTHONUTF8: "0" };
        assert.equal(invoke(args, accepted, env).status, 1);
        assert.equal(calls().length, 0);
        unlinkSync(join(bin, "locale"));
        assert.equal(invoke(args, accepted, env).status, 1);
        assert.equal(calls().length, 0);
        unlinkSync(join(bin, "iconv"));
        const missing = invoke(args, accepted, env);
        assert.equal(missing.status, 1);
        if (track === "candidate" && process.platform === "linux") assert.match(missing.stderr, /Cannot run iconv/);
        assert.equal(calls().length, 0);
      });
    });

    await t.test("reads HKSCS-2004 message files including decomposed and supplementary characters", t => {
      const { root, work, invoke, calls } = fixture(t, track);
      const locale = installedLocale(root, hkscs);
      if (!locale) return t.skip("no installed or buildable HKSCS locale");
      const env = { ...locale, PYTHONUTF8: "0" };
      const args = ["create", "--label", "ordinary", "--message-file", "handoff notes.md"];
      const path = join(work, "handoff notes.md");
      writeFileSync(path, Buffer.from("8862886488a388a5a15a8745", "hex"));
      const created = invoke(args, accepted, env);
      assert.equal(created.status, 0, created.stderr);
      assert.equal(calls().length, 1);
      const command = calls()[0].args;
      assert.deepEqual(command.slice(0, 3), ["gateway", "call", "sessions.create"]);
      const params = JSON.parse(command.at(-1));
      assert.equal(params.message, "\u00ca\u0304\u00ca\u030c\u00ea\u0304\u00ea\u030c\u2574\u{27267}");
      assert.equal(params.label, "ordinary");
      for (const hex of ["8862ff", "877a", "88"]) {
        writeFileSync(path, Buffer.from(hex, "hex"));
        assert.equal(invoke(args, accepted, env).status, 1);
        assert.equal(calls().length, 1);
      }
    });

    await t.test("reads Big5 message bytes with the released file codec and preserves argument decoding", t => {
      const { root, work, launcher, invoke, calls } = fixture(t, track);
      const locale = installedLocale(root, big5);
      if (!locale) return t.skip("no installed or buildable Big5 locale");
      const env = { ...locale, PYTHONUTF8: "0" };
      const args = ["create", "--label", "label-\u2027", "--message-file", "handoff notes.md"];
      const bashArgs = process.platform === "linux" ? ["-c",
        "label=$(printf '\\241\\105'); exec /bin/bash \"$1\" create --label \"$label\" --message-file 'handoff notes.md'",
        "big5-label", launcher] : [launcher, ...args];
      writeFileSync(join(work, "handoff notes.md"), Buffer.from([0xa1, 0x45]));
      const created = invoke(args, accepted, env, bashArgs);
      assert.equal(created.status, 0, created.stderr);
      assert.equal(calls().length, 1);
      const command = calls()[0].args;
      assert.deepEqual(command.slice(0, 3), ["gateway", "call", "sessions.create"]);
      const params = JSON.parse(command.at(-1));
      assert.equal(params.message, "\u2022");
      assert.equal(params.label, process.platform === "linux" ? "\u2027" : "label-\u2027");
      writeFileSync(join(work, "handoff notes.md"), Buffer.from([0xa1]));
      assert.equal(invoke(args, accepted, env, bashArgs).status, 1);
      assert.equal(calls().length, 1);
      if (track === "candidate") {
        const map = join(dirname(launcher), "big5-index.bin");
        const damaged = readFileSync(map);
        damaged[0] ^= 1;
        writeFileSync(map, damaged);
        writeFileSync(join(work, "handoff notes.md"), Buffer.from([0xa1, 0x45]));
        const result = invoke(args, accepted, env, bashArgs);
        assert.equal(result.status, 1);
        assert.match(result.stderr, /Big5 mapping.*Reinstall/);
        assert.equal(calls().length, 1);
      }
    });

    await t.test("reads a message using a genuine Latin-1 locale", t => {
      const { root, work, bin, launcher, invoke, calls } = fixture(t, track);
      const locale = installedLocale(root, latin1);
      if (!locale) return t.skip("no available or buildable Latin-1 locale");
      writeFileSync(join(work, "handoff notes.md"), Buffer.from("caf\u00e9\r\n\u0080", "latin1"));
      const result = invoke([...create, "--dry-run"], {}, { ...locale, PYTHONUTF8: "0" });
      assert.equal(result.status, 0, result.stderr);
      const ellipsis = track === "released" && process.platform === "linux" ? "â\u0080¦" : "…";
      assert.equal(JSON.parse(result.stdout).message, "caf\u00e9\n\u0080" + ellipsis);
      if (track === "candidate") {
        const automatic = invoke([...create, "--dry-run"], {}, locale);
        assert.equal(automatic.status, 0, automatic.stderr);
        assert.equal(JSON.parse(automatic.stdout).message, "caf\u00e9\n\u0080…");
      }
      if (process.platform === "linux") {
        const raw = invoke([], {}, { ...locale, PYTHONUTF8: "0" }, ["-c",
          "label=$(printf 'caf\\351'); file=\"$label.md\"; printf x > \"$file\"; exec /bin/bash \"$1\" create --label \"$label\" --message-file \"$file\" --dry-run",
          "raw-arguments", launcher]);
        assert.equal(raw.status, 0, raw.stderr);
        assert.equal(JSON.parse(raw.stdout).label, "café");
        assert.equal(JSON.parse(raw.stdout).message, "x" + ellipsis);
      }
      writeFileSync(join(work, "handoff notes.md"), "café", "utf8");
      for (const mode of [undefined, "0", "1"]) {
        const settings = { ...locale, PYTHONUTF8: mode };
        const expectedUtf8 = track === "released"
          ? run(join(bin, "python3"), ["-c", "import sys; print(sys.flags.utf8_mode)"], { env: settings }).stdout.trim() === "1"
          : mode === "1";
        const preview = invoke([...create, "--dry-run"], {}, settings);
        assert.equal(preview.status, 0, preview.stderr);
        assert.equal(JSON.parse(preview.stdout).message, (expectedUtf8 ? "café" : "cafÃ©") + (expectedUtf8 ? "…" : ellipsis));
      }
      writeFileSync(join(work, "handoff notes.md"), Buffer.from("café", "latin1"));
      const converter = join(bin, "iconv");
      unlinkSync(converter);
      for (const unavailable of ["missing", "not executable"]) {
        if (unavailable === "not executable") writeFileSync(converter, "", { mode: 0o600 });
        const before = calls().length;
        const preview = invoke([...create, "--dry-run"], {}, { ...locale, PYTHONUTF8: "0" });
        if (track === "released" || process.platform === "darwin") {
          assert.equal(preview.status, 0, preview.stderr);
          assert.equal(JSON.parse(preview.stdout).message, "café" + ellipsis);
        } else {
          assert.equal(preview.status, 1);
          assert.match(preview.stderr, /iconv.*executable.*PATH/);
          assert.doesNotMatch(preview.stderr, /Re-enter/);
        }
        assert.equal(calls().length, before);
        const created = invoke(["create", "--label", "Review", "--message-file", "handoff notes.md"], accepted,
          { ...locale, PYTHONUTF8: "0" });
        assert.equal(created.status, 0, created.stderr);
        assert.equal(calls().length, before + 1);
        const command = calls().at(-1).args;
        assert.deepEqual(command.slice(0, 3), ["gateway", "call", "sessions.create"]);
        assert.deepEqual(JSON.parse(command.at(-1)), { agentId: "main", label: "Review", message: "café",
          projectId: "from-env", worktree: true, worktreeBaseRef: "origin/main" });
      }
      if (track === "candidate" && process.platform === "linux") {
        unlinkSync(converter);
        writeFileSync(converter, "#!/bin/sh\nexit 1\n", { mode: 0o700 });
        const refused = invoke(["create", "--label", "Review", "--message-file", "handoff notes.md"], accepted,
          { ...locale, PYTHONUTF8: "0" });
        assert.equal(refused.status, 1);
        assert.match(refused.stderr, /Cannot read --agent/);
        assert.equal(calls().length, 2);
      }
    });

    if (process.platform === "linux") {
      await t.test("loads a relocated install under a legacy-encoded directory", t => {
        const { root, work, bin, binary, profile, config, invoke, calls } = fixture(t, track);
        const locale = installedLocale(root, latin1);
        if (!locale) return t.skip("no installed or buildable Latin-1 locale");
        const env = { ...locale, PYTHONUTF8: "0", OPENCLAW_HANDOFF_PROFILE_DIR: relative(work, profile),
          OPENCLAW_HANDOFF_CLI: relative(work, join(bin, "openclaw fixture")),
          OPENCLAW_HANDOFF_CLOUDFLARED: relative(work, binary) };
        const raw = Buffer.concat([Buffer.from(join(root, "caf")), Buffer.from([0xe9])]);
        renameSync(join(root, "installed"), raw);
        const args = ["create", "--label", "Review", "--message-file", "handoff notes.md"];
        const bash = ["-c", "dir=$(printf 'caf\\351'); exec /bin/bash \"$1/$dir/team-handoff/scripts/team-handoff.sh\" \"${@:2}\"", "relocation", root];
        const file = join(work, "handoff notes.md");
        writeFileSync(file, "Ready");
        const preview = invoke(args, {}, { ...env, PYTHONUTF8: "1" }, [...bash, ...args, "--dry-run"]);
        assert.equal(preview.status, 0, preview.stderr);
        assert.equal(JSON.parse(preview.stdout).message, "Ready…");
        assert.equal(calls().length, 0);
        writeFileSync(file, Buffer.from("café", "latin1"));
        const latin = invoke(args, accepted, env, [...bash, ...args]);
        assert.equal(latin.status, 0, latin.stderr);
        assert.equal(calls().length, 1);
        assert.equal(JSON.parse(calls()[0].args.at(-1)).message, "café");
        const other = join(root, "Big5 locale");
        mkdirSync(other);
        const mappingLocale = installedLocale(other, big5);
        if (!mappingLocale) return t.skip("no installed or buildable Big5 locale");
        const mappingEnv = { ...env, LOCPATH: undefined, ...mappingLocale };
        writeFileSync(file, Buffer.from("41a1450d0a42", "hex"));
        const result = invoke(args, accepted, mappingEnv, [...bash, ...args]);
        assert.equal(result.status, 0, result.stderr);
        assert.equal(calls().length, 2);
        const command = calls()[1].args;
        assert.deepEqual(command.slice(0, 3), ["gateway", "call", "sessions.create"]);
        assert.deepEqual(JSON.parse(command.at(-1)), { agentId: "main", label: "Review", message: "A•\nB",
          projectId: "from-env", worktree: true, worktreeBaseRef: "origin/main" });
        assert.equal(statSync(config).mode & 0o777, 0o600);
        writeFileSync(file, Buffer.from([0xa1]));
        assert.equal(invoke(args, accepted, mappingEnv, [...bash, ...args]).status, 1);
        assert.equal(calls().length, 2);
      });

      await t.test("opens raw pathname bytes separately from UTF-8 handoff content", t => {
        const { launcher, invoke } = fixture(t, track);
        const args = ["-c", "file=$(printf 'caf\\351.md'); printf 'valid' > \"$file\"; exec /bin/bash \"$1\" create --label ascii --message-file \"$file\" --dry-run", "raw-path", launcher];
        const result = invoke([], {}, { LC_ALL: "C.UTF-8", PYTHONUTF8: "1" }, args);
        assert.equal(result.status, 0, result.stderr);
        assert.equal(JSON.parse(result.stdout).message, "valid…");
      });

      await t.test("coerces the C locale unless the operator disables coercion", t => {
        const { invoke, calls } = fixture(t, track);
        for (const LC_CTYPE of [undefined, "unavailable.UTF-8"]) {
          const env = { LANG: "C", LC_ALL: undefined, LC_CTYPE, PYTHONUTF8: "0" };
          const coerced = invoke([...create, "--dry-run"], {}, env);
          assert.equal(coerced.status, 0, coerced.stderr);
          assert.equal(JSON.parse(coerced.stdout).message, "first\n" + "🦊".repeat(74) + "…");
          assert.equal(invoke([...create, "--dry-run"], {}, { ...env, PYTHONCOERCECLOCALE: "0" }).status, 1);
        }
        assert.deepEqual(calls(), []);
      });

      await t.test("identifies an invalid label separately from the valid message file", t => {
        const { invoke, launcher, calls } = fixture(t, track);
        const preview = invoke([], {}, { LC_ALL: "C.UTF-8", PYTHONUTF8: "1" }, ["-c",
          "label=$(printf 'caf\\351'); exec /bin/bash \"$1\" create --label \"$label\" --message-file 'handoff notes.md' --dry-run",
          "invalid-label", launcher]);
        if (track === "released") {
          assert.equal(preview.status, 0, preview.stderr);
          assert.equal(JSON.parse(preview.stdout).label, "caf\udce9");
        } else {
          assert.equal(preview.status, 1);
          assert.match(preview.stderr, /--label.*UTF-8/);
          assert.doesNotMatch(preview.stderr, /save the file/);
        }
        assert.deepEqual(calls(), []);
      });

      await t.test("resolves a raw-byte cloudflared symlink before writing its executable path", t => {
        const { bin, binary, config, launcher, invoke } = fixture(t, track);
        symlinkSync(binary, Buffer.concat([Buffer.from(join(bin, "flare")), Buffer.from([0xe9])]));
        const result = invoke([], {}, { LC_ALL: "C.UTF-8", PYTHONUTF8: "1" }, ["-c",
          "printf -v OPENCLAW_HANDOFF_CLOUDFLARED '%s/flare\\351' \"$2\"; export OPENCLAW_HANDOFF_CLOUDFLARED; exec /bin/bash \"$1\" probe",
          "raw-symlink", launcher, bin]);
        assert.equal(result.status, 0, result.stderr);
        assert.equal(JSON.parse(readFileSync(config, "utf8")).secrets.providers["cloudflare-access"].command, binary);
      });
    }

    await t.test("uses UTF-8 when the requested locale is unavailable", t => {
      const { work, invoke, calls } = fixture(t, track);
      writeFileSync(join(work, "handoff notes.md"), "café");
      const args = [...create, "--dry-run"];
      for (const LC_ALL of ["no_such_LOCALE", "no_such_LOCALE.UTF-8"]) {
        const preview = invoke(args, {}, { LC_ALL });
        assert.equal(preview.status, 0, preview.stderr);
        assert.equal(JSON.parse(preview.stdout).message, "café…");
        assert.equal(invoke(args, {}, { LC_ALL, PYTHONUTF8: "0" }).status, 1);
      }
      if (process.platform === "darwin" && track === "candidate") {
        assert.equal(invoke(args, {}, { LC_ALL: "en_US.US-ASCII" }).status, 1);
      }
      assert.deepEqual(calls(), []);
    });

    await t.test("uses the actual installed locale on a restricted PATH", t => {
      const { root, work, bin, invoke, calls } = fixture(t, track);
      const locale = installedLocale(root, latin1);
      if (!locale) return t.skip("no available or buildable Latin-1 locale");
      unlinkSync(join(bin, "locale"));
      const args = ["create", "--label", "Review", "--message-file", "handoff notes.md"];
      const path = join(work, "handoff notes.md");
      const invalid = { LC_ALL: "zz_ZZ.missing", PYTHONCOERCECLOCALE: "0" };
      for (const [settings, mode, bytes, message] of [
        [locale, "0", "636166e9", "café"], [locale, "1", "636166c3a9", "café"],
        [locale, "1", "636166e9", undefined], [invalid, "0", "5265616479", "Ready"],
        [invalid, "0", "e9", undefined], [invalid, "1", "636166c3a9", "café"],
      ]) {
        writeFileSync(path, Buffer.from(bytes, "hex"));
        const before = calls().length;
        const result = invoke(args, accepted, { ...settings, PYTHONUTF8: mode });
        if (message === undefined) {
          assert.equal(result.status, 1);
          assert.equal(calls().length, before);
        } else {
          assert.equal(result.status, 0, result.stderr);
          assert.equal(calls().length, before + 1);
          const command = calls().at(-1).args;
          assert.deepEqual(command.slice(0, 3), ["gateway", "call", "sessions.create"]);
          assert.deepEqual(JSON.parse(command.at(-1)), { agentId: "main", label: "Review", message,
            projectId: "from-env", worktree: true, worktreeBaseRef: "origin/main" });
        }
      }
    });

    await t.test("reads ordinary UTF-8 text on a minimal PATH", t => {
      const { bin, work, invoke, calls } = fixture(t, track);
      unlinkSync(join(bin, "locale"));
      unlinkSync(join(bin, "iconv"));
      writeFileSync(join(work, "handoff notes.md"), "café");
      const args = [...create, "--dry-run"];
      const env = { LANG: "en_US.UTF-8", LC_ALL: undefined };
      const preview = invoke(args, {}, env);
      assert.equal(preview.status, 0, preview.stderr);
      assert.equal(JSON.parse(preview.stdout).message, "café…");
      const modes = [
        { LC_ALL: "", LC_CTYPE: utf8Locale, LANG: "C", PYTHONUTF8: "0" },
        { LC_ALL: "C", PYTHONUTF8: "1" },
      ];
      for (const mode of modes) {
        const env = { ...mode, PYTHONCOERCECLOCALE: "0" };
        const before = calls().length;
        const preview = invoke(args, {}, env);
        assert.equal(preview.status, 0, preview.stderr);
        assert.equal(JSON.parse(preview.stdout).message, "café…");
        assert.equal(calls().length, before);
        const created = invoke(create, accepted, env);
        assert.equal(created.status, 0, created.stderr);
        assert.equal(calls().length, before + 1);
        assert.equal(JSON.parse(calls().at(-1).args.at(-1)).message, "café");
      }
      assert.equal(calls().length, modes.length);
    });

    await t.test("coerces C when a UTF-8 locale is installed and locale tools are missing", t => {
      const { bin, work, invoke, calls } = fixture(t, track);
      unlinkSync(join(bin, "locale"));
      unlinkSync(join(bin, "iconv"));
      writeFileSync(join(work, "handoff notes.md"), "café");
      const args = ["create", "--label", "text", "--message-file", "handoff notes.md"];
      for (const LANG of ["C", "POSIX"]) {
        const env = { LANG, LC_ALL: undefined, LC_CTYPE: undefined, PYTHONUTF8: "0" };
        const before = calls().length;
        let coerces = LANG === "C" || process.platform !== "darwin";
        if (!coerces && track === "released") {
          const oracle = run(join(bin, "python3"), ["-c", "import locale; print(locale.getpreferredencoding(False))"], { env });
          assert.equal(oracle.status, 0, oracle.stderr);
          coerces = /^utf-?8$/i.test(oracle.stdout.trim());
        }
        const preview = invoke([...args, "--dry-run"], {}, env);
        assert.equal(preview.status, coerces ? 0 : 1, preview.stderr);
        if (coerces) assert.equal(JSON.parse(preview.stdout).message, "café…");
        assert.equal(calls().length, before);
        const created = invoke(args, accepted, env);
        assert.equal(created.status, coerces ? 0 : 1, created.stderr);
        if (coerces) assert.equal(JSON.parse(calls().at(-1).args.at(-1)).message, "café");
        assert.equal(invoke(args, accepted, { ...env, PYTHONCOERCECLOCALE: "0" }).status, 1);
        assert.equal(calls().length, before + Number(coerces));
      }
    });

    await t.test("creates an ASCII handoff in the C locale without encoding tools", t => {
      const { bin, work, invoke, calls } = fixture(t, track);
      const locale = realpathSync(join(bin, "locale"));
      unlinkSync(join(bin, "locale"));
      unlinkSync(join(bin, "iconv"));
      const args = ["create", "--label", "text", "--message-file", "handoff notes.md"];
      const settings = [
        { LC_ALL: "C", LC_CTYPE: utf8Locale, LANG: utf8Locale },
        { LC_ALL: "POSIX" },
        { LC_ALL: "", LC_CTYPE: "C", LANG: utf8Locale },
        { LC_ALL: undefined, LC_CTYPE: "", LANG: "POSIX" },
        { LC_ALL: undefined, LC_CTYPE: undefined, LANG: "C" },
      ];
      for (const [index, selectors] of [...settings, settings[0]].entries()) {
        if (index === settings.length) symlinkSync(locale, join(bin, "locale"));
        const env = { ...selectors, PYTHONUTF8: "0", PYTHONCOERCECLOCALE: "0" };
        const before = calls().length;
        writeFileSync(join(work, "handoff notes.md"), "ascii");
        const created = invoke(args, accepted, env);
        assert.equal(created.status, 0, created.stderr);
        assert.match(created.stdout, /key: agent:main:ff00-4100/);
        assert.equal(calls().length, before + 1);
        const request = calls().at(-1).args;
        assert.deepEqual(request.slice(0, 3), ["gateway", "call", "sessions.create"]);
        assert.deepEqual(JSON.parse(request.at(-1)), {
          agentId: "main", label: "text", message: "ascii", projectId: "from-env",
          worktree: true, worktreeBaseRef: "origin/main",
        });
        const preview = invoke([...args, "--dry-run"], {}, env);
        if (track === "released" && process.platform === "linux") {
          assert.equal(preview.status, 1);
          assert.match(preview.stderr, /Unable to decode the command/);
        } else {
          assert.equal(preview.status, 0, preview.stderr);
          assert.equal(JSON.parse(preview.stdout).message, "ascii…");
        }
        writeFileSync(join(work, "handoff notes.md"), "café");
        const rejected = invoke(args, accepted, env);
        assert.equal(rejected.status, 1);
        if (track === "candidate") {
          assert.match(rejected.stderr, /handoff notes\.md in US-ASCII/);
          assert.doesNotMatch(rejected.stderr, /iconv/);
        }
        assert.equal(calls().length, before + 1);
      }
    });

    await t.test("expands home-relative executable paths in the SSH login shell", t => {
      const { home, invoke, calls } = fixture(t, track);
      for (const remote of ["~/.local/bin/openclaw", "$HOME/.local/bin/openclaw", "${HOME}/.local/bin/openclaw"]) {
        const result = invoke(["probe", "--via", "ssh"], {},
          { OPENCLAW_HANDOFF_REMOTE_CLI: remote, FIXTURE_PARSE_SSH: "1" });
        assert.equal(result.status, 0, result.stderr);
        assert.equal(calls().at(-1).args[4], join(home, ".local/bin/openclaw"));
      }
      const rootHome = run("/bin/sh", ["-c", "printf '%s' ~root"]).stdout;
      assert.ok(rootHome.startsWith("/"));
      assert.equal(invoke(["probe", "--via", "ssh"], {},
        { OPENCLAW_HANDOFF_REMOTE_CLI: "~root/.local/bin/openclaw", FIXTURE_PARSE_SSH: "1" }).status, 0);
      assert.equal(calls().at(-1).args[4], join(rootHome, ".local/bin/openclaw"));
    });

    if (track === "candidate") {
      await t.test("a POSIX shell passes remote home-relative and absolute executables as one argument", t => {
        const { home, invoke, calls } = fixture(t, track);
        const id = 'session "one"';
        const rootHome = run("/bin/sh", ["-c", "printf '%s' ~root"]).stdout;
        for (const cli of ["~/Operator's Tools/openclaw", "/opt/Operator's Tools/openclaw",
          "~root/Tools [stable]/openclaw", "~invalid account/Tools [stable]/openclaw"]) {
          const result = invoke(["archive", key, id, "--via", "ssh"], { ok: true },
            { OPENCLAW_HANDOFF_REMOTE_CLI: cli, FIXTURE_PARSE_SSH: "1" });
          assert.deepEqual(result, { status: 0, stdout: "archived\n", stderr: "" });
          const [ssh, sudo] = calls().slice(-2);
          assert.deepEqual(JSON.parse(ssh.input), { key, expectedSessionId: id, archived: true });
          const expected = cli.replace(/^~\//, home + "/").replace(/^~root\//, rootHome + "/");
          assert.deepEqual(sudo.args, ["-n", "-u", "openclaw", "-H", expected, "gateway",
            "call", "sessions.patch", "--json", "--timeout", "120000", "--params", ssh.input]);
        }
      });

      await t.test("missing Node stops both routes before profile setup or a call", t => {
        const { bin, profile, invoke, calls } = fixture(t, track);
        unlinkSync(join(bin, "node"));
        for (const via of ["profile", "ssh"]) {
          const result = invoke(["probe", "--via", via]);
          assert.equal(result.status, 2);
          assert.match(result.stderr, /requires Node.js 22.*local Bash PATH/);
        }
        assert.equal(existsSync(profile), false);
        assert.deepEqual(calls(), []);
      });

      await t.test("reports an undecodable message file before contacting the Gateway", t => {
        const { work, invoke, calls } = fixture(t, track);
        writeFileSync(join(work, "handoff notes.md"), Buffer.from([0xff]));
        const result = invoke(create, {}, { PYTHONUTF8: "1" });
        assert.equal(result.status, 1);
        assert.match(result.stderr, /handoff notes\.md.*save the file as UTF-8/);
        assert.deepEqual(calls(), []);
      });

      await t.test("creates a private profile on a filesystem without hard links", t => {
        const { root, config, invoke, calls } = fixture(t, track);
        const preload = join(root, "no-hard-links.mjs");
        writeFileSync(preload, [
          "import fs from 'node:fs'; import { syncBuiltinESMExports } from 'node:module';",
          "fs.linkSync = (_, dest) => {",
          "  if (process.env.FIXTURE_RACING_PROFILE) fs.writeFileSync(dest, '{}', {flag: 'wx', mode: 0o600});",
          "  throw Object.assign(new Error('unsupported'), { code: 'ENOSYS' });",
          "};",
          "syncBuiltinESMExports();",
        ].join("\n"));
        const options = { NODE_OPTIONS: "--import=" + pathToFileURL(preload).href };
        const result = invoke(["probe"], {}, options);
        assert.equal(result.status, 0, result.stderr);
        assert.equal(statSync(config).mode & 0o777, 0o600);
        assert.equal(JSON.parse(readFileSync(config, "utf8")).gateway.remote.url, target.replace("https:", "wss:"));
        assert.equal(calls().length, 1);
        const other = fixture(t, track);
        const refused = other.invoke(["probe"], {}, { ...options, FIXTURE_RACING_PROFILE: "1" });
        assert.equal(refused.status, 1);
        assert.match(refused.stderr, /move it aside/);
        assert.equal(readFileSync(other.config, "utf8"), "{}");
        assert.equal(other.calls().length, 0);
      });

      await t.test("uses an existing v0.12.0 profile without regenerating it", t => {
        const { binary, profile, config, invoke, calls } = fixture(t, track);
        mkdirSync(profile);
        if (reference) {
          const released = fixture(t, "released");
          assert.equal(released.invoke(["probe"]).status, 0);
          copyFileSync(released.config, config);
        } else {
          const provider = { source: "exec", command: binary, args: ["access", "token", "-app=" + target],
            jsonOnly: false, passEnv: ["HOME"], trustedDirs: [dirname(binary)] };
          const remote = { url: target.replace("https:", "wss:"), edgeAuth: {
            "Cf-Access-Token": { source: "exec", provider: "cloudflare-access", id: "token" },
          } };
          writeFileSync(config, JSON.stringify({ secrets: { providers: { "cloudflare-access": provider } },
            gateway: { mode: "remote", remote } }, null, 2), { mode: 0o600 });
        }
        const before = readFileSync(config);
        const result = invoke(["probe"], {}, { OPENCLAW_HANDOFF_CLOUDFLARED: "/missing" });
        assert.deepEqual(result, { status: 0, stdout: "ok\n", stderr: "" });
        assert.deepEqual(readFileSync(config), before);
        assert.equal(statSync(config).mode & 0o777, 0o600);
        assert.equal(calls()[0].config, config);
      });
    }
  });
}
