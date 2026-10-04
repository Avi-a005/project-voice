import type { ProviderKind } from "@/lib/api/client";
import { cn } from "@/lib/utils";

/** Neutral monogram tile (no third-party brand assets). */
export function ProviderTile({ name, className }: { name: string; className?: string }) {
  const letters = name
    .split(/[\s-]+/)
    .map((w) => w.charAt(0))
    .join("")
    .slice(0, 2)
    .toUpperCase();
  return (
    <span
      aria-hidden
      className={cn(
        "grid size-9 shrink-0 place-items-center rounded-md border border-border bg-surface-2 font-mono text-[12px] font-bold text-text",
        className,
      )}
    >
      {letters}
    </span>
  );
}

export const KIND_LABELS: Record<ProviderKind, string> = {
  llm: "LLM",
  stt: "Speech-to-text",
  tts: "Text-to-speech",
  embedding: "Embeddings",
  telephony: "Phone calls",
};

export const KIND_SHORT: Record<ProviderKind, string> = { llm: "LLM", stt: "STT", tts: "TTS", embedding: "EMB", telephony: "TEL" };
