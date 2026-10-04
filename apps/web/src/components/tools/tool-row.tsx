"use client";

import { Globe, Pencil, Play, Server, Trash2 } from "lucide-react";
import { useState } from "react";

import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import type { Tool } from "@/lib/api/client";
import { errorMessage } from "@/lib/api/errors";
import { useDeleteTool, useUpdateTool } from "@/lib/tool-queries";
import { HttpToolDialog } from "./http-tool-dialog";
import { McpToolDialog } from "./mcp-tool-dialog";
import { TestToolDialog } from "./test-tool-dialog";

interface RowConfig {
  method?: string;
  url?: string | null;
  transport?: string;
  server?: string | null;
  tools?: unknown[];
  oauth?: { connected?: boolean } | null;
}

function summary(tool: Tool): string {
  const config = tool.config as RowConfig;
  if (tool.kind === "http") return (config.method ?? "GET") + " " + (config.url ?? "");
  const where = config.transport === "stdio" ? "local server " + (config.server ?? "") : (config.url ?? "");
  return where + " · " + tool.functions.length + " of " + (config.tools?.length ?? 0) + " tools enabled";
}

export function ToolRow({ tool, canManage }: { tool: Tool; canManage: boolean }) {
  const [editing, setEditing] = useState(false);
  const [testing, setTesting] = useState(false);
  const remove = useDeleteTool();
  const toggle = useUpdateTool();
  const Icon = tool.kind === "http" ? Globe : Server;
  const actionError = remove.error ?? toggle.error;

  function onDelete() {
    const message = "Delete " + tool.name + "? Agents using it will stop calling it. This cannot be undone.";
    if (window.confirm(message)) remove.mutate(tool.id);
  }

  return (
    <li className="flex flex-wrap items-start gap-4 border-b border-border px-5 py-4 last:border-b-0">
      <span className="grid size-9 place-items-center rounded-md bg-surface-2 text-muted">
        <Icon className="size-4" aria-hidden />
      </span>
      <div className="min-w-0 flex-1">
        <div className="flex flex-wrap items-center gap-2">
          <p className="font-mono text-[13px] font-medium">{tool.name}</p>
          <Badge>{tool.kind === "http" ? "HTTP" : "MCP"}</Badge>
          {tool.enabled ? null : <Badge tone="danger">Disabled</Badge>}
          {tool.secret_header_names.length ? <Badge tone="signal">Auth</Badge> : null}
          {(tool.config as RowConfig).transport === "stdio" ? <Badge>Local</Badge> : null}
          {(tool.config as RowConfig).oauth?.connected ? <Badge tone="success">Signed in</Badge> : null}
        </div>
        {tool.description ? <p className="mt-0.5 text-[13px] text-muted">{tool.description}</p> : null}
        <p className="mt-0.5 truncate font-mono text-[12px] text-subtle">{summary(tool)}</p>
        {actionError ? <p className="mt-1 text-[12px] text-danger">{errorMessage(actionError)}</p> : null}
      </div>
      {canManage ? (
        <div className="flex items-center gap-1">
          <Button variant="secondary" size="sm" onClick={() => setTesting(true)} disabled={tool.functions.length === 0}>
            <Play /> Test
          </Button>
          <Button
            variant="ghost"
            size="sm"
            loading={toggle.isPending}
            onClick={() => toggle.mutate({ id: tool.id, enabled: !tool.enabled })}
          >
            {tool.enabled ? "Disable" : "Enable"}
          </Button>
          <Button variant="ghost" size="icon" aria-label={"Edit " + tool.name} onClick={() => setEditing(true)}>
            <Pencil />
          </Button>
          <Button variant="ghost" size="icon" aria-label={"Delete " + tool.name} onClick={onDelete} disabled={remove.isPending}>
            <Trash2 />
          </Button>
        </div>
      ) : null}
      {editing && tool.kind === "http" ? <HttpToolDialog tool={tool} open={editing} onOpenChange={setEditing} /> : null}
      {editing && tool.kind === "mcp" ? <McpToolDialog tool={tool} open={editing} onOpenChange={setEditing} /> : null}
      {testing ? <TestToolDialog tool={tool} open={testing} onOpenChange={setTesting} /> : null}
    </li>
  );
}
