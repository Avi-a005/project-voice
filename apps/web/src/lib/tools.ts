/** Pure helpers for tool definitions (kept separate from React for unit tests). */

export type ParamType = "string" | "number" | "integer" | "boolean";

export interface ParamRow {
  name: string;
  type: ParamType;
  description: string;
  required: boolean;
}

export type JsonSchema = Record<string, unknown>;

const TYPES: ParamType[] = ["string", "number", "integer", "boolean"];
const PLACEHOLDER = /\{([A-Za-z_][A-Za-z0-9_]{0,63})\}/g;

/** Names of {placeholders} in a URL template. */
export function urlPlaceholders(url: string): string[] {
  return Array.from(url.matchAll(PLACEHOLDER), (m) => m[1] as string);
}

export function schemaFromRows(rows: ParamRow[]): JsonSchema {
  const properties: Record<string, JsonSchema> = {};
  const required: string[] = [];
  for (const row of rows) {
    const name = row.name.trim();
    if (!name) continue;
    properties[name] = row.description.trim()
      ? { type: row.type, description: row.description.trim() }
      : { type: row.type };
    if (row.required) required.push(name);
  }
  return required.length ? { type: "object", properties, required } : { type: "object", properties };
}

/** Rows for a schema the simple editor can represent, or null (use JSON instead). */
export function rowsFromSchema(schema: JsonSchema): ParamRow[] | null {
  const allowed = new Set(["type", "properties", "required"]);
  if (schema.type !== "object" || Object.keys(schema).some((k) => !allowed.has(k))) return null;
  const properties = (schema.properties ?? {}) as Record<string, JsonSchema>;
  const required = new Set((schema.required ?? []) as string[]);
  const rows: ParamRow[] = [];
  for (const [name, property] of Object.entries(properties)) {
    const keys = Object.keys(property);
    const type = property.type as ParamType;
    if (!TYPES.includes(type) || keys.some((k) => k !== "type" && k !== "description")) return null;
    rows.push({
      name,
      type,
      description: typeof property.description === "string" ? property.description : "",
      required: required.has(name),
    });
  }
  return rows;
}

/** "Name: value" lines to a header map; returns an error message for bad lines. */
export function parseHeaders(text: string): { headers: Record<string, string>; error: string | null } {
  const headers: Record<string, string> = {};
  for (const raw of text.split("\n")) {
    const line = raw.trim();
    if (!line) continue;
    const colon = line.indexOf(":");
    if (colon <= 0) return { headers, error: "Use one header per line, like  X-Api-Version: 2" };
    headers[line.slice(0, colon).trim()] = line.slice(colon + 1).trim();
  }
  return { headers, error: null };
}

export function formatHeaders(headers: Record<string, string>): string {
  return Object.entries(headers)
    .map(([k, v]) => k + ": " + v)
    .join("\n");
}

/** Example arguments for a test call, from the schema (strings left empty). */
export function exampleArguments(schema: JsonSchema): Record<string, unknown> {
  const properties = (schema.properties ?? {}) as Record<string, JsonSchema>;
  const example: Record<string, unknown> = {};
  for (const [name, property] of Object.entries(properties)) {
    const type = property.type;
    example[name] = type === "integer" || type === "number" ? 0 : type === "boolean" ? false : "";
  }
  return example;
}

export const STATUS_LABEL: Record<string, string> = {
  ok: "Succeeded",
  error: "Tool error",
  invalid_arguments: "Invalid arguments",
  timeout: "Timed out",
  blocked: "Blocked",
  unavailable: "Unreachable",
  rate_limited: "Rate limited",
  not_found: "Unknown tool",
  needs_confirmation: "Waiting for the caller",
};

export function statusTone(status: string): "success" | "danger" | "neutral" {
  return status === "ok"
    ? "success"
    : status === "invalid_arguments" || status === "needs_confirmation"
      ? "neutral"
      : "danger";
}
