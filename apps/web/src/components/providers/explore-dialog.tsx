"use client";

import { Play, Search, Square } from "lucide-react";
import { useEffect, useRef, useState } from "react";

import { ErrorAlert } from "@/components/ui/alert";
import { Button } from "@/components/ui/button";
import { Dialog, DialogContent } from "@/components/ui/dialog";
import { Field } from "@/components/ui/field";
import { Input, Select } from "@/components/ui/input";
import { Spinner } from "@/components/ui/spinner";
import type { Credential, Provider, ProviderKind } from "@/lib/api/client";
import { errorMessage } from "@/lib/api/errors";
import {
  fetchSpeechPreview,
  useCredentialModels,
  useCredentialVoices,
} from "@/lib/provider-queries";
import { cn } from "@/lib/utils";
import { KIND_LABELS } from "./provider-tile";

export function ExploreDialog({
  credential,
  provider,
  open,
  onOpenChange,
}: {
  credential: Credential;
  provider: Provider | undefined;
  open: boolean;
  onOpenChange: (open: boolean) => void;
}) {
  const kinds = credential.kinds;
  const [tab, setTab] = useState<ProviderKind>(kinds[0] ?? "llm");
  const source = provider?.name ?? credential.provider;

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent
        className="max-w-xl"
        title={credential.label}
        description={"Live data from " + source + " using this credential."}
      >
        {kinds.length > 1 ? (
          <div role="tablist" className="mb-4 flex gap-1 border-b border-border">
            {kinds.map((kind) => (
              <button
                key={kind}
                role="tab"
                type="button"
                aria-selected={tab === kind}
                onClick={() => setTab(kind)}
                className={cn(
                  "-mb-px border-b-2 px-3 py-2 text-[13px]",
                  tab === kind
                    ? "border-signal font-medium"
                    : "border-transparent text-muted hover:text-text",
                )}
              >
                {KIND_LABELS[kind]}
              </button>
            ))}
          </div>
        ) : null}
        {open ? <KindPanel credential={credential} provider={provider} kind={tab} /> : null}
      </DialogContent>
    </Dialog>
  );
}

function KindPanel({
  credential,
  provider,
  kind,
}: {
  credential: Credential;
  provider: Provider | undefined;
  kind: ProviderKind;
}) {
  const support = provider?.kinds.find((k) => k.kind === kind);
  if (kind === "tts") {
    return <VoicePreview credential={credential} defaultModel={support?.default_model} />;
  }
  if (!support?.capabilities.includes("model_listing")) {
    return <p className="text-[13px] text-muted">This provider does not list its models.</p>;
  }
  return <ModelList credential={credential} kind={kind} defaultModel={support.default_model} />;
}

function ModelList({
  credential,
  kind,
  defaultModel,
}: {
  credential: Credential;
  kind: ProviderKind;
  defaultModel: string | null | undefined;
}) {
  const models = useCredentialModels(credential.id, kind, true);
  const [query, setQuery] = useState("");
  if (models.isPending) return <Loading />;
  if (models.isError) return <ErrorAlert>{errorMessage(models.error)}</ErrorAlert>;
  const q = query.trim().toLowerCase();
  const shown = models.data.filter(
    (m) => !q || m.id.toLowerCase().includes(q) || (m.name ?? "").toLowerCase().includes(q),
  );
  return (
    <div className="flex flex-col gap-3">
      <div className="relative">
        <Search
          className="pointer-events-none absolute left-2.5 top-2.5 size-4 text-subtle"
          aria-hidden
        />
        <Input
          aria-label="Filter models"
          placeholder={"Filter " + models.data.length + " models"}
          value={query}
          onChange={(e) => setQuery(e.target.value)}
          className="pl-8"
        />
      </div>
      <ul className="max-h-72 overflow-y-auto rounded-md border border-border">
        {shown.length === 0 ? (
          <li className="px-3 py-6 text-center text-[13px] text-muted">No matching models</li>
        ) : (
          shown.map((m) => (
            <li
              key={m.id}
              className="flex items-center justify-between gap-3 border-b border-border px-3 py-2 last:border-b-0"
            >
              <code className="truncate font-mono text-[12px]">{m.id}</code>
              <span className="shrink-0 text-[12px] text-muted">
                {m.id === defaultModel ? "Default" : m.name && m.name !== m.id ? m.name : ""}
              </span>
            </li>
          ))
        )}
      </ul>
    </div>
  );
}

function Loading() {
  return (
    <div className="grid place-items-center py-8 text-muted">
      <Spinner />
    </div>
  );
}

function VoicePreview({
  credential,
  defaultModel,
}: {
  credential: Credential;
  defaultModel: string | null | undefined;
}) {
  const voices = useCredentialVoices(credential.id, true);
  const [voice, setVoice] = useState("");
  const [text, setText] = useState("Hello! This is a quick preview of how I sound.");
  const [state, setState] = useState<"idle" | "loading" | "playing">("idle");
  const [error, setError] = useState<string | null>(null);
  const [latency, setLatency] = useState<number | null>(null);
  const audioRef = useRef<HTMLAudioElement | null>(null);
  const urlRef = useRef<string | null>(null);

  useEffect(
    () => () => {
      audioRef.current?.pause();
      if (urlRef.current) URL.revokeObjectURL(urlRef.current);
    },
    [],
  );

  if (voices.isPending) return <Loading />;
  if (voices.isError) return <ErrorAlert>{errorMessage(voices.error)}</ErrorAlert>;
  const selected = voice || voices.data[0]?.id || "";

  async function play() {
    if (state === "playing") {
      audioRef.current?.pause();
      setState("idle");
      return;
    }
    setError(null);
    setState("loading");
    const started = performance.now();
    try {
      const blob = await fetchSpeechPreview(credential.id, {
        text,
        voice: selected,
        model: defaultModel,
      });
      setLatency(Math.round(performance.now() - started));
      if (urlRef.current) URL.revokeObjectURL(urlRef.current);
      urlRef.current = URL.createObjectURL(blob);
      const audio = new Audio(urlRef.current);
      audioRef.current = audio;
      audio.onended = () => setState("idle");
      await audio.play();
      setState("playing");
    } catch (err) {
      setError(errorMessage(err));
      setState("idle");
    }
  }

  return (
    <div className="flex flex-col gap-4">
      {error ? <ErrorAlert>{error}</ErrorAlert> : null}
      <Field label={"Voice (" + voices.data.length + " available)"} htmlFor="preview-voice">
        <Select id="preview-voice" value={selected} onChange={(e) => setVoice(e.target.value)}>
          {voices.data.map((v) => (
            <option key={v.id} value={v.id}>
              {v.name + (v.language ? " (" + v.language + ")" : "")}
            </option>
          ))}
        </Select>
      </Field>
      <Field
        label="Text"
        htmlFor="preview-text"
        hint={text.length + "/300 characters. Uses your provider quota."}
      >
        <textarea
          id="preview-text"
          value={text}
          maxLength={300}
          rows={3}
          onChange={(e) => setText(e.target.value)}
          className="w-full resize-none rounded-md border border-border bg-surface px-3 py-2 text-sm hover:border-border-strong focus-visible:border-signal focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-signal/25"
        />
      </Field>
      <div className="flex items-center gap-3">
        <Button onClick={play} loading={state === "loading"} disabled={!selected || !text.trim()}>
          {state === "playing" ? <Square /> : <Play />}
          {state === "playing" ? "Stop" : "Play preview"}
        </Button>
        {latency !== null ? (
          <span className="text-[12px] text-muted">Audio ready in {latency} ms</span>
        ) : null}
      </div>
    </div>
  );
}
