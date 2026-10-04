/** Display helpers for phone numbers, calls and campaigns. */

export type Tone = "neutral" | "signal" | "success" | "danger";

const ACTIVE = new Set(["queued", "ringing", "in_progress"]);

export function isActiveCall(status: string): boolean {
  return ACTIVE.has(status);
}

export const CALL_STATUS: Record<string, { label: string; tone: Tone }> = {
  queued: { label: "Dialing", tone: "signal" },
  ringing: { label: "Ringing", tone: "signal" },
  in_progress: { label: "On call", tone: "signal" },
  completed: { label: "Completed", tone: "success" },
  busy: { label: "Busy", tone: "neutral" },
  no_answer: { label: "No answer", tone: "neutral" },
  failed: { label: "Failed", tone: "danger" },
  canceled: { label: "Canceled", tone: "neutral" },
};

export const CAMPAIGN_STATUS: Record<string, { label: string; tone: Tone }> = {
  draft: { label: "Draft", tone: "neutral" },
  running: { label: "Running", tone: "signal" },
  paused: { label: "Paused", tone: "neutral" },
  completed: { label: "Completed", tone: "success" },
  canceled: { label: "Canceled", tone: "neutral" },
};

export function callStatus(status: string): { label: string; tone: Tone } {
  return CALL_STATUS[status] ?? { label: status, tone: "neutral" };
}

/** "1:05", "12:00:09" */
export function formatDuration(seconds: number | null | undefined): string {
  if (seconds === null || seconds === undefined) return "";
  const s = Math.max(0, Math.round(seconds));
  const h = Math.floor(s / 3600);
  const m = Math.floor((s % 3600) / 60);
  const rest = String(s % 60).padStart(2, "0");
  return h ? h + ":" + String(m).padStart(2, "0") + ":" + rest : m + ":" + rest;
}

/** Minutes after midnight <-> "HH:MM" (for time inputs). */
export function minutesToTime(minutes: number): string {
  const m = ((minutes % 1440) + 1440) % 1440;
  return String(Math.floor(m / 60)).padStart(2, "0") + ":" + String(m % 60).padStart(2, "0");
}

export function timeToMinutes(value: string): number | null {
  const match = /^(\d{1,2}):(\d{2})$/.exec(value.trim());
  if (!match) return null;
  const h = Number(match[1]);
  const m = Number(match[2]);
  if (h > 23 || m > 59) return null;
  return h * 60 + m;
}

export function callingHours(start: number, end: number, timezone: string): string {
  if (start === end) return "Any time (" + timezone + ")";
  return minutesToTime(start) + " to " + minutesToTime(end) + " (" + timezone + ")";
}

/** Normalizes what people type into +E.164 when it already looks international. */
export function cleanNumber(value: string): string {
  return value.replace(/[\s().-]/g, "");
}

export function looksInternational(value: string): boolean {
  return /^\+[1-9]\d{6,14}$/.test(cleanNumber(value));
}

/** Rows in a contacts CSV (excluding the header), for a preview count. */
export function csvRowCount(text: string): number {
  const lines = text.split(/\r?\n/).filter((line) => line.trim() !== "");
  return Math.max(0, lines.length - 1);
}

export function csvHasPhoneColumn(text: string): boolean {
  const header = text.replace(/^﻿/, "").split(/\r?\n/, 1)[0] ?? "";
  return header
    .split(",")
    .map((h) => h.trim().toLowerCase())
    .includes("phone");
}
