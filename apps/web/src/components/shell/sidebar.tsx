"use client";

import { LogOut } from "lucide-react";
import Link from "next/link";
import { usePathname } from "next/navigation";

import { LogoMark } from "@/components/logo";
import { ThemeToggle } from "@/components/theme-toggle";
import { Button } from "@/components/ui/button";
import type { Me } from "@/lib/api/client";
import { PRODUCT_NAME } from "@/lib/brand";
import { NAV } from "@/lib/nav";
import { atLeast } from "@/lib/roles";
import { useSignOut } from "@/lib/use-sign-out";
import { cn } from "@/lib/utils";
import { useActiveWorkspace } from "@/lib/workspace-context";
import { WorkspaceSwitcher } from "./workspace-switcher";

export function Sidebar({ me }: { me: Me }) {
  const pathname = usePathname();
  const { current } = useActiveWorkspace();
  const signOut = useSignOut();

  return (
    <aside className="flex h-dvh w-60 shrink-0 flex-col border-r border-border bg-surface">
      <div className="flex items-center gap-2 px-4 pb-3 pt-4">
        <LogoMark className="size-5" />
        <span className="text-[13px] font-semibold tracking-tight">{PRODUCT_NAME}</span>
      </div>
      <div className="px-3">
        <WorkspaceSwitcher />
      </div>

      <nav className="mt-4 flex-1 overflow-y-auto px-3" aria-label="Main">
        {NAV.map((group) => {
          const items = group.items.filter((item) => atLeast(current.role, item.minRole));
          if (!items.length) return null;
          return (
            <div key={group.label} className="mb-4">
              <p className="px-2 pb-1 text-[11px] font-semibold uppercase tracking-wide text-subtle">
                {group.label}
              </p>
              <ul className="flex flex-col gap-px">
                {items.map(({ href, label, icon: Icon }) => {
                  const active = href === "/" ? pathname === "/" : pathname === href || pathname.startsWith(href + "/");
                  return (
                    <li key={href}>
                      <Link
                        href={href}
                        aria-current={active ? "page" : undefined}
                        className={cn(
                          "flex items-center gap-2 rounded-md px-2 py-1.5 text-[13px] text-muted transition-colors hover:bg-surface-2 hover:text-text",
                          active && "bg-surface-2 font-medium text-text",
                        )}
                      >
                        <Icon className={cn("size-4", active && "text-signal")} aria-hidden />
                        {label}
                      </Link>
                    </li>
                  );
                })}
              </ul>
            </div>
          );
        })}
      </nav>

      <div className="flex items-center gap-2 border-t border-border px-3 py-3">
        <Link
          href="/account"
          aria-label="Your account"
          className={cn(
            "min-w-0 flex-1 rounded-md px-1 py-0.5 hover:bg-surface-2",
            pathname === "/account" && "bg-surface-2",
          )}
        >
          <p className="truncate text-[13px] font-medium">{me.user?.display_name}</p>
          <p className="truncate text-[11px] text-muted">{me.user?.email}</p>
        </Link>
        <ThemeToggle />
        <Button variant="ghost" size="icon" aria-label="Sign out" onClick={() => signOut()}>
          <LogOut />
        </Button>
      </div>
    </aside>
  );
}
