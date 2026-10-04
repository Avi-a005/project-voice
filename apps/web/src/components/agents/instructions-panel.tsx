"use client";

import { Field } from "@/components/ui/field";
import { Input, Select } from "@/components/ui/input";
import { Textarea } from "@/components/ui/textarea";
import type { EditableConfig as AgentConfig } from "@/lib/agent-config";

type Instructions = AgentConfig["instructions"];

const SECTIONS: { key: keyof Instructions; label: string; hint: string; example: string; rows: number }[] = [
  {
    key: "role",
    label: "Role",
    hint: "Who the agent is and who it serves.",
    example: "You are the front-desk receptionist for {{business_name}}.",
    rows: 2,
  },
  {
    key: "goal",
    label: "Goal",
    hint: "What a successful conversation achieves.",
    example: "Book an appointment or take a message for the team.",
    rows: 2,
  },
  {
    key: "personality",
    label: "Personality and tone",
    hint: "How it sounds. Two or three adjectives work well.",
    example: "Warm, calm and concise.",
    rows: 2,
  },
  {
    key: "flow",
    label: "Conversation flow",
    hint: "The steps to follow and the questions to ask, in order.",
    example: "Ask for the service, then a day, then a time, then name and phone number.",
    rows: 4,
  },
  {
    key: "knowledge",
    label: "Knowledge",
    hint: "Facts the agent may share: hours, prices, policies.",
    example: "Open Monday to Saturday, 10 am to 7 pm.",
    rows: 5,
  },
  {
    key: "rules",
    label: "Rules and boundaries",
    hint: "What it must never do, and when to hand over to a person.",
    example: "Never promise refunds. If the caller is upset, offer to take an urgent message.",
    rows: 3,
  },
  {
    key: "closing",
    label: "Ending the conversation",
    hint: "How to wrap up.",
    example: "Confirm next steps, thank them and say goodbye.",
    rows: 2,
  },
];

export const LANGUAGES = [
  ["en", "English"], ["hi", "Hindi"], ["bn", "Bengali"], ["es", "Spanish"], ["fr", "French"],
  ["de", "German"], ["pt", "Portuguese"], ["ta", "Tamil"], ["te", "Telugu"], ["mr", "Marathi"],
  ["ur", "Urdu"], ["ar", "Arabic"], ["ja", "Japanese"], ["zh", "Chinese"],
] as const;

export function InstructionsPanel({
  config,
  onChange,
  disabled,
}: {
  config: AgentConfig;
  onChange: (config: AgentConfig) => void;
  disabled: boolean;
}) {
  const setSection = (key: keyof Instructions, value: string) =>
    onChange({ ...config, instructions: { ...config.instructions, [key]: value } });

  return (
    <div className="flex flex-col gap-5">
      <p className="text-[13px] text-muted">
        Write in plain language. Built-in rules already make the agent speak in short sentences without
        lists or markdown. Use <code className="font-mono text-[12px]">{"{{variable}}"}</code> to insert
        variables.
      </p>
      <Field
        label="Opening line"
        htmlFor="first-message"
        hint="Said first when a conversation starts. Leave empty to let the user speak first."
      >
        <Input
          id="first-message"
          value={config.first_message}
          maxLength={1000}
          disabled={disabled}
          onChange={(e) => onChange({ ...config, first_message: e.target.value })}
        />
      </Field>
      {SECTIONS.map((section) => (
        <Field key={section.key} label={section.label} htmlFor={"section-" + section.key} hint={section.hint}>
          <Textarea
            id={"section-" + section.key}
            rows={section.rows}
            value={config.instructions[section.key] ?? ""}
            placeholder={section.example}
            disabled={disabled}
            onChange={(e) => setSection(section.key, e.target.value)}
          />
        </Field>
      ))}
      <div className="grid gap-4 sm:grid-cols-2">
        <Field label="Language" htmlFor="agent-language">
          <Select
            id="agent-language"
            value={config.language}
            disabled={disabled}
            onChange={(e) => onChange({ ...config, language: e.target.value })}
          >
            {LANGUAGES.map(([code, name]) => (
              <option key={code} value={code}>
                {name}
              </option>
            ))}
          </Select>
        </Field>
        <Field label="Timezone" htmlFor="agent-timezone" hint="Used for the current date and time.">
          <Input
            id="agent-timezone"
            value={config.timezone}
            placeholder="Asia/Kolkata"
            disabled={disabled}
            onChange={(e) => onChange({ ...config, timezone: e.target.value })}
          />
        </Field>
      </div>
    </div>
  );
}
