/** Formatting and shaping for the Analytics page. */

export interface ChannelSeries {
  key: "text" | "voice" | "phone";
  label: string;
  color: string;
}

/** Fixed order: color follows the channel, never its rank. */
export const CHANNELS: ChannelSeries[] = [
  { key: "text", label: "Text chat", color: "var(--series-1)" },
  { key: "voice", label: "Browser voice", color: "var(--series-2)" },
  { key: "phone", label: "Phone", color: "var(--series-3)" },
];

/** Groups conversation channels into the three chart series. */
export function channelCounts(byChannel: Record<string, number>): Record<ChannelSeries["key"], number> {
  const counts = { text: 0, voice: 0, phone: 0 };
  for (const [channel, count] of Object.entries(byChannel)) {
    if (channel === "voice") counts.voice += count;
    else if (channel === "phone") counts.phone += count;
    else counts.text += count;
  }
  return counts;
}

export function formatMs(ms: number | null | undefined): string {
  if (ms === null || ms === undefined) return "No data";
  return ms >= 1000 ? (ms / 1000).toFixed(ms >= 10_000 ? 0 : 2) + " s" : ms + " ms";
}

export function formatPercent(value: number | null | undefined): string {
  if (value === null || value === undefined) return "No data";
  return Math.round(value * 100) + "%";
}

export function formatCount(value: number): string {
  return new Intl.NumberFormat("en-US", { notation: value >= 100_000 ? "compact" : "standard" }).format(value);
}

/** Costs below a cent keep two significant digits, so small amounts stay distinct. */
export function formatCost(value: number, currency = "USD"): string {
  if (value > 0 && value < 0.01) {
    return new Intl.NumberFormat("en-US", { style: "currency", currency, maximumSignificantDigits: 2 }).format(value);
  }
  return new Intl.NumberFormat("en-US", {
    style: "currency",
    currency,
    minimumFractionDigits: 2,
    maximumFractionDigits: 2,
  }).format(value);
}

export function formatSeconds(seconds: number): string {
  if (seconds < 60) return Math.round(seconds) + " s";
  if (seconds < 3600) return (seconds / 60).toFixed(1) + " min";
  return (seconds / 3600).toFixed(1) + " h";
}

/** A rounded axis maximum and 3-5 evenly spaced ticks (0 included). */
export function niceTicks(max: number): number[] {
  if (max <= 0) return [0, 1];
  const rough = max / 4;
  const power = 10 ** Math.floor(Math.log10(rough));
  const step = [1, 2, 2.5, 5, 10].map((m) => m * power).find((s) => s >= rough) ?? 10 * power;
  const ticks: number[] = [];
  for (let v = 0; v < max + step * 0.999; v += step) ticks.push(Number(v.toPrecision(12)));
  return ticks;
}

export function shortDate(iso: string): string {
  const [y = 1970, m = 1, d = 1] = iso.split("-").map(Number);
  return new Date(y, m - 1, d).toLocaleDateString(undefined, { month: "short", day: "numeric" });
}

export function viewerTimezone(): string {
  try {
    return Intl.DateTimeFormat().resolvedOptions().timeZone || "UTC";
  } catch {
    return "UTC";
  }
}

/** Human description of a usage line's quantity. */
export function usageAmount(line: {
  kind: string;
  input_tokens: number;
  output_tokens: number;
  characters: number;
  seconds: number;
}): string {
  switch (line.kind) {
    case "llm":
      return formatCount(line.input_tokens) + " in / " + formatCount(line.output_tokens) + " out tokens";
    case "embedding":
      return formatCount(line.input_tokens) + " tokens";
    case "tts":
      return formatCount(line.characters) + " characters";
    case "stt":
      return formatSeconds(line.seconds) + " of audio";
    case "telephony":
      return formatSeconds(line.seconds) + " of calls";
    default:
      return "";
  }
}

export const KIND_LABEL: Record<string, string> = {
  llm: "Language model",
  stt: "Speech-to-text",
  tts: "Text-to-speech",
  embedding: "Embeddings",
  telephony: "Phone",
};
