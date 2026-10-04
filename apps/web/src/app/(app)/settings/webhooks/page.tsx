"use client";

import { ChevronDown, ChevronRight, Plus, RefreshCw, Send, Trash2, Webhook as WebhookIcon } from "lucide-react";
import { useState, type FormEvent } from "react";

import { KeyReveal } from "@/components/api-keys/key-reveal";
import { ErrorAlert } from "@/components/ui/alert";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardHeader } from "@/components/ui/card";
import { Dialog, DialogContent, DialogTrigger } from "@/components/ui/dialog";
import { EmptyState } from "@/components/ui/empty-state";
import { Field } from "@/components/ui/field";
import { Input } from "@/components/ui/input";
import { Spinner } from "@/components/ui/spinner";
import { Table, Td, Th } from "@/components/ui/table";
import type { Webhook, WebhookDelivery } from "@/lib/api/client";
import { useAgents } from "@/lib/agent-queries";
import { errorMessage } from "@/lib/api/errors";
import { formatRelative } from "@/lib/utils";
import {
  useCreateWebhook,
  useDeleteWebhook,
  useDeliveries,
  useEventTypes,
  useRedeliver,
  useRotateSecret,
  useSendTest,
  useUpdateWebhook,
  useWebhooks,
} from "@/lib/webhook-queries";

const DELIVERY_TONE: Record<string, "success" | "danger" | "signal" | "neutral"> = {
  succeeded: "success",
  failed: "danger",
  pending: "signal",
  delivering: "signal",
};

export default function WebhooksPage() {
  const hooks = useWebhooks();
  return (
    <Card>
      <CardHeader
        title="Webhooks"
        description="Send signed notifications to your systems when calls end, conversations start and more. Failed deliveries are retried for about a day."
        actions={<CreateWebhookDialog />}
      />
      {hooks.isPending ? (
        <div className="grid place-items-center py-10 text-muted">
          <Spinner />
        </div>
      ) : hooks.isError ? (
        <div className="p-5">
          <ErrorAlert>{errorMessage(hooks.error)}</ErrorAlert>
        </div>
      ) : hooks.data.length === 0 ? (
        <EmptyState
          icon={WebhookIcon}
          title="No webhooks yet"
          description="Add an https URL of your server. Each delivery is signed so you can verify it came from this platform."
          action={<CreateWebhookDialog />}
        />
      ) : (
        <ul>
          {hooks.data.map((hook) => (
            <WebhookRow key={hook.id} hook={hook} />
          ))}
        </ul>
      )}
    </Card>
  );
}

function EventPicker({ value, onChange }: { value: string[]; onChange: (events: string[]) => void }) {
  const types = useEventTypes();
  const all = value.includes("*");
  return (
    <fieldset className="flex flex-col gap-1.5">
      <legend className="mb-1 text-[13px] font-medium">Events</legend>
      <label className="flex items-center gap-2 text-[13px]">
        <input type="checkbox" checked={all} onChange={(e) => onChange(e.target.checked ? ["*"] : [])} />
        All events (including ones added later)
      </label>
      {(types.data ?? []).map((t) => (
        <label key={t.type} className={"flex items-start gap-2 text-[13px] " + (all ? "opacity-50" : "")}>
          <input
            type="checkbox"
            className="mt-0.5"
            disabled={all}
            checked={all || value.includes(t.type)}
            onChange={(e) => onChange(e.target.checked ? [...value, t.type] : value.filter((v) => v !== t.type))}
          />
          <span>
            <span className="font-mono text-[12px]">{t.type}</span>
            <span className="block text-[12px] text-muted">{t.description}</span>
          </span>
        </label>
      ))}
    </fieldset>
  );
}

/** Limits events to some agents (none ticked = every agent). */
function AgentPicker({ value, onChange }: { value: string[]; onChange: (ids: string[]) => void }) {
  const agents = useAgents();
  if (!agents.data?.length) return null;
  return (
    <fieldset className="flex flex-col gap-1.5">
      <legend className="mb-1 text-[13px] font-medium">Agents</legend>
      <p className="text-[12px] text-muted">
        Only events about the ticked agents. None ticked: every agent. Campaign and knowledge events are always sent.
      </p>
      {agents.data.map((a) => (
        <label key={a.id} className="flex items-center gap-2 text-[13px]">
          <input
            type="checkbox"
            checked={value.includes(a.id)}
            onChange={(e) => onChange(e.target.checked ? [...value, a.id] : value.filter((v) => v !== a.id))}
          />
          {a.name}
        </label>
      ))}
    </fieldset>
  );
}

