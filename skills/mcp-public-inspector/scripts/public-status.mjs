#!/usr/bin/env node
import process from "node:process";
import { pathToFileURL } from "node:url";

const USER_AGENT = "openclaw-mcp-public-inspector-readonly/1.0";
const REQUEST_TIMEOUT_MS = 10_000;
const MAX_DOCUMENTS = 4;
const MAX_TOOL_PAGES = 20;
const MAX_RENDERED_DOCUMENT_CHARS = 12_000;
const PREFERRED_PROTOCOL_VERSION = "2025-06-18";
const SUPPORTED_PROTOCOL_VERSIONS = new Set(["2025-06-18", "2025-03-26"]);

function parseHttpUrl(value, flag) {
  let url;
  try {
    url = new URL(value);
  } catch {
    throw new Error(`${flag} needs an absolute HTTP(S) URL`);
  }
  if (!["http:", "https:"].includes(url.protocol)) throw new Error(`${flag} only accepts HTTP(S) URLs`);
  if (url.username || url.password) throw new Error(`${flag} must not include credentials`);
  return url.href;
}

export function parseArgs(argv) {
  const options = { mcp: null, documents: [], json: false, limit: 5, help: false };
  const documents = [];
  for (let index = 0; index < argv.length; index += 1) {
    const argument = argv[index];
    if (argument === "--json") options.json = true;
    else if (argument === "--help" || argument === "-h") options.help = true;
    else if (argument === "--mcp") {
      const value = argv[++index];
      if (!value) throw new Error("--mcp needs an MCP endpoint URL");
      options.mcp = parseHttpUrl(value, "--mcp");
    } else if (argument === "--document") {
      const value = argv[++index];
      if (!value) throw new Error("--document needs a JSON endpoint URL");
      documents.push({ url: parseHttpUrl(value, "--document"), entries: null });
    } else if (argument === "--entries") {
      const value = argv[++index];
      if (!value || !/^[A-Za-z0-9_.-]+$/.test(value)) {
        throw new Error("--entries needs a dotted field path such as entries or data.items");
      }
      if (documents.length === 0) throw new Error("--entries requires at least one preceding --document");
      if (documents.at(-1).entries !== null) throw new Error("--entries applies only to the preceding --document");
      documents.at(-1).entries = value;
    } else if (argument === "--limit") {
      const value = Number(argv[++index]);
      if (!Number.isInteger(value) || value < 1 || value > 20) {
        throw new Error("--limit must be an integer from 1 to 20");
      }
      options.limit = value;
    } else {
      throw new Error(`Unknown argument: ${argument}`);
    }
  }
  if (documents.length > MAX_DOCUMENTS) throw new Error(`at most ${MAX_DOCUMENTS} --document endpoints are supported`);
  if (new Set(documents.map((entry) => entry.url)).size !== documents.length) {
    throw new Error("duplicate --document endpoint");
  }
  options.documents = documents;
  return options;
}

export async function getJson(url, { fetchImpl = fetch } = {}) {
  const response = await fetchImpl(url, {
    headers: { accept: "application/json", "User-Agent": USER_AGENT },
    signal: AbortSignal.timeout(REQUEST_TIMEOUT_MS),
  });
  if (!response.ok) throw new Error(`GET ${url} returned HTTP ${response.status}`);
  const data = await response.json();
  if (!data || typeof data !== "object") throw new Error(`GET ${url} returned a non-object response`);
  return data;
}

export function parseMcpPayload(text) {
  try {
    return JSON.parse(text);
  } catch {
    const events = [];
    let dataLines = [];
    const finishEvent = () => {
      if (dataLines.length > 0) events.push(dataLines.join("\n"));
      dataLines = [];
    };
    for (const line of text.split(/\r?\n/)) {
      if (line === "") {
        finishEvent();
        continue;
      }
      if (line.startsWith(":")) continue;
      const colon = line.indexOf(":");
      const field = colon === -1 ? line : line.slice(0, colon);
      if (field !== "data") continue;
      let value = colon === -1 ? "" : line.slice(colon + 1);
      if (value.startsWith(" ")) value = value.slice(1);
      dataLines.push(value);
    }
    finishEvent();
    if (events.length === 0) throw new Error("MCP returned neither JSON nor an SSE data frame");
    return JSON.parse(events.at(-1));
  }
}

async function postMcp(mcpUrl, message, headers, fetchImpl) {
  return fetchImpl(mcpUrl, {
    method: "POST",
    headers: {
      accept: "application/json, text/event-stream",
      "content-type": "application/json",
      "User-Agent": USER_AGENT,
      ...headers,
    },
    body: JSON.stringify(message),
    signal: AbortSignal.timeout(REQUEST_TIMEOUT_MS),
  });
}

async function readMcpResponse(response, operation) {
  if (!response.ok) throw new Error(`MCP ${operation} returned HTTP ${response.status}`);
  const payload = parseMcpPayload(await response.text());
  if (payload.error) throw new Error(`MCP ${operation} returned ${payload.error.message || "an error"}`);
  return payload;
}

