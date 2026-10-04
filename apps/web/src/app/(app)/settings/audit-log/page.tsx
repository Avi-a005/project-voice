"use client";

import { ScrollText } from "lucide-react";

import { ErrorAlert } from "@/components/ui/alert";
import { Button } from "@/components/ui/button";
import { Card, CardHeader } from "@/components/ui/card";
import { EmptyState } from "@/components/ui/empty-state";
import { Spinner } from "@/components/ui/spinner";
import { Table, Td, Th } from "@/components/ui/table";
import type { AuditEntry } from "@/lib/api/client";
import { errorMessage } from "@/lib/api/errors";
import { useAuditLog, useMembers } from "@/lib/queries";
import { describeDetails } from "@/lib/audit";
import { formatDateTime } from "@/lib/utils";

export default function AuditLogPage() {
  const log = useAuditLog();
  const members = useMembers();
  const names = new Map(members.data?.map((m) => [m.user_id, m.display_name]) ?? []);
  const entries = log.data?.pages.flatMap((p) => p.items) ?? [];

  function actorLabel(entry: AuditEntry): string {
    if (entry.actor_type === "api_key") return "API key";
    if (entry.actor_type === "system") return "System";
    return (entry.actor_id && names.get(entry.actor_id)) || "Former member";
  }

  return (
    <Card>
      <CardHeader
        title="Audit log"
        description="Security-relevant activity in this workspace, newest first."
      />
      {log.isPending ? (
        <div className="grid place-items-center py-10 text-muted">
          <Spinner />
        </div>
      ) : log.isError ? (
        <div className="p-5">
          <ErrorAlert>{errorMessage(log.error)}</ErrorAlert>
        </div>
      ) : entries.length === 0 ? (
        <EmptyState icon={ScrollText} title="No activity yet" description="Actions will appear here." />
      ) : (
        <>
          <Table>
            <thead>
              <tr>
                <Th>Time</Th>
                <Th>Actor</Th>
                <Th>Action</Th>
                <Th>Details</Th>
                <Th>IP</Th>
              </tr>
            </thead>
            <tbody>
              {entries.map((entry) => (
                <tr key={entry.id}>
                  <Td className="whitespace-nowrap text-muted">{formatDateTime(entry.created_at)}</Td>
                  <Td>{actorLabel(entry)}</Td>
                  <Td>
                    <code className="font-mono text-[12px]">{entry.action}</code>
                  </Td>
                  <Td className="max-w-xs truncate text-muted" title={describeDetails(entry.details)}>
                    {describeDetails(entry.details) || "—"}
                  </Td>
                  <Td className="font-mono text-[12px] text-muted">{entry.ip_address ?? "—"}</Td>
                </tr>
              ))}
            </tbody>
          </Table>
          {log.hasNextPage ? (
            <div className="flex justify-center p-4">
              <Button variant="secondary" onClick={() => log.fetchNextPage()} loading={log.isFetchingNextPage}>
                Load older entries
              </Button>
            </div>
          ) : null}
        </>
      )}
    </Card>
  );
}
