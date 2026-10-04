import type { AuditEntry } from "./api/client";

/** Compact one-line rendering of an audit entry's details object. */
export function describeDetails(details: AuditEntry["details"]): string {
  return Object.entries(details)
    .map(([k, v]) => k + ": " + (typeof v === "string" ? v : JSON.stringify(v)))
    .join(" · ");
}
