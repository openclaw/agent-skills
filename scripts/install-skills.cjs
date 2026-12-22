#!/usr/bin/env node

const fs = require("node:fs");
const os = require("node:os");
const path = require("node:path");
const { parseArgs } = require("node:util");

const usage = `usage: scripts/install-skills [options] [skill ...]

  --target DIR  Install target (default ~/.agents/skills)
  --mode MODE   symlink or copy (default symlink)
  --dry-run     Print actions without changing files
  --force       Replace existing skill entries
  --list        List available skills and exit
  -h, --help    Show this help`;

function ancestors(dir) {
  const dirs = [dir];
  while (path.dirname(dir) !== dir) {
    dir = path.dirname(dir);
    dirs.push(dir);
  }
  return dirs;
}

function identity(stat) {
  return stat && `${stat.dev}:${stat.ino}`;
}

function entryStat(file) {
  return fs.lstatSync(file, { bigint: true, throwIfNoEntry: false });
}

function resolveDirectory(dir) {
  try {
    return fs.realpathSync.native(dir);
  } catch (error) {
    const parent = path.dirname(dir);
    if (error.code !== "ENOENT" || parent === dir || entryStat(dir)) throw error;
    return path.resolve(resolveDirectory(parent), path.basename(dir));
  }
}

function targetDirectory(input) {
  const home = os.homedir();
  if (input === "~") input = home;
  else if (input.startsWith("~/") || (path.sep === "\\" && input.startsWith("~\\"))) {
    input = home + input.slice(1);
  } else if (input.startsWith("~")) {
    throw new Error("use an absolute path for another user's home directory");
  }

  const absolute = path.isAbsolute(input) ? input : process.cwd() + path.sep + input;
  const root = resolveDirectory(absolute);
  const hasParent = absolute.split(path.sep === "\\" ? /[\\/]/ : "/").includes("..");
  return { root, displayRoot: hasParent ? root : absolute };
}

async function install(source, target, mode, existing) {
  const copyOptions = { recursive: true, dereference: true, preserveTimestamps: true };
  if (!existing) {
    try {
      if (mode === "symlink") {
        fs.symlinkSync(source, target, "dir");
        return true;
      }
      fs.mkdirSync(target, { mode: 0o700 });
    } catch (error) {
      if (error.code === "EEXIST") return false;
      throw error;
    }
    const created = identity(entryStat(target));
    try {
      await fs.promises.cp(source, target, copyOptions);
      fs.chmodSync(target, fs.statSync(source).mode & 0o7777);
    } catch (error) {
      if (identity(entryStat(target)) === created) fs.rmSync(target, { recursive: true });
      throw error;
    }
    return true;
  }

  const stage = fs.mkdtempSync(path.join(path.dirname(target), ".install-skills-"));
  const next = path.join(stage, "next");
  const previous = path.join(stage, "previous");
  try {
    if (mode === "symlink") fs.symlinkSync(source, next, "dir");
    else await fs.promises.cp(source, next, copyOptions);

    fs.renameSync(target, previous);
    try {
      fs.renameSync(next, target);
    } catch (error) {
      if (!entryStat(target)) fs.renameSync(previous, target);
      throw error;
    }
    fs.rmSync(previous, { recursive: true, force: true });
    return true;
  } finally {
    if (entryStat(previous)) {
      console.error(`previous installation retained at ${previous}`);
    } else {
      fs.rmSync(stage, { recursive: true, force: true });
    }
  }
}

async function main() {
  let args;
  try {
    args = parseArgs({
      args: process.argv.slice(2),
      allowPositionals: true,
      options: {
        target: { type: "string", default: "~/.agents/skills" },
        mode: { type: "string", default: "symlink" },
        "dry-run": { type: "boolean" },
        force: { type: "boolean" },
        list: { type: "boolean" },
        help: { type: "boolean", short: "h" },
      },
    });
  } catch (error) {
    console.error(usage.split("\n")[0], "\n" + error.message);
    return 2;
  }
  const { values: flags, positionals } = args;
  if (flags.help) {
    console.log(usage);
    return 0;
  }
  if (!flags.target.trim()) {
    console.error("--target requires a nonblank directory");
    return 2;
  }
  if (flags.mode !== "copy" && flags.mode !== "symlink") {
    console.error(`invalid --mode: ${flags.mode}`);
    return 2;
  }

  const catalog = fs.realpathSync.native(path.resolve(__dirname, "..", "skills"));
  const available = fs.readdirSync(catalog).filter(name =>
    fs.statSync(path.join(catalog, name, "SKILL.md"), { throwIfNoEntry: false })?.isFile()
  ).sort();
  if (flags.list) {
    console.log(available.join("\n"));
    return 0;
  }
  const selected = positionals.length ? positionals : available;
  const missing = selected.filter(name => !available.includes(name));
  if (missing.length) {
    console.error(`unknown skill(s): ${missing.join(", ")}\navailable: ${available.join(", ")}`);
    return 1;
  }

  const { root, displayRoot } = targetDirectory(flags.target);
  const sources = [catalog, ...available.map(name => fs.realpathSync.native(path.join(catalog, name)))];
  const sourceIds = new Set(sources.map(file => identity(entryStat(file))));
  const protectedIds = new Set(sources.flatMap(ancestors).map(file => identity(entryStat(file))));
  const withinSource = ancestors(root).some(dir => sourceIds.has(identity(entryStat(dir))));
  for (const name of selected) {
    const target = path.join(root, name);
    const entry = entryStat(target);
    const source = fs.statSync(path.join(catalog, name), { bigint: true });
    if (identity(entry) === identity(source) && !entry.isSymbolicLink()) continue;
    if (withinSource || protectedIds.has(identity(entry))) {
      console.error(`target overlaps source, refusing: ${path.join(displayRoot, name)}`);
      return 1;
    }
  }

  if (!flags["dry-run"]) fs.mkdirSync(root, { recursive: true });
  for (const name of selected) {
    const source = path.join(catalog, name);
    const target = path.join(root, name);
    const display = path.join(displayRoot, name);
    const entry = entryStat(target);
    if (entry && !flags.force) {
      console.error(`exists, skipping: ${display}`);
      continue;
    }
    if (entry && !entry.isSymbolicLink() && identity(entry) === identity(fs.statSync(source, { bigint: true }))) {
      console.error(`target is source, skipping: ${display}`);
      continue;
    }
    if (flags["dry-run"]) {
      if (entry) console.log(`remove ${display}`);
    } else {
      if (!(await install(source, target, flags.mode, entry))) {
        console.error(`exists, skipping: ${display}`);
        continue;
      }
    }
    console.log(`${flags["dry-run"] ? "would " : ""}${flags.mode} ${name} -> ${display}`);
  }
  return 0;
}

main().then(
  code => { process.exitCode = code; },
  error => {
    console.error(`install-skills: ${error.message}`);
    process.exitCode = 1;
  },
);
