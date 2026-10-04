"use client";

import { PhoneIncoming, PhoneOff, PhoneOutgoing, PhoneCall as PhoneCallIcon } from "lucide-react";
import { useState } from "react";

import { ErrorAlert } from "@/components/ui/alert";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Dialog, DialogContent } from "@/components/ui/dialog";
import { EmptyState } from "@/components/ui/empty-state";
import { Spinner } from "@/components/ui/spinner";
import { Table, Td, Th } from "@/components/ui/table";
import { useAgents } from "@/lib/agent-queries";
import type { PhoneCall } from "@/lib/api/client";
import { formatCost } from "@/lib/analytics";
import { errorMessage } from "@/lib/api/errors";
import { callStatus, formatDuration, isActiveCall } from "@/lib/phone";
import { useConversation, useHangUp } from "@/lib/phone-queries";

export function CallsTable({ calls, canCall }: { calls: PhoneCall[]; canCall: boolean }) {
  const agents = useAgents();
  const hangUp = useHangUp();
  const [open, setOpen] = useState<PhoneCall | null>(null);
  const names = new Map((agents.data ?? []).map((a) => [a.id, a.name]));

  if (calls.length === 0) {
    return (
      <EmptyState
        icon={PhoneCallIcon}
        title="No calls yet"
        description="Incoming and outbound calls appear here with their status and transcript."
      />
    );
  }
  return (
    <>
      {hangUp.error ? (
        <div className="p-4">
          <ErrorAlert>{errorMessage(hangUp.error)}</ErrorAlert>
        </div>
      ) : null}
      <Table>
        <thead>
          <tr>
            <Th>Call</Th>
            <Th>Agent</Th>
            <Th>Status</Th>
            <Th>Started</Th>
            <Th>Length</Th>
            <Th>Cost</Th>
            <Th className="text-right">
              <span className="sr-only">Actions</span>
            </Th>
          </tr>
        </thead>
        <tbody>
          {calls.map((c) => {
            const status = callStatus(c.status);
            const inbound = c.direction === "inbound";
            const Icon = inbound ? PhoneIncoming : PhoneOutgoing;
            return (
              <tr key={c.id}>
                <Td>
                  <span className="flex items-center gap-2">
                    <Icon className="size-3.5 text-muted" aria-label={inbound ? "Incoming" : "Outbound"} />
                    <span className="font-mono">{inbound ? c.from_number : c.to_number}</span>
                  </span>
                </Td>
                <Td className="text-muted">{c.agent_id ? (names.get(c.agent_id) ?? "Deleted agent") : ""}</Td>
                <Td>
                  <Badge tone={status.tone}>{status.label}</Badge>
                  {c.answered_by === "machine" ? <Badge className="ml-1">Machine</Badge> : null}
                  {c.transferred_to ? (
                    <span className="mt-1 block text-[12px] text-muted">{"Transferred to " + c.transferred_to}</span>
                  ) : null}
                  {c.error ? (
                    <span className="mt-1 block max-w-64 truncate text-[12px] text-danger" title={c.error}>
                      {c.error}
                    </span>
                  ) : null}
                </Td>
                <Td className="whitespace-nowrap text-muted">{new Date(c.created_at).toLocaleString()}</Td>
                <Td className="font-mono text-muted">{formatDuration(c.duration_seconds)}</Td>
                <Td className="font-mono text-muted">{c.cost === null || c.cost === undefined ? "-" : formatCost(c.cost)}</Td>
                <Td className="text-right">
                  {isActiveCall(c.status) && canCall ? (
                    <Button size="sm" variant="secondary" loading={hangUp.isPending && hangUp.variables === c.id} onClick={() => hangUp.mutate(c.id)}>
                      <PhoneOff /> End
                    </Button>
                  ) : c.conversation_id ? (
                    <Button size="sm" variant="ghost" onClick={() => setOpen(c)}>
                      Transcript
                    </Button>
                  ) : null}
                </Td>
              </tr>
            );
          })}
        </tbody>
      </Table>
      <Dialog open={open !== null} onOpenChange={(next) => !next && setOpen(null)}>
        {open ? <TranscriptContent call={open} /> : null}
      </Dialog>
    </>
  );
}

function TranscriptContent({ call }: { call: PhoneCall }) {
  const conversation = useConversation(call.conversation_id);
  const party = call.direction === "inbound" ? call.from_number : call.to_number;
  return (
    <DialogContent className="max-w-2xl" title={"Call with " + party} description={new Date(call.created_at).toLocaleString()}>
      {conversation.isPending ? (
        <div className="grid place-items-center py-8 text-muted">
          <Spinner />
        </div>
      ) : conversation.isError ? (
        <ErrorAlert>{errorMessage(conversation.error)}</ErrorAlert>
      ) : (
        <div className="flex max-h-[60vh] flex-col gap-3 overflow-y-auto">
          {conversation.data.has_recording ? (
            <audio controls preload="none" className="w-full" src={"/api/v1/conversations/" + conversation.data.id + "/recording"} />
          ) : null}
          {conversation.data.messages.map((m) => (
            <div key={m.id} className={m.role === "user" ? "self-end text-right" : "self-start"}>
              <span className="block text-[11px] uppercase tracking-wide text-subtle">{m.role === "user" ? "Caller" : "Agent"}</span>
              <span className="inline-block max-w-md rounded-md bg-surface-2 px-3 py-2 text-[13px]">{m.content}</span>
            </div>
          ))}
        </div>
      )}
    </DialogContent>
  );
}
