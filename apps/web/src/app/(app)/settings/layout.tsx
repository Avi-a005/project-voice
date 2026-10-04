"use client";

import Link from "next/link";
import { usePathname } from "next/navigation";
import type { ReactNode } from "react";

import { PageHeader } from "@/components/page-header";
import { NAV } from "@/lib/nav";
import { atLeast } from "@/lib/roles";
import { cn } from "@/lib/utils";
import { useActiveWorkspace } from "@/lib/workspace-context";

const SETTINGS = NAV.find((g) => g.label === "Settings")?.items ?? [];

export default function SettingsLayout({ children }: { children: ReactNode }) {
  const pathname = usePathname();
  const { current } = useActiveWorkspace();
  const tabs = SETTINGS.filter((t) => atLeast(current.role, t.minRole));

  return (
    <>
      <PageHeader title="Settings" description={"Configuration for " + current.name} />
      <nav aria-label="Settings" className="mb-6 flex gap-1 border-b border-border">
        {tabs.map((tab) => {
          const active = pathname === tab.href;
          return (
            <Link
              key={tab.href}
              href={tab.href}
              aria-current={active ? "page" : undefined}
              className={cn(
                "-mb-px border-b-2 px-3 py-2 text-[13px] transition-colors",
                active
                  ? "border-signal font-medium text-text"
                  : "border-transparent text-muted hover:text-text",
              )}
            >
              {tab.label}
            </Link>
          );
        })}
      </nav>
      {children}
    </>
  );
}
