"use client";

import { PhoneOutgoing } from "lucide-react";
import { useState, type FormEvent } from "react";

import { ErrorAlert } from "@/components/ui/alert";
import { Button } from "@/components/ui/button";
import { Dialog, DialogContent, DialogTrigger } from "@/components/ui/dialog";
import { Field } from "@/components/ui/field";
import { Input, Select } from "@/components/ui/input";
import { Textarea } from "@/components/ui/textarea";
import { useAgents } from "@/lib/agent-queries";
import type { PhoneNumber } from "@/lib/api/client";
import { errorMessage } from "@/lib/api/errors";
import { looksInternational } from "@/lib/phone";
import { usePlaceCall } from "@/lib/phone-queries";

/** "name=value" lines -> variables. */
export function parseVariables(text: string): Record<string, string> {
  const result: Record<string, string> = {};
  for (const line of text.split(/\r?\n/)) {
    const at = line.indexOf("=");
    if (at > 0) result[line.slice(0, at).trim()] = line.slice(at + 1).trim();
  }
  return result;
}

export function CallDialog({ numbers }: { numbers: PhoneNumber[] }) {
  const [open, setOpen] = useState(false);
  const [agentId, setAgentId] = useState("");
  const [fromId, setFromId] = useState("");
  const [to, setTo] = useState("");
  const [variables, setVariables] = useState("");
  const agents = useAgents();
  const call = usePlaceCall();

  async function onSubmit(e: FormEvent) {
    e.preventDefault();
    const placed = await call
      .mutateAsync({
        agent_id: agentId,
        phone_number_id: fromId || numbers[0]?.id || "",
        to: to.trim(),
        variables: parseVariables(variables),
      })
      .catch(() => null);
    if (placed) {
      setOpen(false);
      setTo("");
      call.reset();
    }
  }

  return (
    <Dialog open={open} onOpenChange={setOpen}>
      <DialogTrigger asChild>
        <Button variant="secondary" disabled={numbers.length === 0}>
          <PhoneOutgoing /> Call a number
        </Button>
      </DialogTrigger>
      <DialogContent
        className="max-w-lg"
        title="Call a number"
        description="The agent calls the number and talks to whoever answers. The call shows up in the list below."
      >
        <form onSubmit={onSubmit} className="flex flex-col gap-4">
          {call.error ? <ErrorAlert>{errorMessage(call.error)}</ErrorAlert> : null}
          <Field label="Agent" htmlFor="call-agent" hint="Uses the latest published version, or the draft if none is published.">
            <Select id="call-agent" required value={agentId} onChange={(e) => setAgentId(e.target.value)}>
              <option value="">Choose an agent</option>
              {(agents.data ?? []).map((a) => (
                <option key={a.id} value={a.id}>
                  {a.name}
                </option>
              ))}
            </Select>
          </Field>
          <Field label="Call from" htmlFor="call-from">
            <Select id="call-from" value={fromId || numbers[0]?.id || ""} onChange={(e) => setFromId(e.target.value)}>
              {numbers.map((n) => (
                <option key={n.id} value={n.id}>
                  {n.number + (n.label ? " (" + n.label + ")" : "")}
                </option>
              ))}
            </Select>
          </Field>
          <Field label="Number to call" htmlFor="call-to" hint="International format, for example +14155550123.">
            <Input id="call-to" required className="font-mono" value={to} onChange={(e) => setTo(e.target.value)} />
          </Field>
          <Field
            label="Variables (optional)"
            htmlFor="call-vars"
            hint="One per line as name=value, for the agent's variables (for example customer_name=Ravi)."
          >
            <Textarea id="call-vars" rows={3} className="font-mono text-[12px]" value={variables} onChange={(e) => setVariables(e.target.value)} />
          </Field>
          <div className="flex justify-end gap-2">
            <Button type="button" variant="ghost" onClick={() => setOpen(false)}>
              Cancel
            </Button>
            <Button type="submit" loading={call.isPending} disabled={!agentId || !looksInternational(to)}>
              <PhoneOutgoing /> Call
            </Button>
          </div>
        </form>
      </DialogContent>
    </Dialog>
  );
}
