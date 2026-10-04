"use client";

import { Plus, Trash2 } from "lucide-react";

import { Button } from "@/components/ui/button";
import { Input, Select } from "@/components/ui/input";
import { Textarea } from "@/components/ui/textarea";
import type { ParamRow, ParamType } from "@/lib/tools";

const TYPES: ParamType[] = ["string", "number", "integer", "boolean"];

/** Simple parameter rows; `json` mode edits the raw JSON Schema instead. */
export function ParamsEditor({
  rows,
  onRows,
  json,
  onJson,
  mode,
  onMode,
  lockedRequired,
}: {
  rows: ParamRow[];
  onRows: (rows: ParamRow[]) => void;
  json: string;
  onJson: (json: string) => void;
  mode: "rows" | "json";
  onMode: (mode: "rows" | "json") => void;
  /** Parameters used in the URL path (always required). */
  lockedRequired: string[];
}) {
  const set = (index: number, patch: Partial<ParamRow>) =>
    onRows(rows.map((row, i) => (i === index ? { ...row, ...patch } : row)));

  return (
    <div className="flex flex-col gap-2">
      <div className="flex items-center justify-between">
        <span className="text-[13px] font-medium">Parameters</span>
        <button
          type="button"
          className="text-[12px] text-muted hover:text-text"
          onClick={() => onMode(mode === "rows" ? "json" : "rows")}
        >
          {mode === "rows" ? "Edit as JSON Schema" : "Use the simple editor"}
        </button>
      </div>
      {mode === "json" ? (
        <Textarea
          aria-label="Parameters JSON Schema"
          rows={8}
          className="font-mono text-[12px]"
          value={json}
          onChange={(e) => onJson(e.target.value)}
        />
      ) : (
        <>
          {rows.length === 0 ? (
            <p className="text-[12px] text-muted">No parameters. The model calls this tool without arguments.</p>
          ) : null}
          {rows.map((row, index) => {
            const locked = lockedRequired.includes(row.name.trim());
            return (
              <div key={index} className="grid grid-cols-[1fr_110px_auto_auto] items-center gap-2">
                <Input
                  aria-label={"Parameter " + (index + 1) + " name"}
                  placeholder="name"
                  className="font-mono"
                  value={row.name}
                  onChange={(e) => set(index, { name: e.target.value })}
                />
                <Select
                  aria-label={"Parameter " + (index + 1) + " type"}
                  value={row.type}
                  onChange={(e) => set(index, { type: e.target.value as ParamType })}
                >
                  {TYPES.map((t) => (
                    <option key={t} value={t}>
                      {t}
                    </option>
                  ))}
                </Select>
                <label className="flex items-center gap-1 text-[12px] text-muted">
                  <input
                    type="checkbox"
                    checked={row.required || locked}
                    disabled={locked}
                    onChange={(e) => set(index, { required: e.target.checked })}
                  />
                  required
                </label>
                <Button
                  type="button"
                  variant="ghost"
                  size="icon"
                  aria-label={"Remove parameter " + (index + 1)}
                  onClick={() => onRows(rows.filter((_, i) => i !== index))}
                >
                  <Trash2 />
                </Button>
                <Input
                  aria-label={"Parameter " + (index + 1) + " description"}
                  placeholder="What it means, so the model fills it correctly"
                  className="col-span-4"
                  value={row.description}
                  onChange={(e) => set(index, { description: e.target.value })}
                />
              </div>
            );
          })}
          <Button
            type="button"
            variant="secondary"
            size="sm"
            className="self-start"
            onClick={() => onRows([...rows, { name: "", type: "string", description: "", required: true }])}
          >
            <Plus /> Add parameter
          </Button>
        </>
      )}
    </div>
  );
}
