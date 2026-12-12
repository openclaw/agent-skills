import test from "node:test";
import assert from "node:assert/strict";
import { spawn } from "node:child_process";
import { once } from "node:events";
import { copyFile, mkdtemp, rm } from "node:fs/promises";
import { createServer } from "node:http";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { fileURLToPath } from "node:url";

async function readRequestBody(request) {
  const chunks = [];
  for await (const chunk of request) chunks.push(chunk);
  return Buffer.concat(chunks).toString("utf8");
}

test("shipped CLI negotiates a required session, reads two tool pages and runs from a path with spaces", {
  timeout: 20_000,
}, async (t) => {
  const trace = [];
  let initialized = false;
  const sessionId = "proof-session";
  const protocolVersion = "2025-06-18";

  const server = createServer(async (request, response) => {
    const text = await readRequestBody(request);
    const body = text ? JSON.parse(text) : null;
    const recordedRequest = {
      method: request.method,
      url: request.url,
      headers: {
        accept: request.headers.accept || null,
        "content-type": request.headers["content-type"] || null,
        "mcp-session-id": request.headers["mcp-session-id"] || null,
        "mcp-protocol-version": request.headers["mcp-protocol-version"] || null,
      },
      body,
    };
    const send = (status, responseBody, headers = {}) => {
      trace.push({ request: recordedRequest, response: { status, headers, body: responseBody } });
      if (responseBody === null) {
        response.writeHead(status, headers).end();
      } else if (typeof responseBody === "string") {
        response.writeHead(status, headers).end(responseBody);
      } else {
        response.writeHead(status, { "content-type": "application/json", ...headers })
          .end(JSON.stringify(responseBody));
      }
    };

    if (request.url === "/independent.json") {
      send(200, {
        provenance: "separate-json-document",
        items: [{ name: "independent-1" }, { name: "independent-2" }],
      });
      return;
    }
    if (request.url !== "/mcp" || request.method !== "POST") {
      send(404, { error: "not found" });
      return;
    }

    if (body.method !== "initialize") {
      if (request.headers["mcp-session-id"] !== sessionId
        || request.headers["mcp-protocol-version"] !== protocolVersion
        || (!initialized && body.method !== "notifications/initialized")) {
        send(400, { error: "initialize and the negotiated session headers are required" });
        return;
      }
    }

    if (body.method === "initialize") {
      send(200, {
        jsonrpc: "2.0",
        id: body.id,
        result: {
          protocolVersion,
          capabilities: { tools: {} },
          serverInfo: { name: "strict-proof-server", version: "1.0.0" },
        },
      }, { "mcp-session-id": sessionId });
      return;
    }
    if (body.method === "notifications/initialized") {
      initialized = true;
      send(202, null);
      return;
    }
    if (body.method === "tools/list" && !body.params.cursor) {
      const firstPage = JSON.stringify({
        jsonrpc: "2.0",
        id: body.id,
        result: { tools: [{ name: "alpha" }], nextCursor: "page-2" },
      });
      const resultStart = firstPage.indexOf(',"result"');
      send(200, `data: ${firstPage.slice(0, resultStart)}\ndata: ${firstPage.slice(resultStart)}\n\n`, {
        "content-type": "text/event-stream",
      });
      return;
    }
    if (body.method === "tools/list" && body.params.cursor === "page-2") {
      send(200, {
        jsonrpc: "2.0",
        id: body.id,
        result: { tools: [{ name: "beta" }] },
      });
      return;
    }
    send(400, { error: "unexpected request" });
  });

  server.listen(0, "127.0.0.1");
  await once(server, "listening");
  t.after(() => new Promise((resolve) => {
    server.close(resolve);
    server.closeAllConnections();
  }));
  const address = server.address();
  const origin = `http://127.0.0.1:${address.port}`;
  const mcpUrl = `${origin}/mcp`;

  const rejected = await fetch(mcpUrl, {
    method: "POST",
    headers: { accept: "application/json, text/event-stream", "content-type": "application/json" },
    body: JSON.stringify({ jsonrpc: "2.0", id: 99, method: "tools/list", params: {} }),
  });
  assert.equal(rejected.status, 400);
  await rejected.text();

  const temporaryDirectory = await mkdtemp(join(tmpdir(), "mcp inspector "));
  t.after(() => rm(temporaryDirectory, { recursive: true, force: true }));
  const source = fileURLToPath(new URL("./public-status.mjs", import.meta.url));
  const copiedCli = join(temporaryDirectory, "public status.mjs");
  await copyFile(source, copiedCli);

  const child = spawn(process.execPath, [
    copiedCli,
    "--mcp", mcpUrl,
    "--document", `${origin}/independent.json`, "--entries", "items",
    "--limit", "1", "--json",
  ], { stdio: ["ignore", "pipe", "pipe"] });
  t.after(() => child.kill());
  let stdout = "";
  let stderr = "";
  child.stdout.setEncoding("utf8");
  child.stderr.setEncoding("utf8");
  child.stdout.on("data", (chunk) => { stdout += chunk; });
  child.stderr.on("data", (chunk) => { stderr += chunk; });
  const [exitCode, signal] = await once(child, "close");

  t.diagnostic(`Runtime: ${process.version}; ${process.platform} ${process.arch}`);
  t.diagnostic(`Command (path with spaces): "${process.execPath}" "${copiedCli}" --mcp "${mcpUrl}" --document "${origin}/independent.json" --entries items --limit 1 --json`);
  t.diagnostic(`CLI exit: code=${exitCode}, signal=${signal}; stderr=${JSON.stringify(stderr)}`);
  t.diagnostic(`CLI stdout:\n${stdout.trim()}`);
  t.diagnostic(`HTTP request/response trace:\n${JSON.stringify(trace, null, 2)}`);

  assert.equal(exitCode, 0, stderr);
  assert.equal(signal, null);
  assert.equal(stderr, "");
  const output = JSON.parse(stdout);
  assert.deepEqual(output.mcp_tools, ["alpha", "beta"]);
  assert.deepEqual(output.documents[0].data, [{ name: "independent-1" }]);
  assert.equal(trace[0].response.status, 400);
  const cliMcpCalls = trace.slice(1).filter((entry) => entry.request.url === "/mcp");
  assert.deepEqual(cliMcpCalls.map((entry) => entry.request.body.method), [
    "initialize", "notifications/initialized", "tools/list", "tools/list",
  ]);
  assert.ok(cliMcpCalls.slice(1).every((entry) => (
    entry.request.headers["mcp-session-id"] === sessionId
    && entry.request.headers["mcp-protocol-version"] === protocolVersion
  )));
  assert.equal(cliMcpCalls.at(-1).request.body.params.cursor, "page-2");
});
