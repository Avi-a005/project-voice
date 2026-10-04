import type { ComponentProps } from "react";

import { cn } from "@/lib/utils";

export function Textarea({ className, ...props }: ComponentProps<"textarea">) {
  return (
    <textarea
      className={cn(
        "w-full rounded-md border border-border bg-surface px-3 py-2 text-sm leading-relaxed text-text placeholder:text-subtle",
        "transition-colors hover:border-border-strong focus-visible:border-signal focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-signal/25",
        "disabled:opacity-60",
        className,
      )}
      {...props}
    />
  );
}
