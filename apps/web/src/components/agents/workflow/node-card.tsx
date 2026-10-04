"use client";

import { Handle, Position, type Node, type NodeProps } from "@xyflow/react";
import { AlertTriangle, BookOpen, Flag, GitBranch, MessageSquare, Play, Wrench } from "lucide-react";

import { cn } from "@/lib/utils";
import { NODE_LABEL, type WorkflowNode } from "@/lib/workflow";

export interface NodeCardData extends Record<string, unknown> {
  node: WorkflowNode;
  errors: number;
  current: boolean;
}

const ICON = {
  start: Play,
  step: MessageSquare,
  decision: GitBranch,
  tool: Wrench,
  knowledge: BookOpen,
  end: Flag,
} as const;
const TONE = {
  start: "border-l-success",
  step: "border-l-signal",
  decision: "border-l-[#6b6bd6]",
  tool: "border-l-[#2f8fb8]",
  knowledge: "border-l-[#3c9a6d]",
  end: "border-l-text-muted",
} as const;

function summary(node: WorkflowNode): string {
  switch (node.type) {
    case "step":
      return node.extract.length ? "Collects " + node.extract.map((f) => f.name).join(", ") : node.instructions.slice(0, 60);
    case "tool":
      return node.function ? node.function + " -> " + node.result_variable : "Choose a tool";
    case "knowledge":
      return node.query ? "Looks up: " + node.query.slice(0, 50) : "Set what to look up";
    case "end":
      return node.message ? node.message.slice(0, 60) : "Ends the conversation";
    case "decision":
      return "First matching rule wins";
    default:
      return "Conversation begins";
  }
}

/** One workflow node on the canvas. */
export function NodeCard({ data, selected }: NodeProps<Node<NodeCardData>>) {
  const { node, errors, current } = data;
  const Icon = ICON[node.type];
  return (
    <div
      className={cn(
        "w-56 rounded-md border border-l-4 bg-surface px-3 py-2 text-left shadow-card",
        TONE[node.type],
        selected ? "border-signal ring-2 ring-signal/25" : "border-border",
        current && "ring-2 ring-success/40",
      )}
    >
      {node.type !== "start" ? <Handle type="target" position={Position.Left} /> : null}
      <div className="flex items-center gap-1.5">
        <Icon className="size-3.5 text-muted" aria-hidden />
        <span className="text-[11px] font-semibold uppercase tracking-wide text-subtle">{NODE_LABEL[node.type]}</span>
        {errors ? (
          <span className="ml-auto flex items-center gap-0.5 text-[11px] text-danger" title="Has problems">
            <AlertTriangle className="size-3" aria-hidden /> {errors}
          </span>
        ) : null}
      </div>
      <p className="mt-0.5 truncate text-[13px] font-medium">{node.name || NODE_LABEL[node.type]}</p>
      <p className="truncate text-[11px] text-muted">{summary(node)}</p>
      {node.type !== "end" ? <Handle type="source" position={Position.Right} /> : null}
    </div>
  );
}

export const NODE_TYPES = { workflow: NodeCard };
