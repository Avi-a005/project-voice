// Minimal OpenAI-compatible server used only by end-to-end tests.
// Implements GET /v1/models; requires "Authorization: Bearer e2e-key" when a key is sent.
// Also serves GET /orders/{id} for tool tests (needs "X-Tool-Key: tool-secret"), and the
// fake model calls the first offered tool when the user mentions an order, and takes the
// first workflow step exit when the user says "my name is X ... about Y".
import { createServer } from "node:http";

const port = Number(process.env.MOCK_OPENAI_PORT ?? 18080);

createServer((req, res) => {
  if (req.method === "GET" && req.url.startsWith("/orders/")) {
    const ok = req.headers["x-tool-key"] === "tool-secret";
    res.writeHead(ok ? 200 : 401, { "content-type": "application/json" });
    const id = decodeURIComponent(req.url.slice("/orders/".length));
    res.end(JSON.stringify(ok ? { order: id, status: "shipped" } : { error: "missing tool key" }));
    return;
  }
  const auth = req.headers.authorization;
  if (auth && auth !== "Bearer e2e-key") {
    res.writeHead(401, { "content-type": "application/json" });
    res.end(JSON.stringify({ error: { message: "Invalid API key (mock)" } }));
    return;
  }
  if (req.method === "POST" && req.url === "/v1/embeddings") {
    // Deterministic bag-of-words vectors: texts that share words are similar.
    let raw = "";
    req.on("data", (chunk) => (raw += chunk));
    req.on("end", () => {
      const body = JSON.parse(raw);
      const inputs = Array.isArray(body.input) ? body.input : [body.input];
      const embed = (text) => {
        const v = new Array(64).fill(0);
        for (const word of String(text).toLowerCase().match(/[a-z0-9]+/g) ?? []) {
          let h = 0;
          for (const ch of word) h = (h * 31 + ch.charCodeAt(0)) % 9973;
          v[h % 64] += 1;
        }
        const norm = Math.sqrt(v.reduce((a, x) => a + x * x, 0)) || 1;
        return v.map((x) => x / norm);
      };
      res.writeHead(200, { "content-type": "application/json" });
      res.end(JSON.stringify({ data: inputs.map((t, index) => ({ index, embedding: embed(t) })) }));
    });
    return;
  }
  if (req.method === "POST" && req.url === "/v1/chat/completions") {
    let raw = "";
    req.on("data", (chunk) => (raw += chunk));
    req.on("end", () => {
      const body = JSON.parse(raw);
      const lastMessage = body.messages[body.messages.length - 1];
      const last = lastMessage.content ?? "";
      const NL = String.fromCharCode(10);
      res.writeHead(200, { "content-type": "text/event-stream" });
      const exit = body.tools?.find((t) => t.function.name.startsWith("step__"));
      const said = /name is (\w+).*about (.+)/i.exec(last);
      if (exit && lastMessage.role === "user" && said) {
        // Workflow step exit with the details the caller gave.
        const args = { caller_name: said[1], reason: said[2] };
        const call = { index: 0, id: "call_step", function: { name: exit.function.name, arguments: JSON.stringify(args) } };
        res.write("data: " + JSON.stringify({ choices: [{ delta: { content: "Thank you. " } }] }) + NL + NL);
        res.write("data: " + JSON.stringify({ choices: [{ delta: { tool_calls: [call] } }] }) + NL + NL);
        res.write("data: " + JSON.stringify({ choices: [{ delta: {}, finish_reason: "tool_calls" }] }) + NL + NL);
        res.end("data: [DONE]" + NL + NL);
        return;
      }
      if (body.tools?.length && lastMessage.role === "user" && /order/i.test(last)) {
        const call = { index: 0, id: "call_e2e", function: { name: body.tools[0].function.name, arguments: JSON.stringify({ order_id: "A1" }) } };
        res.write("data: " + JSON.stringify({ choices: [{ delta: { content: "One moment. " } }] }) + NL + NL);
        res.write("data: " + JSON.stringify({ choices: [{ delta: { tool_calls: [call] } }] }) + NL + NL);
        res.write("data: " + JSON.stringify({ choices: [{ delta: {}, finish_reason: "tool_calls" }] }) + NL + NL);
        res.end("data: [DONE]" + NL + NL);
        return;
      }
      const pieces = lastMessage.role === "tool" ? ["Order status: ", last] : ["Happy to help. ", "You said: " + last];
      for (const piece of pieces) {
        res.write("data: " + JSON.stringify({ choices: [{ delta: { content: piece } }] }) + NL + NL);
      }
      const usage = { prompt_tokens: 120, completion_tokens: 9 };
      res.write("data: " + JSON.stringify({ choices: [{ delta: {}, finish_reason: "stop" }] }) + NL + NL);
      res.write("data: " + JSON.stringify({ choices: [], usage }) + NL + NL);
      res.end("data: [DONE]" + NL + NL);
    });
    return;
  }
  if (req.method === "GET" && req.url === "/v1/models") {
    res.writeHead(200, { "content-type": "application/json" });
    res.end(JSON.stringify({ data: [{ id: "e2e-model-large" }, { id: "e2e-model-small" }] }));
    return;
  }
  res.writeHead(404, { "content-type": "application/json" });
  res.end(JSON.stringify({ error: { message: "not found" } }));
}).listen(port, "127.0.0.1", () => console.log("mock openai listening on " + port));
