"use client";

import { Play } from "lucide-react";
import Link from "next/link";
import { useRef, useState } from "react";

import { ErrorAlert } from "@/components/ui/alert";
import { Button } from "@/components/ui/button";
import { Card, CardBody, CardHeader } from "@/components/ui/card";
import { Field } from "@/components/ui/field";
import { Input, Select } from "@/components/ui/input";
import type { EditableConfig as AgentConfig } from "@/lib/agent-config";
import type { Credential } from "@/lib/api/client";
import { CallBehaviorCard, PhoneCallsCard, SpeechInputCard } from "./call-settings";
import { errorMessage } from "@/lib/api/errors";
import {
  fetchSpeechPreview,
  useCredentialModels,
  useCredentialVoices,
  useCredentials,
} from "@/lib/provider-queries";

interface PanelProps {
  config: AgentConfig;
  onChange: (config: AgentConfig) => void;
  disabled: boolean;
}

export function ModelPanel({ config, onChange, disabled }: PanelProps) {
  const credentials = useCredentials();
  const all = credentials.data ?? [];
  const llmCredentials = all.filter((c) => c.kinds.includes("llm"));
  const ttsCredentials = all.filter((c) => c.kinds.includes("tts"));

  return (
    <div className="flex flex-col gap-5">
      <Card>
        <CardHeader
          title="Language model"
          description="Fast models feel natural in conversation. Aim for under half a second to the first word."
        />
        <CardBody className="flex flex-col gap-4">
          {llmCredentials.length === 0 ? (
            <NoProviders kind="language model" />
          ) : (
            <LlmFields config={config} onChange={onChange} disabled={disabled} credentials={llmCredentials} />
          )}
        </CardBody>
      </Card>
      <Card>
        <CardHeader
          title="Voice"
          description="Used by real-time voice in the next phase. You can already preview it here."
        />
        <CardBody className="flex flex-col gap-4">
          {ttsCredentials.length === 0 ? (
            <NoProviders kind="text-to-speech" />
          ) : (
            <VoiceFields config={config} onChange={onChange} disabled={disabled} credentials={ttsCredentials} />
          )}
        </CardBody>
      </Card>
      <SpeechInputCard config={config} onChange={onChange} disabled={disabled} credentials={all} />
      <CallBehaviorCard config={config} onChange={onChange} disabled={disabled} />
      <PhoneCallsCard config={config} onChange={onChange} disabled={disabled} />
    </div>
  );
}

function NoProviders({ kind }: { kind: string }) {
  return (
    <p className="text-[13px] text-muted">
      {"No " + kind + " provider is connected yet. "}
      <Link href="/providers" className="font-medium text-text underline-offset-4 hover:underline">
        Connect one on the Providers page
      </Link>
      .
    </p>
  );
}

