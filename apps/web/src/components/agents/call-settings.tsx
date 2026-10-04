"use client";

import Link from "next/link";

import { Card, CardBody, CardHeader } from "@/components/ui/card";
import { Field } from "@/components/ui/field";
import { Input, Select } from "@/components/ui/input";
import type { EditableConfig as AgentConfig } from "@/lib/agent-config";
import type { Credential } from "@/lib/api/client";
import { useCredentialModels } from "@/lib/provider-queries";

interface Props {
  config: AgentConfig;
  onChange: (config: AgentConfig) => void;
  disabled: boolean;
  credentials: Credential[];
}

export function SpeechInputCard({ config, onChange, disabled, credentials }: Props) {
  const stt = config.stt;
  const credentialId = stt.credential_id ?? "";
  const models = useCredentialModels(credentialId, "stt", Boolean(credentialId));
  const set = (patch: Partial<AgentConfig["stt"]>) => onChange({ ...config, stt: { ...stt, ...patch } });
  const sttCredentials = credentials.filter((c) => c.kinds.includes("stt"));

  return (
    <Card>
      <CardHeader
        title="Speech recognition"
        description="Turns the caller voice into text. Needed for voice calls."
      />
      <CardBody className="flex flex-col gap-4">
        {sttCredentials.length === 0 ? (
          <p className="text-[13px] text-muted">
            {"No speech-to-text provider is connected. "}
            <Link href="/providers" className="font-medium text-text underline-offset-4 hover:underline">
              Connect one
            </Link>
            {" (for example a self-hosted Whisper server)."}
          </p>
        ) : (
          <div className="grid gap-4 sm:grid-cols-2">
            <Field label="Provider" htmlFor="stt-credential">
              <Select
                id="stt-credential"
                value={credentialId}
                disabled={disabled}
                onChange={(e) => set({ credential_id: e.target.value || null, model: null })}
              >
                <option value="">Choose a provider</option>
                {sttCredentials.map((c) => (
                  <option key={c.id} value={c.id}>
                    {c.label}
                  </option>
                ))}
              </Select>
            </Field>
            <Field label="Model (optional)" htmlFor="stt-model" hint="Leave empty to use the provider default.">
              <Input
                id="stt-model"
                list="stt-model-options"
                value={stt.model ?? ""}
                disabled={disabled || !credentialId}
                placeholder="Provider default"
                onChange={(e) => set({ model: e.target.value || null })}
              />
              <datalist id="stt-model-options">
                {(models.data ?? []).map((m) => (
                  <option key={m.id} value={m.id} />
                ))}
              </datalist>
            </Field>
          </div>
        )}
      </CardBody>
    </Card>
  );
}

export function CallBehaviorCard({ config, onChange, disabled }: Omit<Props, "credentials">) {
  const turn = config.turn;
  const setTurn = (patch: Partial<AgentConfig["turn"]>) => onChange({ ...config, turn: { ...turn, ...patch } });
  return (
    <Card>
      <CardHeader title="Call behavior" description="How the agent takes turns in a voice conversation." />
      <CardBody className="flex flex-col gap-4">
        <Field
          label={"Pause before replying: " + turn.stop_secs.toFixed(1) + " s"}
          htmlFor="turn-stop"
          hint="An end-of-turn model decides whether the caller has finished. Raise this if people get cut off while thinking."
        >
          <input
            id="turn-stop"
            type="range"
            min={0.2}
            max={2}
            step={0.1}
            value={turn.stop_secs}
            disabled={disabled}
            onChange={(e) => setTurn({ stop_secs: Number(e.target.value) })}
            className="accent-[var(--signal)]"
          />
        </Field>
        <label className="flex items-start gap-2 text-[13px]">
          <input
            type="checkbox"
            checked={turn.allow_interruptions}
            disabled={disabled}
            onChange={(e) => setTurn({ allow_interruptions: e.target.checked })}
            className="mt-0.5 accent-[var(--signal)]"
          />
          <span>
            <span className="font-medium">Let callers interrupt</span>
            <span className="block text-[12px] text-muted">The agent stops talking as soon as the caller speaks.</span>
          </span>
        </label>
        <label className="flex items-start gap-2 text-[13px]">
          <input
            type="checkbox"
            checked={config.recording}
            disabled={disabled}
            onChange={(e) => onChange({ ...config, recording: e.target.checked })}
            className="mt-0.5 accent-[var(--signal)]"
          />
          <span>
            <span className="font-medium">Record calls</span>
            <span className="block text-[12px] text-muted">
              Saves call audio on this server. Tell callers when you record them.
            </span>
          </span>
        </label>
      </CardBody>
    </Card>
  );
}

export function PhoneCallsCard({ config, onChange, disabled }: Omit<Props, "credentials">) {
  const phone = config.phone;
  const set = (patch: Partial<AgentConfig["phone"]>) => onChange({ ...config, phone: { ...phone, ...patch } });
  return (
    <Card>
      <CardHeader title="Phone calls" description="Only used when the agent answers or makes phone calls." />
      <CardBody className="flex flex-col gap-4">
        <label className="flex items-start gap-2 text-[13px]">
          <input
            type="checkbox"
            checked={phone.keypad}
            disabled={disabled}
            onChange={(e) => set({ keypad: e.target.checked })}
            className="mt-0.5 accent-[var(--signal)]"
          />
          <span>
            <span className="font-medium">Keypad input</span>
            <span className="block text-[12px] text-muted">
              Keys the caller presses reach the agent as text (for example a menu choice or an account number). # sends
              them at once.
            </span>
          </span>
        </label>
        <div className="grid gap-4 sm:grid-cols-2">
          <Field
            label="Transfer to a person (optional)"
            htmlFor="transfer-number"
            hint="When set, the agent can hand the caller to this number."
          >
            <Input
              id="transfer-number"
              type="tel"
              placeholder="+14155550123"
              value={phone.transfer_number ?? ""}
              disabled={disabled}
              onChange={(e) => set({ transfer_number: e.target.value.trim() || null })}
            />
          </Field>
          <Field label="Said before transferring" htmlFor="transfer-message">
            <Input
              id="transfer-message"
              maxLength={300}
              value={phone.transfer_message}
              disabled={disabled || !phone.transfer_number}
              onChange={(e) => set({ transfer_message: e.target.value })}
            />
          </Field>
        </div>
      </CardBody>
    </Card>
  );
}
