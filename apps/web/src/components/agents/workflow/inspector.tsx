"use client";

import { Trash2 } from "lucide-react";

import { Button } from "@/components/ui/button";
import { Field } from "@/components/ui/field";
import { Input, Select } from "@/components/ui/input";
import { Textarea } from "@/components/ui/textarea";
import type { Tool } from "@/lib/api/client";
import {
  NODE_LABEL,
  OPERATORS,
  remove,
  updateEdge,
  updateNode,
  type Operator,
  type ToolNode,
  type Workflow,
  type WorkflowEdge,
  type WorkflowNode,
} from "@/lib/workflow";
import { StepFields } from "./step-fields";

export type Selection = { kind: "node" | "edge"; id: string } | null;

function ToolFields({
  node,
  onChange,
  tools,
  disabled,
}: {
  node: ToolNode;
  onChange: (patch: Partial<ToolNode>) => void;
  tools: Tool[];
  disabled: boolean;
}) {
  const tool = tools.find((t) => t.id === node.tool_id);
  const fn = tool?.functions.find((f) => f.name === node.function);
  const params = Object.keys(((fn?.parameters ?? {}) as { properties?: Record<string, unknown> }).properties ?? {});
  return (
    <>
      <Field label="Tool" htmlFor="wf-tool" hint={tools.length ? undefined : "Attach tools on the Tools tab first."}>
        <Select
          id="wf-tool"
          disabled={disabled}
          value={node.tool_id ?? ""}
          onChange={(e) => {
            const picked = tools.find((t) => t.id === e.target.value);
            onChange({ tool_id: e.target.value || null, function: picked?.functions[0]?.name ?? "", arguments: {} });
          }}
        >
          <option value="">Choose a tool</option>
          {tools.map((t) => (
            <option key={t.id} value={t.id}>
              {t.name}
            </option>
          ))}
        </Select>
      </Field>
      {tool && tool.functions.length > 1 ? (
        <Field label="Function" htmlFor="wf-function">
          <Select id="wf-function" disabled={disabled} value={node.function} onChange={(e) => onChange({ function: e.target.value })}>
            {tool.functions.map((f) => (
              <option key={f.name} value={f.name}>
                {f.name}
              </option>
            ))}
          </Select>
        </Field>
      ) : null}
      {params.length ? (
        <div className="flex flex-col gap-1">
          <span className="text-[13px] font-medium">Arguments</span>
          <p className="text-[12px] text-muted">Fixed values or {"{{variable}}"} from collected details.</p>
          {params.map((name) => (
            <label key={name} className="grid grid-cols-[110px_1fr] items-center gap-2 text-[12px]">
              <span className="truncate font-mono">{name}</span>
              <Input
                aria-label={"Argument " + name}
                className="font-mono"
                disabled={disabled}
                value={node.arguments[name] ?? ""}
                onChange={(e) => onChange({ arguments: { ...node.arguments, [name]: e.target.value } })}
              />
            </label>
          ))}
        </div>
      ) : null}
      <Field label="Save the result as" htmlFor="wf-result" hint="Use it in later steps as {{name}} or in decisions.">
        <Input
          id="wf-result"
          className="font-mono"
          disabled={disabled}
          value={node.result_variable}
          onChange={(e) => onChange({ result_variable: e.target.value.toLowerCase().replace(/[^a-z0-9_]/g, "_") })}
        />
      </Field>
    </>
  );
}

function EdgeFields({
  graph,
  edge,
  onChange,
  variables,
  disabled,
}: {
  graph: Workflow;
  edge: WorkflowEdge;
  onChange: (patch: Partial<WorkflowEdge>) => void;
  variables: string[];
  disabled: boolean;
}) {
  const source = graph.nodes.find((n) => n.id === edge.source);
  const target = graph.nodes.find((n) => n.id === edge.target);
  const route = (source?.name || source?.type) + " to " + (target?.name || target?.type);
  if (source?.type === "step") {
    return (
      <Field label="Take this exit when" htmlFor="wf-edge-label" hint={"The model reads this to decide. " + route}>
        <Input
          id="wf-edge-label"
          maxLength={200}
          disabled={disabled}
          placeholder="e.g. The caller gave their name"
          value={edge.label}
          onChange={(e) => onChange({ label: e.target.value })}
        />
      </Field>
    );
  }
  if (source?.type === "tool") {
    return (
      <Field label="Follow when the tool" htmlFor="wf-edge-outcome" hint={route}>
        <Select
          id="wf-edge-outcome"
          disabled={disabled}
          value={edge.outcome ?? "always"}
          onChange={(e) => onChange({ outcome: e.target.value === "always" ? null : (e.target.value as "success" | "error") })}
        >
          <option value="success">succeeds</option>
          <option value="error">fails</option>
          <option value="always">always</option>
        </Select>
      </Field>
    );
  }
  if (source?.type === "decision") {
    const condition = edge.condition;
    return (
      <div className="flex flex-col gap-2">
        <p className="text-[12px] text-muted">{route}. Rules are checked in order; the otherwise exit catches the rest.</p>
        <label className="flex items-center gap-2 text-[13px]">
          <input
            type="checkbox"
            disabled={disabled}
            checked={condition === null}
            onChange={(e) => onChange({ condition: e.target.checked ? null : { variable: "", operator: "equals", value: "" } })}
          />
          Otherwise (no rule)
        </label>
        {condition ? (
          <div className="grid gap-2">
            <Input
              aria-label="Variable"
              list="wf-variables"
              className="font-mono"
              placeholder="variable"
              disabled={disabled}
              value={condition.variable}
              onChange={(e) => onChange({ condition: { ...condition, variable: e.target.value } })}
            />
            <datalist id="wf-variables">
              {variables.map((v) => (
                <option key={v} value={v} />
              ))}
            </datalist>
            <Select
              aria-label="Operator"
              disabled={disabled}
              value={condition.operator}
              onChange={(e) => onChange({ condition: { ...condition, operator: e.target.value as Operator } })}
            >
              {OPERATORS.map(([key, label]) => (
                <option key={key} value={key}>
                  {label}
                </option>
              ))}
            </Select>
            {!["exists", "not_exists"].includes(condition.operator) ? (
              <Input
                aria-label="Value"
                disabled={disabled}
                value={condition.value}
                onChange={(e) => onChange({ condition: { ...condition, value: e.target.value } })}
              />
            ) : null}
          </div>
        ) : null}
      </div>
    );
  }
  return <p className="text-[12px] text-muted">{route}</p>;
}