function LlmFields({ config, onChange, disabled, credentials }: PanelProps & { credentials: Credential[] }) {
  const llm = config.llm;
  const credentialId = llm.credential_id ?? "";
  const models = useCredentialModels(credentialId, "llm", Boolean(credentialId));
  const set = (patch: Partial<AgentConfig["llm"]>) => onChange({ ...config, llm: { ...llm, ...patch } });

  return (
    <>
      <div className="grid gap-4 sm:grid-cols-2">
        <Field label="Provider" htmlFor="llm-credential">
          <Select
            id="llm-credential"
            value={credentialId}
            disabled={disabled}
            onChange={(e) => set({ credential_id: e.target.value || null, model: null })}
          >
            <option value="">Choose a provider</option>
            {credentials.map((c) => (
              <option key={c.id} value={c.id}>
                {c.label}
              </option>
            ))}
          </Select>
        </Field>
        <Field
          label="Model"
          htmlFor="llm-model"
          hint={models.isError ? "Could not list models; type the model name." : undefined}
        >
          <Input
            id="llm-model"
            list="llm-model-options"
            value={llm.model ?? ""}
            placeholder={models.isPending && credentialId ? "Loading models" : "Model name"}
            disabled={disabled || !credentialId}
            onChange={(e) => set({ model: e.target.value || null })}
          />
          <datalist id="llm-model-options">
            {(models.data ?? []).map((m) => (
              <option key={m.id} value={m.id} />
            ))}
          </datalist>
        </Field>
      </div>
      <div className="grid gap-4 sm:grid-cols-2">
        <Field
          label="Creativity (temperature)"
          htmlFor="llm-temperature"
          hint="Lower is more consistent. Some hosted models ignore this."
        >
          <Input
            id="llm-temperature"
            type="number"
            min={0}
            max={2}
            step={0.1}
            value={llm.temperature ?? ""}
            disabled={disabled}
            onChange={(e) => set({ temperature: e.target.value === "" ? null : Number(e.target.value) })}
          />
        </Field>
        <Field
          label="Max reply length (tokens)"
          htmlFor="llm-max-tokens"
          hint="Spoken replies rarely need more than 300."
        >
          <Input
            id="llm-max-tokens"
            type="number"
            min={16}
            max={4096}
            value={llm.max_tokens}
            disabled={disabled}
            onChange={(e) => set({ max_tokens: Number(e.target.value) || 300 })}
          />
        </Field>
      </div>
    </>
  );
}

const PLACEHOLDER_PATTERN = /\{\{[^}]*\}\}/g;

function VoiceFields({ config, onChange, disabled, credentials }: PanelProps & { credentials: Credential[] }) {
  const voice = config.voice;
  const credentialId = voice.credential_id ?? "";
  const voices = useCredentialVoices(credentialId, Boolean(credentialId));
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);
  const audioRef = useRef<HTMLAudioElement | null>(null);
  const set = (patch: Partial<AgentConfig["voice"]>) =>
    onChange({ ...config, voice: { ...voice, ...patch } });
  const sample =
    config.first_message.replace(PLACEHOLDER_PATTERN, "").trim() || "Hello, how can I help you today?";

  async function preview() {
    if (!voice.voice_id || !credentialId) return;
    setError(null);
    setLoading(true);
    try {
      const blob = await fetchSpeechPreview(credentialId, {
        text: sample.slice(0, 300),
        voice: voice.voice_id,
        model: voice.model,
      });
      audioRef.current?.pause();
      audioRef.current = new Audio(URL.createObjectURL(blob));
      await audioRef.current.play();
    } catch (err) {
      setError(errorMessage(err));
    } finally {
      setLoading(false);
    }
  }

  return (
    <>
      {error ? <ErrorAlert>{error}</ErrorAlert> : null}
      <div className="grid gap-4 sm:grid-cols-2">
        <Field label="Provider" htmlFor="tts-credential">
          <Select
            id="tts-credential"
            value={credentialId}
            disabled={disabled}
            onChange={(e) => set({ credential_id: e.target.value || null, voice_id: null })}
          >
            <option value="">No voice</option>
            {credentials.map((c) => (
              <option key={c.id} value={c.id}>
                {c.label}
              </option>
            ))}
          </Select>
        </Field>
        <Field label="Voice" htmlFor="tts-voice">
          <Select
            id="tts-voice"
            value={voice.voice_id ?? ""}
            disabled={disabled || !credentialId || voices.isPending}
            onChange={(e) => set({ voice_id: e.target.value || null })}
          >
            <option value="">{voices.isPending && credentialId ? "Loading voices" : "Choose a voice"}</option>
            {(voices.data ?? []).map((v) => (
              <option key={v.id} value={v.id}>
                {v.name + (v.language ? " (" + v.language + ")" : "")}
              </option>
            ))}
          </Select>
        </Field>
      </div>
      <div>
        <Button variant="secondary" onClick={preview} loading={loading} disabled={!voice.voice_id}>
          <Play /> Hear the opening line
        </Button>
      </div>
    </>
  );
}
