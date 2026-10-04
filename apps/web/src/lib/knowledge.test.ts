import { describe, expect, it } from "vitest";

import { sourcesFromMetrics } from "@/components/agents/tool-calls";
import { formatSize } from "@/components/knowledge/documents-list";
import { addNode, emptyWorkflow, newNode, normalizeWorkflow, workflowVariables } from "./workflow";

describe("knowledge helpers", () => {
  it("formats document sizes", () => {
    expect(formatSize(512)).toBe("512 B");
    expect(formatSize(20_480)).toBe("20 KB");
    expect(formatSize(3_355_443)).toBe("3.2 MB");
  });

  it("reads sources from message metrics", () => {
    expect(sourcesFromMetrics({ sources: [{ title: "Handbook", heading: "Prices" }] })).toEqual([
      { title: "Handbook", heading: "Prices" },
    ]);
    expect(sourcesFromMetrics({})).toEqual([]);
  });

  it("supports knowledge nodes in workflows", () => {
    let graph = emptyWorkflow();
    const node = newNode(graph, "knowledge", { x: 0, y: 0 });
    expect(node).toMatchObject({ type: "knowledge", query: "", top_k: 3, result_variable: "knowledge" });
    graph = addNode(graph, node);
    expect(workflowVariables(graph, [])).toEqual(["knowledge"]);
    const loaded = normalizeWorkflow({ nodes: [{ id: "k", type: "knowledge", query: "prices" }] });
    expect(loaded.nodes[0]).toMatchObject({ type: "knowledge", query: "prices", top_k: 3 });
  });
});
