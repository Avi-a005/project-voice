import { BookOpen, GitBranch, Wrench } from "lucide-react";

import { STATUS_LABEL } from "@/lib/tools";
import { cn } from "@/lib/utils";

export interface ToolActivity {
  id: string;
  name: string;
  status?: string;
  duration_ms?: number;
  /** "step": the workflow moved to this step (no timing). */
  kind?: "tool" | "step";
}

/** Tool calls made while producing a reply (live while running, then with timing). */
export function ToolCallChips({ calls }: { calls: ToolActivity[] }) {
  if (calls.length === 0) return null;
  return (
    <ul className="flex flex-wrap gap-1" aria-label="Tool calls">
      {calls.map((call) => {
        if (call.kind === "step") {
          return (
            <li
              key={call.id}
              className="inline-flex items-center gap-1 rounded-sm border border-signal/40 px-1.5 py-0.5 text-[11px] text-signal"
            >
              <GitBranch className="size-3" aria-hidden />
              {call.name}
            </li>
          );
        }
        const failed = call.status !== undefined && call.status !== "ok";
        return (
          <li
            key={call.id}
            className={cn(
              "inline-flex items-center gap-1 rounded-sm border px-1.5 py-0.5 font-mono text-[11px]",
              failed ? "border-danger/40 text-danger" : "border-border text-muted",
            )}
          >
            <Wrench className="size-3" aria-hidden />
            {call.name}
            <span className="text-subtle">
              {call.status === undefined
                ? "running"
                : (failed ? (STATUS_LABEL[call.status] ?? call.status) + " · " : "") + call.duration_ms + " ms"}
            </span>
          </li>
        );
      })}
    </ul>
  );
}

/** Tool calls and workflow steps recorded in a message metrics object. */
export function toolsFromMetrics(metrics: Record<string, unknown>): ToolActivity[] {
  const steps: ToolActivity[] = Array.isArray(metrics.workflow)
    ? metrics.workflow.map((name, index) => ({ id: "step-" + index, name: String(name), kind: "step" as const }))
    : [];
  const tools = metrics.tools;
  if (!Array.isArray(tools)) return steps;
  return [...steps, ...tools.map((t: Record<string, unknown>, index) => ({
    id: typeof t.id === "string" ? t.id : String(index),
    name: String(t.name ?? "tool"),
    status: typeof t.status === "string" ? t.status : undefined,
    duration_ms: typeof t.duration_ms === "number" ? t.duration_ms : undefined,
  }))];
}

export interface Source {
  title: string;
  heading?: string | null;
  chunk_id?: string;
  similarity?: number | null;
}

/** Knowledge passages used for a reply. */
export function SourceList({ sources }: { sources: Source[] }) {
  if (sources.length === 0) return null;
  const unique = sources.filter(
    (s, i) => sources.findIndex((o) => o.title === s.title && o.heading === s.heading) === i,
  );
  return (
    <ul className="flex flex-wrap gap-1" aria-label="Sources">
      {unique.map((s, i) => (
        <li
          key={i}
          className="inline-flex max-w-full items-center gap-1 truncate rounded-sm bg-surface-2 px-1.5 py-0.5 text-[11px] text-muted"
          title={s.similarity !== null && s.similarity !== undefined ? "similarity " + s.similarity : "keyword match"}
        >
          <BookOpen className="size-3 shrink-0" aria-hidden />
          {s.title + (s.heading ? " > " + s.heading : "")}
        </li>
      ))}
    </ul>
  );
}

export function sourcesFromMetrics(metrics: Record<string, unknown>): Source[] {
  return Array.isArray(metrics.sources) ? (metrics.sources as Source[]) : [];
}
