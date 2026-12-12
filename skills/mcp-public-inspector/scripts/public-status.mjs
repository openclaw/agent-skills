#!/usr/bin/env node
import process from "node:process";

const USER_AGENT = "openclaw-mcp-public-inspector-readonly/1.0";
const REQUEST_TIMEOUT_MS = 10_000;
const MAX_DOCUMENTS = 4;
const MAX_RENDERED_DOCUMENT_CHARS = 12_000;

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
    const frames = text
      .split(/\r?\n/)
      .filter((line) => line.startsWith("data:"))
      .map((line) => line.slice(5).trim())
      .filter(Boolean);
    if (frames.length === 0) throw new Error("MCP returned neither JSON nor an SSE data frame");
    return JSON.parse(frames.at(-1));
  }
}

export async function getMcpTools(mcpUrl, { fetchImpl = fetch } = {}) {
  const response = await fetchImpl(mcpUrl, {
    method: "POST",
    headers: {
      accept: "application/json, text/event-stream",
      "content-type": "application/json",
      "User-Agent": USER_AGENT,
    },
    body: JSON.stringify({ jsonrpc: "2.0", id: 1, method: "tools/list", params: {} }),
    signal: AbortSignal.timeout(REQUEST_TIMEOUT_MS),
  });
  if (!response.ok) throw new Error(`MCP tools/list returned HTTP ${response.status}`);
  const payload = parseMcpPayload(await response.text());
  if (payload.error) throw new Error(`MCP tools/list returned ${payload.error.message || "an error"}`);
  if (!Array.isArray(payload.result?.tools)) throw new Error("MCP tools/list returned no tools array");
  return payload.result.tools.map((tool) => tool.name).filter((name) => typeof name === "string");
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

if (import.meta.url === `file://${process.argv[1]}`) {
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
