"use client";

import { AlertTriangle, RotateCcw, Send } from "lucide-react";
import { useQueryClient } from "@tanstack/react-query";
import { useEffect, useRef, useState, type FormEvent } from "react";

import { ErrorAlert } from "@/components/ui/alert";
import { Button } from "@/components/ui/button";
import { Input, Select } from "@/components/ui/input";
import { Textarea } from "@/components/ui/textarea";
import { useStartConversation } from "@/lib/agent-queries";
import type { ChatMessage, Conversation } from "@/lib/api/client";
import { errorMessage } from "@/lib/api/errors";
import { sendMessage } from "@/lib/chat-stream";
import { cn } from "@/lib/utils";
import { SourceList, ToolCallChips, sourcesFromMetrics, toolsFromMetrics, type Source, type ToolActivity } from "./tool-calls";
import { VoicePanel } from "./voice-panel";

interface PlaygroundProps {
  agentId: string;
  latestVersion: number | null | undefined;
  variables: { name: string; default: string }[];
  /** Node names of the saved workflow, to show the current step. */
  workflowNodes?: Record<string, string>;
  unsaved: boolean;
  canChat: boolean;
}

export function Playground({ agentId, latestVersion, variables, unsaved, canChat, workflowNodes }: PlaygroundProps) {
  const start = useStartConversation(agentId);
  const queryClient = useQueryClient();
  const [mode, setMode] = useState<"text" | "voice">("text");
  const [target, setTarget] = useState<string>("draft");
  const [values, setValues] = useState<Record<string, string>>({});
  const [conversation, setConversation] = useState<Conversation | null>(null);
  const [messages, setMessages] = useState<ChatMessage[]>([]);
  const [streaming, setStreaming] = useState<string | null>(null);
  const [liveTools, setLiveTools] = useState<ToolActivity[]>([]);
  const [liveSources, setLiveSources] = useState<Source[]>([]);
  const [step, setStep] = useState<string | null>(null);
  const [ended, setEnded] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [input, setInput] = useState("");
  const abortRef = useRef<AbortController | null>(null);
  const endRef = useRef<HTMLDivElement | null>(null);

  useEffect(() => () => abortRef.current?.abort(), []);
  useEffect(() => {
    endRef.current?.scrollIntoView({ block: "end" });
  }, [messages, streaming]);

  async function begin() {
    setError(null);
    const overrides = Object.fromEntries(Object.entries(values).filter(([, v]) => v.trim() !== ""));
    const created = await start
      .mutateAsync({ version: target === "draft" ? null : Number(target), variables: overrides })
      .catch((err: unknown) => {
        setError(errorMessage(err));
        return null;
      });
    if (created) {
      setConversation(created);
      setMessages(created.messages);
      const state = created.workflow_state as { node_id?: string; ended?: boolean } | null | undefined;
      setStep(state?.node_id ? (workflowNodes?.[state.node_id] ?? state.node_id) : null);
      setEnded(Boolean(state?.ended));
    }
  }

  async function onSend(e?: FormEvent) {
    e?.preventDefault();
    const content = input.trim();
    if (!conversation || !content || streaming !== null) return;
    setInput("");
    setError(null);
    setStreaming("");
    setLiveTools([]);
    setLiveSources([]);
    const controller = new AbortController();
    abortRef.current = controller;
    try {
      for await (const event of sendMessage(conversation.id, content, controller.signal)) {
        if (event.event === "user") setMessages((m) => [...m, event.data.message]);
        else if (event.event === "delta") setStreaming((s) => (s ?? "") + event.data.text);
        else if (event.event === "sources") setLiveSources((s) => [...s, ...event.data.sources])
        else if (event.event === "tool_call")
          setLiveTools((t) => [...t, { id: event.data.id, name: event.data.name }]);
        else if (event.event === "workflow") {
          if (event.data.node) setStep(event.data.node.name || event.data.node.id);
          if (event.data.ended) {
            setStep(null);
            setEnded(true);
          }
          const names = event.data.entered.map((n) => n.name);
          if (names.length) {
            setLiveTools((t) => [...t, ...names.map((name, i) => ({ id: "wf-" + t.length + "-" + i, name, kind: "step" as const }))]);
          }
        } else if (event.event === "tool_result")
          setLiveTools((t) => t.map((c) => (c.id === event.data.id ? { ...c, ...event.data } : c)));
        else if (event.event === "done") {
          setMessages((m) => [...m, event.data.message]);
          // Tool calls were recorded; refresh any open trace lists.
          if (event.data.message.metrics?.tools) void queryClient.invalidateQueries({ queryKey: ["tool-executions"] });
        }
        else if (event.event === "error") setError(event.data.message);
      }
    } catch (err) {
      if (!controller.signal.aborted) setError(errorMessage(err));
    } finally {
      setStreaming(null);
    }
  }

  return (
    <div className="flex h-full min-h-[520px] flex-col rounded-lg border border-border bg-surface shadow-card">
      <header className="flex items-center justify-between gap-2 border-b border-border px-4 py-3">
        <div>
          <h2 className="text-sm font-semibold">Playground</h2>
          <div role="tablist" aria-label="Playground mode" className="mt-1 flex gap-1">
            {(["text", "voice"] as const).map((m) => (
              <button
                key={m}
                role="tab"
                type="button"
                aria-selected={mode === m}
                onClick={() => setMode(m)}
                className={cn(
                  "rounded-sm px-2 py-0.5 text-[12px] capitalize",
                  mode === m ? "bg-signal-soft font-medium text-signal" : "text-muted hover:text-text",
                )}
              >
                {m}
              </button>
            ))}
          </div>
        </div>
        {mode === "text" && conversation ? (
          <Button
            variant="ghost"
            size="sm"
            onClick={() => {
              abortRef.current?.abort();
              setConversation(null);
              setMessages([]);
              setError(null);
              setStep(null);
              setEnded(false);
            }}
          >
            <RotateCcw /> New
          </Button>
        ) : null}
      </header>

      {mode === "voice" ? (
        <VoicePanel agentId={agentId} latestVersion={latestVersion} unsaved={unsaved} canChat={canChat} />
      ) : conversation === null ? (
        <SetupForm
          target={target}
          setTarget={setTarget}
          latestVersion={latestVersion}
          variables={variables}
          values={values}
          setValues={setValues}
          unsaved={unsaved}
          canChat={canChat}
          starting={start.isPending}
          error={error}
          onStart={begin}
        />
      ) : (
        <>
          {step || ended ? (
            <div className="flex items-center gap-2 border-b border-border px-4 py-1.5 text-[12px]" aria-label="Workflow position">
              <span className="text-subtle">{ended ? "Workflow" : "Step"}</span>
              <span className="font-medium">{ended ? "Conversation ended" : step}</span>
            </div>
          ) : null}
          <ol className="flex-1 space-y-3 overflow-y-auto px-4 py-4" aria-live="polite">
            {messages.map((m) => (
              <Bubble key={m.id} message={m} />
            ))}
            {streaming !== null ? (
              <li className="flex flex-col items-start gap-1">
                <div className="max-w-[85%] rounded-lg bg-surface-2 px-3 py-2 text-[13px]">
                  {streaming || <span className="text-muted">Thinking...</span>}
                </div>
                <ToolCallChips calls={liveTools} />
                <SourceList sources={liveSources} />
              </li>
            ) : null}
            <div ref={endRef} />
          </ol>
          {error ? (
            <div className="px-4 pb-2">
              <ErrorAlert>{error}</ErrorAlert>
            </div>
          ) : null}
          <form onSubmit={onSend} className="flex items-end gap-2 border-t border-border p-3">
            <Textarea
              aria-label="Message"
              rows={1}
              value={input}
              placeholder={ended ? "This conversation has ended. Start a new one." : "Say something to the agent"}
              disabled={ended}
              onChange={(e) => setInput(e.target.value)}
              onKeyDown={(e) => {
                if (e.key === "Enter" && !e.shiftKey) {
                  e.preventDefault();
                  void onSend();
                }
              }}
              className="max-h-32 min-h-9 resize-none"
            />
            <Button type="submit" size="icon" aria-label="Send" disabled={!input.trim() || streaming !== null || ended}>
              <Send />
            </Button>
          </form>
        </>
      )}
    </div>
  );
}

