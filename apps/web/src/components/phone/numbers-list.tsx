"use client";

import { Copy, Phone, PlugZap, Trash2 } from "lucide-react";
import { useState } from "react";

import { ErrorAlert, NoticeAlert } from "@/components/ui/alert";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { EmptyState } from "@/components/ui/empty-state";
import { Select } from "@/components/ui/input";
import { useAgents } from "@/lib/agent-queries";
import type { PhoneNumber } from "@/lib/api/client";
import { errorMessage } from "@/lib/api/errors";
import { useConnectNumber, useDeleteNumber, useUpdateNumber } from "@/lib/phone-queries";

import { AddNumberDialog } from "./add-number-dialog";

export function NumbersList({ numbers, canManage }: { numbers: PhoneNumber[]; canManage: boolean }) {
  if (numbers.length === 0) {
    return (
      <EmptyState
        icon={Phone}
        title="No phone numbers yet"
        description={
          canManage
            ? "Connect a phone account on the Providers page, then add one of its numbers here."
            : "An admin needs to add a phone number."
        }
        action={canManage ? <AddNumberDialog /> : undefined}
      />
    );
  }
  return (
    <ul>
      {numbers.map((n) => (
        <NumberRow key={n.id} number={n} canManage={canManage} />
      ))}
    </ul>
  );
}

function NumberRow({ number, canManage }: { number: PhoneNumber; canManage: boolean }) {
  const agents = useAgents();
  const update = useUpdateNumber(number.id);
  const connect = useConnectNumber();
  const remove = useDeleteNumber();
  const [showUrls, setShowUrls] = useState(false);
  const error = update.error ?? connect.error ?? remove.error;

  return (
    <li className="border-b border-border px-5 py-4 last:border-b-0">
      <div className="flex flex-wrap items-center gap-3">
        <Phone className="size-4 text-muted" aria-hidden />
        <span className="min-w-0 flex-1">
          <span className="block font-mono font-medium">{number.number}</span>
          <span className="block text-[12px] text-muted">{number.label || "No label"}</span>
        </span>
        <Badge>{number.provider}</Badge>
        <label className="flex items-center gap-2 text-[12px] text-muted">
          Answered by
          <Select
            aria-label={"Agent that answers " + number.number}
            className="h-7 w-44 text-[13px]"
            disabled={!canManage || update.isPending}
            value={number.inbound_agent_id ?? ""}
            onChange={(e) => update.mutate({ inbound_agent_id: e.target.value || null })}
          >
            <option value="">Nobody (decline)</option>
            {(agents.data ?? []).map((a) => (
              <option key={a.id} value={a.id}>
                {a.name}
              </option>
            ))}
          </Select>
        </label>
        {canManage ? (
          <>
            <Button size="sm" variant="secondary" loading={connect.isPending} onClick={() => connect.mutate(number.id)}>
              <PlugZap /> Connect
            </Button>
            <Button size="sm" variant="ghost" onClick={() => setShowUrls((v) => !v)}>
              Webhook URLs
            </Button>
            <Button
              size="icon"
              variant="ghost"
              aria-label={"Remove " + number.number}
              loading={remove.isPending}
              onClick={() => {
                if (window.confirm("Remove " + number.number + " from this workspace? Your provider keeps the number.")) {
                  remove.mutate(number.id);
                }
              }}
            >
              <Trash2 />
            </Button>
          </>
        ) : null}
      </div>
      {error ? (
        <div className="mt-3">
          <ErrorAlert>{errorMessage(error)}</ErrorAlert>
        </div>
      ) : null}
      {connect.data ? (
        <div className="mt-3">
          <NoticeAlert>{connect.data.message}</NoticeAlert>
        </div>
      ) : null}
      {showUrls || (connect.data && !connect.data.configured) ? (
        <dl className="mt-3 grid gap-2 rounded-md bg-surface-2 p-3 text-[12px]">
          <UrlLine label="Incoming calls (Voice URL / answer URL, POST)" value={number.inbound_url} />
          <UrlLine label="Call status events (POST)" value={number.events_url} />
        </dl>
      ) : null}
    </li>
  );
}

function UrlLine({ label, value }: { label: string; value: string }) {
  return (
    <div>
      <dt className="text-muted">{label}</dt>
      <dd className="flex items-center gap-2">
        <code className="min-w-0 flex-1 truncate font-mono">{value}</code>
        <Button size="icon" variant="ghost" aria-label={"Copy " + label} onClick={() => void navigator.clipboard.writeText(value)}>
          <Copy />
        </Button>
      </dd>
    </div>
  );
}
