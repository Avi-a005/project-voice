
/** "Sales, faq  support" -> ["faq", "sales", "support"] (the API lower-cases too). */
export function parseTags(text: string): string[] {
  return Array.from(
    new Set(
      text
        .split(/[\s,]+/)
        .map((t) => t.trim().toLowerCase())
        .filter(Boolean),
    ),
  ).sort();
}

export const REFRESH_CHOICES: { hours: number; label: string }[] = [
  { hours: 0, label: "Never (import once)" },
  { hours: 6, label: "Every 6 hours" },
  { hours: 24, label: "Every day" },
  { hours: 168, label: "Every week" },
];

export function refreshLabel(hours: number | null | undefined): string | null {
  if (!hours) return null;
  if (hours % 168 === 0) return "re-imported every " + (hours / 168 === 1 ? "week" : hours / 168 + " weeks");
  if (hours % 24 === 0) return "re-imported every " + (hours / 24 === 1 ? "day" : hours / 24 + " days");
  return "re-imported every " + hours + " h";
}
