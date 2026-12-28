// Generate strict POSIX file decoders from local copies of the pinned sources.
// The Python interpreter is only used separately as a differential test oracle.
import { createHash } from "node:crypto";
import { readFileSync, writeFileSync } from "node:fs";
import { join } from "node:path";

const [directory, check, ...rest] = process.argv.slice(2);
if (!directory || (check !== undefined && check !== "--check") || rest.length) {
  throw new Error("Usage: node scripts/generate-team-handoff-codecs.mjs SOURCE_DIRECTORY [--check]");
}
const manifest = JSON.parse(readFileSync(new URL("./team-handoff-codec-sources.json", import.meta.url)));
const digest = bytes => createHash("sha256").update(bytes).digest("hex");
const source = {};
for (const [path, { sha256 }] of Object.entries(manifest)) {
  const bytes = readFileSync(join(directory, path));
  if (digest(bytes) !== sha256) throw new Error("Unexpected input digest: " + path);
  source[path] = bytes.toString("utf8");
}
const blocks = [];
let size = 0;
function append(bytes) {
  const offset = size;
  size += bytes.length;
  blocks.push(bytes);
  return offset;
}
const integer = hex => Number.parseInt(hex, 16);
function alphabet(spec) {
  const bytes = [];
  for (const part of spec.split(" ")) {
    const [first, last = first] = part.split("-").map(integer);
    for (let b = first; b <= last; b++) bytes.push(b);
  }
  return bytes;
}
function table(axes, lookup) {
  let keys = [0];
  for (const axis of axes) keys = keys.flatMap(key => alphabet(axis).map(byte => key * 256 + byte));
  const bytes = Buffer.alloc(keys.length * 2);
  keys.forEach((key, i) => bytes.writeUInt16LE(lookup(key) ?? 0, i * 2));
  return { offset: append(bytes), axes };
}
function mapping(file) {
  return [...source[file].matchAll(/^0x([\da-f]+)\s+0x([\da-f]+)(?:\s+0x([\da-f]+))?/gim)]
    .map(match => match.slice(1).filter(Boolean).map(integer));
}
const gbAxes = ["81-fe", "40-7e 80-fe"];
const ksAxes = ["a1-fe", "a1-fe"];
const codecs = {};
const gb = new Map();
const ranges = [];
function position4([a, b, c, d]) {
  return (((a - 129) * 10 + b - 48) * 126 + c - 129) * 10 + d - 48;
}
const hexBytes = string => Buffer.from(string.replaceAll(" ", ""), "hex");
const xml = source["gb-18030-2000.xml"];
for (const [, unicode, encoded] of xml.matchAll(/<a u="([\da-f]+)" b="([\da-f ]+)"\/>/gi)) {
  const bytes = hexBytes(encoded);
  if (bytes.length === 2) gb.set(bytes.readUInt16BE(), integer(unicode));
  if (bytes.length === 4) {
    const position = position4(bytes);
    ranges.push([position, position, integer(unicode)]);
  }
}
for (const [, unicode, last, firstBytes, lastBytes] of xml.matchAll(
  /<range uFirst="([\da-f]+)" uLast="([\da-f]+)"\s+bFirst="([\da-f ]+)" bLast="([\da-f ]+)"/gi
)) {
  const firstIndex = position4(hexBytes(firstBytes)), lastIndex = position4(hexBytes(lastBytes));
  if (lastIndex - firstIndex !== integer(last) - integer(unicode)) throw new Error("Nonlinear GB18030 range");
  ranges.push([firstIndex, lastIndex, integer(unicode)]);
}
const runs = [];
for (const [first, last, value] of ranges.sort((a, b) => a[0] - b[0])) {
  const previous = runs.at(-1);
  if (previous && first === previous[1] + 1 && value === previous[2] + first - previous[0]) previous[1] = last;
  else runs.push([first, last, value]);
}
const four = Buffer.alloc(runs.length * 12);
runs.flat().forEach((value, i) => four.writeUInt32LE(value, i * 4));
const gbTable = table(gbAxes, key => gb.get(key));
codecs.gb18030 = [
  { axes: ["81-fe", "30-39", "81-fe", "30-39"], prefix: 2, runs: [append(four), runs.length] },
  gbTable,
];
// GBK shares GB18030's two-byte values, but accepts fewer positions.
const cp936 = new Map(mapping("CP936.TXT"));
const mask = Buffer.alloc(Math.ceil(126 * 190 / 8));
let i = 0;
for (const a of alphabet(gbAxes[0])) for (const b of alphabet(gbAxes[1])) {
  const key = a * 256 + b;
  if (cp936.has(key)) {
    if (cp936.get(key) !== gb.get(key)) throw new Error("GBK no longer shares GB18030's mapping");
    mask[i >> 3] |= 1 << (i & 7);
  }
  i++;
}
codecs.gbk = [{ ...gbTable, mask: append(mask) }];
const chinese = new Map();
for (const [, cp, a, b] of source["gb2312.ucm"].matchAll(/<U([\dA-F]+)> \\x(..)\\x(..) \|[03]/g)) {
  chinese.set(integer(a + b), integer(cp));
}
codecs.gb2312 = [table(ksAxes, key => chinese.get(key))];

