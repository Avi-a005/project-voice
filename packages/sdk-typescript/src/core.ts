/** Transport: authentication, errors, safe retries and event streams. */

import { APIConnectionError, errorFromResponse } from "./errors.js";

export const VERSION = "0.1.0";
const RETRY_STATUSES = new Set([408, 429, 500, 502, 503, 504]);
const SAFE_METHODS = new Set(["GET", "HEAD", "PUT", "DELETE", "PATCH"]);
const MAX_RETRY_DELAY_MS = 8000;

// --- Types derived from the OpenAPI operations --------------------------------

/** JSON request body of an operation. */
export type JsonBody<Op> = Op extends { requestBody: { content: { "application/json": infer B } } }
  ? B
  : Op extends { requestBody?: { content: { "application/json": infer B } } }
    ? B
    : never;

/** Query parameters of an operation. */
export type QueryOf<Op> = Op extends { parameters: { query?: infer Q } } ? NonNullable<Q> : never;

/** Successful JSON response of an operation (200 or 201), or void. */
export type Success<Op> = Op extends { responses: { 200: { content: { "application/json": infer T } } } }
  ? T
  : Op extends { responses: { 201: { content: { "application/json": infer T } } } }
    ? T
    : void;

export interface RequestOptions {
  /** Abort the request (and stop retries). */
  signal?: AbortSignal;
  /** Idempotency key for operations that accept one (generated when omitted). */
  idempotencyKey?: string;
  /** Extra headers for this request. */
  headers?: Record<string, string>;
}

export interface StreamEvent {
  event: string;
  data: unknown;
}

interface Call extends RequestOptions {
  query?: object;
  body?: unknown;
  form?: FormData;
  idempotent?: boolean;
  raw?: boolean;
}

export interface CoreOptions {
  apiKey: string;
  baseUrl: string;
  maxRetries: number;
  timeoutMs: number;
  workspaceId?: string;
  fetch: typeof fetch;
}

function sleep(ms: number, signal?: AbortSignal): Promise<void> {
  return new Promise((resolve, reject) => {
    const timer = setTimeout(resolve, ms);
    signal?.addEventListener("abort", () => {
      clearTimeout(timer);
      reject(new APIConnectionError("Request aborted"));
    });
  });
}

export function retryDelay(attempt: number, response?: Response): number {
  const after = Number(response?.headers.get("retry-after"));
  if (Number.isFinite(after) && after > 0) return Math.min(after * 1000, MAX_RETRY_DELAY_MS);
  return Math.min(500 * 2 ** attempt, MAX_RETRY_DELAY_MS) * (0.75 + Math.random() / 2);
}

function queryString(query: object | undefined): string {
  if (!query) return "";
  const params = new URLSearchParams();
  for (const [key, value] of Object.entries(query)) {
    if (value !== undefined && value !== null) params.append(key, String(value));
  }
  const text = params.toString();
  return text ? "?" + text : "";
}

/** Parses server-sent events from a byte stream, yielding complete events. */
export async function* parseEvents(body: ReadableStream<Uint8Array>): AsyncGenerator<StreamEvent> {
  const decoder = new TextDecoder();
  const reader = body.getReader();
  let buffer = "";
  let event = "message";
  let data: string[] = [];
  const flush = (): StreamEvent | undefined => {
    if (!data.length) return undefined;
    const text = data.join("\n");
    let parsed: unknown = text;
    try {
      parsed = JSON.parse(text);
    } catch {
      parsed = text;
    }
    const out = { event, data: parsed };
    event = "message";
    data = [];
    return out;
  };
  try {
    for (;;) {
      const { value, done } = await reader.read();
      buffer += done ? decoder.decode() : decoder.decode(value, { stream: true });
      let newline: number;
      while ((newline = buffer.indexOf("\n")) !== -1) {
        const line = buffer.slice(0, newline).replace(/\r$/, "");
        buffer = buffer.slice(newline + 1);
        if (line === "") {
          const out = flush();
          if (out) yield out;
        } else if (line.startsWith("event:")) {
          event = line.slice(6).trim();
        } else if (line.startsWith("data:")) {
          data.push(line.slice(5).trimStart());
        }
      }
      if (done) break;
    }
    const last = flush();
    if (last) yield last;
  } finally {
    reader.releaseLock();
  }
}

export class Core {
  constructor(private readonly options: CoreOptions) {}

  private async send(method: string, path: string, call: Call, accept: string): Promise<Response> {
    const { apiKey, baseUrl, maxRetries, timeoutMs, workspaceId } = this.options;
    const headers: Record<string, string> = {
      authorization: "Bearer " + apiKey,
      accept,
      ...(workspaceId ? { "x-workspace-id": workspaceId } : {}),
      ...call.headers,
    };
    let body: BodyInit | undefined;
    if (call.form) body = call.form;
    else if (call.body !== undefined) {
      headers["content-type"] = "application/json";
      body = JSON.stringify(call.body);
    }
    let retryable = SAFE_METHODS.has(method);
    if (call.idempotent) {
      headers["idempotency-key"] = call.idempotencyKey ?? crypto.randomUUID();
      retryable = true;
    }
    const url = baseUrl.replace(/\/+$/, "") + path + queryString(call.query);
    for (let attempt = 0; ; attempt++) {
      const timeout = AbortSignal.timeout(timeoutMs);
      const signal = call.signal ? AbortSignal.any([call.signal, timeout]) : timeout;
      let response: Response | undefined;
      try {
        response = await this.options.fetch(url, { method, headers, body, signal, redirect: "manual" });
      } catch (error) {
        if (call.signal?.aborted || !retryable || attempt >= maxRetries) {
          throw new APIConnectionError(error instanceof Error ? error.message : String(error));
        }
      }
      if (response) {
        if (!RETRY_STATUSES.has(response.status) || !retryable || attempt >= maxRetries) {
          if (!response.ok) throw await errorFromResponse(response);
          return response;
        }
        await response.body?.cancel();
      }
      await sleep(retryDelay(attempt, response), call.signal);
    }
  }

  async request(method: string, path: string, call: Call = {}): Promise<unknown> {
    const response = await this.send(method, path, call, call.raw ? "*/*" : "application/json");
    if (call.raw) return response.arrayBuffer();
    if (response.status === 204) return undefined;
    const text = await response.text();
    return text ? JSON.parse(text) : undefined;
  }

  async *stream(method: string, path: string, call: Call = {}): AsyncGenerator<StreamEvent> {
    const response = await this.send(method, path, call, "text/event-stream");
    if (!response.body) return;
    yield* parseEvents(response.body);
  }
}
