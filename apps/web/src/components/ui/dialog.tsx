"use client";

import { X } from "lucide-react";
import { Dialog as D } from "radix-ui";
import type { ReactNode } from "react";

import { cn } from "@/lib/utils";

export const Dialog = D.Root;
export const DialogTrigger = D.Trigger;
export const DialogClose = D.Close;

export function DialogContent({
  title,
  description,
  children,
  className,
}: {
  title: string;
  description?: ReactNode;
  children: ReactNode;
  className?: string;
}) {
  return (
    <D.Portal>
      <D.Overlay className="fixed inset-0 z-40 bg-black/40 backdrop-blur-[2px]" />
      <D.Content
        className={cn(
          "fixed left-1/2 top-[10vh] z-50 max-h-[85vh] w-[calc(100vw-2rem)] max-w-md -translate-x-1/2 overflow-y-auto",
          "rounded-lg border border-border bg-surface p-5 shadow-card focus:outline-none",
          className,
        )}
      >
        <div className="mb-4 flex items-start justify-between gap-4">
          <div>
            <D.Title className="text-[15px] font-semibold">{title}</D.Title>
            <D.Description className={description ? "mt-1 text-[13px] text-muted" : "sr-only"}>
              {description ?? title}
            </D.Description>
          </div>
          <D.Close
            className="rounded-sm p-1 text-muted hover:bg-surface-2 hover:text-text"
            aria-label="Close"
          >
            <X className="size-4" />
          </D.Close>
        </div>
        {children}
      </D.Content>
    </D.Portal>
  );
}
