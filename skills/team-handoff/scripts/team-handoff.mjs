import {
  chmodSync, constants, copyFileSync, linkSync, mkdirSync, mkdtempSync, readFileSync, realpathSync,
  rmSync, writeFileSync,
} from "node:fs";
import { isAscii } from "node:buffer";
import { execFileSync } from "node:child_process";
import { dirname } from "node:path";
import { decodeMessageFile } from "./file-codec.mjs";

function json(value, indent = 0) {
  let text = JSON.stringify(value ?? null, null, indent);
  if (!indent) {
    text = text.replace(/"(?:\\.|[^"\\])*"|[,:]/g, token => token.length === 1 ? token + " " : token);
  }
  return text.replace(/[\u007f-\uffff]/g, char => "\\u" + char.charCodeAt(0).toString(16).padStart(4, "0"));
}

function publishProfile(file, path) {
  try {
    linkSync(file, path);
  } catch (error) {
    if (!["ENOSYS", "ENOTSUP", "EOPNOTSUPP", "EPERM", "EMLINK"].includes(error.code)) throw error;
    copyFileSync(file, path, constants.COPYFILE_EXCL);
  }
}

function profile([url, ws]) {
  // Bash supplies the two filesystem paths as bytes. Node argv would replace
  // non-UTF-8 path bytes before validation or publication could open the file.
  const paths = readFileSync(0);
  const separator = paths.indexOf(0);
  const path = paths.subarray(0, separator);
  const executable = paths.subarray(separator + 1);
  if (executable.length) {
    const binary = realpathSync.native(executable);
    const config = {
      secrets: { providers: { "cloudflare-access": {
        source: "exec", command: binary, args: ["access", "token", "-app=" + url],
        jsonOnly: false, passEnv: ["HOME"], trustedDirs: [dirname(binary)],
      } } },
      gateway: { mode: "remote", remote: { url: ws, edgeAuth: {
        "Cf-Access-Token": { source: "exec", provider: "cloudflare-access", id: "token" },
      } } },
    };
    const directory = path.subarray(0, path.lastIndexOf(0x2f));
    mkdirSync(directory, { recursive: true });
    const temp = mkdtempSync(Buffer.concat([directory, Buffer.from("/.team-handoff-")]), { encoding: "buffer" });
    try {
      const file = Buffer.concat([temp, Buffer.from("/openclaw.json")]);
      writeFileSync(file, json(config, 2), { mode: 0o600 });
      chmodSync(file, 0o600);
      try {
        publishProfile(file, path);
        process.stderr.write(Buffer.concat([Buffer.from("wrote "), path, Buffer.from("\n")]));
        return;
      } catch (error) {
        if (error.code !== "EEXIST") throw error;
      }
    } finally {
      rmSync(temp, { recursive: true, force: true });
    }
  }

  const config = JSON.parse(readFileSync(path, "utf8"));
  const remote = config.gateway?.remote?.url;
  const args = config.secrets?.providers?.["cloudflare-access"]?.args ?? [];
  const app = args.find(arg => typeof arg === "string" && arg.startsWith("-app="))?.slice(5);
  if (remote !== ws || app !== url) {
    throw new Error("profile " + path + " targets " + (remote ?? "None") + " / " + (app ?? "None")
      + ", not " + url + "; move it aside or fix it before using this URL");
  }
}

function prefix(text, length) {
  let prefix = "";
  let count = 0;
  for (const character of text) {
    if (count++ === length) break;
    prefix += character;
  }
  return prefix;
}

function decode(bytes, charset, source, recovery, asciiIfConverterMissing = false) {
  const invalid = "Cannot read " + source + " in " + charset + ". " + recovery;
  if (charset === "US-ASCII") {
    if (isAscii(bytes)) return bytes.toString("ascii");
    throw new Error(invalid);
  }
  try {
    const decoded = /^utf-?8$/i.test(charset) ? bytes : execFileSync("iconv", ["-f", charset, "-t", "UTF-8"], {
      input: bytes, stdio: ["pipe", "pipe", "pipe"], maxBuffer: Math.max(1024 * 1024, 4 * bytes.length + 16),
    });
    return new TextDecoder("utf-8", { fatal: true, ignoreBOM: true }).decode(decoded);
  } catch (error) {
    if (["ENOENT", "EACCES", "EPERM"].includes(error.code)) {
      if (asciiIfConverterMissing && isAscii(bytes)) return bytes.toString("ascii");
      throw new Error("Cannot run iconv for " + charset + ". Install iconv and make it executable on PATH.");
    }
    throw new Error(invalid);
  }
}

