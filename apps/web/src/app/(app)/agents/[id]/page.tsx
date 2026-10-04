"use client";

import { ArrowLeft, Save, Trash2 } from "lucide-react";
import Link from "next/link";
import { useParams, useRouter } from "next/navigation";
import { useEffect, useMemo, useState } from "react";

import { InstructionsPanel } from "@/components/agents/instructions-panel";
import { ModelPanel } from "@/components/agents/model-panel";
import { Playground } from "@/components/agents/playground";
import { PromptDialog } from "@/components/agents/prompt-dialog";
import { PublishDialog } from "@/components/agents/publish-dialog";
import { KnowledgePanel } from "@/components/agents/knowledge-panel";
import { ToolsPanel } from "@/components/agents/tools-panel";
import { WorkflowPanel } from "@/components/agents/workflow/workflow-panel";
import { VARIABLE_NAME, VariablesPanel } from "@/components/agents/variables-panel";
import { VersionsPanel } from "@/components/agents/versions-panel";
import { ErrorAlert } from "@/components/ui/alert";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Spinner } from "@/components/ui/spinner";
import { normalizeConfig, sameConfig, type EditableConfig } from "@/lib/agent-config";
import { useAgent, useDeleteAgent, useUpdateAgent } from "@/lib/agent-queries";
import type { Agent } from "@/lib/api/client";
import { errorMessage } from "@/lib/api/errors";
import { atLeast } from "@/lib/roles";
import { cn } from "@/lib/utils";
import { useActiveWorkspace } from "@/lib/workspace-context";

const TABS = [
  ["instructions", "Instructions"],
  ["model", "Model and voice"],
  ["tools", "Tools"],
  ["knowledge", "Knowledge"],
  ["workflow", "Workflow"],
  ["variables", "Variables"],
  ["versions", "Versions"],
] as const;
type Tab = (typeof TABS)[number][0];

export default function AgentEditorPage() {
  const params = useParams<{ id: string }>();
  const agent = useAgent(params.id);

  if (agent.isPending) {
    return (
      <div className="grid place-items-center py-20 text-muted">
        <Spinner />
      </div>
    );
  }
  if (agent.isError) return <ErrorAlert>{errorMessage(agent.error)}</ErrorAlert>;
  return <Editor key={agent.data.id} agent={agent.data} />;
}

