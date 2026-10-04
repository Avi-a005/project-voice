import { describe, expect, it } from "vitest";

import { toolsFromMetrics } from "@/components/agents/tool-calls";
import { applyWorkflowEvent } from "@/components/agents/voice-panel";
import {
  addNode,
  connect,
  edgeLabel,
  emptyWorkflow,
  exampleWorkflow,
  newNode,
  normalizeWorkflow,
  remove,
  workflowVariables,
} from "./workflow";

describe("workflow editing", () => {
  it("connects nodes with defaults that fit the source", () => {
    let graph = emptyWorkflow();
    const step = newNode(graph, "step", { x: 200, y: 0 });
    graph = addNode(graph, step);
    const decision = newNode(graph, "decision", { x: 400, y: 0 });
    graph = addNode(graph, decision);
    const endA = newNode(graph, "end", { x: 600, y: 0 });
    graph = addNode(graph, endA);
    const endB = newNode(graph, "end", { x: 600, y: 200 });
    graph = addNode(graph, endB);

    graph = connect(graph, "start", step.id);
    expect(connect(graph, "start", decision.id)).toBe(graph); // Start has one exit
    expect(connect(graph, step.id, "start")).toBe(graph); // nothing leads to Start
    expect(connect(graph, endA.id, step.id)).toBe(graph); // End has no exits
    graph = connect(graph, step.id, decision.id);
    graph = connect(graph, decision.id, endA.id);
    graph = connect(graph, decision.id, endB.id);
    const [first, second] = graph.edges.filter((e) => e.source === decision.id);
    expect(first?.condition).toBeNull(); // the first decision exit is "otherwise"
    expect(second?.condition).toEqual({ variable: "", operator: "equals", value: "" });
    expect(edgeLabel(graph, first!)).toBe("otherwise");
    expect(edgeLabel(graph, second!)).toBe("? equals ?");
  });

  it("tool exits default to success, then error", () => {
    let graph = emptyWorkflow();
    const tool = newNode(graph, "tool", { x: 0, y: 0 });
    graph = addNode(graph, tool);
    const a = newNode(graph, "end", { x: 0, y: 0 });
    graph = addNode(graph, a);
    const b = newNode(graph, "end", { x: 0, y: 0 });
    graph = addNode(graph, b);
    graph = connect(connect(graph, tool.id, a.id), tool.id, b.id);
    expect(graph.edges.map((e) => e.outcome)).toEqual(["success", "error"]);
  });

  it("removing a node removes its connections but never Start", () => {
    const graph = exampleWorkflow();
    const next = remove(graph, ["decision_1", "start"]);
    expect(next.nodes.some((n) => n.id === "start")).toBe(true);
    expect(next.nodes.some((n) => n.id === "decision_1")).toBe(false);
    expect(next.edges.some((e) => e.source === "decision_1" || e.target === "decision_1")).toBe(false);
  });

  it("lists variables from details, tool results and agent variables", () => {
    expect(workflowVariables(exampleWorkflow(), ["business_name"])).toEqual(["business_name", "caller_name", "phone", "reason"]);
  });

  it("fills defaults for drafts from the API", () => {
    const graph = normalizeWorkflow({ nodes: [{ id: "s", type: "step" }], edges: [{ id: "e", source: "a", target: "b" }] });
    expect(graph.enabled).toBe(false);
    expect(graph.nodes[0]).toMatchObject({ type: "step", instructions: "", extract: [], tools: [] });
    expect(graph.edges[0]).toMatchObject({ label: "", condition: null, outcome: null });
  });

  it("shows steps from metrics and voice events", () => {
    expect(toolsFromMetrics({ workflow: ["Get name"] })).toEqual([{ id: "step-0", name: "Get name", kind: "step" }]);
    const lines = applyWorkflowEvent([], ["Get reason"]);
    expect(lines[0]?.tool).toMatchObject({ name: "Get reason", kind: "step" });
  });
});
