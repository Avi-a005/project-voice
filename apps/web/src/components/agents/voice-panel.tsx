"use client";

import { Headphones, Mic, PhoneOff } from "lucide-react";
import { useEffect, useRef, useState } from "react";

import { ErrorAlert } from "@/components/ui/alert";
import { Button } from "@/components/ui/button";
import { Select } from "@/components/ui/input";
import { useStartVoiceSession } from "@/lib/agent-queries";
import { getActiveWorkspaceId } from "@/lib/api/client";
import { errorMessage } from "@/lib/api/errors";
import { cn } from "@/lib/utils";
import { SourceList, ToolCallChips, type Source, type ToolActivity } from "./tool-calls";
import { VoiceCall, voiceSocketUrl, type CallState, type VoiceEvent } from "@/lib/voice-client";

type Phase = "listening" | "user" | "thinking" | "agent";
export interface Line {
  role: "user" | "agent" | "tool";
  text: string;
  interrupted?: boolean;
  tool?: ToolActivity;
}

export const STAGES: [string, string][] = [
  ["stt_ms", "Speech recognition"],
  ["llm_ms", "Model first word"],
  ["tts_ms", "First audio"],
  ["voice_to_voice_ms", "You stop talking to agent speaks"],
];

const PHASE_LABEL: Record<Phase, string> = {
  listening: "Listening",
  user: "You are speaking",
  thinking: "Thinking",
  agent: "Agent speaking",
};

/** Applies agent text to the transcript: extends the current agent line or starts one. */
export function appendAgentText(lines: Line[], text: string): Line[] {
  const last = lines[lines.length - 1];
  if (last && last.role === "agent" && !last.interrupted) {
    return [...lines.slice(0, -1), { ...last, text: last.text + text }];
  }
  return [...lines, { role: "agent", text }];
}

/** A tool call starts a tool line; its result completes the latest running call of that name. */
export function applyToolEvent(
  lines: Line[],
  event: { type: "tool_call"; name: string } | { type: "tool_result"; name: string; status: string; duration_ms: number },
): Line[] {
  if (event.type === "tool_call") {
    return [...lines, { role: "tool", text: event.name, tool: { id: "tool-" + lines.length, name: event.name } }];
  }
  for (let i = lines.length - 1; i >= 0; i--) {
    const line = lines[i];
    if (line?.tool && line.tool.name === event.name && line.tool.status === undefined) {
      const done = { ...line, tool: { ...line.tool, status: event.status, duration_ms: event.duration_ms } };
      return [...lines.slice(0, i), done, ...lines.slice(i + 1)];
    }
  }
  return lines;
}

/** Workflow steps entered during the call appear in the transcript. */
export function applyWorkflowEvent(lines: Line[], names: string[]): Line[] {
  return [
    ...lines,
    ...names.map((name, i) => ({
      role: "tool" as const,
      text: name,
      tool: { id: "step-" + (lines.length + i), name, kind: "step" as const },
    })),
  ];
}

export function markInterrupted(lines: Line[]): Line[] {
  const last = lines[lines.length - 1];
  return last && last.role === "agent" ? [...lines.slice(0, -1), { ...last, interrupted: true }] : lines;
}

