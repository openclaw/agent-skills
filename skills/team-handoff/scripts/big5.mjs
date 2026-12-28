import { createHash } from "node:crypto";
import { readFileSync } from "node:fs";

const indexes = new Map();
export const indexDigests = {
  big5: "6599b630ec39a573fbb21bd09d08535e373199c4a69d9b6313e1977832e102c2",
  big5hkscs: "1ad8999889dfde54c97ea59a45da8b6bdb5e24078b505b63dfb079141f891461",
};

function loadIndex(name) {
  if (indexes.has(name)) return indexes.get(name);
  const bytes = readFileSync(new URL("./" + name + "-index.bin", import.meta.url));
  if (createHash("sha256").update(bytes).digest("hex") !== indexDigests[name]) {
    throw new Error("Invalid Big5 mapping (" + name + "). Reinstall the Team Handoff skill.");
  }
  indexes.set(name, bytes);
  return bytes;
}

export function big5FileEncoding(name) {
  if (/^(?:big5|csbig5|big5[-_]tw|x[-_]mac[-_]trad[-_]chinese)$/i.test(name)) return "big5";
  if (/^(?:big5[-_]?hkscs|csbig5hkscs|hkscs)$/i.test(name)) return "big5hkscs";
}

export function pointer(pair) {
  const trail = pair & 255;
  let column;
  if (trail >= 0x40 && trail <= 0x7e) column = trail - 0x40;
  else if (trail >= 0xa1 && trail <= 0xfe) column = trail - 0x62;
  else return -1;
  return (pair >> 8) * 157 + column;
}

// HKSCS-2004 replaces or extends Big5 in exactly these three regions.
// Pack only their valid trail slots. The ordinary Big5 index serves the rest.
const regions = [[0x8740, 0xa0fe], [0xc6a1, 0xc8fe], [0xf9d6, 0xfefe]]
  .map(([first, last]) => [pointer(first), pointer(last)]);

export function extensionSlot(position) {
  let start = 0;
  for (const [first, last] of regions) {
    if (position < first) return -1;
    if (position <= last) return start + position - first;
    start += last - first + 1;
  }
  return -1;
}

export function decodeBig5(bytes, encoding) {
  const base = loadIndex("big5");
  const extension = encoding === "big5hkscs" ? loadIndex(encoding) : undefined;
  let text = "";
  for (let offset = 0; offset < bytes.length; offset++) {
    const lead = bytes[offset];
    if (lead < 0x80) {
      text += String.fromCharCode(lead);
      continue;
    }
    if (++offset === bytes.length) return undefined;
    const position = pointer((lead << 8) | bytes[offset]);
    if (position < 0) return undefined;
    const slot = extension ? extensionSlot(position) : -1;
    let value;
    if (slot >= 0) value = extension.readUInt32LE(slot * 4);
    else if (lead >= 0xa1 && lead <= 0xf9) value = base.readUInt16LE((position - pointer(0xa140)) * 2);
    if (!value) return undefined;
    // Four HKSCS characters decode to a pair of BMP scalars packed high/low.
    text += value > 0x10ffff ? String.fromCharCode(value >>> 16, value & 0xffff) : String.fromCodePoint(value);
  }
  return text;
}
