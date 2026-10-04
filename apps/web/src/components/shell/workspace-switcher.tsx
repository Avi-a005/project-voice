"use client";

import { Check, ChevronsUpDown, Plus } from "lucide-react";
import { DropdownMenu as M } from "radix-ui";
import { useState } from "react";

import { CreateWorkspaceDialog } from "./create-workspace-dialog";
import { useActiveWorkspace } from "@/lib/workspace-context";

const itemClass =
  "flex cursor-default select-none items-center gap-2 rounded-sm px-2 py-1.5 text-[13px] outline-none data-[highlighted]:bg-surface-2";

export function WorkspaceSwitcher() {
  const { current, memberships, switchTo } = useActiveWorkspace();
  const [creating, setCreating] = useState(false);

  return (
    <>
      <M.Root>
        <M.Trigger
          className="flex w-full items-center gap-2 rounded-md border border-border bg-surface px-2 py-1.5 text-left hover:bg-surface-2"
          aria-label="Switch workspace"
        >
          <WorkspaceAvatar name={current.name} />
          <span className="min-w-0 flex-1">
            <span className="block truncate text-[13px] font-semibold">{current.name}</span>
            <span className="block text-[11px] capitalize text-muted">{current.role}</span>
          </span>
          <ChevronsUpDown className="size-3.5 text-subtle" aria-hidden />
        </M.Trigger>
        <M.Portal>
          <M.Content
            align="start"
            sideOffset={6}
            className="z-50 w-[var(--radix-dropdown-menu-trigger-width)] min-w-56 rounded-md border border-border bg-surface p-1 shadow-card"
          >
            <M.Label className="px-2 py-1 text-[11px] font-semibold uppercase tracking-wide text-subtle">
              Workspaces
            </M.Label>
            {memberships.map((m) => (
              <M.Item key={m.id} className={itemClass} onSelect={() => switchTo(m.id)}>
                <WorkspaceAvatar name={m.name} />
                <span className="flex-1 truncate">{m.name}</span>
                {m.id === current.id ? <Check className="size-3.5 text-signal" aria-label="Current" /> : null}
              </M.Item>
            ))}
            <M.Separator className="my-1 h-px bg-border" />
            <M.Item className={itemClass} onSelect={() => setCreating(true)}>
              <Plus className="size-3.5" aria-hidden /> New workspace
            </M.Item>
          </M.Content>
        </M.Portal>
      </M.Root>
      <CreateWorkspaceDialog open={creating} onOpenChange={setCreating} />
    </>
  );
}

function WorkspaceAvatar({ name }: { name: string }) {
  return (
    <span
      aria-hidden
      className="grid size-6 shrink-0 place-items-center rounded-sm bg-text text-[11px] font-bold text-bg"
    >
      {name.trim().charAt(0).toUpperCase() || "W"}
    </span>
  );
}