function SetupForm(props: {
  target: string;
  setTarget: (value: string) => void;
  latestVersion: number | null | undefined;
  variables: { name: string; default: string }[];
  /** Node names of the saved workflow, to show the current step. */
  workflowNodes?: Record<string, string>;
  values: Record<string, string>;
  setValues: (values: Record<string, string>) => void;
  unsaved: boolean;
  canChat: boolean;
  starting: boolean;
  error: string | null;
  onStart: () => void;
}) {
  const versions = Array.from({ length: props.latestVersion ?? 0 }, (_, i) => (props.latestVersion ?? 0) - i);
  return (
    <div className="flex flex-1 flex-col gap-4 p-4">
      {props.error ? <ErrorAlert>{props.error}</ErrorAlert> : null}
      {props.unsaved && props.target === "draft" ? (
        <p className="flex items-start gap-1.5 rounded-md bg-signal-soft px-3 py-2 text-[12px] text-text">
          <AlertTriangle className="mt-0.5 size-3.5 shrink-0 text-signal" aria-hidden />
          You have unsaved edits. Save the draft to test them.
        </p>
      ) : null}
      <label className="flex flex-col gap-1.5 text-[13px] font-medium">
        Test
        <Select value={props.target} onChange={(e) => props.setTarget(e.target.value)}>
          <option value="draft">Saved draft</option>
          {versions.map((v) => (
            <option key={v} value={String(v)}>
              {"Published v" + v}
            </option>
          ))}
        </Select>
      </label>
      {props.variables.length > 0 ? (
        <fieldset className="flex flex-col gap-2">
          <legend className="mb-1 text-[13px] font-medium">Variables for this conversation</legend>
          {props.variables.map((v) => (
            <label key={v.name} className="flex flex-col gap-1 text-[12px] text-muted">
              <code className="font-mono">{v.name}</code>
              <Input
                value={props.values[v.name] ?? ""}
                placeholder={v.default || "(empty)"}
                onChange={(e) => props.setValues({ ...props.values, [v.name]: e.target.value })}
              />
            </label>
          ))}
        </fieldset>
      ) : null}
      <Button onClick={props.onStart} loading={props.starting} disabled={!props.canChat}>
        Start conversation
      </Button>
      {!props.canChat ? (
        <p className="text-[12px] text-muted">Viewers can read agents but cannot start conversations.</p>
      ) : null}
    </div>
  );
}

