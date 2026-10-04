import type { AgentConfig } from "./api/client";
import { normalizeWorkflow, type Workflow } from "./workflow";

type Instructions = NonNullable<AgentConfig["instructions"]>;
type Variable = NonNullable<AgentConfig["variables"]>[number];

/** AgentConfig with every field present (the API fills defaults; the editor needs them). */
export interface EditableConfig {
  language: string;
  timezone: string;
  llm: { credential_id: string | null; model: string | null; temperature: number | null; max_tokens: number };
  voice: { credential_id: string | null; voice_id: string | null; model: string | null };
  stt: { credential_id: string | null; model: string | null };
  turn: { stop_secs: number; allow_interruptions: boolean };
  recording: boolean;
  instructions: Required<Instructions>;
  first_message: string;
  variables: Required<Variable>[];
  /** Ids of workspace tools the agent may call. */
  tools: string[];
  knowledge: { base_ids: string[]; mode: "always" | "tool"; top_k: number; tags: string[] };
  workflow: Workflow;
  phone: { keypad: boolean; transfer_number: string | null; transfer_message: string };
}

export function normalizeConfig(config: AgentConfig | undefined): EditableConfig {
  const c: Partial<AgentConfig> = config ?? {};
  const i: Partial<Instructions> = c.instructions ?? {};
  return {
    language: c.language ?? "en",
    timezone: c.timezone ?? "UTC",
    llm: {
      credential_id: c.llm?.credential_id ?? null,
      model: c.llm?.model ?? null,
      temperature: c.llm?.temperature === undefined ? 0.6 : c.llm.temperature,
      max_tokens: c.llm?.max_tokens ?? 300,
    },
    voice: {
      credential_id: c.voice?.credential_id ?? null,
      voice_id: c.voice?.voice_id ?? null,
      model: c.voice?.model ?? null,
    },
    stt: { credential_id: c.stt?.credential_id ?? null, model: c.stt?.model ?? null },
    turn: {
      stop_secs: c.turn?.stop_secs ?? 0.2,
      allow_interruptions: c.turn?.allow_interruptions ?? true,
    },
    recording: c.recording ?? false,
    instructions: {
      role: i.role ?? "",
      goal: i.goal ?? "",
      personality: i.personality ?? "",
      flow: i.flow ?? "",
      knowledge: i.knowledge ?? "",
      rules: i.rules ?? "",
      closing: i.closing ?? "",
    },
    first_message: c.first_message ?? "",
    variables: (c.variables ?? []).map((v) => ({
      name: v.name,
      default: v.default ?? "",
      description: v.description ?? "",
    })),
    tools: c.tools ?? [],
    knowledge: {
      base_ids: c.knowledge?.base_ids ?? [],
      mode: c.knowledge?.mode ?? "always",
      top_k: c.knowledge?.top_k ?? 4,
      tags: c.knowledge?.tags ?? [],
    },
    workflow: normalizeWorkflow(c.workflow),
    phone: {
      keypad: c.phone?.keypad ?? true,
      transfer_number: c.phone?.transfer_number ?? null,
      transfer_message: c.phone?.transfer_message ?? "One moment please, I am transferring you to a colleague.",
    },
  };
}

/** Stable comparison for "unsaved changes". */
export function sameConfig(a: EditableConfig, b: EditableConfig): boolean {
  return JSON.stringify(a) === JSON.stringify(b);
}
