"use client";

import { Plus, Trash2 } from "lucide-react";

import { Button } from "@/components/ui/button";
import { Field } from "@/components/ui/field";
import { Input, Select } from "@/components/ui/input";
import { Textarea } from "@/components/ui/textarea";
import type { Tool } from "@/lib/api/client";
import type { ExtractField, StepNode } from "@/lib/workflow";

export function StepFields({
  node,
  onChange,
  tools,
  disabled,
}: {
  node: StepNode;
  onChange: (patch: Partial<StepNode>) => void;
  tools: Tool[];
  disabled: boolean;
}) {
  const setField = (index: number, patch: Partial<ExtractField>) =>
    onChange({ extract: node.extract.map((f, i) => (i === index ? { ...f, ...patch } : f)) });
  return (
    <>
      <Field
        label="Instructions"
        htmlFor="wf-instructions"
        hint="What the agent does in this step. Use {{variable}} for collected details."
      >
        <Textarea
          id="wf-instructions"
          rows={5}
          maxLength={4000}
          disabled={disabled}
          value={node.instructions}
          onChange={(e) => onChange({ instructions: e.target.value })}
        />
      </Field>
      <div className="flex flex-col gap-2">
        <span className="text-[13px] font-medium">Details to collect</span>
        {node.extract.length === 0 ? (
          <p className="text-[12px] text-muted">None. The agent leaves this step when an exit fits.</p>
        ) : null}
        {node.extract.map((f, index) => (
          <div key={index} className="flex flex-col gap-1 rounded border border-border p-2">
            <div className="grid grid-cols-[1fr_92px_auto] gap-1">
              <Input
                aria-label={"Detail " + (index + 1) + " name"}
                className="font-mono"
                placeholder="name"
                disabled={disabled}
                value={f.name}
                onChange={(e) => setField(index, { name: e.target.value.toLowerCase().replace(/[^a-z0-9_]/g, "_") })}
              />
              <Select
                aria-label={"Detail " + (index + 1) + " type"}
                disabled={disabled}
                value={f.type}
                onChange={(e) => setField(index, { type: e.target.value as ExtractField["type"] })}
              >
                <option value="string">text</option>
                <option value="number">number</option>
                <option value="boolean">yes/no</option>
              </Select>
              <Button
                type="button"
                variant="ghost"
                size="icon"
                aria-label={"Remove detail " + (index + 1)}
                disabled={disabled}
                onClick={() => onChange({ extract: node.extract.filter((_, i) => i !== index) })}
              >
                <Trash2 />
              </Button>
            </div>
            <Input
              aria-label={"Detail " + (index + 1) + " description"}
              placeholder="Description for the model"
              disabled={disabled}
              value={f.description}
              onChange={(e) => setField(index, { description: e.target.value })}
            />
            <label className="flex items-center gap-1 text-[12px] text-muted">
              <input
                type="checkbox"
                disabled={disabled}
                checked={f.required}
                onChange={(e) => setField(index, { required: e.target.checked })}
              />
              Required before leaving the step
            </label>
          </div>
        ))}
        <Button
          type="button"
          variant="secondary"
          size="sm"
          className="self-start"
          disabled={disabled || node.extract.length >= 10}
          onClick={() => onChange({ extract: [...node.extract, { name: "", type: "string", description: "", required: true }] })}
        >
          <Plus /> Add detail
        </Button>
      </div>
      {tools.length ? (
        <div className="flex flex-col gap-1">
          <span className="text-[13px] font-medium">Tools in this step</span>
          {tools.map((t) => (
            <label key={t.id} className="flex items-center gap-2 text-[13px]">
              <input
                type="checkbox"
                disabled={disabled}
                checked={node.tools.includes(t.id)}
                onChange={(e) =>
                  onChange({ tools: e.target.checked ? [...node.tools, t.id] : node.tools.filter((id) => id !== t.id) })
                }
              />
              <span className="font-mono">{t.name}</span>
            </label>
          ))}
        </div>
      ) : null}
    </>
  );
}
