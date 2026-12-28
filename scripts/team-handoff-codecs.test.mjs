import assert from "node:assert/strict";
import { execFileSync } from "node:child_process";
import { createHash } from "node:crypto";
import test from "node:test";
import { decodeMessageFile } from "../skills/team-handoff/scripts/file-codec.mjs";

// CPython 3.14.8, strict decoding. Hash a length and UTF-8 text for each
// successful vector, or a single FF for a rejection. The released launcher
// also exercises these mappings in the installed command fixtures.
const expected = {
  "ascii": "68cda3e0d6fbe9eac5c3e220bc7aebbedbd2837f9553e06188dfc6ee4d3475ec",
  "big5": "a21bb073113cf048622c026a10919d4898c2af3c7b40f012040670a652d83caf",
  "big5hkscs": "e246677e0ffbe72171249ddf7f38ac828d9dcee63c0668e533161ec586aa4941",
  "cp1251": "f0fa54d12b6f7848670fe3925dce6bab8ca8dbe619a6ef348b669ea183e5fc8a",
  "cp1255": "e94ac182d8b49d18bf9e99ac91d89d4751826691e2539571d5d584ca269151d1",
  "cp866": "f69c7455fa13af93ece285840391eac601cd3fcc63a34d90480707e7956e53b7",
  "cp949": "4384c23fd3b4eafd2fb7de238fc129c87ee7c74ef4ef1ad9127332ff412ee5a5",
  "euc_jp": "c7e11a40c963c7921eb23ecb585ea153cdd440a7f9f248419df1804ff5a5c7b7",
  "euc_kr": "242830a6734cda0e9d77502d3ec12d5b234ebfaa2fe8364ff4743fba2a79b6fa",
  "gb18030": "eb7fe9fde2fb710c966ac70d8076fc98af8e94e79a87c4acfef83935d2d41431",
  "gb2312": "1a9822124754790be5134caa59e7849aa15cb4b70ccc0dd8bc1dbb7ba71b553b",
  "gbk": "29498ff97a3cf29e7d620ec7a42ad61cec6ee523f743ca442e1468dfcde9bc59",
  "iso8859_10": "edadfdc23fac99660da5dc66d6f0bbd866c625f2f303ceb6e96146bf7502c7ee",
  "iso8859_13": "b1b2587facc4dd6ce9ee6d761d85242e2bd2fe594805292e9de090bd18f71374",
  "iso8859_14": "cd04a9466f8f125e5568dcf10790fd432a301423d38734b66cbcb172f07e0c78",
  "iso8859_15": "97a28c0bcad6092a12d4c6b92db70621c6fb3252777395868c6da3ce68f609f4",
  "iso8859_2": "90b1d852c24de34203cbdb34aac06133b5654055509f8d5a6aa4e7814372b7e1",
  "iso8859_3": "51f984ad52b3d3a6dc4f45ec5e421193b024049b5822f9979d6977735360c268",
  "iso8859_4": "7320dd7b4d8e999b4c48577fa5f9ac3b911e017a327f1a40b1061626fbd29766",
  "iso8859_5": "750b4873adb1d5c3c77627464f6cca2257e39626c9e9ecafeb3724ae51fc3650",
  "iso8859_6": "63154f0477c07faf405cd71eccd917d0d2a293f7d6b8a30609317ac8ac303f01",
  "iso8859_7": "1de55acdf0270c1498df7f3475b2dfbed803368c8b979f38fcbdddad1e24ae45",
  "iso8859_8": "43fadf27e7e5d82e345d508a3d3b3e57bfaa78f7fd75da1826d5ea79e546d38e",
  "iso8859_9": "776be3cbc8bf4d80f561595ec2a9691b4cad156c3c5cda097a34cab94e861745",
  "koi8_r": "a38a613d51d905cd20cc8210c648a85aadbfe205d4890810642ca05872c463d5",
  "koi8_t": "35e07373740c9bf258d8cce28248da5f97b2d06b37b5035afab38cbcb4d77f80",
  "koi8_u": "6d88b8c0016973220a92e26b64e5f70b9407e93cce5be942944385cee8d51442",
  "kz1048": "a1be928df7617d5feb245b8b81e67316b837fcb50a9ae1b2b56089b562328b46",
  "latin_1": "4a2dd8074c87badc037d2aa818414689ca7c067e2332d78566db0a3021745494",
  "ptcp154": "72581cb60ae53c636133f2b00c9970d82198a637c27e7606fbd382eea499ef82",
  "shift_jis": "be6b72daadfbc65ebfef956aadf8f9492c8d4a7fa3c48109370ea5047ff88459",
  "tis_620": "b6f76271e03926c5d69a29d1cc0f27ac6d84b143b07bc48c8b5f4c8c7d7f38ff",
  "utf_8": "b78e9c11a8995d4505da3154e4280dd37a2fbe0ed3f0de566f72c0826ac314f0"
};
const multibyte = new Set(["big5", "big5hkscs", "cp949", "euc_jp", "euc_kr", "gb18030", "gb2312", "gbk", "shift_jis", "utf_8"]);
function* vectors(codec) {
  for (let byte = 0; byte < 256; byte++) yield Buffer.from([byte]);
  if (multibyte.has(codec)) {
    for (let pair = 0; pair < 65536; pair++) yield Buffer.from([pair >> 8, pair & 255]);
  }
  if (codec === "gb18030") {
    for (let a = 129; a <= 254; a++) for (let b = 48; b <= 57; b++) {
      for (let c = 129; c <= 254; c++) for (let d = 48; d <= 57; d++) yield Buffer.from([a, b, c, d]);
    }
  }
  if (codec === "euc_jp") {
    for (let pair = 0; pair < 65536; pair++) yield Buffer.from([0x8f, pair >> 8, pair & 255]);
  }
  if (codec === "euc_kr") {
    for (let a = 160; a < 192; a++) for (let b = 190; b < 213; b++) {
      for (let c = 160; c < 214; c++) {
        if (c < 192 || c >= 212) yield Buffer.from([164, 212, 164, a, 164, b, 164, c]);
      }
    }
  }
  for (const hex of ["", "410d0a42", "ff", "8135f437a8bc", "8135f4", "90309032", "8fa2b7ff",
    "a4d4a4a8a4c7a4b1", "a4d4a4a8a4c7a4", "efbbbf", "a2418f", "00a14500", "88628864", "f09fa68a"]) {
    yield Buffer.from(hex, "hex");
  }
}