function CreateWebhookDialog() {
  const [open, setOpen] = useState(false);
  const [url, setUrl] = useState("");
  const [description, setDescription] = useState("");
  const [events, setEvents] = useState<string[]>(["*"]);
  const [agentIds, setAgentIds] = useState<string[]>([]);
  const [secret, setSecret] = useState<string | null>(null);
  const create = useCreateWebhook();

  function reset() {
    setUrl("");
    setDescription("");
    setEvents(["*"]);
    setAgentIds([]);
    setSecret(null);
    create.reset();
  }

  async function onSubmit(e: FormEvent) {
    e.preventDefault();
    const created = await create.mutateAsync({ url: url.trim(), description: description.trim(), events, agent_ids: agentIds }).catch(() => null);
    if (created) setSecret(created.secret);
  }

  return (
    <Dialog
      open={open}
      onOpenChange={(next) => {
        if (!next && secret) return; // the secret must be acknowledged first
        setOpen(next);
        if (!next) reset();
      }}
    >
      <DialogTrigger asChild>
        <Button>
          <Plus /> Add webhook
        </Button>
      </DialogTrigger>
      <DialogContent
        className="max-w-lg"
        title={secret ? "Signing secret" : "Add a webhook"}
        description={secret ? "Use it to verify that deliveries come from this platform (see the SDKs)." : undefined}
      >
        {secret ? (
          <KeyReveal
            secret={secret}
            noun="signing secret"
            copyLabel="Copy signing secret"
            onDone={() => {
              setOpen(false);
              reset();
            }}
          />
        ) : (
          <form onSubmit={onSubmit} className="flex flex-col gap-4">
            {create.error ? <ErrorAlert>{errorMessage(create.error)}</ErrorAlert> : null}
            <Field label="URL" htmlFor="hook-url" hint="Your endpoint receives POST requests with a JSON event.">
              <Input
                id="hook-url"
                type="url"
                required
                placeholder="https://example.com/webhooks/voice"
                className="font-mono"
                value={url}
                onChange={(e) => setUrl(e.target.value)}
              />
            </Field>
            <Field label="Description (optional)" htmlFor="hook-description">
              <Input id="hook-description" maxLength={300} value={description} onChange={(e) => setDescription(e.target.value)} />
            </Field>
            <EventPicker value={events} onChange={setEvents} />
            <AgentPicker value={agentIds} onChange={setAgentIds} />
            <div className="flex justify-end gap-2">
              <Button type="button" variant="ghost" onClick={() => setOpen(false)}>
                Cancel
              </Button>
              <Button type="submit" loading={create.isPending} disabled={!url.trim() || events.length === 0}>
                Add webhook
              </Button>
            </div>
          </form>
        )}
      </DialogContent>
    </Dialog>
  );
}

function WebhookRow({ hook }: { hook: Webhook }) {
  const [expanded, setExpanded] = useState(false);
  const [secret, setSecret] = useState<string | null>(null);
  const update = useUpdateWebhook(hook.id);
  const remove = useDeleteWebhook();
  const rotate = useRotateSecret();
  const test = useSendTest();
  const error = update.error ?? remove.error ?? rotate.error ?? test.error;
  const failing = hook.failures_in_a_row > 0;

  return (
    <li className="border-b border-border last:border-b-0">
      <div className="flex flex-wrap items-center gap-3 px-5 py-4">
        <button
          type="button"
          aria-expanded={expanded}
          aria-label={(expanded ? "Hide" : "Show") + " deliveries for " + hook.url}
          onClick={() => setExpanded((v) => !v)}
          className="text-muted hover:text-text"
        >
          {expanded ? <ChevronDown className="size-4" /> : <ChevronRight className="size-4" />}
        </button>
        <span className="min-w-0 flex-1">
          <span className="block truncate font-mono text-[13px]">{hook.url}</span>
          <span className="block text-[12px] text-muted">
            {(hook.events.includes("*") ? "All events" : hook.events.join(", ")) +
              (hook.agent_ids.length ? " · " + hook.agent_ids.length + " agent(s)" : "") +
              " · secret ending " +
              hook.secret_hint +
              (hook.last_success_at ? " · last delivered " + formatRelative(hook.last_success_at) : "")}
          </span>
          {hook.disabled_reason ? (
            <span className="mt-1 block text-[12px] text-danger">{hook.disabled_reason}</span>
          ) : null}
        </span>
        {!hook.enabled ? <Badge>Disabled</Badge> : failing ? <Badge tone="danger">{hook.failures_in_a_row + " failed in a row"}</Badge> : <Badge tone="success">Active</Badge>}
        <Button size="sm" variant="secondary" loading={test.isPending} disabled={!hook.enabled} onClick={() => test.mutate(hook.id)}>
          <Send /> Send test
        </Button>
        <Button size="sm" variant="ghost" loading={update.isPending} onClick={() => update.mutate({ enabled: !hook.enabled })}>
          {hook.enabled ? "Disable" : "Enable"}
        </Button>
        <Button
          size="sm"
          variant="ghost"
          loading={rotate.isPending}
          onClick={async () => {
            if (!window.confirm("Replace the signing secret? Deliveries are signed with the new one right away.")) return;
            const rotated = await rotate.mutateAsync(hook.id).catch(() => null);
            if (rotated) setSecret(rotated.secret);
          }}
        >
          <RefreshCw /> New secret
        </Button>
        <Button
          size="icon"
          variant="ghost"
          aria-label={"Delete webhook " + hook.url}
          onClick={() => {
            if (window.confirm("Delete this webhook? Pending deliveries are dropped.")) remove.mutate(hook.id);
          }}
        >
          <Trash2 />
        </Button>
      </div>
      {error ? (
        <div className="px-5 pb-3">
          <ErrorAlert>{errorMessage(error)}</ErrorAlert>
        </div>
      ) : null}
      {test.data ? (
        <p className="px-5 pb-3 text-[12px] text-muted">
          {"Test event: " +
            (test.data.status === "succeeded"
              ? "delivered (HTTP " + test.data.response_status + ", " + test.data.response_ms + " ms)"
              : "not delivered (" + (test.data.error ?? "unknown error") + "); it will be retried")}
        </p>
      ) : null}
      {expanded ? <Deliveries hookId={hook.id} /> : null}
      <Dialog open={secret !== null} onOpenChange={() => undefined}>
        {secret ? (
          <DialogContent title="New signing secret">
            <KeyReveal secret={secret} noun="signing secret" copyLabel="Copy signing secret" onDone={() => setSecret(null)} />
          </DialogContent>
        ) : null}
      </Dialog>
    </li>
  );
}

