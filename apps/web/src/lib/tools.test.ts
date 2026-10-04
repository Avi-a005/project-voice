import { describe, expect, it } from "vitest";

import { toolsFromMetrics } from "@/components/agents/tool-calls";
import { applyToolEvent, type Line } from "@/components/agents/voice-panel";
import { withPathParams } from "@/components/tools/http-tool-dialog";
import { mcpEndpoint } from "@/components/tools/mcp-tool-dialog";
import { EMPTY_SECRETS, secretChanges } from "@/components/tools/secret-headers-field";
import { exampleArguments, parseHeaders, rowsFromSchema, schemaFromRows, urlPlaceholders } from "./tools";

describe("tool schemas", () => {
  it("round-trips simple parameter rows", () => {
    const rows = [
      { name: "order_id", type: "string" as const, description: "Order number", required: true },
      { name: "limit", type: "integer" as const, description: "", required: false },
    ];
    const schema = schemaFromRows(rows);
    expect(schema).toEqual({
      type: "object",
      properties: { order_id: { type: "string", description: "Order number" }, limit: { type: "integer" } },
      required: ["order_id"],
    });
    expect(rowsFromSchema(schema)).toEqual(rows);
  });

  it("refuses schemas the simple editor cannot show", () => {
    expect(rowsFromSchema({ type: "object", properties: { a: { type: "array" } } })).toBeNull();
    expect(rowsFromSchema({ type: "object", properties: {}, additionalProperties: false })).toBeNull();
    expect(rowsFromSchema({ type: "object", properties: { a: { type: "string", enum: ["x"] } } })).toBeNull();
  });

  it("finds URL placeholders and makes them required parameters", () => {
    expect(urlPlaceholders("https://api.example.com/orders/{order_id}/items/{item}")).toEqual(["order_id", "item"]);
    const rows = withPathParams([{ name: "order_id", type: "string", description: "", required: false }], [
      "order_id",
      "item",
    ]);
    expect(rows.map((r) => [r.name, r.required])).toEqual([
      ["order_id", true],
      ["item", true],
    ]);
  });

  it("builds example arguments from a schema", () => {
    const schema = { type: "object", properties: { q: { type: "string" }, n: { type: "integer" }, ok: { type: "boolean" } } };
    expect(exampleArguments(schema)).toEqual({ q: "", n: 0, ok: false });
  });
});

describe("headers", () => {
  it("parses one header per line", () => {
    expect(parseHeaders("X-Api-Version: 2\n\nAccept:  application/json")).toEqual({
      headers: { "X-Api-Version": "2", Accept: "application/json" },
      error: null,
    });
    expect(parseHeaders("not a header").error).toMatch(/one header per line/);
  });

  it("turns secret edits into API changes", () => {
    expect(secretChanges(EMPTY_SECRETS)).toEqual({});
    expect(
      secretChanges({
        added: [
          { name: " Authorization ", value: "Bearer x" },
          { name: "X-Empty", value: "" },
        ],
        removed: ["X-Old"],
      }),
    ).toEqual({ "X-Old": null, Authorization: "Bearer x" });
  });
});

describe("tool activity", () => {
  it("reads tool calls from message metrics", () => {
    expect(toolsFromMetrics({ tools: [{ id: "c1", name: "lookup", status: "ok", duration_ms: 12 }] })).toEqual([
      { id: "c1", name: "lookup", status: "ok", duration_ms: 12 },
    ]);
    expect(toolsFromMetrics({})).toEqual([]);
  });

  it("tracks voice tool calls in the transcript", () => {
    let lines: Line[] = [{ role: "agent", text: "One moment." }];
    lines = applyToolEvent(lines, { type: "tool_call", name: "lookup" });
    expect(lines[1]?.tool).toEqual({ id: "tool-1", name: "lookup" });
    lines = applyToolEvent(lines, { type: "tool_result", name: "lookup", status: "ok", duration_ms: 80 });
    expect(lines[1]?.tool?.status).toBe("ok");
    expect(lines[1]?.tool?.duration_ms).toBe(80);
  });
});

describe("mcp servers", () => {
  it("identifies a server by its transport and address", () => {
    expect(mcpEndpoint("http", " https://mcp.example.com/mcp ", "")).toBe("https://mcp.example.com/mcp");
    expect(mcpEndpoint("stdio", "https://ignored", "time")).toBe("stdio:time");
  });
});
