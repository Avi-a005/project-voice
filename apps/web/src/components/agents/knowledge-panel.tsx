"use client";

import { BookOpen } from "lucide-react";
import Link from "next/link";
import { useState } from "react";

import { ErrorAlert } from "@/components/ui/alert";
import { Badge } from "@/components/ui/badge";
import { Card } from "@/components/ui/card";
import { Field } from "@/components/ui/field";
import { Input } from "@/components/ui/input";
import { Spinner } from "@/components/ui/spinner";
import type { EditableConfig } from "@/lib/agent-config";
import { errorMessage } from "@/lib/api/errors";
import { useKnowledgeBases } from "@/lib/knowledge-queries";
import { parseTags } from "@/lib/knowledge";
import { cn } from "@/lib/utils";

const MODES = [
  [
    "always",
    "Look up before every reply",
    "Searches with the latest words of the caller and gives the model the best passages. Reliable with small local models; adds one search (about 0.2 s locally) to each turn.",
  ],
  [
    "tool",
    "Let the model decide",
    "Offers a search_knowledge function; no delay on turns that do not need it, but small models may forget to search.",
  ],
] as const;

export function KnowledgePanel({
  config,
  onChange,
  disabled,
}: {
  config: EditableConfig;
  onChange: (config: EditableConfig) => void;
  disabled: boolean;
}) {
  const bases = useKnowledgeBases();
  const knowledge = config.knowledge;
  const set = (patch: Partial<EditableConfig["knowledge"]>) => onChange({ ...config, knowledge: { ...knowledge, ...patch } });

  if (bases.isPending) {
    return (
      <div className="grid place-items-center py-12 text-muted">
        <Spinner />
      </div>
    );
  }
  if (bases.isError) return <ErrorAlert>{errorMessage(bases.error)}</ErrorAlert>;
  return (
    <div className="flex flex-col gap-4">
      <p className="text-[13px] text-muted">
        The agent answers from these documents. Manage them on the{" "}
        <Link href="/knowledge" className="underline hover:text-text">
          Knowledge
        </Link>{" "}
        page.
      </p>
      {bases.data.length === 0 ? (
        <Card className="flex flex-col items-center gap-2 px-5 py-10 text-center">
          <BookOpen className="size-5 text-muted" aria-hidden />
          <p className="text-[13px] font-medium">No knowledge bases in this workspace</p>
        </Card>
      ) : (
        <Card>
          <ul>
            {bases.data.map((kb) => (
              <li key={kb.id} className="border-b border-border last:border-b-0">
                <label className="flex cursor-pointer items-start gap-3 px-4 py-3 hover:bg-surface-2">
                  <input
                    type="checkbox"
                    className="mt-1"
                    disabled={disabled}
                    checked={knowledge.base_ids.includes(kb.id)}
                    onChange={(e) =>
                      set({
                        base_ids: e.target.checked
                          ? [...knowledge.base_ids, kb.id]
                          : knowledge.base_ids.filter((id) => id !== kb.id),
                      })
                    }
                  />
                  <span className="min-w-0 flex-1">
                    <span className="flex items-center gap-2 text-[13px] font-medium">
                      {kb.name}
                      {kb.ready === 0 ? <Badge>No ready documents</Badge> : null}
                    </span>
                    <span className="block text-[12px] text-muted">
                      {kb.description || kb.documents + " documents, " + kb.chunks + " passages"}
                    </span>
                  </span>
                </label>
              </li>
            ))}
          </ul>
        </Card>
      )}
      <div role="radiogroup" aria-label="When to search" className="grid gap-2 sm:grid-cols-2">
        {MODES.map(([value, label, hint]) => (
          <label
            key={value}
            className={cn(
              "flex cursor-pointer flex-col gap-1 rounded-md border px-3 py-2",
              knowledge.mode === value ? "border-signal bg-signal-soft" : "border-border",
            )}
          >
            <span className="flex items-center gap-2 text-[13px] font-medium">
              <input
                type="radio"
                name="knowledge-mode"
                disabled={disabled}
                checked={knowledge.mode === value}
                onChange={() => set({ mode: value })}
              />
              {label}
            </span>
            <span className="text-[12px] text-muted">{hint}</span>
          </label>
        ))}
      </div>
      <Field label="Passages per search" htmlFor="knowledge-top-k" hint="More passages give more context but longer prompts.">
        <Input
          id="knowledge-top-k"
          type="number"
          min={1}
          max={10}
          className="w-24"
          disabled={disabled}
          value={knowledge.top_k}
          onChange={(e) => set({ top_k: Math.min(10, Math.max(1, Number(e.target.value) || 1)) })}
        />
      </Field>
      <TagFilter tags={knowledge.tags} disabled={disabled} onChange={(tags) => set({ tags })} />
    </div>
  );
}

function TagFilter({
  tags,
  disabled,
  onChange,
}: {
  tags: string[];
  disabled?: boolean;
  onChange: (tags: string[]) => void;
}) {
  const [text, setText] = useState(tags.join(", "));
  return (
    <Field
      label="Only documents tagged"
      htmlFor="knowledge-tags"
      hint="Comma-separated. Empty: every document of the selected knowledge bases."
    >
      <Input
        id="knowledge-tags"
        disabled={disabled}
        value={text}
        placeholder="e.g. pricing, faq"
        onChange={(e) => setText(e.target.value)}
        onBlur={() => onChange(parseTags(text))}
      />
    </Field>
  );
}
