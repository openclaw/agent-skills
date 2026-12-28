import { createHash } from "node:crypto";
import { readFileSync, writeFileSync } from "node:fs";
import { extensionSlot, indexDigests, pointer } from "../skills/team-handoff/scripts/big5.mjs";

function digest(bytes) {
  return createHash("sha256").update(bytes).digest("hex");
}

function pinnedSource(path, expected) {
  const bytes = readFileSync(path);
  if (digest(bytes) !== expected) throw new Error("Unexpected source digest: " + path);
  return bytes.toString("utf8");
}

function big5Index(mapping, corrections) {
  const index = Buffer.alloc((0xf9 - 0xa1 + 1) * 157 * 2);
  for (const source of [mapping, corrections]) {
    for (const [, pair, scalar] of source.matchAll(/^[ \t]*0x([\da-f]+)[ \t]+0x([\da-f]+)/gim)) {
      const code = Number.parseInt(pair, 16);
      if (code >= 0x100) index.writeUInt16LE(Number.parseInt(scalar, 16), (pointer(code) - pointer(0xa140)) * 2);
    }
  }
  return index;
}

function hkscsIndex(repertoire, modern, sequences) {
  const index = Buffer.alloc((extensionSlot(pointer(0xfefe)) + 1) * 4);
  const assigned = new Set();
  for (const [, lead, trail] of repertoire.matchAll(/\\x(..)\\x(..) \|[03]/g)) {
    assigned.add(Number.parseInt(lead + trail, 16));
  }
  // The earlier IBM converter defines the 2004 repertoire. Its successor
  // carries standardized values for characters previously assigned private-use
  // scalars. Prefer a decode mapping; use a non-private fallback for a PUA row.
  for (const [, hex, lead, trail, type] of modern.matchAll(/<U([\dA-F]+)> \\x(..)\\x(..) \|([013])/g)) {
    const pair = Number.parseInt(lead + trail, 16);
    const slot = extensionSlot(pointer(pair));
    const value = Number.parseInt(hex, 16);
    if (slot < 0 || !assigned.has(pair) || (value >= 0xe000 && value <= 0xf8ff)) continue;
    if (type !== "1" || !index.readUInt32LE(slot * 4)) index.writeUInt32LE(value, slot * 4);
  }
  for (const [, code, first, second] of sequences.matchAll(/case 0x(....): OUTCHAR2\(0x(....), 0x(....)\)/g)) {
    const slot = extensionSlot(pointer(Number.parseInt(code, 16)));
    index.writeUInt32LE(Number.parseInt(first + second, 16), slot * 4);
  }
  return index;
}

const [mappingFile, generatorFile, oldIbm, newIbm, decoder, check, ...rest] = process.argv.slice(2);
if (!decoder || (check !== undefined && check !== "--check") || rest.length) {
  throw new Error("Usage: node scripts/generate-team-handoff-big5.mjs BIG5.TXT genmap_tchinese.py ibm-1375_P100-2006.ucm ibm-1375_P100-2008.ucm _codecs_hk.c [--check]");
}
const mapping = pinnedSource(mappingFile, "d1b60c58a1d327918f1616a620162c60ad2079a229ee42a73488f186e11f3aac");
const generator = pinnedSource(generatorFile, "96706701969bafb414bf00ea74a59e7256d51c39f632a07e7ff61e98148e5ce4");
const corrections = generator.slice(generator.indexOf("def load_big5_map()"), generator.indexOf("def load_cp950_map()"));
const earlier = pinnedSource(oldIbm, "3693c99f7f024a1750ef5cea82a1dfd4a856caf6d85bb45f508d354d8db59535");
const later = pinnedSource(newIbm, "de7a6afbaa2d4a26bd6f3e6e9203f8939cc19686f213383de46c2a02c827122a");
const sequences = pinnedSource(decoder, "2b1c4a0516cc930c58bf885baae06e7b7b676b5dc1713c0653bba1fc39c4e12d");
for (const [name, index] of [["big5", big5Index(mapping, corrections)], ["big5hkscs", hkscsIndex(earlier, later, sequences)]]) {
  const output = new URL("../skills/team-handoff/scripts/" + name + "-index.bin", import.meta.url);
  if (digest(index) !== indexDigests[name]) throw new Error("Generated index digest mismatch: " + name);
  if (check) {
    if (!readFileSync(output).equals(index)) throw new Error("Installed index differs from its sources: " + name);
  } else {
    writeFileSync(output, index);
  }
  console.log(name + " index " + index.length + " bytes · SHA-256 " + indexDigests[name]);
}