const asciiArgumentCharsets = new Set([
  "BIG5", "BIG5-HKSCS", "CP1251", "CP1252", "CP1255", "EUC-JP", "EUC-KR", "GB18030", "GB2312", "GBK",
  "ISO-8859-1", "ISO-8859-2", "ISO-8859-3", "ISO-8859-5", "ISO-8859-6", "ISO-8859-7", "ISO-8859-8",
  "ISO-8859-9", "ISO-8859-10", "ISO-8859-13", "ISO-8859-14", "ISO-8859-15", "KOI8-R", "KOI8-T", "KOI8-U",
  "PT154", "RK1048", "TIS-620",
]);

function fields(fd, charset, flags) {
  const input = readFileSync(fd);
  const encoding = process.platform === "darwin" ? "UTF-8" : charset;
  let start = 0;
  return flags.map(flag => {
    const end = input.indexOf(0, start);
    if (end < 0) throw new Error("Missing handoff field for " + flag);
    const bytes = input.subarray(start, end);
    start = end + 1;
    return decode(bytes, encoding, flag, "Re-enter that argument as text valid in " + encoding + ".",
      asciiArgumentCharsets.has(encoding));
  });
}

function readMessage(path, charset) {
  const bytes = readFileSync(3);
  const recovery = "Choose the file's encoding or save the file as UTF-8 and run with PYTHONUTF8=1.";
  const text = decodeMessageFile(bytes, charset, () => decode(bytes, charset, path, recovery));
  if (text === undefined) throw new Error("Cannot read " + path + " in " + charset + ". " + recovery);
  return text;
}

function createParams([dry, charset, path]) {
  const [agentId, projectId, label, name, base] = fields(0, charset, ["--agent", "--project", "--label", "--name", "--base"]);
  const message = readMessage(path, charset).replace(/\r\n?/g, "\n");
  const params = { agentId, label, message, projectId, worktree: true, worktreeBaseRef: base };
  if (name) params.worktreeName = name;
  if (dry === "1") params.message = prefix(message, 80) + "…";
  console.log(json(params, dry === "1" ? 2 : 0));
}

function present(value) {
  return Boolean(value) && (typeof value !== "object" || Object.keys(value).length > 0);
}

function created(raw, [url, via, charset]) {
  let result;
  try {
    result = JSON.parse(raw);
  } catch {
    console.error(raw);
    return 1;
  }
  if (!result?.ok || !result.key) {
    console.error(raw);
    return 1;
  }
  if (url) {
    const [agent, label] = fields(3, charset, ["--agent", "--label"]);
    const suffix = result.key.split(":").at(-1).replaceAll("-", "");
    const slug = label.toLowerCase().replace(/[^a-z0-9]+/g, "-").replace(/^-|-$/g, "");
    console.log("url: " + url.replace(/\/+$/, "") + "/chat/" + agent + "/" + slug + "-" + suffix);
  }
  console.log("key:", result.key);
  if (result.runStarted === false || present(result.runError)) {
    console.error("runStarted: false | runError:", json(result.runError), "| the session exists but the handoff turn did not start");
    return 1;
  }
  const identity = via === "ssh" ? "Gateway operator (ssh fallback)" : "operator via Access";
  console.log("runId:", result.runId ?? "None", "| status:", result.status ?? "None", "| identity:", identity);
}

function render(method, result) {
  if (method === "archive") {
    console.log(result.ok ? "archived" : json(result.error));
    return;
  }
  if (!present(Object.hasOwn(result, "ok") ? result.ok : true) || present(result.error)) {
    console.log(json(result.error));
    return 1;
  }
  if (method === "probe") {
    console.log("ok");
    return;
  }
  const { sessionInfo = {}, messages = [] } = result;
  console.log("status:", sessionInfo.status ?? "None", "| worktree:", json(sessionInfo.worktree), "| messages:", messages.length);
  for (const { role, content } of messages.slice(-2)) {
    const text = Array.isArray(content)
      ? content.filter(block => block && typeof block === "object" && !Array.isArray(block)).map(block => block.text ?? "").join(" ")
      : String(content ?? "None");
    console.log("-", role ?? "None", ":", prefix(text, 200).replaceAll("\n", " "));
  }
}

function main([action, ...args]) {
  switch (action) {
    case "profile": return profile(args);
    case "create-params": return createParams(args);
    case "status-params": return console.log(JSON.stringify({ sessionKey: args[0], limit: 3 }));
    case "archive-params": return console.log(JSON.stringify({ key: args[0], expectedSessionId: args[1], archived: true }));
    case "created": return created(readFileSync(0, "utf8"), args);
    case "probe": case "status": case "archive": return render(action, JSON.parse(readFileSync(0, "utf8")));
    default: throw new Error("Unknown team-handoff operation " + action);
  }
}

try {
  process.exitCode = main(process.argv.slice(2)) ?? 0;
} catch (error) {
  console.error(error.message);
  process.exitCode = 1;
}
