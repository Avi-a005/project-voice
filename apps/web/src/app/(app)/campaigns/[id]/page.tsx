"use client";

import { ArrowLeft, Pause, Play, Trash2, Upload, XCircle } from "lucide-react";
import Link from "next/link";
import { useParams, useRouter } from "next/navigation";
import { useState, type ChangeEvent } from "react";

import { PageHeader } from "@/components/page-header";
import { CallsTable } from "@/components/phone/calls-table";
import { ErrorAlert, NoticeAlert } from "@/components/ui/alert";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardHeader } from "@/components/ui/card";
import { Field } from "@/components/ui/field";
import { Spinner } from "@/components/ui/spinner";
import { Table, Td, Th } from "@/components/ui/table";
import { Textarea } from "@/components/ui/textarea";
import { useAgents } from "@/lib/agent-queries";
import type { Campaign } from "@/lib/api/client";
import { errorMessage } from "@/lib/api/errors";
import { CAMPAIGN_STATUS, callStatus, callingHours, csvHasPhoneColumn, csvRowCount } from "@/lib/phone";
import {
  useAddContacts,
  useCalls,
  useCampaign,
  useCampaignAction,
  useContacts,
  useDeleteCampaign,
  usePhoneNumbers,
} from "@/lib/phone-queries";
import { atLeast } from "@/lib/roles";
import { useActiveWorkspace } from "@/lib/workspace-context";

const CONTACT_STATUS: Record<string, string> = {
  pending: "Waiting",
  calling: "Calling",
  done: "Reached",
  failed: "Not reached",
  canceled: "Canceled",
};

export default function CampaignPage() {
  const { id } = useParams<{ id: string }>();
  const { current } = useActiveWorkspace();
  const campaign = useCampaign(id);
  const canManage = atLeast(current.role, "admin");

  if (campaign.isPending) {
    return (
      <div className="grid place-items-center py-16 text-muted">
        <Spinner />
      </div>
    );
  }
  if (campaign.isError) return <ErrorAlert>{errorMessage(campaign.error)}</ErrorAlert>;
  return <CampaignView campaign={campaign.data} canManage={canManage} />;
}

function CampaignView({ campaign, canManage }: { campaign: Campaign; canManage: boolean }) {
  const router = useRouter();
  const agents = useAgents();
  const numbers = usePhoneNumbers();
  const action = useCampaignAction(campaign.id);
  const remove = useDeleteCampaign();
  const running = campaign.status === "running";
  const contacts = useContacts(campaign.id, running);
  const calls = useCalls(campaign.id);
  const status = CAMPAIGN_STATUS[campaign.status] ?? { label: campaign.status, tone: "neutral" as const };
  const agent = agents.data?.find((a) => a.id === campaign.agent_id);
  const number = numbers.data?.find((n) => n.id === campaign.phone_number_id);
  const counts = campaign.contacts;
  const finished = campaign.status === "completed" || campaign.status === "canceled";

  return (
    <>
      <Link href="/campaigns" className="mb-3 inline-flex items-center gap-1 text-[13px] text-muted hover:text-text">
        <ArrowLeft className="size-3.5" aria-hidden /> Campaigns
      </Link>
      <PageHeader
        title={campaign.name}
        description={
          (agent ? agent.name : "Agent") +
          " calls from " +
          (number?.number ?? "a removed number") +
          ", " +
          callingHours(campaign.window_start, campaign.window_end, campaign.timezone) +
          ", up to " +
          campaign.max_concurrent +
          " at once, " +
          campaign.max_attempts +
          " tries per person."
        }
        actions={
          canManage ? (
            <div className="flex items-center gap-2">
              <Badge tone={status.tone}>{status.label}</Badge>
              {campaign.status === "draft" || campaign.status === "paused" ? (
                <Button loading={action.isPending && action.variables === "start"} onClick={() => action.mutate("start")}>
                  <Play /> {campaign.status === "paused" ? "Resume" : "Start calling"}
                </Button>
              ) : null}
              {running ? (
                <Button variant="secondary" loading={action.isPending && action.variables === "pause"} onClick={() => action.mutate("pause")}>
                  <Pause /> Pause
                </Button>
              ) : null}
              {!finished ? (
                <Button
                  variant="ghost"
                  onClick={() => {
                    if (window.confirm("Cancel this campaign? People not called yet will not be called.")) action.mutate("cancel");
                  }}
                >
                  <XCircle /> Cancel
                </Button>
              ) : null}
              {!running ? (
                <Button
                  size="icon"
                  variant="ghost"
                  aria-label="Delete campaign"
                  onClick={async () => {
                    if (!window.confirm("Delete this campaign and its contact list?")) return;
                    await remove.mutateAsync(campaign.id).catch(() => null);
                    router.push("/campaigns");
                  }}
                >
                  <Trash2 />
                </Button>
              ) : null}
            </div>
          ) : (
            <Badge tone={status.tone}>{status.label}</Badge>
          )
        }
      />
      {action.error ?? remove.error ? (
        <div className="mb-4">
          <ErrorAlert>{errorMessage(action.error ?? remove.error)}</ErrorAlert>
        </div>
      ) : null}
      {campaign.last_error && campaign.status === "paused" ? (
        <div className="mb-4">
          <ErrorAlert>{"Paused automatically: " + campaign.last_error}</ErrorAlert>
        </div>
      ) : null}
      <div className="mb-6 grid grid-cols-2 gap-3 sm:grid-cols-5">
        {(
          [
            ["Waiting", counts.pending],
            ["Calling", counts.calling],
            ["Reached", counts.done],
            ["Not reached", counts.failed],
            ["Canceled", counts.canceled],
          ] as const
        ).map(([label, value]) => (
          <Card key={label} className="px-4 py-3">
            <span className="block text-[11px] uppercase tracking-wide text-subtle">{label}</span>
            <span className="block text-xl font-semibold tabular-nums">{value}</span>
          </Card>
        ))}
      </div>
      {canManage && !finished ? <AddContacts campaignId={campaign.id} /> : null}
      <Card className="mb-6">
        <CardHeader title="Contacts" />
        {contacts.isPending ? (
          <div className="grid place-items-center py-8 text-muted">
            <Spinner />
          </div>
        ) : contacts.isError ? (
          <div className="p-5">
            <ErrorAlert>{errorMessage(contacts.error)}</ErrorAlert>
          </div>
        ) : contacts.data.length === 0 ? (
          <p className="px-5 py-6 text-[13px] text-muted">No contacts yet.</p>
        ) : (
          <Table>
            <thead>
              <tr>
                <Th>Phone</Th>
                <Th>Name</Th>
                <Th>Status</Th>
                <Th>Tries</Th>
                <Th>Last result</Th>
              </tr>
            </thead>
            <tbody>
              {contacts.data.map((c) => (
                <tr key={c.id}>
                  <Td className="font-mono">{c.phone}</Td>
                  <Td>{c.name}</Td>
                  <Td>{CONTACT_STATUS[c.status] ?? c.status}</Td>
                  <Td className="tabular-nums">{c.attempts}</Td>
                  <Td className="text-muted">
                    {c.last_outcome ? callStatus(c.last_outcome).label : ""}
                    {c.status === "pending" && c.next_attempt_at ? " (next try " + new Date(c.next_attempt_at).toLocaleTimeString() + ")" : ""}
                  </Td>
                </tr>
              ))}
            </tbody>
          </Table>
        )}
      </Card>
      <Card>
        <CardHeader title="Calls" />
        {calls.data ? <CallsTable calls={calls.data} canCall={canManage} /> : null}
      </Card>
    </>
  );
}

