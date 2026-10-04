/**
 * TypeScript SDK for the Project Voice API.
 *
 *   import { ProjectVoice } from "@project-voice/sdk";
 *   const pv = new ProjectVoice({ apiKey: "pv_...", baseUrl: "https://voice.example.com/api" });
 *   const agents = await pv.listAgents();
 */

import { Core } from "./core.js";
import { Operations } from "./generated/operations.js";

export interface ProjectVoiceOptions {
  /** API key (`pv_...`). Defaults to the PROJECT_VOICE_API_KEY environment variable. */
  apiKey?: string;
  /** API root: `https://<your domain>/api` behind the bundled proxy, or `http://localhost:8000`. */
  baseUrl?: string;
  /** Retries for network errors, 408, 429 and 5xx on safe requests (default 2). */
  maxRetries?: number;
  /** Per-attempt timeout in milliseconds (default 60 000). */
  timeoutMs?: number;
  /** Only for session-less use with a user token; API keys already belong to a workspace. */
  workspaceId?: string;
  /** Custom fetch (tests, proxies). Defaults to the global fetch. */
  fetch?: typeof fetch;
}

function env(name: string): string | undefined {
  const g = globalThis as { process?: { env?: Record<string, string | undefined> } };
  return g.process?.env?.[name];
}

export class ProjectVoice extends Operations {
  constructor(options: ProjectVoiceOptions = {}) {
    const apiKey = options.apiKey ?? env("PROJECT_VOICE_API_KEY");
    if (!apiKey) throw new Error("An API key is required (apiKey or PROJECT_VOICE_API_KEY)");
    super(
      new Core({
        apiKey,
        baseUrl: options.baseUrl ?? env("PROJECT_VOICE_BASE_URL") ?? "http://localhost:8000",
        maxRetries: Math.max(0, options.maxRetries ?? 2),
        timeoutMs: options.timeoutMs ?? 60_000,
        workspaceId: options.workspaceId,
        fetch: options.fetch ?? globalThis.fetch.bind(globalThis),
      }),
    );
  }
}

export { Core, VERSION, parseEvents } from "./core.js";
export type { JsonBody, QueryOf, RequestOptions, StreamEvent, Success } from "./core.js";
export { APIConnectionError, APIError, ProjectVoiceError } from "./errors.js";
export type { Problem } from "./errors.js";
export { constructEvent, signature as webhookSignature, WebhookVerificationError } from "./webhooks.js";
export type { WebhookEvent } from "./webhooks.js";
export type { components, paths } from "./generated/schema.js";