const cp949 = new Map(mapping("CP949.TXT"));
const ksTable = table(ksAxes, key => cp949.get(key));
function jamo(axis) {
  const entries = source["cpython-kr.c"].match(new RegExp("u2cgk_" + axis + "\\[\\d+\\] = \\{([^}]+)\\}"));
  return [...entries[1].matchAll(/0x(..)/g)].map(m => m[1]).join(" ");
}
// A4 D4 reserves the complete eight-byte KS X 1001:1998 makeup sequence.
// CP949 treats the same pair as an ordinary table entry.
codecs.euc_kr = [
  { axes: ["a4", "d4", "a4", jamo("choseong"), "a4", jamo("jungseong"), "a4", jamo("jongseong")], prefix: 2, base: 0xac00 },
  ksTable,
];
codecs.cp949 = [
  { ...ksTable, prefix: 2 },
  table(["81-a0", "41-fe"], key => cp949.get(key)),
  table(["a1-fe", "41-a0"], key => cp949.get(key)),
];

const jis208 = new Map(mapping("JIS0208.TXT").map(([, jis, cp]) => [jis, cp]));
const jis212 = new Map(mapping("JIS0212.TXT"));
// The normal (non-STRICT_BUILD) CPython decoder uses full-width reverse solidus.
const reverseSolidus = source["cpython-jp.c"].match(/if \(c1 == 0x(..) && c2 == 0x(..)\) \{\s*\/\* FULL-WIDTH REVERSE SOLIDUS \*\/\s*OUTCHAR\(0x(....)\)/i);
jis208.set(integer(reverseSolidus[1] + reverseSolidus[2]), integer(reverseSolidus[3]));
const jisTable = table(ksAxes, key => jis208.get(key & 0x7f7f));
codecs.euc_jp = [
  { axes: ["8e", "a1-df"], base: 0xff61 },
  { ...table(ksAxes, key => jis212.get(key & 0x7f7f)), axes: ["8f", ...ksAxes] },
  jisTable,
];
// The Shift-JIS trail order walks two adjacent 94-column JIS rows per lead.
codecs.shift_jis = [
  { axes: ["a1-df"], base: 0xff61 },
  { ...jisTable, axes: ["81-9f e0-ef", "40-7e 80-fc"] },
];
for (const path of Object.keys(source).filter(path => path.startsWith("py-encodings/") || path === "tis_620.py")) {
  const codec = path.split("/").at(-1).replace(".py", "");
  const values = new Map();
  const literals = source[path].split("decoding_table = (")[1].split("\n)")[0].trim().split("\n");
  if (literals.length !== 256) throw new Error("Incomplete byte table: " + path);
  for (let byte = 128; byte <= 255; byte++) {
    const hex = literals[byte].match(/^\s*'\\[xu]([\da-f]+)'/i);
    if (!hex) throw new Error("Unexpected non-ASCII codec literal: " + path + " " + byte);
    if (integer(hex[1]) !== 0xfffe) values.set(byte, integer(hex[1]));
  }
  codecs[codec] = [table(["80-ff"], key => values.get(key))];
}

const docs = source["cpython-codecs.rst"].split("\nStandard Encodings\n")[1].split("\nBinary Transforms\n")[0];
const names = new Set([...docs.matchAll(/^\| ([a-z][a-z0-9_]+)\s+\|/gm)].map(match => match[1]));
// The standard-encodings documentation omits a few shipped POSIX text modules.
for (const path of Object.keys(source).filter(path => path.startsWith("text-encodings/"))) {
  names.add(path.split("/").at(-1).replace(".py", ""));
}
for (const codec of Object.keys(codecs)) names.add(codec);
// These two names are only registered by CPython on native Windows.
names.delete("mbcs");
names.delete("oem");
const aliases = {};
for (const [, name, canonical] of source["cpython-aliases.py"].matchAll(/^\s*'([^']+)'\s*:\s*'([^']+)'/gm)) {
  if (name === name.toLowerCase() && names.has(canonical)) aliases[name] = canonical;
}
const data = Buffer.concat(blocks);
const metadata = Buffer.from(JSON.stringify({ dataDigest: digest(data), names: [...names].sort(), aliases, codecs }) + "\n");
for (const [file, bytes] of [["file-codecs.bin", data], ["file-codecs.json", metadata]]) {
  const path = new URL("../skills/team-handoff/scripts/" + file, import.meta.url);
  if (check) {
    if (!readFileSync(path).equals(bytes)) throw new Error("Generated file differs: " + file);
  } else {
    writeFileSync(path, bytes);
  }
  console.log(file, bytes.length, digest(bytes));
}
