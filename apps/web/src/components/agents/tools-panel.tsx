"use client";

import { Globe, Server, Wrench } from "lucide-react";
import Link from "next/link";

import { ErrorAlert } from "@/components/ui/alert";
import { Badge } from "@/components/ui/badge";
import { Card } from "@/components/ui/card";
import { Spinner } from "@/components/ui/spinner";
import type { EditableConfig } from "@/lib/agent-config";
import { errorMessage } from "@/lib/api/errors";
import { useTools } from "@/lib/tool-queries";

export function ToolsPanel({
  config,
  onChange,
  disabled,
}: {
  config: EditableConfig;
  onChange: (config: EditableConfig) => void;
  disabled: boolean;
}) {
  const tools = useTools();
  const selected = new Set(config.tools);

  function toggle(id: string, on: boolean) {
    onChange({ ...config, tools: on ? [...config.tools, id] : config.tools.filter((t) => t !== id) });
  }

  if (tools.isPending) {
    return (
      <div className="grid place-items-center py-12 text-muted">
        <Spinner />
      </div>
    );
  }
  if (tools.isError) return <ErrorAlert>{errorMessage(tools.error)}</ErrorAlert>;

  const missing = config.tools.filter((id) => !tools.data.some((t) => t.id === id));
  return (
    <div className="flex flex-col gap-4">
      <p className="text-[13px] text-muted">
        The agent decides when to call these during a conversation. Before calling, it tells the caller what it is
        doing, then answers from the result. Every call is recorded on the{" "}
        <Link href="/tools" className="underline hover:text-text">
          Tools
        </Link>{" "}
        page.
      </p>
      {tools.data.length === 0 ? (
        <Card className="flex flex-col items-center gap-2 px-5 py-10 text-center">
          <Wrench className="size-5 text-muted" aria-hidden />
          <p className="text-[13px] font-medium">No tools in this workspace</p>
          <p className="text-[12px] text-muted">
            Create an HTTP tool or connect an MCP server on the{" "}
            <Link href="/tools" className="underline">
              Tools
            </Link>{" "}
            page first.
          </p>
        </Card>
      ) : (
        <Card>
          <ul>
            {tools.data.map((tool) => {
              const Icon = tool.kind === "http" ? Globe : Server;
              const usable = tool.enabled && tool.functions.length > 0;
              return (
                <li key={tool.id} className="border-b border-border last:border-b-0">
                  <label className="flex cursor-pointer items-start gap-3 px-4 py-3 hover:bg-surface-2">
                    <input
                      type="checkbox"
                      className="mt-1"
                      checked={selected.has(tool.id)}
                      disabled={disabled}
                      onChange={(e) => toggle(tool.id, e.target.checked)}
                    />
                    <Icon className="mt-0.5 size-4 text-muted" aria-hidden />
                    <span className="min-w-0 flex-1">
                      <span className="flex flex-wrap items-center gap-2">
                        <span className="font-mono text-[13px]">{tool.name}</span>
                        {!tool.enabled ? <Badge tone="danger">Disabled</Badge> : null}
                        {tool.enabled && tool.functions.length === 0 ? <Badge tone="danger">No tools enabled</Badge> : null}
                      </span>
                      <span className="block text-[12px] text-muted">
                        {tool.description || tool.functions.map((f) => f.name).join(", ")}
                      </span>
                      {usable && tool.kind === "mcp" ? (
                        <span className="block font-mono text-[11px] text-subtle">
                          {tool.functions.map((f) => f.name).join(", ")}
                        </span>
                      ) : null}
                    </span>
                  </label>
                </li>
              );
            })}
          </ul>
        </Card>
      )}
      {missing.length ? (
        <p className="flex items-center gap-2 text-[12px] text-danger">
          {missing.length + " selected tool(s) no longer exist."}
          <button
            type="button"
            className="underline"
            disabled={disabled}
            onClick={() => onChange({ ...config, tools: config.tools.filter((id) => !missing.includes(id)) })}
          >
            Remove
          </button>
        </p>
      ) : null}
    </div>
  );
}