export function metricsLine(metrics: Record<string, unknown>): string[] {
  const parts: string[] = [];
  const num = (key: string) => (typeof metrics[key] === "number" ? (metrics[key] as number) : null);
  const ttft = num("ttft_ms");
  const total = num("total_ms");
  const outTokens = num("output_tokens");
  if (ttft !== null) parts.push("first word " + ttft + " ms");
  if (total !== null) parts.push("total " + total + " ms");
  if (outTokens !== null) parts.push(outTokens + " tokens");
  const retrievalMs = num("retrieval_ms");
  if (retrievalMs !== null) parts.push("knowledge " + retrievalMs + " ms");
  const checkMs = num("step_check_ms");
  if (checkMs !== null) parts.push("step check " + checkMs + " ms");
  const toolMs = num("tool_ms");
  if (toolMs !== null) parts.push("tools " + toolMs + " ms");
  if (typeof metrics.model === "string") parts.push(metrics.model);
  if (metrics.interrupted) parts.push("interrupted");
  return parts;
}

function Bubble({ message }: { message: ChatMessage }) {
  const isUser = message.role === "user";
  const metrics = (message.metrics ?? {}) as Record<string, unknown>;
  const line = metricsLine(metrics);
  const reasoning = typeof metrics.reasoning_chars === "number" ? metrics.reasoning_chars : 0;
  const error = metrics.error as { message?: string } | undefined;
  return (
    <li className={cn("flex flex-col gap-1", isUser ? "items-end" : "items-start")}>
      <div
        className={cn(
          "max-w-[85%] whitespace-pre-wrap rounded-lg px-3 py-2 text-[13px]",
          isUser ? "bg-text text-bg" : "bg-surface-2",
        )}
      >
        {message.content || <span className="text-muted">(no reply)</span>}
      </div>
      {!isUser ? <ToolCallChips calls={toolsFromMetrics(metrics)} /> : null}
      {!isUser ? <SourceList sources={sourcesFromMetrics(metrics)} /> : null}
      {!isUser && metrics.kind === "greeting" ? (
        <span className="text-[11px] text-subtle">Opening line</span>
      ) : null}
      {!isUser && line.length ? (
        <span className="font-mono text-[11px] text-subtle">{line.join(" · ")}</span>
      ) : null}
      {reasoning > 0 ? (
        <span className="flex items-center gap-1 text-[11px] text-signal">
          <AlertTriangle className="size-3" aria-hidden />
          {"This model reasoned silently (" + reasoning + " characters) before answering. That adds delay in voice; consider a non-thinking model."}
        </span>
      ) : null}
      {error?.message ? <span className="text-[11px] text-danger">{error.message}</span> : null}
    </li>
  );
}
