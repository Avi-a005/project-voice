"use client";

import { Plus } from "lucide-react";
import { useRouter } from "next/navigation";
import { useState, type FormEvent } from "react";

import { ErrorAlert } from "@/components/ui/alert";
import { Button } from "@/components/ui/button";
import { Dialog, DialogContent, DialogTrigger } from "@/components/ui/dialog";
import { Field } from "@/components/ui/field";
import { Input, Select } from "@/components/ui/input";
import { useAgents } from "@/lib/agent-queries";
import { errorMessage } from "@/lib/api/errors";
import { timeToMinutes } from "@/lib/phone";
import { useCreateCampaign, usePhoneNumbers } from "@/lib/phone-queries";

function browserTimezone(): string {
  try {
    return Intl.DateTimeFormat().resolvedOptions().timeZone || "UTC";
  } catch {
    return "UTC";
  }
}

export function CreateCampaignDialog() {
  const router = useRouter();
  const [open, setOpen] = useState(false);
  const [name, setName] = useState("");
  const [agentId, setAgentId] = useState("");
  const [numberId, setNumberId] = useState("");
  const [concurrent, setConcurrent] = useState("1");
  const [attempts, setAttempts] = useState("2");
  const [retry, setRetry] = useState("30");
  const [start, setStart] = useState("09:00");
  const [end, setEnd] = useState("20:00");
  const [timezone, setTimezone] = useState(browserTimezone);
  const [voicemail, setVoicemail] = useState<"continue" | "hang_up" | "leave_message">("continue");
  const [voicemailMessage, setVoicemailMessage] = useState("");
  const agents = useAgents();
  const numbers = usePhoneNumbers();
  const create = useCreateCampaign();
  const windowStart = timeToMinutes(start);
  const windowEnd = timeToMinutes(end);

  async function onSubmit(e: FormEvent) {
    e.preventDefault();
    if (windowStart === null || windowEnd === null) return;
    const created = await create
      .mutateAsync({
        name: name.trim(),
        agent_id: agentId,
        phone_number_id: numberId || numbers.data?.[0]?.id || "",
        max_concurrent: Number(concurrent) || 1,
        max_attempts: Number(attempts) || 1,
        retry_minutes: Number(retry) || 30,
        window_start: windowStart,
        window_end: windowEnd,
        timezone: timezone.trim() || "UTC",
        voicemail_action: voicemail,
        voicemail_message: voicemailMessage.trim(),
      })
      .catch(() => null);
    if (created) {
      setOpen(false);
      router.push("/campaigns/" + created.id);
    }
  }

  return (
    <Dialog open={open} onOpenChange={setOpen}>
      <DialogTrigger asChild>
        <Button>
          <Plus /> New campaign
        </Button>
      </DialogTrigger>
      <DialogContent
        className="max-w-lg"
        title="New campaign"
        description="An agent calls a list of people. You add the contacts next, then start it."
      >
        <form onSubmit={onSubmit} className="flex flex-col gap-4">
          {create.error ? <ErrorAlert>{errorMessage(create.error)}</ErrorAlert> : null}
          <Field label="Name" htmlFor="cmp-name">
            <Input id="cmp-name" required maxLength={80} value={name} onChange={(e) => setName(e.target.value)} />
          </Field>
          <Field label="Agent" htmlFor="cmp-agent">
            <Select id="cmp-agent" required value={agentId} onChange={(e) => setAgentId(e.target.value)}>
              <option value="">Choose an agent</option>
              {(agents.data ?? []).map((a) => (
                <option key={a.id} value={a.id}>
                  {a.name}
                </option>
              ))}
            </Select>
          </Field>
          <Field
            label="Call from"
            htmlFor="cmp-number"
            hint={numbers.data?.length ? undefined : "Add a phone number on the Phone page first."}
          >
            <Select id="cmp-number" required value={numberId || numbers.data?.[0]?.id || ""} onChange={(e) => setNumberId(e.target.value)}>
              {(numbers.data ?? []).map((n) => (
                <option key={n.id} value={n.id}>
                  {n.number + (n.label ? " (" + n.label + ")" : "")}
                </option>
              ))}
            </Select>
          </Field>
          <div className="grid grid-cols-3 gap-3">
            <Field label="Calls at once" htmlFor="cmp-concurrent">
              <Input id="cmp-concurrent" type="number" min={1} max={20} value={concurrent} onChange={(e) => setConcurrent(e.target.value)} />
            </Field>
            <Field label="Tries per person" htmlFor="cmp-attempts">
              <Input id="cmp-attempts" type="number" min={1} max={5} value={attempts} onChange={(e) => setAttempts(e.target.value)} />
            </Field>
            <Field label="Retry after (min)" htmlFor="cmp-retry">
              <Input id="cmp-retry" type="number" min={1} max={1440} value={retry} onChange={(e) => setRetry(e.target.value)} />
            </Field>
          </div>
          <div className="grid grid-cols-3 gap-3">
            <Field label="Call from" htmlFor="cmp-start">
              <Input id="cmp-start" type="time" required value={start} onChange={(e) => setStart(e.target.value)} />
            </Field>
            <Field label="Until" htmlFor="cmp-end">
              <Input id="cmp-end" type="time" required value={end} onChange={(e) => setEnd(e.target.value)} />
            </Field>
            <Field label="Time zone" htmlFor="cmp-tz">
              <Input id="cmp-tz" required value={timezone} onChange={(e) => setTimezone(e.target.value)} />
            </Field>
          </div>
          <Field
            label="If an answering machine picks up"
            htmlFor="cmp-voicemail"
            hint="Detection asks the phone provider to listen for a greeting and beep (it can add a few seconds)."
          >
            <Select
              id="cmp-voicemail"
              value={voicemail}
              onChange={(e) => setVoicemail(e.target.value as typeof voicemail)}
            >
              <option value="continue">Let the agent talk (no detection)</option>
              <option value="hang_up">Hang up and try again later</option>
              <option value="leave_message">Leave a message</option>
            </Select>
          </Field>
          {voicemail === "leave_message" ? (
            <Field label="Message" htmlFor="cmp-voicemail-message" hint="Spoken by the phone provider's voice after the beep.">
              <Input
                id="cmp-voicemail-message"
                required
                maxLength={1000}
                value={voicemailMessage}
                onChange={(e) => setVoicemailMessage(e.target.value)}
              />
            </Field>
          ) : null}
          <p className="-mt-2 text-[12px] text-muted">
            Busy, unanswered and failed calls are tried again. Calls only start inside the calling hours, in the
            time zone above. Set the same start and end time to call at any hour.
          </p>
          <div className="flex justify-end gap-2">
            <Button type="button" variant="ghost" onClick={() => setOpen(false)}>
              Cancel
            </Button>
            <Button
              type="submit"
              loading={create.isPending}
              disabled={!name.trim() || !agentId || !numbers.data?.length || windowStart === null || windowEnd === null}
            >
              Create
            </Button>
          </div>
        </form>
      </DialogContent>
    </Dialog>
  );
}