function Editor({ agent }: { agent: Agent }) {
  const router = useRouter();
  const { current } = useActiveWorkspace();
  const canEdit = atLeast(current.role, "member");
  const canDelete = atLeast(current.role, "admin");
  const saved = useMemo(() => normalizeConfig(agent.config), [agent.config]);
  const [config, setConfig] = useState<EditableConfig>(saved);
  const [name, setName] = useState(agent.name);
  const [tab, setTab] = useState<Tab>("instructions");
  // When the server copy changes (save, restore), sync the form without remounting,
  // so an ongoing playground conversation is kept.
  const [syncedAt, setSyncedAt] = useState(agent.updated_at);
  if (agent.updated_at !== syncedAt) {
    setSyncedAt(agent.updated_at);
    setConfig(saved);
    setName(agent.name);
  }
  const update = useUpdateAgent(agent.id);
  const remove = useDeleteAgent(agent.id);

  const dirty = !sameConfig(config, saved) || name.trim() !== agent.name;
  const invalidVariable = config.variables.some((v) => !VARIABLE_NAME.test(v.name));

  useEffect(() => {
    if (!dirty) return;
    const warn = (e: BeforeUnloadEvent) => e.preventDefault();
    window.addEventListener("beforeunload", warn);
    return () => window.removeEventListener("beforeunload", warn);
  }, [dirty]);

  async function save(): Promise<boolean> {
    if (!dirty) return true;
    return update
      .mutateAsync({ name: name.trim() || agent.name, config })
      .then(() => true, () => false);
  }

  async function onDelete() {
    if (!window.confirm("Delete " + agent.name + " and all its conversations? This cannot be undone.")) return;
    const ok = await remove.mutateAsync(undefined).then(() => true, () => false);
    if (ok) router.replace("/agents");
  }

  const status = agent.latest_version
    ? agent.has_unpublished_changes || dirty
      ? { label: "v" + agent.latest_version + " + changes", tone: "signal" as const }
      : { label: "Published v" + agent.latest_version, tone: "success" as const }
    : { label: "Draft", tone: "neutral" as const };

  return (
    <div className="-mx-2">
      <Link href="/agents" className="mb-3 inline-flex items-center gap-1 text-[12px] text-muted hover:text-text">
        <ArrowLeft className="size-3.5" aria-hidden /> Agents
      </Link>
      <header className="mb-5 flex flex-wrap items-center gap-3">
        <Input
          aria-label="Agent name"
          value={name}
          maxLength={80}
          disabled={!canEdit}
          onChange={(e) => setName(e.target.value)}
          className="h-9 w-auto min-w-24 max-w-96 border-transparent bg-transparent px-1 text-lg font-semibold [field-sizing:content] hover:border-border"
        />
        <Badge tone={status.tone}>{status.label}</Badge>
        <div className="ml-auto flex flex-wrap items-center gap-2">
          <PromptDialog agentId={agent.id} unsaved={dirty} />
          {canEdit ? (
            <>
              <Button
                variant="secondary"
                onClick={() => void save()}
                loading={update.isPending}
                disabled={!dirty || invalidVariable}
              >
                <Save /> {dirty ? "Save draft" : "Saved"}
              </Button>
              <PublishDialog
                agentId={agent.id}
                nextVersion={(agent.latest_version ?? 0) + 1}
                disabled={invalidVariable}
                beforePublish={save}
              />
            </>
          ) : null}
          {canDelete ? (
            <Button variant="ghost" size="icon" aria-label="Delete agent" onClick={onDelete}>
              <Trash2 />
            </Button>
          ) : null}
        </div>
      </header>
      {update.error ? (
        <div className="mb-4">
          <ErrorAlert>{errorMessage(update.error)}</ErrorAlert>
        </div>
      ) : null}
      <div className="grid gap-6 xl:grid-cols-[minmax(0,1fr)_380px]">
        <section>
          <nav role="tablist" aria-label="Agent settings" className="mb-5 flex gap-1 border-b border-border">
            {TABS.map(([key, label]) => (
              <button
                key={key}
                role="tab"
                type="button"
                aria-selected={tab === key}
                onClick={() => setTab(key)}
                className={cn(
                  "-mb-px border-b-2 px-3 py-2 text-[13px] transition-colors",
                  tab === key ? "border-signal font-medium text-text" : "border-transparent text-muted hover:text-text",
                )}
              >
                {label}
              </button>
            ))}
          </nav>
          {tab === "instructions" ? (
            <InstructionsPanel config={config} onChange={setConfig} disabled={!canEdit} />
          ) : tab === "model" ? (
            <ModelPanel config={config} onChange={setConfig} disabled={!canEdit} />
          ) : tab === "tools" ? (
            <ToolsPanel config={config} onChange={setConfig} disabled={!canEdit} />
          ) : tab === "knowledge" ? (
            <KnowledgePanel config={config} onChange={setConfig} disabled={!canEdit} />
          ) : tab === "workflow" ? (
            <WorkflowPanel agentId={agent.id} config={config} onChange={setConfig} disabled={!canEdit} />
          ) : tab === "variables" ? (
            <VariablesPanel config={config} onChange={setConfig} disabled={!canEdit} />
          ) : (
            <VersionsPanel
              agentId={agent.id}
              latest={agent.latest_version}
              canEdit={canEdit}
              hasUnsavedChanges={dirty}
            />
          )}
        </section>
        <aside className="xl:sticky xl:top-6 xl:h-[calc(100dvh-7rem)]">
          <Playground
            agentId={agent.id}
            latestVersion={agent.latest_version}
            variables={saved.variables}
            workflowNodes={Object.fromEntries(saved.workflow.nodes.map((n) => [n.id, n.name || n.type]))}
            unsaved={dirty}
            canChat={canEdit}
          />
        </aside>
      </div>
    </div>
  );
}
