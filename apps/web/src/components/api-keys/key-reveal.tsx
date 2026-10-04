"use client";

import { Check, Copy, ShieldAlert } from "lucide-react";
import { useState } from "react";

import { Button } from "@/components/ui/button";

/** Shows a newly created secret exactly once, with copy-to-clipboard. */
export function KeyReveal({
  secret,
  onDone,
  noun = "key",
  copyLabel = "Copy API key",
}: {
  secret: string;
  onDone: () => void;
  /** What the secret is called in the text ("key", "signing secret"). */
  noun?: string;
  copyLabel?: string;
}) {
  const [copied, setCopied] = useState(false);
  const [copyFailed, setCopyFailed] = useState(false);

  async function copy() {
    try {
      await navigator.clipboard.writeText(secret);
      setCopied(true);
      setCopyFailed(false);
    } catch {
      setCopyFailed(true);
    }
  }

  return (
    <div className="flex flex-col gap-4">
      <div className="flex items-start gap-2 rounded-md border border-signal/30 bg-signal-soft px-3 py-2 text-[13px]">
        <ShieldAlert className="mt-0.5 size-4 shrink-0 text-signal" aria-hidden />
        <p>
          {"Copy this " + noun + " now. It will not be shown again. Store it in a secret manager, never in source control."}
        </p>
      </div>
      <div className="flex items-center gap-2">
        <code
          data-testid="api-key-secret"
          className="min-w-0 flex-1 select-all break-all rounded-md border border-border bg-surface-2 px-3 py-2 font-mono text-[12px]"
        >
          {secret}
        </code>
        <Button variant="secondary" size="icon" onClick={copy} aria-label={copyLabel}>
          {copied ? <Check className="text-success" /> : <Copy />}
        </Button>
      </div>
      {copyFailed ? (
        <p className="text-[12px] text-danger">Clipboard unavailable. {"Select the " + noun + " and copy it manually."}</p>
      ) : null}
      <Button onClick={onDone}>{"I have stored the " + noun}</Button>
    </div>
  );
}
