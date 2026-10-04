"use client";

import { History } from "lucide-react";

import { ErrorAlert } from "@/components/ui/alert";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { EmptyState } from "@/components/ui/empty-state";
import { Spinner } from "@/components/ui/spinner";
import { useAgentVersions, useRestoreVersion } from "@/lib/agent-queries";
import { errorMessage } from "@/lib/api/errors";
import { formatDateTime } from "@/lib/utils";

export function VersionsPanel({
  agentId,
  latest,
  canEdit,
  hasUnsavedChanges,
}: {
  agentId: string;
  latest: number | null | undefined;
  canEdit: boolean;
  hasUnsavedChanges: boolean;
}) {
  const versions = useAgentVersions(agentId);
  const restore = useRestoreVersion(agentId);

  if (versions.isPending) {
    return (
      <div className="grid place-items-center py-10 text-muted">
        <Spinner />
      </div>
    );
  }
  if (versions.isError) return <ErrorAlert>{errorMessage(versions.error)}</ErrorAlert>;
  if (versions.data.length === 0) {
    return (
      <EmptyState
        icon={History}
        title="Not published yet"
        description="Publishing saves an unchangeable version. Conversations record which version they used."
      />
    );
  }

  function onRestore(version: number) {
    const warning = hasUnsavedChanges ? " Unsaved edits will be replaced." : "";
    if (window.confirm("Copy version " + version + " into the draft?" + warning)) restore.mutate(version);
  }

  return (
    <div className="flex flex-col gap-3">
      {restore.error ? <ErrorAlert>{errorMessage(restore.error)}</ErrorAlert> : null}
      <ul className="rounded-lg border border-border">
        {versions.data.map((v) => (
          <li key={v.version} className="flex items-center gap-3 border-b border-border px-4 py-3 last:border-b-0">
            <Badge tone={v.version === latest ? "success" : "neutral"}>{"v" + v.version}</Badge>
            <div className="min-w-0 flex-1">
              <p className="truncate text-[13px]">{v.note || "No note"}</p>
              <p className="text-[12px] text-muted">
                {formatDateTime(v.created_at) + " · " + (v.config.llm?.model ?? "no model")}
              </p>
            </div>
            {canEdit ? (
              <Button variant="ghost" size="sm" onClick={() => onRestore(v.version)} loading={restore.isPending}>
                Restore to draft
              </Button>
            ) : null}
          </li>
        ))}
      </ul>
    </div>
  );
}
