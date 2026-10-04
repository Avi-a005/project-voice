import type { ComponentProps } from "react";

import { cn } from "@/lib/utils";

const control =
  "rounded-md border border-border bg-surface text-sm text-text transition-colors hover:border-border-strong focus-visible:border-signal focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-signal/25 disabled:opacity-60";

export function Input({ className, ...props }: ComponentProps<"input">) {
  return (
    <input
      className={cn(
        control,
        "h-9 w-full px-3 placeholder:text-subtle aria-[invalid=true]:border-danger",
        className,
      )}
      {...props}
    />
  );
}

export function Select({ className, ...props }: ComponentProps<"select">) {
  return <select className={cn(control, "h-9 px-2.5", className)} {...props} />;
}
