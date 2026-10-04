/**
 * Verify webhook deliveries (Web Crypto: Node 20+, Deno, Bun, edge runtimes).
 *
 *   const event = await constructEvent(rawBody, request.headers, "whsec_...");
 *   if (event.type === "call.ended") { ... }
 *
 * Pass the raw request body exactly as received: re-serialized JSON does not
 * match the signature.
 */

import { ProjectVoiceError } from "./errors.js";

export const DEFAULT_TOLERANCE_SECONDS = 300;

export interface WebhookEvent<T = Record<string, unknown>> {
  id: string;
  type: string;
  created_at: string;
  workspace_id: string;
  data: T;
}

export class WebhookVerificationError extends ProjectVoiceError {
  override name = "WebhookVerificationError";
}

type HeaderSource = Headers | Record<string, string | string[] | undefined>;

function header(headers: HeaderSource, name: string): string {
  let value: string | string[] | null | undefined;
  if (headers instanceof Headers) value = headers.get(name);
  else {
    const key = Object.keys(headers).find((k) => k.toLowerCase() === name);
    value = key ? headers[key] : undefined;
  }
  if (Array.isArray(value)) value = value[0];
  if (!value) throw new WebhookVerificationError("Missing header " + name);
  return value;
}

const encoder = new TextEncoder();

function toHex(buffer: ArrayBuffer): string {
  return Array.from(new Uint8Array(buffer), (b) => b.toString(16).padStart(2, "0")).join("");
}

function constantTimeEqual(a: string, b: string): boolean {
  if (a.length !== b.length) return false;
  let diff = 0;
  for (let i = 0; i < a.length; i++) diff |= a.charCodeAt(i) ^ b.charCodeAt(i);
  return diff === 0;
}

/** The `v1=<hex>` signature for a delivery (HMAC-SHA256 of "id.timestamp.body"). */
export async function signature(secret: string, eventId: string, timestamp: number, body: string | Uint8Array): Promise<string> {
  const key = await crypto.subtle.importKey("raw", encoder.encode(secret), { name: "HMAC", hash: "SHA-256" }, false, ["sign"]);
  const bytes = typeof body === "string" ? encoder.encode(body) : body;
  const prefix = encoder.encode(eventId + "." + timestamp + ".");
  const message = new Uint8Array(prefix.length + bytes.length);
  message.set(prefix);
  message.set(bytes, prefix.length);
  return "v1=" + toHex(await crypto.subtle.sign("HMAC", key, message));
}

/** Checks the signature and age of a delivery and returns the event. */
export async function constructEvent<T = Record<string, unknown>>(
  body: string | Uint8Array,
  headers: HeaderSource,
  secret: string,
  { tolerance = DEFAULT_TOLERANCE_SECONDS, now = Date.now() / 1000 }: { tolerance?: number; now?: number } = {},
): Promise<WebhookEvent<T>> {
  const eventId = header(headers, "pv-webhook-id");
  const timestamp = header(headers, "pv-webhook-timestamp");
  const given = header(headers, "pv-webhook-signature");
  if (!/^\d+$/.test(timestamp)) throw new WebhookVerificationError("Invalid timestamp");
  if (Math.abs(now - Number(timestamp)) > tolerance) {
    throw new WebhookVerificationError("Timestamp outside the tolerance (possible replay)");
  }
  const expected = await signature(secret, eventId, Number(timestamp), body);
  if (!given.split(" ").some((candidate) => constantTimeEqual(candidate, expected))) {
    throw new WebhookVerificationError("Signature mismatch");
  }
  const text = typeof body === "string" ? body : new TextDecoder().decode(body);
  const event = JSON.parse(text) as WebhookEvent<T>;
  if (event.id !== eventId) throw new WebhookVerificationError("Event id does not match the header");
  return event;
}