/** Edits the selected node or connection. */
export function Inspector({
  graph,
  selection,
  onChange,
  onClear,
  tools,
  variables,
  disabled,
}: {
  graph: Workflow;
  selection: Selection;
  onChange: (graph: Workflow) => void;
  onClear: () => void;
  tools: Tool[];
  variables: string[];
  disabled: boolean;
}) {
  const node = selection?.kind === "node" ? graph.nodes.find((n) => n.id === selection.id) : undefined;
  const edge = selection?.kind === "edge" ? graph.edges.find((e) => e.id === selection.id) : undefined;
  if (!node && !edge) {
    return (
      <div className="flex flex-col gap-2 text-[13px] text-muted">
        <p className="font-medium text-text">Nothing selected</p>
        <p>Click a node or a connection to edit it. Drag from the right edge of a node to another node to connect them.</p>
        <p>Steps talk with the caller; decisions route on collected details; tool nodes call a tool; End finishes the conversation.</p>
      </div>
    );
  }
  const patchNode = (patch: Partial<WorkflowNode>) => node && onChange(updateNode(graph, node.id, patch));
  const deletable = node ? node.type !== "start" : true;
  return (
    <div className="flex flex-col gap-3">
      <div className="flex items-center justify-between">
        <span className="text-[11px] font-semibold uppercase tracking-wide text-subtle">
          {node ? NODE_LABEL[node.type] : "Connection"}
        </span>
        {deletable ? (
          <Button
            type="button"
            variant="ghost"
            size="sm"
            disabled={disabled}
            onClick={() => {
              onChange(node ? remove(graph, [node.id]) : remove(graph, [], [edge?.id ?? ""]));
              onClear();
            }}
          >
            <Trash2 /> Delete
          </Button>
        ) : null}
      </div>
      {node && node.type !== "start" ? (
        <Field label="Name" htmlFor="wf-name">
          <Input id="wf-name" maxLength={80} disabled={disabled} value={node.name} onChange={(e) => patchNode({ name: e.target.value })} />
        </Field>
      ) : null}
      {node?.type === "start" ? <p className="text-[12px] text-muted">Connect Start to the first step.</p> : null}
      {node?.type === "step" ? (
        <StepFields node={node} onChange={(p) => patchNode(p)} tools={tools} disabled={disabled} />
      ) : null}
      {node?.type === "decision" ? (
        <p className="text-[12px] text-muted">Add rules on the outgoing connections: select a connection to set its rule.</p>
      ) : null}
      {node?.type === "tool" ? <ToolFields node={node} onChange={(p) => patchNode(p)} tools={tools} disabled={disabled} /> : null}
      {node?.type === "knowledge" ? (
        <>
          <Field
            label="What to look up"
            htmlFor="wf-query"
            hint="Searches the agent knowledge bases; {{variables}} allowed, e.g. prices for {{service}}."
          >
            <Input id="wf-query" maxLength={500} disabled={disabled} value={node.query} onChange={(e) => patchNode({ query: e.target.value })} />
          </Field>
          <Field label="Passages" htmlFor="wf-topk">
            <Input
              id="wf-topk"
              type="number"
              min={1}
              max={10}
              className="w-24"
              disabled={disabled}
              value={node.top_k}
              onChange={(e) => patchNode({ top_k: Math.min(10, Math.max(1, Number(e.target.value) || 1)) })}
            />
          </Field>
          <Field label="Save the passages as" htmlFor="wf-kresult" hint="Use them in later steps as {{name}}.">
            <Input
              id="wf-kresult"
              className="font-mono"
              disabled={disabled}
              value={node.result_variable}
              onChange={(e) => patchNode({ result_variable: e.target.value.toLowerCase().replace(/[^a-z0-9_]/g, "_") })}
            />
          </Field>
        </>
      ) : null}
      {node?.type === "end" ? (
        <Field label="Closing line (optional)" htmlFor="wf-end" hint="Spoken as-is, then the conversation ends. {{variables}} allowed.">
          <Textarea
            id="wf-end"
            rows={3}
            maxLength={1000}
            disabled={disabled}
            value={node.message}
            onChange={(e) => patchNode({ message: e.target.value })}
          />
        </Field>
      ) : null}
      {edge ? (
        <EdgeFields
          graph={graph}
          edge={edge}
          onChange={(patch) => onChange(updateEdge(graph, edge.id, patch))}
          variables={variables}
          disabled={disabled}
        />
      ) : null}
    </div>
  );
}
