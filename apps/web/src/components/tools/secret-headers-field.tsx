"use client";

import { KeyRound, Plus, Trash2, Undo2 } from "lucide-react";

import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";

export interface SecretEdit {
  added: { name: string; value: string }[];
  removed: string[];
}

export const EMPTY_SECRETS: SecretEdit = { added: [], removed: [] };

/** The API change set: a value sets or replaces a header, null removes it. */
export function secretChanges(edit: SecretEdit): Record<string, string | null> {
  const changes: Record<string, string | null> = {};
  for (const name of edit.removed) changes[name] = null;
  for (const { name, value } of edit.added) {
    if (name.trim() && value !== "") changes[name.trim()] = value;
  }
  return changes;
}

/** Secret headers are write-only: stored values are never shown, only replaced or removed. */
export function SecretHeadersField({
  stored,
  value,
  onChange,
}: {
  stored: string[];
  value: SecretEdit;
  onChange: (value: SecretEdit) => void;
}) {
  const setAdded = (added: SecretEdit["added"]) => onChange({ ...value, added });
  return (
    <div className="flex flex-col gap-2">
      <span className="text-[13px] font-medium">Secret headers</span>
      <p className="text-xs text-muted">
        For API keys and tokens, e.g. Authorization: Bearer ... They are encrypted and never shown again.
      </p>
      {stored.map((name) => {
        const removed = value.removed.includes(name);
        return (
          <div key={name} className="flex items-center gap-2 text-[13px]">
            <KeyRound className="size-3.5 text-muted" aria-hidden />
            <span className={"font-mono " + (removed ? "text-subtle line-through" : "")}>{name}</span>
            <span className="text-[12px] text-subtle">{removed ? "will be removed" : "stored"}</span>
            <Button
              type="button"
              variant="ghost"
              size="sm"
              onClick={() =>
                onChange({
                  ...value,
                  removed: removed ? value.removed.filter((n) => n !== name) : [...value.removed, name],
                })
              }
            >
              {removed ? <Undo2 /> : <Trash2 />} {removed ? "Keep" : "Remove"}
            </Button>
          </div>
        );
      })}
      {value.added.map((entry, index) => (
        <div key={index} className="grid grid-cols-[180px_1fr_auto] gap-2">
          <Input
            aria-label={"Secret header " + (index + 1) + " name"}
            placeholder="Authorization"
            className="font-mono"
            value={entry.name}
            onChange={(e) => setAdded(value.added.map((a, i) => (i === index ? { ...a, name: e.target.value } : a)))}
          />
          <Input
            aria-label={"Secret header " + (index + 1) + " value"}
            type="password"
            autoComplete="off"
            placeholder={stored.includes(entry.name.trim()) ? "New value (replaces the stored one)" : "Value"}
            value={entry.value}
            onChange={(e) => setAdded(value.added.map((a, i) => (i === index ? { ...a, value: e.target.value } : a)))}
          />
          <Button
            type="button"
            variant="ghost"
            size="icon"
            aria-label={"Remove secret header " + (index + 1)}
            onClick={() => setAdded(value.added.filter((_, i) => i !== index))}
          >
            <Trash2 />
          </Button>
        </div>
      ))}
      <Button
        type="button"
        variant="secondary"
        size="sm"
        className="self-start"
        onClick={() => setAdded([...value.added, { name: "", value: "" }])}
      >
        <Plus /> Add secret header
      </Button>
    </div>
  );
}
