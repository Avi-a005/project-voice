/** Workflow graph editing helpers (pure; React Flow mapping lives in the panel). */

export type NodeType = "start" | "step" | "decision" | "tool" | "knowledge" | "end";
export type Operator = "equals" | "not_equals" | "contains" | "exists" | "not_exists" | "greater_than" | "less_than";

export interface Position {
  x: number;
  y: number;
}

export interface ExtractField {
  name: string;
  type: "string" | "number" | "boolean";
  description: string;
  required: boolean;
}

interface BaseNode {
  id: string;
  name: string;
  position: Position;
}

export interface StartNode extends BaseNode {
  type: "start";
}
export interface StepNode extends BaseNode {
  type: "step";
  instructions: string;
  extract: ExtractField[];
  tools: string[];
}
export interface DecisionNode extends BaseNode {
  type: "decision";
}
export interface ToolNode extends BaseNode {
  type: "tool";
  tool_id: string | null;
  function: string;
  arguments: Record<string, string>;
  result_variable: string;
}
export interface KnowledgeNode extends BaseNode {
  type: "knowledge";
  query: string;
  top_k: number;
  result_variable: string;
}
export interface EndNode extends BaseNode {
  type: "end";
  message: string;
}
export type WorkflowNode = StartNode | StepNode | DecisionNode | ToolNode | KnowledgeNode | EndNode;

export interface Condition {
  variable: string;
  operator: Operator;
  value: string;
}

export interface WorkflowEdge {
  id: string;
  source: string;
  target: string;
  label: string;
  condition: Condition | null;
  outcome: "success" | "error" | null;
}

export interface Workflow {
  enabled: boolean;
  /** Ask the model before each reply whether a step exit is satisfied. */
  check_steps: boolean;
  nodes: WorkflowNode[];
  edges: WorkflowEdge[];
}

export const OPERATORS: [Operator, string][] = [
  ["equals", "equals"],
  ["not_equals", "is not"],
  ["contains", "contains"],
  ["exists", "is set"],
  ["not_exists", "is empty"],
  ["greater_than", "is more than"],
  ["less_than", "is less than"],
];

export const NODE_LABEL: Record<NodeType, string> = {
  start: "Start",
  step: "Step",
  decision: "Decision",
  tool: "Tool",
  knowledge: "Knowledge",
  end: "End",
};

/** Fills defaults so the editor can rely on every field (the API omits none, but drafts may). */
export function normalizeWorkflow(raw: unknown): Workflow {
  const w = (raw ?? {}) as Partial<Workflow> & { nodes?: Partial<WorkflowNode>[]; edges?: Partial<WorkflowEdge>[] };
  const nodes = (w.nodes ?? []).map((n): WorkflowNode => {
    const base = { id: String(n.id), name: n.name ?? "", position: n.position ?? { x: 0, y: 0 } };
    const any = n as unknown as Record<string, unknown>;
    switch (n.type) {
      case "step":
        return {
          ...base,
          type: "step",
          instructions: (any.instructions as string) ?? "",
          extract: ((any.extract as ExtractField[]) ?? []).map((f) => ({
            name: f.name,
            type: f.type ?? "string",
            description: f.description ?? "",
            required: f.required ?? true,
          })),
          tools: (any.tools as string[]) ?? [],
        };
      case "decision":
        return { ...base, type: "decision" };
      case "tool":
        return {
          ...base,
          type: "tool",
          tool_id: (any.tool_id as string | null) ?? null,
          function: (any.function as string) ?? "",
          arguments: (any.arguments as Record<string, string>) ?? {},
          result_variable: (any.result_variable as string) ?? "tool_result",
        };
      case "knowledge":
        return {
          ...base,
          type: "knowledge",
          query: (any.query as string) ?? "",
          top_k: (any.top_k as number) ?? 3,
          result_variable: (any.result_variable as string) ?? "knowledge",
        };
      case "end":
        return { ...base, type: "end", message: (any.message as string) ?? "" };
      default:
        return { ...base, type: "start" };
    }
  });
  const edges = (w.edges ?? []).map((e) => ({
    id: String(e.id),
    source: String(e.source),
    target: String(e.target),
    label: e.label ?? "",
    condition: e.condition ?? null,
    outcome: e.outcome ?? null,
  }));
  return { enabled: Boolean(w.enabled), check_steps: w.check_steps ?? true, nodes, edges };
}

function nextId(graph: Workflow, prefix: string): string {
  const taken = new Set([...graph.nodes.map((n) => n.id), ...graph.edges.map((e) => e.id)]);
  let i = 1;
  while (taken.has(prefix + i)) i += 1;
  return prefix + i;
}

export function newNode(graph: Workflow, type: Exclude<NodeType, "start">, position: Position): WorkflowNode {
  const id = nextId(graph, type + "_");
  const base = { id, position };
  switch (type) {
    case "step":
      return { ...base, type, name: "New step", instructions: "", extract: [], tools: [] };
    case "decision":
      return { ...base, type, name: "Decision" };
    case "tool":
      return { ...base, type, name: "Call tool", tool_id: null, function: "", arguments: {}, result_variable: "tool_result" };
    case "knowledge":
      return { ...base, type, name: "Look up", query: "", top_k: 3, result_variable: "knowledge" };
    case "end":
      return { ...base, type, name: "End", message: "" };
  }
}

export function addNode(graph: Workflow, node: WorkflowNode): Workflow {
  return { ...graph, nodes: [...graph.nodes, node] };
}

