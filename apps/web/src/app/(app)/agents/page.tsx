"use client";

import { Bot, ChevronRight } from "lucide-react";
import Link from "next/link";

import { CreateAgentDialog } from "@/components/agents/create-agent-dialog";
import { PageHeader } from "@/components/page-header";
import { ErrorAlert } from "@/components/ui/alert";
import { Badge } from "@/components/ui/badge";
import { Card } from "@/components/ui/card";
import { EmptyState } from "@/components/ui/empty-state";
import { Spinner } from "@/components/ui/spinner";
import { useAgents } from "@/lib/agent-queries";
import { errorMessage } from "@/lib/api/errors";
import { atLeast } from "@/lib/roles";
import { formatRelative } from "@/lib/utils";
import { useActiveWorkspace } from "@/lib/workspace-context";

export default function AgentsPage() {
  const { current } = useActiveWorkspace();
  const agents = useAgents();
  const canEdit = atLeast(current.role, "member");

  return (
    <>
      <PageHeader
        title="Agents"
        description="Design what your voice agents say and how they behave, then test them in the playground."
        actions={canEdit ? <CreateAgentDialog /> : null}
      />
      <Card>
        {agents.isPending ? (
          <div className="grid place-items-center py-12 text-muted">
            <Spinner />
          </div>
        ) : agents.isError ? (
          <div className="p-5">
            <ErrorAlert>{errorMessage(agents.error)}</ErrorAlert>
          </div>
        ) : agents.data.length === 0 ? (
          <EmptyState
            icon={Bot}
            title="No agents yet"
            description="Create one from a template such as Receptionist or Appointment booking."
            action={canEdit ? <CreateAgentDialog /> : undefined}
          />
        ) : (
          <ul>
            {agents.data.map((agent) => (
              <li key={agent.id} className="border-b border-border last:border-b-0">
                <Link
                  href={"/agents/" + agent.id}
                  className="flex items-center gap-4 px-5 py-4 transition-colors hover:bg-surface-2"
                >
                  <span className="grid size-9 place-items-center rounded-md bg-signal-soft text-signal">
                    <Bot className="size-4" aria-hidden />
                  </span>
                  <span className="min-w-0 flex-1">
                    <span className="flex items-center gap-2">
                      <span className="font-medium">{agent.name}</span>
                      <Badge tone={agent.latest_version ? "success" : "neutral"}>
                        {agent.latest_version ? "v" + agent.latest_version : "Draft"}
                      </Badge>
                    </span>
                    <span className="block truncate text-[12px] text-muted">
                      {(agent.model ?? "No model selected") + " · edited " + formatRelative(agent.updated_at)}
                    </span>
                  </span>
                  <ChevronRight className="size-4 text-subtle" aria-hidden />
                </Link>
              </li>
            ))}
          </ul>
        )}
      </Card>
    </>
  );
}
