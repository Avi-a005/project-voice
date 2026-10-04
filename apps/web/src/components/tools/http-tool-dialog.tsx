"use client";

import { useState, type FormEvent } from "react";

import { ErrorAlert } from "@/components/ui/alert";
import { Button } from "@/components/ui/button";
import { Dialog, DialogContent } from "@/components/ui/dialog";
import { Field } from "@/components/ui/field";
import { Input, Select } from "@/components/ui/input";
import { Textarea } from "@/components/ui/textarea";
import type { Tool } from "@/lib/api/client";
import { errorMessage } from "@/lib/api/errors";
import { useCreateTool, useUpdateTool } from "@/lib/tool-queries";
import {
  formatHeaders,
  parseHeaders,
  rowsFromSchema,
  schemaFromRows,
  urlPlaceholders,
  type JsonSchema,
  type ParamRow,
} from "@/lib/tools";
import { ParamsEditor } from "./params-editor";
import { EMPTY_SECRETS, SecretHeadersField, secretChanges, type SecretEdit } from "./secret-headers-field";

const METHODS = ["GET", "POST", "PUT", "PATCH", "DELETE"] as const;
type Method = (typeof METHODS)[number];

interface HttpConfig {
  method?: Method;
  url?: string;
  headers?: Record<string, string>;
  parameters?: JsonSchema;
  timeout_secs?: number;
  confirm?: boolean;
}

/** Path placeholders are always required string parameters unless defined otherwise. */
export function withPathParams(rows: ParamRow[], placeholders: string[]): ParamRow[] {
  const marked = rows.map((r) => (placeholders.includes(r.name.trim()) ? { ...r, required: true } : r));
  const names = marked.map((r) => r.name.trim());
  const missing = placeholders.filter((p) => !names.includes(p));
  return [...marked, ...missing.map((p) => ({ name: p, type: "string" as const, description: "", required: true }))];
}

