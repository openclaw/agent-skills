import { isAscii } from "node:buffer";
import { createHash } from "node:crypto";
import { readFileSync } from "node:fs";
import { decodeBig5 } from "./big5.mjs";

const utf8 = new TextDecoder("utf-8", { fatal: true, ignoreBOM: true });
const shapes = new Map();
const alphabets = new Map();
let registry, data;

function verifiedFile(name, expected) {
  const bytes = readFileSync(new URL(name, import.meta.url));
  if (createHash("sha256").update(bytes).digest("hex") !== expected) {
    throw new Error("Invalid file codec data (" + name + "). Reinstall the Team Handoff skill.");
  }
  return bytes;
}

function loadRegistry() {
  registry ??= JSON.parse(verifiedFile("./file-codecs.json", "acf80015ac4cb9384cac3791e17c04aa52e47f6948953820581c3f1a84c01ae9"));
  return registry;
}

function alphabet(spec) {
  if (alphabets.has(spec)) return alphabets.get(spec);
  const rank = new Int16Array(256).fill(-1);
  let size = 0;
  for (const part of spec.split(" ")) {
    const [first, last = first] = part.split("-").map(hex => Number.parseInt(hex, 16));
    for (let byte = first; byte <= last; byte++) rank[byte] = size++;
  }
  const axis = { rank, size };
  alphabets.set(spec, axis);
  return axis;
}

function rangeScalar([offset, count], position) {
  let low = 0, high = count;
  while (low < high) {
    const middle = (low + high) >>> 1;
    const start = offset + middle * 12;
    const first = data.readUInt32LE(start);
    if (position < first) high = middle;
    else if (position > data.readUInt32LE(start + 4)) low = middle + 1;
    else return data.readUInt32LE(start + 8) + position - first;
  }
}

function scalar(shape, position) {
  if (shape.base !== undefined) return shape.base + position;
  if (shape.runs) return rangeScalar(shape.runs, position);
  if (shape.mask !== undefined && !(data[shape.mask + (position >> 3)] & (1 << (position & 7)))) return;
  return data.readUInt16LE(shape.offset + position * 2) || undefined;
}

function decodeTable(bytes, name) {
  data ??= verifiedFile("./file-codecs.bin", registry.dataDigest);
  if (!shapes.has(name)) {
    shapes.set(name, registry.codecs[name].map(shape => {
      const axes = shape.axes.map(alphabet);
      return { ...shape, axes, prefixAxes: axes.slice(0, shape.prefix ?? 1) };
    }));
  }
  const entries = shapes.get(name);
  let text = "";
  for (let i = 0; i < bytes.length;) {
    if (bytes[i] < 128) {
      text += String.fromCharCode(bytes[i++]);
      continue;
    }
    // A reserved prefix commits to its complete code word. Falling back to a
    // shorter table entry here would turn an invalid handoff into a valid one.
    const shape = entries.find(entry => entry.prefixAxes.every((axis, j) => axis.rank[bytes[i + j]] >= 0));
    if (!shape || i + shape.axes.length > bytes.length) return;
    let position = 0;
    for (const axis of shape.axes) {
      const digit = axis.rank[bytes[i++]];
      if (digit < 0) return;
      position = position * axis.size + digit;
    }
    const value = scalar(shape, position);
    if (value === undefined) return;
    text += String.fromCodePoint(value);
  }
  return text;
}

export function decodeMessageFile(bytes, charset, nativeDecode) {
  // Darwin returns an empty charmap for its unsuffixed UTF-8 locale names.
  if (/^utf-?8$/i.test(charset) || (!charset && process.platform === "darwin")) {
    try { return utf8.decode(bytes); } catch { return; }
  }
  if (charset === "US-ASCII") return isAscii(bytes) ? bytes.toString("ascii") : undefined;
  const { aliases, codecs, names } = loadRegistry();
  const key = charset.toLowerCase().replace(/[^a-z0-9.]+/g, "_").replace(/^_|_$/g, "");
  // CPython also tries dots as underscores in its alias dictionary, but it
  // never imports a dotted module as a canonical file codec.
  const aliasKey = Object.hasOwn(aliases, key) ? key : key.replaceAll(".", "_");
  const name = Object.hasOwn(aliases, aliasKey) ? aliases[aliasKey] : key;
  if (!names.includes(name) || name === "undefined") return;
  if (name === "utf_8") return decodeMessageFile(bytes, "UTF-8", nativeDecode);
  if (name === "ascii") return decodeMessageFile(bytes, "US-ASCII", nativeDecode);
  if (name === "latin_1") return bytes.toString("latin1");
  if (name === "big5" || name === "big5hkscs") return decodeBig5(bytes, name);
  if (Object.hasOwn(codecs, name)) return decodeTable(bytes, name);
  // Custom locales may select another released text codec. Keep their native
  // converter and its error handling; an unknown name never reaches it.
  return nativeDecode(bytes, charset);
}