function Deliveries({ hookId }: { hookId: string }) {
  const deliveries = useDeliveries(hookId);
  const redeliver = useRedeliver();
  const [open, setOpen] = useState<WebhookDelivery | null>(null);
  if (deliveries.isPending) {
    return (
      <div className="grid place-items-center py-6 text-muted">
        <Spinner />
      </div>
    );
  }
  if (deliveries.isError) return <ErrorAlert>{errorMessage(deliveries.error)}</ErrorAlert>;
  if (deliveries.data.length === 0) return <p className="px-5 pb-4 text-[13px] text-muted">No deliveries yet. Send a test event.</p>;
  return (
    <div className="border-t border-border bg-surface-2/40">
      <Table aria-label="Deliveries">
        <thead>
          <tr>
            <Th>Event</Th>
            <Th>Status</Th>
            <Th>Response</Th>
            <Th>Tries</Th>
            <Th>Created</Th>
            <Th className="text-right">
              <span className="sr-only">Actions</span>
            </Th>
          </tr>
        </thead>
        <tbody>
          {deliveries.data.map((d) => (
            <tr key={d.id}>
              <Td>
                <button type="button" className="font-mono text-[12px] hover:underline" onClick={() => setOpen(d)}>
                  {d.event_type}
                </button>
              </Td>
              <Td>
                <Badge tone={DELIVERY_TONE[d.status] ?? "neutral"}>{d.status}</Badge>
              </Td>
              <Td className="text-[12px] text-muted">
                {d.response_status ? "HTTP " + d.response_status + " · " + d.response_ms + " ms" : (d.error ?? "")}
                {d.next_attempt_at ? <span className="block">{"Next try " + formatRelative(d.next_attempt_at)}</span> : null}
              </Td>
              <Td className="tabular-nums">{d.attempts}</Td>
              <Td className="whitespace-nowrap text-[12px] text-muted">{formatRelative(d.created_at)}</Td>
              <Td className="text-right">
                {d.status === "succeeded" || d.status === "failed" ? (
                  <Button size="sm" variant="ghost" loading={redeliver.isPending && redeliver.variables === d.id} onClick={() => redeliver.mutate(d.id)}>
                    Send again
                  </Button>
                ) : null}
              </Td>
            </tr>
          ))}
        </tbody>
      </Table>
      <Dialog open={open !== null} onOpenChange={(next) => !next && setOpen(null)}>
        {open ? (
          <DialogContent className="max-w-2xl" title={open.event_type} description={"Event id " + open.event_id}>
            <pre className="max-h-[60vh] overflow-auto rounded-md bg-surface-2 p-3 font-mono text-[12px]">
              {JSON.stringify(open.payload, null, 2)}
            </pre>
          </DialogContent>
        ) : null}
      </Dialog>
    </div>
  );
}