/** Connects two nodes with defaults that fit the source type. */
export function connect(graph: Workflow, source: string, target: string): Workflow {
  const from = graph.nodes.find((n) => n.id === source);
  if (!from || source === target || from.type === "end") return graph;
  const to = graph.nodes.find((n) => n.id === target);
  if (!to || to.type === "start") return graph;
  if (graph.edges.some((e) => e.source === source && e.target === target)) return graph;
  const existing = graph.edges.filter((e) => e.source === source);
  if (from.type === "start" && existing.length) return graph;
  let condition: Condition | null = null;
  let outcome: WorkflowEdge["outcome"] = null;
  if (from.type === "decision" && existing.some((e) => e.condition === null)) {
    condition = { variable: "", operator: "equals", value: "" };
  }
  if (from.type === "tool") outcome = existing.some((e) => e.outcome === "success") ? "error" : "success";
  const edge: WorkflowEdge = { id: nextId(graph, "e_"), source, target, label: "", condition, outcome };
  return { ...graph, edges: [...graph.edges, edge] };
}

export function updateNode(graph: Workflow, id: string, patch: Partial<WorkflowNode>): Workflow {
  return { ...graph, nodes: graph.nodes.map((n) => (n.id === id ? ({ ...n, ...patch } as WorkflowNode) : n)) };
}

export function updateEdge(graph: Workflow, id: string, patch: Partial<WorkflowEdge>): Workflow {
  return { ...graph, edges: graph.edges.map((e) => (e.id === id ? { ...e, ...patch } : e)) };
}

/** Removes nodes (never Start) and edges, and any edge left dangling. */
export function remove(graph: Workflow, nodeIds: string[], edgeIds: string[] = []): Workflow {
  const dropNodes = new Set(nodeIds.filter((id) => graph.nodes.find((n) => n.id === id)?.type !== "start"));
  const dropEdges = new Set(edgeIds);
  return {
    ...graph,
    nodes: graph.nodes.filter((n) => !dropNodes.has(n.id)),
    edges: graph.edges.filter((e) => !dropEdges.has(e.id) && !dropNodes.has(e.source) && !dropNodes.has(e.target)),
  };
}

export function edgeLabel(graph: Workflow, edge: WorkflowEdge): string {
  const source = graph.nodes.find((n) => n.id === edge.source);
  if (source?.type === "decision") {
    if (!edge.condition) return "otherwise";
    const op = OPERATORS.find(([key]) => key === edge.condition?.operator)?.[1] ?? edge.condition.operator;
    const needsValue = !["exists", "not_exists"].includes(edge.condition.operator);
    return (edge.condition.variable || "?") + " " + op + (needsValue ? " " + (edge.condition.value || "?") : "");
  }
  if (source?.type === "tool") return edge.outcome ?? "always";
  return edge.label;
}

/** Variable names available to conditions and templates. */
export function workflowVariables(graph: Workflow, agentVariables: string[]): string[] {
  const names = new Set(agentVariables);
  for (const node of graph.nodes) {
    if (node.type === "step") node.extract.forEach((f) => f.name && names.add(f.name));
    if ((node.type === "tool" || node.type === "knowledge") && node.result_variable) names.add(node.result_variable);
  }
  return [...names].sort();
}

/** A small working example: greet, collect name and reason, branch, close. */
export function exampleWorkflow(): Workflow {
  return {
    enabled: true,
    check_steps: true,
    nodes: [
      { id: "start", type: "start", name: "Start", position: { x: 0, y: 110 } },
      {
        id: "step_1",
        type: "step",
        name: "Get name and reason",
        position: { x: 200, y: 100 },
        instructions: "Greet the caller warmly. Ask for their first name and why they are calling.",
        extract: [
          { name: "caller_name", type: "string", description: "Caller first name", required: true },
          { name: "reason", type: "string", description: "Why they are calling, in a few words", required: true },
        ],
        tools: [],
      },
      { id: "decision_1", type: "decision", name: "Urgent?", position: { x: 470, y: 100 } },
      {
        id: "step_2",
        type: "step",
        name: "Take a message",
        position: { x: 740, y: 0 },
        instructions: "Ask {{caller_name}} for a phone number so the team can call back today.",
        extract: [{ name: "phone", type: "string", description: "Callback phone number", required: true }],
        tools: [],
      },
      { id: "end_1", type: "end", name: "Callback promised", position: { x: 1010, y: 0 }, message: "Thanks {{caller_name}}. Someone will call you back today. Goodbye!" },
      { id: "end_2", type: "end", name: "Wrap up", position: { x: 740, y: 200 }, message: "Thanks {{caller_name}}, we have noted that. Have a great day!" },
    ],
    edges: [
      { id: "e_1", source: "start", target: "step_1", label: "", condition: null, outcome: null },
      { id: "e_2", source: "step_1", target: "decision_1", label: "Caller gave their name and reason", condition: null, outcome: null },
      { id: "e_3", source: "decision_1", target: "step_2", label: "", condition: { variable: "reason", operator: "contains", value: "urgent" }, outcome: null },
      { id: "e_4", source: "decision_1", target: "end_2", label: "", condition: null, outcome: null },
      { id: "e_5", source: "step_2", target: "end_1", label: "Caller gave a phone number", condition: null, outcome: null },
    ],
  };
}

export function emptyWorkflow(): Workflow {
  return {
    enabled: false,
    check_steps: true,
    nodes: [{ id: "start", type: "start", name: "Start", position: { x: 0, y: 120 } }],
    edges: [],
  };
}