export function VoicePanel({
  agentId,
  latestVersion,
  unsaved,
  canChat,
}: {
  agentId: string;
  latestVersion: number | null | undefined;
  unsaved: boolean;
  canChat: boolean;
}) {
  const startSession = useStartVoiceSession(agentId);
  const [target, setTarget] = useState("draft");
  const [state, setState] = useState<CallState | "idle">("idle");
  const [error, setError] = useState<string | null>(null);
  const [phase, setPhase] = useState<Phase>("listening");
  const [level, setLevel] = useState(0);
  const [lines, setLines] = useState<Line[]>([]);
  const [metrics, setMetrics] = useState<Record<string, unknown> | null>(null);
  const [sources, setSources] = useState<Source[]>([]);
  const [conversationId, setConversationId] = useState<string | null>(null);
  const [recorded, setRecorded] = useState(false);
  const callRef = useRef<VoiceCall | null>(null);

  useEffect(() => () => callRef.current?.hangUp(), []);

  function onEvent(event: VoiceEvent) {
    if (event.type === "ready") setRecorded(event.recording);
    else if (event.type === "user_started_speaking") setPhase("user");
    else if (event.type === "user_stopped_speaking") setPhase("thinking");
    else if (event.type === "transcript") setLines((l) => [...l, { role: "user", text: event.text }]);
    else if (event.type === "bot_text") setLines((l) => appendAgentText(l, event.text));
    else if (event.type === "tool_call" || event.type === "tool_result") setLines((l) => applyToolEvent(l, event));
    else if (event.type === "workflow") setLines((l) => applyWorkflowEvent(l, event.entered.map((n) => n.name)));
    else if (event.type === "bot_started_speaking") setPhase("agent");
    else if (event.type === "bot_stopped_speaking") setPhase("listening");
    else if (event.type === "interrupt") setLines(markInterrupted);
    else if (event.type === "turn_metrics") setMetrics(event);
    else if (event.type === "sources") setSources(event.sources);
    else if (event.type === "error") setError(event.message);
  }

  async function start() {
    setError(null);
    setLines([]);
    setMetrics(null);
    setPhase("listening");
    const session = await startSession
      .mutateAsync({ version: target === "draft" ? null : Number(target) })
      .catch((err: unknown) => {
        setError(errorMessage(err));
        return null;
      });
    if (!session) return;
    setConversationId(session.conversation.id);
    const greeting = session.conversation.messages[0];
    if (greeting) setLines([{ role: "agent", text: greeting.content }]);
    const call = new VoiceCall({
      onEvent,
      onLevel: setLevel,
      onState: (next, detail) => {
        setState(next);
        if (detail) setError(detail);
      },
    });
    callRef.current = call;
    await call.connect(
      voiceSocketUrl(session.ws_path, session.token),
      session.output_sample_rate,
      session.input_sample_rate,
    );
  }

  const live = state === "connecting" || state === "live";
  const versions = Array.from({ length: latestVersion ?? 0 }, (_, i) => (latestVersion ?? 0) - i);

  return (
    <div className="flex flex-1 flex-col overflow-hidden">
      <div className="flex-1 space-y-3 overflow-y-auto px-4 py-4">
        {error ? <ErrorAlert>{error}</ErrorAlert> : null}
        {!live && lines.length === 0 ? (
          <div className="flex flex-col gap-3 text-[13px] text-muted">
            <p className="flex items-start gap-2">
              <Headphones className="mt-0.5 size-4 shrink-0" aria-hidden />
              Use headphones so the agent does not hear itself through your speakers.
            </p>
            {unsaved ? <p className="text-signal">Save the draft to talk to your latest edits.</p> : null}
            <label className="flex flex-col gap-1.5 font-medium text-text">
              Talk to
              <Select value={target} onChange={(e) => setTarget(e.target.value)}>
                <option value="draft">Saved draft</option>
                {versions.map((v) => (
                  <option key={v} value={String(v)}>
                    {"Published v" + v}
                  </option>
                ))}
              </Select>
            </label>
          </div>
        ) : (
          <ol className="space-y-2" aria-live="polite">
            {lines.map((line, index) =>
              line.tool ? (
                <li key={index}>
                  <ToolCallChips calls={[line.tool]} />
                </li>
              ) : (
                <li key={index} className={cn("flex", line.role === "user" ? "justify-end" : "justify-start")}>
                  <span
                    className={cn(
                      "max-w-[85%] rounded-lg px-3 py-2 text-[13px]",
                      line.role === "user" ? "bg-text text-bg" : "bg-surface-2",
                    )}
                  >
                    {line.text}
                    {line.interrupted ? <span className="ml-1 text-[11px] text-subtle">(interrupted)</span> : null}
                  </span>
                </li>
              ),
            )}
          </ol>
        )}
        {metrics ? <MetricsTable metrics={metrics} /> : null}
        {sources.length ? (
          <div className="flex flex-col gap-1">
            <p className="text-[11px] font-semibold uppercase tracking-wide text-subtle">Last knowledge lookup</p>
            <SourceList sources={sources} />
          </div>
        ) : null}
        {!live && conversationId && recorded ? <Recording conversationId={conversationId} /> : null}
      </div>
      <footer className="flex items-center gap-3 border-t border-border p-3">
        {live ? (
          <>
            <span className="flex items-center gap-2 text-[13px] font-medium">
              <span className={cn("size-2 rounded-full", phase === "agent" ? "bg-signal" : "bg-success")} aria-hidden />
              {state === "connecting" ? "Connecting" : PHASE_LABEL[phase]}
            </span>
            <span className="h-1.5 flex-1 overflow-hidden rounded-full bg-surface-2" aria-label="Microphone level">
              <span
                className="block h-full rounded-full bg-success transition-[width]"
                style={{ width: Math.min(100, Math.round(level * 140)) + "%" }}
              />
            </span>
            <Button variant="danger" size="sm" onClick={() => callRef.current?.hangUp()}>
              <PhoneOff /> End
            </Button>
          </>
        ) : (
          <Button className="w-full" onClick={start} loading={startSession.isPending} disabled={!canChat}>
            <Mic /> {lines.length ? "Call again" : "Start voice call"}
          </Button>
        )}
      </footer>
    </div>
  );
}