function AddContacts({ campaignId }: { campaignId: string }) {
  const [csv, setCsv] = useState("");
  const add = useAddContacts(campaignId);
  const rows = csvRowCount(csv);
  const validHeader = csv.trim() === "" || csvHasPhoneColumn(csv);

  async function onFile(e: ChangeEvent<HTMLInputElement>) {
    const file = e.target.files?.[0];
    if (file) setCsv(await file.text());
    e.target.value = "";
  }

  return (
    <Card className="mb-6 p-4">
      <Field
        label="Add contacts"
        htmlFor="contacts-csv"
        error={validHeader ? undefined : "The first line must be a header with a 'phone' column."}
        hint="CSV with a header row: phone (international format), name, and any agent variables as extra columns."
      >
        <Textarea
          id="contacts-csv"
          rows={5}
          className="font-mono text-[12px]"
          placeholder={"phone,name,customer_name\n+14155550123,Ravi,Ravi Kumar"}
          value={csv}
          onChange={(e) => setCsv(e.target.value)}
        />
      </Field>
      <div className="mt-3 flex flex-wrap items-center gap-2">
        <label className="inline-flex h-8 cursor-pointer items-center gap-1.5 rounded-md border border-border px-3 text-[13px] hover:bg-surface-2">
          <Upload className="size-3.5" aria-hidden /> Choose CSV file
          <input type="file" accept=".csv,text/csv" className="sr-only" onChange={onFile} />
        </label>
        <Button
          disabled={!rows || !validHeader}
          loading={add.isPending}
          onClick={async () => {
            const result = await add.mutateAsync(csv).catch(() => null);
            if (result && result.errors.length === 0) setCsv("");
          }}
        >
          {"Add " + (rows || "") + (rows === 1 ? " contact" : " contacts")}
        </Button>
      </div>
      {add.error ? (
        <div className="mt-3">
          <ErrorAlert>{errorMessage(add.error)}</ErrorAlert>
        </div>
      ) : null}
      {add.data ? (
        <div className="mt-3 flex flex-col gap-2">
          <NoticeAlert>
            {add.data.added + " added" + (add.data.skipped ? ", " + add.data.skipped + " already in the list" : "") + "."}
          </NoticeAlert>
          {add.data.errors.length ? (
            <ErrorAlert>
              <ul className="list-disc pl-4">
                {add.data.errors.map((e) => (
                  <li key={e}>{e}</li>
                ))}
              </ul>
            </ErrorAlert>
          ) : null}
        </div>
      ) : null}
    </Card>
  );
}
