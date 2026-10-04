"use client";

import { Globe, Server, ShieldCheck, Wrench } from "lucide-react";
import { useEffect, useState } from "react";

import { PageHeader } from "@/components/page-header";
import { ExecutionsList } from "@/components/tools/executions-list";
import { HttpToolDialog } from "@/components/tools/http-tool-dialog";
import { McpToolDialog } from "@/components/tools/mcp-tool-dialog";
import { ToolRow } from "@/components/tools/tool-row";
import { ErrorAlert, NoticeAlert } from "@/components/ui/alert";
import { Button } from "@/components/ui/button";
import { Card } from "@/components/ui/card";
import { EmptyState } from "@/components/ui/empty-state";
import { Spinner } from "@/components/ui/spinner";
import { errorMessage } from "@/lib/api/errors";
import { atLeast } from "@/lib/roles";
import { useTools } from "@/lib/tool-queries";
import { useActiveWorkspace } from "@/lib/workspace-context";

export default function ToolsPage() {
  const { current } = useActiveWorkspace();
  const tools = useTools();
  const canManage = atLeast(current.role, "admin");
  const [adding, setAdding] = useState<"http" | "mcp" | null>(null);
  const [notice, setNotice] = useState<{ ok: boolean; text: string } | null>(null);

  // Back from an MCP sign-in: show the result once, then clean the address bar.
  useEffect(() => {
    const params = new URLSearchParams(window.location.search);
    const result = params.get("oauth");
    if (!result) return;
    window.history.replaceState(null, "", window.location.pathname);
    const timer = window.setTimeout(() =>
      setNotice(
        result === "connected"
          ? { ok: true, text: "Signed in to " + (params.get("tool") ?? "the MCP server") + ". Refresh its tools to see what you can use." }
          : { ok: false, text: "Sign-in failed: " + (params.get("message") ?? "unknown error") },
      ),
    );
    return () => window.clearTimeout(timer);
  }, []);

  const actions = canManage ? (
    <div className="flex gap-2">
      <Button variant="secondary" onClick={() => setAdding("mcp")}>
        <Server /> Connect MCP server
      </Button>
      <Button onClick={() => setAdding("http")}>
        <Globe /> New HTTP tool
      </Button>
    </div>
  ) : null;

  return (
    <>
      <PageHeader
        title="Tools"
        description="Let agents look things up and take actions: call your HTTP APIs or tools from MCP servers."
        actions={actions}
      />
      {notice ? (
        <div className="mb-4">
          {notice.ok ? <NoticeAlert>{notice.text}</NoticeAlert> : <ErrorAlert>{notice.text}</ErrorAlert>}
        </div>
      ) : null}
      <Card>
        {tools.isPending ? (
          <div className="grid place-items-center py-12 text-muted">
            <Spinner />
          </div>
        ) : tools.isError ? (
          <div className="p-5">
            <ErrorAlert>{errorMessage(tools.error)}</ErrorAlert>
          </div>
        ) : tools.data.length === 0 ? (
          <EmptyState
            icon={Wrench}
            title="No tools yet"
            description={
              canManage
                ? "Add an HTTP endpoint or connect an MCP server, then attach it to an agent."
                : "An admin needs to add tools for this workspace."
            }
            action={actions ?? undefined}
          />
        ) : (
          <ul>
            {tools.data.map((t) => (
              <ToolRow key={t.id} tool={t} canManage={canManage} />
            ))}
          </ul>
        )}
      </Card>
      <p className="mt-4 flex items-center gap-1.5 text-[12px] text-muted">
        <ShieldCheck className="size-3.5" aria-hidden />
        Calls are validated against each tool schema, time-limited, size-capped and blocked from private networks
        unless allowed. Secret headers are encrypted and never sent to the browser.
      </p>
      <h2 className="mb-2 mt-8 text-sm font-semibold">Recent calls</h2>
      <Card>
        <ExecutionsList />
      </Card>
      {adding === "http" ? <HttpToolDialog open onOpenChange={(open) => !open && setAdding(null)} /> : null}
      {adding === "mcp" ? <McpToolDialog open onOpenChange={(open) => !open && setAdding(null)} /> : null}
    </>
  );
}
