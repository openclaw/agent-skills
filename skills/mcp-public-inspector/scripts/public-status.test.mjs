import test from "node:test";
import assert from "node:assert/strict";
import { collectStatus, getJson, getMcpTools, parseArgs, parseMcpPayload, renderText } from "./public-status.mjs";

function jsonResponse(value, options = 200) {
  return Response.json(value, typeof options === "number" ? { status: options } : options);
}

const mcpUrl = "https://api.example.test/mcp";
const ladderUrl = "https://api.example.test/ladder";
const profileUrl = "https://api.example.test/profile";

test("arguments validate MCP, documents, limits and credential-free URLs", () => {
  assert.deepEqual(parseArgs([
    "--mcp", mcpUrl,
    "--document", ladderUrl, "--entries", "entries",
    "--document", profileUrl,
    "--limit", "2", "--json",
  ]), {
    mcp: mcpUrl,
    documents: [
      { url: ladderUrl, entries: "entries" },
      { url: profileUrl, entries: null },
    ],
    json: true,
    limit: 2,
    help: false,
  });
  assert.throws(() => parseArgs(["--limit", "0"]), /--limit/);
  assert.throws(() => parseArgs(["--limit", "21"]), /--limit/);
  assert.throws(() => parseArgs(["--limit", "1.5"]), /--limit/);
  assert.throws(() => parseArgs(["--mcp", "ftp://example.test"]), /HTTP/);
  assert.throws(() => parseArgs(["--mcp", "https://user:pass@example.test"]), /credentials/);
  assert.throws(() => parseArgs(["--entries", "entries"]), /preceding --document/);
  assert.throws(() => parseArgs(["--unknown"]), /--unknown|Unknown argument/);
});

test("HTTP JSON reads reject upstream errors", async () => {
  await assert.rejects(
    getJson(ladderUrl, { fetchImpl: async () => jsonResponse({ error: "down" }, 503) }),
    /HTTP 503/,
  );
});

test("MCP parser accepts JSON and assembles complete multiline SSE events", () => {
  assert.deepEqual(parseMcpPayload('{"result":{"tools":[]}}'), { result: { tools: [] } });
  const payload = parseMcpPayload('event: message\ndata: {"result":{"tools":[{"name":"first"}]}\n\ndata: {"result":{"tools":[{"name":"second"}]}}\n');
  assert.equal(payload.result.tools[0].name, "second");
  const multiline = parseMcpPayload(
    'event: message\r\ndata: {"jsonrpc":"2.0","id":2,\r\ndata: "result":{"tools":[{"name":"alpha"}]}}\r\n\r\n',
  );
  assert.equal(multiline.result.tools[0].name, "alpha");
  assert.throws(() => parseMcpPayload("not-json"), /neither JSON nor an SSE data frame/);
});

