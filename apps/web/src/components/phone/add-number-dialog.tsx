"use client";

import { Plus } from "lucide-react";
import Link from "next/link";
import { useState, type FormEvent } from "react";

import { ErrorAlert } from "@/components/ui/alert";
import { Button } from "@/components/ui/button";
import { Dialog, DialogContent, DialogTrigger } from "@/components/ui/dialog";
import { Field } from "@/components/ui/field";
import { Input, Select } from "@/components/ui/input";
import { useAgents } from "@/lib/agent-queries";
import { errorMessage } from "@/lib/api/errors";
import { looksInternational } from "@/lib/phone";
import { useCreateNumber, useOwnedNumbers } from "@/lib/phone-queries";
import { useCredentials } from "@/lib/provider-queries";

export function AddNumberDialog() {
  const [open, setOpen] = useState(false);
  const [credentialId, setCredentialId] = useState("");
  const [number, setNumber] = useState("");
  const [providerRef, setProviderRef] = useState<string | null>(null);
  const [label, setLabel] = useState("");
  const [agentId, setAgentId] = useState("");
  const credentials = useCredentials();
  const agents = useAgents();
  const owned = useOwnedNumbers(credentialId);
  const create = useCreateNumber();
  const accounts = (credentials.data ?? []).filter((c) => c.kinds.includes("telephony"));
  const available = (owned.data ?? []).filter((n) => !n.added);

  function reset() {
    setCredentialId("");
    setNumber("");
    setProviderRef(null);
    setLabel("");
    setAgentId("");
    create.reset();
  }

  function pick(value: string) {
    const found = available.find((n) => n.number === value);
    setNumber(value);
    setProviderRef(found?.provider_ref ?? null);
    if (found?.label && !label) setLabel(found.label);
  }

  async function onSubmit(e: FormEvent) {
    e.preventDefault();
    const created = await create
      .mutateAsync({
        credential_id: credentialId,
        number: number.trim(),
        label: label.trim(),
        provider_ref: providerRef,
        inbound_agent_id: agentId || null,
      })
      .catch(() => null);
    if (created) {
      setOpen(false);
      reset();
    }
  }

  return (
    <Dialog
      open={open}
      onOpenChange={(next) => {
        setOpen(next);
        if (!next) reset();
      }}
    >
      <DialogTrigger asChild>
        <Button>
          <Plus /> Add number
        </Button>
      </DialogTrigger>
      <DialogContent
        className="max-w-lg"
        title="Add a phone number"
        description="Use a number you already have with your phone provider. Calls to it are answered by the agent you choose."
      >
        <form onSubmit={onSubmit} className="flex flex-col gap-4">
          {create.error ? <ErrorAlert>{errorMessage(create.error)}</ErrorAlert> : null}
          <Field
            label="Phone account"
            htmlFor="pn-account"
            hint={
              accounts.length ? undefined : (
                <>
                  Connect Twilio, Telnyx or Vonage on the <Link href="/providers" className="underline">Providers</Link> page first.
                </>
              )
            }
          >
            <Select
              id="pn-account"
              required
              value={credentialId}
              onChange={(e) => {
                setCredentialId(e.target.value);
                setNumber("");
                setProviderRef(null);
              }}
            >
              <option value="">Choose an account</option>
              {accounts.map((c) => (
                <option key={c.id} value={c.id}>
                  {c.label}
                </option>
              ))}
            </Select>
          </Field>
          {available.length ? (
            <Field label="Numbers on this account" htmlFor="pn-owned">
              <Select id="pn-owned" value={providerRef ? number : ""} onChange={(e) => pick(e.target.value)}>
                <option value="">Choose a number, or type one below</option>
                {available.map((n) => (
                  <option key={n.number} value={n.number}>
                    {n.number + (n.label ? " (" + n.label + ")" : "")}
                  </option>
                ))}
              </Select>
            </Field>
          ) : null}
          {owned.error ? (
            <p className="text-[12px] text-muted">
              {"Could not list the account's numbers (" + errorMessage(owned.error) + "). You can still type one."}
            </p>
          ) : null}
          <Field label="Number" htmlFor="pn-number" hint="International format with country code, for example +14155550123.">
            <Input
              id="pn-number"
              required
              className="font-mono"
              placeholder="+14155550123"
              value={number}
              onChange={(e) => {
                setNumber(e.target.value);
                setProviderRef(null);
              }}
            />
          </Field>
          <Field label="Label (optional)" htmlFor="pn-label">
            <Input id="pn-label" maxLength={80} value={label} onChange={(e) => setLabel(e.target.value)} />
          </Field>
          <Field label="Agent that answers calls" htmlFor="pn-agent" hint="Leave empty to use the number only for outbound calls.">
            <Select id="pn-agent" value={agentId} onChange={(e) => setAgentId(e.target.value)}>
              <option value="">No agent (incoming calls are declined)</option>
              {(agents.data ?? []).map((a) => (
                <option key={a.id} value={a.id}>
                  {a.name}
                </option>
              ))}
            </Select>
          </Field>
          <div className="flex justify-end gap-2">
            <Button type="button" variant="ghost" onClick={() => setOpen(false)}>
              Cancel
            </Button>
            <Button type="submit" loading={create.isPending} disabled={!credentialId || !looksInternational(number)}>
              Add number
            </Button>
          </div>
        </form>
      </DialogContent>
    </Dialog>
  );
}
