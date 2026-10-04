"use client";

import { ChevronRight } from "lucide-react";

import { ErrorAlert } from "@/components/ui/alert";
import { Badge } from "@/components/ui/badge";
import { Spinner } from "@/components/ui/spinner";
import { errorMessage } from "@/lib/api/errors";
import { useToolExecutions } from "@/lib/tool-queries";
import { STATUS_LABEL, statusTone } from "@/lib/tools";
import { formatDateTime, formatRelative } from "@/lib/utils";

/** Recent tool calls (traces) with arguments, result and timing. */
export function ExecutionsList({ toolId, conversationId }: { toolId?: string; conversationId?: string }) {
  const executions = useToolExecutions({ toolId, conversationId });
  if (executions.isPending) {
    return (
      <div className="grid place-items-center py-8 text-muted">
        <Spinner />
      </div>
    );
  }
  if (executions.isError) return <ErrorAlert>{errorMessage(executions.error)}</ErrorAlert>;
  if (executions.data.length === 0) {
    return <p className="px-5 py-6 text-[13px] text-muted">No tool calls yet. Test a tool or chat with an agent that uses one.</p>;
  }
  return (
    <ul>
      {executions.data.map((e) => (
        <li key={e.id} className="border-b border-border last:border-b-0">
          <details className="group px-5 py-3">
            <summary className="flex cursor-pointer list-none flex-wrap items-center gap-2 text-[13px]">
              <ChevronRight className="size-3.5 text-muted transition-transform group-open:rotate-90" aria-hidden />
              <span className="font-mono">{e.function_name}</span>
              <Badge tone={statusTone(e.status)}>{STATUS_LABEL[e.status] ?? e.status}</Badge>
              <span className="font-mono text-[12px] text-muted">{e.duration_ms + " ms"}</span>
              <Badge>{e.source}</Badge>
              <span className="ml-auto text-[12px] text-subtle" title={formatDateTime(e.created_at)}>
                {formatRelative(e.created_at)}
              </span>
            </summary>
            <div className="mt-2 grid gap-2 pl-5 text-[12px]">
              <div>
                <p className="text-subtle">Arguments</p>
                <pre className="overflow-auto whitespace-pre-wrap break-all rounded bg-surface-2 p-2 font-mono">
                  {JSON.stringify(e.arguments, null, 2)}
                </pre>
              </div>
              <div>
                <p className="text-subtle">{e.http_status ? "Result (HTTP " + e.http_status + ")" : "Result"}</p>
                <pre className="max-h-48 overflow-auto whitespace-pre-wrap break-all rounded bg-surface-2 p-2 font-mono">
                  {e.result}
                </pre>
              </div>
              {e.error ? <p className="text-danger">{e.error}</p> : null}
            </div>
          </details>
        </li>
      ))}
    </ul>
  );
}
