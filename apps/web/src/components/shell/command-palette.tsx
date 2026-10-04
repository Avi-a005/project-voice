"use client";

import { ArrowRight, Building2, LogOut, SunMoon, UserRound } from "lucide-react";
import { useRouter } from "next/navigation";
import { Dialog as D } from "radix-ui";
import { useEffect, useMemo, useState, type KeyboardEvent, type ReactNode } from "react";

import { ALL_NAV_ITEMS } from "@/lib/nav";
import { atLeast } from "@/lib/roles";
import { applyTheme } from "@/lib/theme";
import { useSignOut } from "@/lib/use-sign-out";
import { cn } from "@/lib/utils";
import { useActiveWorkspace } from "@/lib/workspace-context";

interface Command {
  id: string;
  label: string;
  group: string;
  icon: ReactNode;
  keywords: string;
  run: () => void;
}

export function filterCommands<T extends { label: string; keywords: string }>(
  commands: T[],
  query: string,
): T[] {
  const terms = query.toLowerCase().split(/\s+/).filter(Boolean);
  if (!terms.length) return commands;
  return commands.filter((c) => {
    const haystack = (c.label + " " + c.keywords).toLowerCase();
    return terms.every((t) => haystack.includes(t));
  });
}

function toggleTheme() {
  applyTheme(document.documentElement.dataset.theme === "dark" ? "light" : "dark");
}

/** Cmd+K / Ctrl+K: jump to pages, switch workspace, toggle theme, sign out. */
export function CommandPalette() {
  const router = useRouter();
  const signOut = useSignOut();
  const { current, memberships, switchTo } = useActiveWorkspace();
  const [open, setOpen] = useState(false);
  const [query, setQuery] = useState("");
  const [cursor, setCursor] = useState(0);

  useEffect(() => {
    function onKey(e: globalThis.KeyboardEvent) {
      if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === "k") {
        e.preventDefault();
        setOpen((o) => !o);
      }
    }
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, []);

  const commands = useMemo<Command[]>(() => {
    const nav = ALL_NAV_ITEMS.filter((i) => atLeast(current.role, i.minRole)).map((item) => ({
      id: "nav:" + item.href,
      label: item.label,
      group: "Go to",
      icon: <item.icon className="size-4" aria-hidden />,
      keywords: (item.keywords ?? []).join(" "),
      run: () => router.push(item.href),
    }));
    const workspaces = memberships
      .filter((m) => m.id !== current.id)
      .map((m) => ({
        id: "ws:" + m.id,
        label: "Switch to " + m.name,
        group: "Workspaces",
        icon: <Building2 className="size-4" aria-hidden />,
        keywords: "workspace " + m.slug,
        run: () => switchTo(m.id),
      }));
    const actions: Command[] = [
      {
        id: "account",
        label: "Your account",
        group: "Actions",
        icon: <UserRound className="size-4" aria-hidden />,
        keywords: "profile password two-factor mfa 2fa sessions security",
        run: () => router.push("/account"),
      },
      {
        id: "theme",
        label: "Toggle theme",
        group: "Actions",
        icon: <SunMoon className="size-4" aria-hidden />,
        keywords: "dark light appearance",
        run: toggleTheme,
      },
      {
        id: "signout",
        label: "Sign out",
        group: "Actions",
        icon: <LogOut className="size-4" aria-hidden />,
        keywords: "logout",
        run: () => void signOut(),
      },
    ];
    return [...nav, ...workspaces, ...actions];
  }, [current, memberships, router, signOut, switchTo]);

  const results = filterCommands(commands, query);

  function close() {
    setOpen(false);
    setQuery("");
    setCursor(0);
  }

  function execute(command: Command | undefined) {
    if (!command) return;
    close();
    command.run();
  }

  function onInputKey(e: KeyboardEvent<HTMLInputElement>) {
    if (e.key === "ArrowDown") {
      e.preventDefault();
      setCursor((c) => Math.min(c + 1, results.length - 1));
    } else if (e.key === "ArrowUp") {
      e.preventDefault();
      setCursor((c) => Math.max(c - 1, 0));
    } else if (e.key === "Enter") {
      e.preventDefault();
      execute(results[cursor]);
    }
  }

  const active = results[cursor];

  return (
    <D.Root open={open} onOpenChange={(next) => (next ? setOpen(true) : close())}>
      <D.Portal>
        <D.Overlay className="fixed inset-0 z-40 bg-black/40 backdrop-blur-[2px]" />
        <D.Content className="fixed left-1/2 top-[12vh] z-50 w-[calc(100vw-2rem)] max-w-lg -translate-x-1/2 overflow-hidden rounded-lg border border-border bg-surface shadow-card">
          <D.Title className="sr-only">Command palette</D.Title>
          <D.Description className="sr-only">Search pages and actions</D.Description>
          <input
            autoFocus
            value={query}
            onChange={(e) => {
              setQuery(e.target.value);
              setCursor(0);
            }}
            onKeyDown={onInputKey}
            placeholder="Type a command or search"
            aria-label="Search commands"
            role="combobox"
            aria-expanded="true"
            aria-controls="command-results"
            aria-activedescendant={active ? "cmd-" + active.id : undefined}
            className="h-12 w-full border-b border-border bg-transparent px-4 text-sm outline-none placeholder:text-subtle"
          />
          <ul id="command-results" role="listbox" className="max-h-80 overflow-y-auto p-1.5">
            {results.length === 0 ? (
              <li className="px-3 py-6 text-center text-[13px] text-muted">No matching commands</li>
            ) : (
              results.map((command, index) => (
                <li
                  key={command.id}
                  id={"cmd-" + command.id}
                  role="option"
                  aria-selected={index === cursor}
                  onMouseEnter={() => setCursor(index)}
                  onClick={() => execute(command)}
                  className={cn(
                    "flex cursor-pointer items-center gap-2.5 rounded-md px-2.5 py-2 text-[13px]",
                    index === cursor ? "bg-surface-2 text-text" : "text-muted",
                  )}
                >
                  {command.icon}
                  <span className="flex-1">{command.label}</span>
                  <span className="text-[11px] text-subtle">{command.group}</span>
                  {index === cursor ? <ArrowRight className="size-3.5" aria-hidden /> : null}
                </li>
              ))
            )}
          </ul>
        </D.Content>
      </D.Portal>
    </D.Root>
  );
}