function MetricsTable({ metrics }: { metrics: Record<string, unknown> }) {
  return (
    <div className="rounded-md border border-border p-3">
      <p className="mb-2 text-[11px] font-semibold uppercase tracking-wide text-subtle">Last reply timing</p>
      <dl className="grid grid-cols-[1fr_auto] gap-x-3 gap-y-1 text-[12px]">
        {[
          ...(typeof metrics.check_ms === "number" ? [["check_ms", "Step check"] as [string, string]] : []),
          ...(typeof metrics.retrieval_ms === "number" ? [["retrieval_ms", "Knowledge search"] as [string, string]] : []),
          ...STAGES.slice(0, -1),
          ...(typeof metrics.tool_ms === "number" ? [["tool_ms", "Tool calls"] as [string, string]] : []),
          ...STAGES.slice(-1),
        ].map(([key, label]) => (
          <div key={key} className="contents">
            <dt className={cn("text-muted", key === "voice_to_voice_ms" && "font-medium text-text")}>
              {key === "voice_to_voice_ms" && metrics.after_tool ? "You stop talking to answer (after tool)" : label}
            </dt>
            <dd className={cn("text-right font-mono", key === "voice_to_voice_ms" && "font-semibold")}>
              {typeof metrics[key] === "number" ? metrics[key] + " ms" : "-"}
            </dd>
          </div>
        ))}
      </dl>
    </div>
  );
}

function Recording({ conversationId }: { conversationId: string }) {
  const [url, setUrl] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  async function load() {
    const headers: Record<string, string> = {};
    const workspaceId = getActiveWorkspaceId();
    if (workspaceId) headers["x-workspace-id"] = workspaceId;
    const response = await fetch("/api/v1/conversations/" + conversationId + "/recording", { headers });
    if (!response.ok) {
      setError("The recording is not available yet. Try again in a moment.");
      return;
    }
    setUrl(URL.createObjectURL(await response.blob()));
  }
  if (url) return <audio controls src={url} className="w-full" aria-label="Call recording" />;
  return (
    <div className="flex flex-col gap-1">
      <Button variant="secondary" size="sm" onClick={load}>
        Load call recording
      </Button>
      {error ? <span className="text-[12px] text-danger">{error}</span> : null}
    </div>
  );
}