export async function getMcpTools(mcpUrl, { fetchImpl = fetch } = {}) {
  const initializeResponse = await postMcp(mcpUrl, {
    jsonrpc: "2.0",
    id: 1,
    method: "initialize",
    params: {
      protocolVersion: PREFERRED_PROTOCOL_VERSION,
      capabilities: {},
      clientInfo: { name: "openclaw-mcp-public-inspector", version: "1.0.0" },
    },
  }, {}, fetchImpl);
  const initialize = await readMcpResponse(initializeResponse, "initialize");
  const protocolVersion = initialize.result?.protocolVersion;
  if (!SUPPORTED_PROTOCOL_VERSIONS.has(protocolVersion)) {
    throw new Error(`MCP initialize negotiated unsupported protocol version ${String(protocolVersion)}`);
  }

  const sessionId = initializeResponse.headers.get("mcp-session-id");
  const sessionHeaders = { "MCP-Protocol-Version": protocolVersion };
  if (sessionId) sessionHeaders["Mcp-Session-Id"] = sessionId;

  const initializedResponse = await postMcp(mcpUrl, {
    jsonrpc: "2.0",
    method: "notifications/initialized",
  }, sessionHeaders, fetchImpl);
  if (!initializedResponse.ok) {
    throw new Error(`MCP notifications/initialized returned HTTP ${initializedResponse.status}`);
  }
  await initializedResponse.text();

  const tools = [];
  const seenCursors = new Set();
  let cursor;
  for (let page = 0; page < MAX_TOOL_PAGES; page += 1) {
    const params = cursor === undefined ? {} : { cursor };
    const response = await postMcp(mcpUrl, {
      jsonrpc: "2.0", id: page + 2, method: "tools/list", params,
    }, sessionHeaders, fetchImpl);
    const payload = await readMcpResponse(response, "tools/list");
    if (!Array.isArray(payload.result?.tools)) throw new Error("MCP tools/list returned no tools array");
    tools.push(...payload.result.tools.map((tool) => tool.name).filter((name) => typeof name === "string"));

    const nextCursor = payload.result.nextCursor;
    if (nextCursor === undefined || nextCursor === null) return tools;
    if (typeof nextCursor !== "string" || nextCursor.length === 0) {
      throw new Error("MCP tools/list returned an invalid continuation cursor");
    }
    if (seenCursors.has(nextCursor)) throw new Error("MCP tools/list repeated a continuation cursor");
    seenCursors.add(nextCursor);
    cursor = nextCursor;
  }
  throw new Error(`MCP tools/list exceeded ${MAX_TOOL_PAGES} pages; listing incomplete`);
}

function atPath(document, path) {
  let value = document;
  for (const key of path.split(".")) value = value?.[key];
  return value;
}

export async function collectStatus({ mcp, documents = [], limit = 5, fetchImpl = fetch } = {}) {
  if (!mcp) throw new Error("an MCP endpoint is required");
  const requests = [getMcpTools(mcp, { fetchImpl })];
  for (const document of documents) requests.push(getJson(document.url, { fetchImpl }));
  const [mcpTools, ...apiDocuments] = await Promise.all(requests);
  return {
    source: mcp,
    retrieved_at: new Date().toISOString(),
    mcp_tools: mcpTools,
    documents: apiDocuments.map((data, index) => {
      const definition = documents[index];
      if (!definition.entries) return { url: definition.url, data };
      const entries = atPath(data, definition.entries);
      if (!Array.isArray(entries)) {
        throw new Error(`GET ${definition.url} returned no array at ${definition.entries}`);
      }
      return { url: definition.url, entriesPath: definition.entries, data: entries.slice(0, limit) };
    }),
  };
}

export function renderText(status) {
  const lines = [
    `MCP endpoint: ${status.source} (retrieved ${status.retrieved_at})`,
    `MCP tools (${status.mcp_tools.length}): ${status.mcp_tools.join(", ")}`,
  ];
  for (const document of status.documents) {
    lines.push(`Document: ${document.url}${document.entriesPath ? ` (${document.entriesPath})` : ""}`);
    const rendered = JSON.stringify(document.data, null, 2);
    lines.push(rendered.length > MAX_RENDERED_DOCUMENT_CHARS
      ? `${rendered.slice(0, MAX_RENDERED_DOCUMENT_CHARS)}\n… [truncated]`
      : rendered);
  }
  return lines.join("\n");
}

function usage() {
  return [
    "Usage: node public-status.mjs --mcp <url> [--document <url> [--entries <dot.path>]] [--limit 1..20] [--json]",
    "Example: node public-status.mjs --mcp https://api.battle.training/mcp --document https://api.battle.training/api/ladder --entries entries --limit 5 --json",
  ].join("\n");
}

if (process.argv[1] && import.meta.url === pathToFileURL(process.argv[1]).href) {
  try {
    const options = parseArgs(process.argv.slice(2));
    if (options.help) {
      console.log(usage());
      process.exit(0);
    }
    const status = await collectStatus(options);
    console.log(options.json ? JSON.stringify(status, null, 2) : renderText(status));
  } catch (error) {
    console.error(`public MCP inspection failed: ${error.message}`);
    console.error(usage());
    process.exit(1);
  }
}
