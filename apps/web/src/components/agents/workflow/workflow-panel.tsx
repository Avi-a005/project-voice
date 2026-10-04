"use client";

import "@xyflow/react/dist/style.css";

import {
  Background,
  Controls,
  MarkerType,
  ReactFlow,
  type Connection,
  type Edge,
  type EdgeChange,
  type Node,
  type NodeChange,
} from "@xyflow/react";
import {
  AlertTriangle,
  BookOpen,
  CheckCircle2,
  Flag,
  GitBranch,
  Maximize2,
  MessageSquare,
  Minimize2,
  Sparkles,
  Wrench,
} from "lucide-react";
import { useEffect, useMemo, useState } from "react";

import { Button } from "@/components/ui/button";
import { Card } from "@/components/ui/card";
import type { EditableConfig } from "@/lib/agent-config";
import { useWorkflowIssues } from "@/lib/agent-queries";
import { useTools } from "@/lib/tool-queries";
import { cn } from "@/lib/utils";
import {
  addNode,
  connect,
  edgeLabel,
  exampleWorkflow,
  newNode,
  remove,
  updateNode,
  workflowVariables,
  type NodeType,
  type Workflow,
} from "@/lib/workflow";
import { WorkflowInsights } from "./insights";
import { Inspector, type Selection } from "./inspector";
import { NODE_TYPES, type NodeCardData } from "./node-card";

const ADD: [Exclude<NodeType, "start">, string, typeof MessageSquare][] = [
  ["step", "Step", MessageSquare],
  ["decision", "Decision", GitBranch],
  ["tool", "Tool", Wrench],
  ["knowledge", "Knowledge", BookOpen],
  ["end", "End", Flag],
];