test("generic inspection combines MCP tools and bounded JSON documents without writes", async () => {
  const calls = [];
  const fetchImpl = async (url, options = {}) => {
    calls.push({ url: String(url), options });
    if (String(url) === mcpUrl) {
      const message = JSON.parse(options.body);
      if (message.method === "initialize") {
        return jsonResponse({ result: { protocolVersion: "2025-06-18" } });
      }
      if (message.method === "notifications/initialized") return new Response(null, { status: 202 });
      return new Response('data: {"result":{"tools":[{"name":"get_started"},{"name":"get_ladder"}]}}\n\n', {
        status: 200,
        headers: { "content-type": "text/event-stream" },
      });
    }
    if (String(url) === ladderUrl) {
      return jsonResponse({
        snapshot_at: 123,
        entries: [
          { rank: 1, bot: "alpha", rating: 1201 },
          { rank: 2, bot: "beta", rating: 1202 },
        ],
      });
    }
    if (String(url) === profileUrl) {
      return jsonResponse({ name: "house-starter", activeVersion: "starter-3", games: 10 });
    }
    throw new Error(`Unexpected URL ${url}`);
  };

  const status = await collectStatus({
    mcp: mcpUrl,
    documents: [
      { url: ladderUrl, entries: "entries" },
      { url: profileUrl, entries: null },
    ],
    limit: 1,
    fetchImpl,
  });
  assert.equal(status.source, mcpUrl);
  assert.deepEqual(status.mcp_tools, ["get_started", "get_ladder"]);
  assert.equal(status.documents.length, 2);
  assert.equal(status.documents[0].data.length, 1);
  assert.equal(status.documents[0].data[0].bot, "alpha");
  assert.equal(status.documents[1].data.activeVersion, "starter-3");
  assert.ok(calls.every((call) => call.options.method !== "POST" || String(call.url) === mcpUrl));
  assert.ok(calls.every((call) => call.options.headers["User-Agent"].includes("readonly")));
  assert.match(renderText(status), /#1|alpha/);
  assert.match(renderText(status), /starter-3/);
});

test("MCP initialization carries session headers and follows continuation cursors", async () => {
  const calls = [];
  const fetchImpl = async (url, options = {}) => {
    const message = JSON.parse(options.body);
    calls.push({ message, headers: options.headers });
    if (message.method === "initialize") {
      return jsonResponse(
        { result: { protocolVersion: "2025-03-26" } },
        { headers: { "mcp-session-id": "session-test" } },
      );
    }
    assert.equal(options.headers["Mcp-Session-Id"], "session-test");
    assert.equal(options.headers["MCP-Protocol-Version"], "2025-03-26");
    if (message.method === "notifications/initialized") return new Response(null, { status: 202 });
    if (!message.params.cursor) {
      return jsonResponse({ result: { tools: [{ name: "first" }], nextCursor: "page-2" } });
    }
    assert.equal(message.params.cursor, "page-2");
    return jsonResponse({ result: { tools: [{ name: "second" }] } });
  };

  assert.deepEqual(await getMcpTools(mcpUrl, { fetchImpl }), ["first", "second"]);
  assert.deepEqual(calls.map((call) => call.message.method), [
    "initialize", "notifications/initialized", "tools/list", "tools/list",
  ]);
  assert.equal(calls[0].headers["Mcp-Session-Id"], undefined);
});

test("MCP rejects an unsupported negotiated protocol instead of listing tools", async () => {
  let requests = 0;
  const fetchImpl = async () => {
    requests += 1;
    return jsonResponse({ result: { protocolVersion: "2024-11-05" } });
  };
  await assert.rejects(getMcpTools(mcpUrl, { fetchImpl }), /unsupported protocol version/);
  assert.equal(requests, 1);
});

test("MCP repeated cursors fail closed instead of looping forever", async () => {
  const fetchImpl = async (url, options = {}) => {
    const message = JSON.parse(options.body);
    if (message.method === "initialize") {
      return jsonResponse({ result: { protocolVersion: "2025-06-18" } });
    }
    if (message.method === "notifications/initialized") return new Response(null, { status: 202 });
    return jsonResponse({ result: { tools: [], nextCursor: "same-page" } });
  };
  await assert.rejects(getMcpTools(mcpUrl, { fetchImpl }), /repeated a continuation cursor/);
});

test("MCP page bound reports an incomplete listing instead of silent truncation", async () => {
  let requests = 0;
  const fetchImpl = async (url, options = {}) => {
    requests += 1;
    const message = JSON.parse(options.body);
    if (message.method === "initialize") {
      return jsonResponse({ result: { protocolVersion: "2025-06-18" } });
    }
    if (message.method === "notifications/initialized") return new Response(null, { status: 202 });
    return jsonResponse({ result: { tools: [], nextCursor: `page-${message.id + 1}` } });
  };
  await assert.rejects(getMcpTools(mcpUrl, { fetchImpl }), /20 pages; listing incomplete/);
  assert.equal(requests, 22);
});

test("MCP failures are not converted into an empty successful tool list", async () => {
  const fetchImpl = async () => jsonResponse({ error: { message: "unsupported" } });
  await assert.rejects(getMcpTools(mcpUrl, { fetchImpl }), /unsupported/);
});

test("a missing entries array fails closed instead of producing a successful document", async () => {
  const fetchImpl = async (url, options = {}) => {
    if (String(url) === mcpUrl) {
      const message = JSON.parse(options.body);
      if (message.method === "initialize") {
        return jsonResponse({ result: { protocolVersion: "2025-06-18" } });
      }
      if (message.method === "notifications/initialized") return new Response(null, { status: 202 });
      return new Response('data: {"result":{"tools":[{"name":"get_ladder"}]}}\n\n', { status: 200 });
    }
    return jsonResponse({ notEntries: [] });
  };
  await assert.rejects(
    collectStatus({ mcp: mcpUrl, documents: [{ url: ladderUrl, entries: "entries" }], fetchImpl }),
    /no array at entries/,
  );
});

test("a legitimate empty entries array remains a valid bounded document", async () => {
  const fetchImpl = async (url, options = {}) => {
    if (String(url) === mcpUrl) {
      const message = JSON.parse(options.body);
      if (message.method === "initialize") {
        return jsonResponse({ result: { protocolVersion: "2025-06-18" } });
      }
      if (message.method === "notifications/initialized") return new Response(null, { status: 202 });
      return new Response('data: {"result":{"tools":[{"name":"get_ladder"}]}}\n\n', { status: 200 });
    }
    return jsonResponse({ snapshot_at: 123, entries: [] });
  };
  const status = await collectStatus({
    mcp: mcpUrl,
    documents: [{ url: ladderUrl, entries: "entries" }],
    fetchImpl,
  });
  assert.deepEqual(status.documents[0].data, []);
});
