import { describe, expect, it } from "vitest";

import { metricsLine } from "@/components/agents/playground";
import { normalizeConfig, sameConfig } from "./agent-config";
import { readEvents } from "./chat-stream";

function streamOf(chunks: string[]): ReadableStream<Uint8Array> {
  const encoder = new TextEncoder();
  return new ReadableStream({
    start(controller) {
      for (const c of chunks) controller.enqueue(encoder.encode(c));
      controller.close();
    },
  });
}

async function collect(chunks: string[]) {
  const out = [];
  for await (const e of readEvents(streamOf(chunks))) out.push(e);
  return out;
}

describe("readEvents", () => {
  const raw =
    'event: delta\ndata: {"text":"Hel"}\n\nevent: delta\ndata: {"text":"lo"}\n\n' +
    'event: done\ndata: {"message":{"id":"m1"}}\n\n';

  it("parses whole events", async () => {
    const events = await collect([raw]);
    expect(events.map((e) => e.event)).toEqual(["delta", "delta", "done"]);
    expect(events[0]?.data).toEqual({ text: "Hel" });
  });

  it.each([1, 3, 7, 16])("handles chunks split every %i characters", async (size) => {
    const chunks: string[] = [];
    for (let i = 0; i < raw.length; i += size) chunks.push(raw.slice(i, i + size));
    const events = await collect(chunks);
    expect(events.filter((e) => e.event === "delta").map((e) => (e.data as { text: string }).text).join("")).toBe(
      "Hello",
    );
  });
});

describe("agent config helpers", () => {
  it("fills every default", () => {
    const config = normalizeConfig({ llm: { model: "llama3.1:8b" } } as never);
    expect(config.llm).toEqual({ credential_id: null, model: "llama3.1:8b", temperature: 0.6, max_tokens: 300 });
    expect(config.instructions.role).toBe("");
    expect(config.variables).toEqual([]);
  });

  it("detects changes", () => {
    const a = normalizeConfig(undefined);
    const b = normalizeConfig(undefined);
    expect(sameConfig(a, b)).toBe(true);
    b.instructions.goal = "Help";
    expect(sameConfig(a, b)).toBe(false);
  });
});

describe("metricsLine", () => {
  it("formats latency and tokens", () => {
    expect(metricsLine({ ttft_ms: 228, total_ms: 900, output_tokens: 12, model: "qwen3:4b-instruct" })).toEqual([
      "first word 228 ms",
      "total 900 ms",
      "12 tokens",
      "qwen3:4b-instruct",
    ]);
    expect(metricsLine({ kind: "greeting" })).toEqual([]);
  });
});