export function WorkflowPanel({
  agentId,
  config,
  onChange,
  disabled,
}: {
  agentId: string;
  config: EditableConfig;
  onChange: (config: EditableConfig) => void;
  disabled: boolean;
}) {
  const graph = config.workflow;
  const set = (workflow: Workflow) => onChange({ ...config, workflow });
  const [selection, setSelection] = useState<Selection>(null);
  const [expanded, setExpanded] = useState(false);
  // Remounting the canvas re-runs fitView once the nodes are measured.
  const [layoutKey, setLayoutKey] = useState(0);
  const refit = () => setLayoutKey((k) => k + 1);

  useEffect(() => {
    if (!expanded) return;
    const onKey = (e: KeyboardEvent) => e.key === "Escape" && setExpanded(false);
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [expanded]);
  const tools = useTools();
  const agentTools = (tools.data ?? []).filter((t) => config.tools.includes(t.id));
  const issues = useWorkflowIssues(agentId, graph, graph.nodes.length > 0);
  const problems = issues.data ?? [];
  const errors = problems.filter((i) => i.level === "error");
  const variables = workflowVariables(graph, config.variables.map((v) => v.name));

  const nodes: Node<NodeCardData>[] = useMemo(
    () =>
      graph.nodes.map((n) => ({
        id: n.id,
        type: "workflow",
        position: n.position,
        deletable: !disabled && n.type !== "start",
        selected: selection?.kind === "node" && selection.id === n.id,
        data: { node: n, errors: errors.filter((i) => i.node_id === n.id).length, current: false },
      })),
    [graph.nodes, selection, errors, disabled],
  );
  const edges: Edge[] = useMemo(
    () =>
      graph.edges.map((e) => ({
        id: e.id,
        source: e.source,
        target: e.target,
        label: edgeLabel(graph, e) || undefined,
        selected: selection?.kind === "edge" && selection.id === e.id,
        deletable: !disabled,
        markerEnd: { type: MarkerType.ArrowClosed },
        style: errors.some((i) => i.edge_id === e.id) ? { stroke: "var(--danger)" } : undefined,
      })),
    [graph, selection, errors, disabled],
  );

  function onNodesChange(changes: NodeChange<Node<NodeCardData>>[]) {
    let next = graph;
    const removed: string[] = [];
    for (const change of changes) {
      if (change.type === "position" && change.position && !disabled) {
        next = updateNode(next, change.id, { position: change.position });
      } else if (change.type === "remove") {
        removed.push(change.id);
      } else if (change.type === "select" && change.selected) {
        setSelection({ kind: "node", id: change.id });
      }
    }
    if (removed.length) {
      next = remove(next, removed);
      setSelection(null);
    }
    if (next !== graph) set(next);
  }

  function onEdgesChange(changes: EdgeChange[]) {
    const removed = changes.filter((c) => c.type === "remove").map((c) => c.id);
    const picked = changes.find((c) => c.type === "select" && c.selected);
    if (picked && picked.type === "select") setSelection({ kind: "edge", id: picked.id });
    if (removed.length && !disabled) {
      set(remove(graph, [], removed));
      setSelection(null);
    }
  }

  function onConnect(connection: Connection) {
    if (disabled || !connection.source || !connection.target) return;
    const next = connect(graph, connection.source, connection.target);
    if (next !== graph) {
      set(next);
      const created = next.edges[next.edges.length - 1];
      if (created) setSelection({ kind: "edge", id: created.id });
    }
  }

  function add(type: Exclude<NodeType, "start">) {
    const right = Math.max(0, ...graph.nodes.map((n) => n.position.x));
    const node = newNode(graph, type, { x: right + 260, y: 80 + (graph.nodes.length % 4) * 40 });
    set(addNode(graph, node));
    setSelection({ kind: "node", id: node.id });
  }

  const empty = graph.nodes.length <= 1 && graph.edges.length === 0;
  return (
    <div
      className={cn("flex flex-col gap-3", expanded && "fixed inset-0 z-40 overflow-y-auto bg-bg p-4")}
      role={expanded ? "dialog" : undefined}
      aria-label={expanded ? "Workflow editor" : undefined}
    >
      <div className="flex flex-wrap items-center gap-2">
        <label className="mr-auto flex items-center gap-2 text-[13px] font-medium">
          <input
            type="checkbox"
            disabled={disabled || graph.nodes.length === 0}
            checked={graph.enabled}
            onChange={(e) => set({ ...graph, enabled: e.target.checked })}
          />
          Use this workflow in conversations
        </label>
        <label
          className="flex items-center gap-2 text-[12px] text-muted"
          title="Before each reply, one short model call checks whether the caller already satisfied a step exit. Much more reliable with small local models; adds that call to every turn (about 1 s on a local 4B model)."
        >
          <input
            type="checkbox"
            disabled={disabled}
            checked={graph.check_steps}
            onChange={(e) => set({ ...graph, check_steps: e.target.checked })}
          />
          Check steps before each reply
        </label>
        {ADD.map(([type, label, Icon]) => (
          <Button key={type} type="button" variant="secondary" size="sm" disabled={disabled} onClick={() => add(type)}>
            <Icon /> {label}
          </Button>
        ))}
        <Button
          type="button"
          variant="ghost"
          size="icon"
          aria-label={expanded ? "Exit full screen" : "Full screen"}
          onClick={() => {
            setExpanded((v) => !v);
            refit();
          }}
        >
          {expanded ? <Minimize2 /> : <Maximize2 />}
        </Button>
      </div>
      {graph.nodes.length === 0 || empty ? (
        <Card className="flex flex-wrap items-center gap-3 px-4 py-3 text-[13px]">
          <Sparkles className="size-4 text-signal" aria-hidden />
          <span className="flex-1 text-muted">
            Workflows guide the agent step by step: collect details, branch on them, call tools, and end the call.
          </span>
          <Button
            type="button"
            size="sm"
            disabled={disabled}
            onClick={() => {
              set(exampleWorkflow());
              setSelection(null);
              refit();
            }}
          >
            Load an example
          </Button>
        </Card>
      ) : null}
      <div className={cn("grid gap-3", expanded ? "grid-cols-[minmax(0,1fr)_340px]" : "2xl:grid-cols-[minmax(0,1fr)_300px]")}>
        <div
          className={cn("overflow-hidden rounded-lg border border-border", expanded ? "h-[calc(100dvh-9rem)]" : "h-[520px]")}
          aria-label="Workflow canvas"
        >
          <ReactFlow
            key={layoutKey}
            nodes={nodes}
            edges={edges}
            nodeTypes={NODE_TYPES}
            onNodesChange={onNodesChange}
            onEdgesChange={onEdgesChange}
            onConnect={onConnect}
            onPaneClick={() => setSelection(null)}
            nodesDraggable={!disabled}
            nodesConnectable={!disabled}
            deleteKeyCode={disabled ? null : ["Backspace", "Delete"]}
            fitView
            fitViewOptions={{ padding: 0.15, minZoom: 0.2 }}
            minZoom={0.2}
            proOptions={{ hideAttribution: true }}
          >
            <Background gap={20} size={1} />
            <Controls showInteractive={false} />
          </ReactFlow>
        </div>
        <Card className={cn("overflow-y-auto p-4", expanded ? "h-[calc(100dvh-9rem)]" : "2xl:max-h-[520px]")}>
          <Inspector
            graph={graph}
            selection={selection}
            onChange={set}
            onClear={() => setSelection(null)}
            tools={agentTools}
            variables={variables}
            disabled={disabled}
          />
        </Card>
      </div>
      <section aria-label="Workflow checks" className="flex flex-col gap-1">
        {graph.nodes.length === 0 ? null : problems.length === 0 ? (
          <p className="flex items-center gap-1.5 text-[12px] text-success">
            <CheckCircle2 className="size-3.5" aria-hidden /> No problems found.
          </p>
        ) : (
          problems.map((issue, index) => (
            <button
              key={index}
              type="button"
              className={cn(
                "flex items-center gap-1.5 text-left text-[12px] hover:underline",
                issue.level === "error" ? "text-danger" : "text-muted",
              )}
              onClick={() =>
                issue.node_id
                  ? setSelection({ kind: "node", id: issue.node_id })
                  : issue.edge_id
                    ? setSelection({ kind: "edge", id: issue.edge_id })
                    : undefined
              }
            >
              <AlertTriangle className="size-3.5 shrink-0" aria-hidden />
              {(issue.level === "error" ? "Error: " : "Warning: ") + issue.message}
            </button>
          ))
        )}
        {graph.enabled && errors.length ? (
          <p className="text-[12px] text-danger">Fix the errors before chatting with or publishing this agent.</p>
        ) : null}
      </section>
      {graph.nodes.length > 1 && !expanded ? <WorkflowInsights agentId={agentId} graph={graph} /> : null}
    </div>
  );
}