export function HttpToolDialog({
  tool,
  open,
  onOpenChange,
}: {
  tool?: Tool;
  open: boolean;
  onOpenChange: (open: boolean) => void;
}) {
  const config = (tool?.config ?? {}) as HttpConfig;
  const initialSchema = config.parameters ?? { type: "object", properties: {} };
  const initialRows = rowsFromSchema(initialSchema);
  const [name, setName] = useState(tool?.name ?? "");
  const [description, setDescription] = useState(tool?.description ?? "");
  const [method, setMethod] = useState<Method>(config.method ?? "GET");
  const [url, setUrl] = useState(config.url ?? "https://");
  const [rows, setRows] = useState<ParamRow[]>(initialRows ?? []);
  const [json, setJson] = useState(JSON.stringify(initialSchema, null, 2));
  const [mode, setMode] = useState<"rows" | "json">(initialRows ? "rows" : "json");
  const [headers, setHeaders] = useState(formatHeaders(config.headers ?? {}));
  const [secrets, setSecrets] = useState<SecretEdit>(EMPTY_SECRETS);
  const [timeout, setTimeoutSecs] = useState(String(config.timeout_secs ?? 10));
  const [confirm, setConfirm] = useState(config.confirm ?? false);
  const [problem, setProblem] = useState<string | null>(null);
  const create = useCreateTool();
  const update = useUpdateTool();
  const mutation = tool ? update : create;
  const placeholders = urlPlaceholders(url);

  function parameters(): JsonSchema | null {
    if (mode === "rows") return schemaFromRows(withPathParams(rows, placeholders));
    try {
      return JSON.parse(json) as JsonSchema;
    } catch {
      setProblem("The parameters are not valid JSON.");
      return null;
    }
  }

  function switchMode(next: "rows" | "json") {
    setProblem(null);
    if (next === "json") {
      setJson(JSON.stringify(schemaFromRows(rows), null, 2));
    } else {
      let converted: ParamRow[] | null = null;
      try {
        converted = rowsFromSchema(JSON.parse(json) as JsonSchema);
      } catch {
        converted = null;
      }
      if (!converted) {
        setProblem("This schema is not valid JSON or uses features the simple editor cannot show.");
        return;
      }
      setRows(converted);
    }
    setMode(next);
  }

  async function onSubmit(e: FormEvent) {
    e.preventDefault();
    setProblem(null);
    const schema = parameters();
    if (!schema) return;
    const parsed = parseHeaders(headers);
    if (parsed.error) {
      setProblem(parsed.error);
      return;
    }
    const http = { method, url: url.trim(), headers: parsed.headers, parameters: schema, timeout_secs: Number(timeout) || 10, confirm };
    const changes = secretChanges(secrets);
    const result = tool
      ? await update
          .mutateAsync({
            id: tool.id,
            name: name.trim(),
            description: description.trim(),
            http,
            secret_headers: Object.keys(changes).length ? changes : null,
          })
          .catch(() => null)
      : await create
          .mutateAsync({
            kind: "http",
            enabled: true,
            name: name.trim(),
            description: description.trim(),
            http,
            secret_headers: Object.fromEntries(
              Object.entries(changes).filter((entry): entry is [string, string] => entry[1] !== null),
            ),
          })
          .catch(() => null);
    if (result) onOpenChange(false);
  }

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent
        className="max-w-2xl"
        title={tool ? "Edit " + tool.name : "New HTTP tool"}
        description="The model decides when to call this endpoint and fills in the parameters."
      >
        <form onSubmit={onSubmit} className="flex max-h-[70vh] flex-col gap-4 overflow-y-auto pr-1">
          {problem || mutation.error ? <ErrorAlert>{problem ?? errorMessage(mutation.error)}</ErrorAlert> : null}
          <div className="grid gap-4 sm:grid-cols-2">
            <Field label="Name" htmlFor="tool-name" hint="What the model calls it, e.g. lookup_order.">
              <Input
                id="tool-name"
                required
                className="font-mono"
                pattern="[a-z][a-z0-9_]{1,39}"
                value={name}
                onChange={(e) => setName(e.target.value)}
              />
            </Field>
            <Field label="Timeout (seconds)" htmlFor="tool-timeout">
              <Input
                id="tool-timeout"
                type="number"
                min={1}
                max={30}
                value={timeout}
                onChange={(e) => setTimeoutSecs(e.target.value)}
              />
            </Field>
          </div>
          <label className="flex items-start gap-2 text-[13px]">
            <input type="checkbox" className="mt-0.5" checked={confirm} onChange={(e) => setConfirm(e.target.checked)} />
            <span>
              Ask the caller to confirm first
              <span className="block text-[12px] text-muted">
                For actions such as bookings, payments or cancellations: the agent reads the details back and the
                request is sent only after the caller agrees in a later turn.
              </span>
            </span>
          </label>
          <Field label="Description" htmlFor="tool-description" hint="Tell the model when to use it and what it returns.">
            <Textarea
              id="tool-description"
              required
              rows={2}
              maxLength={1000}
              value={description}
              onChange={(e) => setDescription(e.target.value)}
            />
          </Field>
          <Field
            label="Endpoint"
            htmlFor="tool-url"
            hint="Use {name} in the path for parameters, e.g. /orders/{order_id}. Other parameters go to the query (GET, DELETE) or the JSON body."
          >
            <div className="flex gap-2">
              <Select aria-label="Method" className="w-28" value={method} onChange={(e) => setMethod(e.target.value as Method)}>
                {METHODS.map((m) => (
                  <option key={m}>{m}</option>
                ))}
              </Select>
              <Input id="tool-url" required className="font-mono" value={url} onChange={(e) => setUrl(e.target.value)} />
            </div>
          </Field>
          <ParamsEditor
            rows={rows}
            onRows={setRows}
            json={json}
            onJson={setJson}
            mode={mode}
            onMode={switchMode}
            lockedRequired={placeholders}
          />
          <Field label="Headers" htmlFor="tool-headers" hint="Plain headers, one per line (Name: value).">
            <Textarea
              id="tool-headers"
              rows={2}
              className="font-mono text-[12px]"
              placeholder="X-Api-Version: 2"
              value={headers}
              onChange={(e) => setHeaders(e.target.value)}
            />
          </Field>
          <SecretHeadersField stored={tool?.secret_header_names ?? []} value={secrets} onChange={setSecrets} />
          <div className="flex justify-end gap-2">
            <Button type="button" variant="ghost" onClick={() => onOpenChange(false)}>
              Cancel
            </Button>
            <Button type="submit" loading={mutation.isPending}>
              {tool ? "Save" : "Create tool"}
            </Button>
          </div>
        </form>
      </DialogContent>
    </Dialog>
  );
}