// A tagged comparison also checks the pinned answers against the installed
// reference interpreter. Send exactly the same vectors, including empty ones.
function referenceDigest(name) {
  const chunks = [];
  let chunk = Buffer.allocUnsafe(64 * 1024), used = 0;
  for (const bytes of vectors(name)) {
    if (used + 1 + bytes.length > chunk.length) {
      chunks.push(chunk.subarray(0, used));
      chunk = Buffer.allocUnsafe(64 * 1024);
      used = 0;
    }
    chunk[used++] = bytes.length;
    used += bytes.copy(chunk, used);
  }
  chunks.push(chunk.subarray(0, used));
  const script = [
    "import hashlib, sys",
    "digest = hashlib.sha256()",
    "stream = sys.stdin.buffer",
    "while size := stream.read(1):",
    "    data = stream.read(size[0])",
    "    try: text = data.decode(sys.argv[1], 'strict').encode('utf8')",
    "    except UnicodeDecodeError: digest.update(bytes([255]))",
    "    else: digest.update(bytes([len(text)]) + text)",
    "print(digest.hexdigest())",
  ].join("\n");
  return execFileSync("python3", ["-c", script, name], { input: Buffer.concat(chunks), encoding: "utf8" }).trim();
}

test("stock locale file codecs match the released strict byte grammars", () => {
  const markers = Array.from({ length: 256 }, (_, n) => Buffer.from([n]));
  for (const [name, expectedDigest] of Object.entries(expected)) {
    const digest = createHash("sha256");
    for (const bytes of vectors(name)) {
      const text = decodeMessageFile(bytes, name, () => assert.fail("stock codec used native conversion: " + name));
      if (text === undefined) digest.update(markers[255]);
      else {
        const utf8 = Buffer.from(text);
        digest.update(markers[utf8.length]).update(utf8);
      }
    }
    assert.equal(digest.digest("hex"), expectedDigest, name);
    if (process.env.TEAM_HANDOFF_TEST_REFERENCE) assert.equal(referenceDigest(name), expectedDigest, name);
  }
});

test("recognized aliases, custom text codecs and unsupported spellings", () => {
  const bytes = Buffer.from([0xa1, 0x45]);
  const neverNative = () => assert.fail("unexpected native conversion");
  for (const name of ["Big5", "big5_tw", "csbig5", "x-mac-trad-chinese"]) {
    assert.equal(decodeMessageFile(bytes, name, neverNative), "\u2022");
  }
  for (const name of ["Big5HKSCS", "BIG5-HKSCS", "big5_hkscs", "big5.hkscs", "hkscs"]) {
    assert.equal(decodeMessageFile(Buffer.from([0x88, 0x62]), name, neverNative), "\u00ca\u0304");
  }
  for (const name of ["ARMSCII-8", "ISCII-DEV", "CP1131", "EUC-TW", "GEORGIAN-PS", "UTF-8@latin",
    "BIG-5", "utf.8", "csbig5hkscs", "base64", "rot13", "mbcs", "constructor"]) {
    assert.equal(decodeMessageFile(Buffer.from("hello"), name, neverNative), undefined, name);
  }
  for (const name of ["WINDOWS-1252", "CP950"]) {
    assert.equal(decodeMessageFile(bytes, name, (input, encoding) => {
      assert.equal(input, bytes);
      assert.equal(encoding, name);
      return "native";
    }), "native");
  }
});
