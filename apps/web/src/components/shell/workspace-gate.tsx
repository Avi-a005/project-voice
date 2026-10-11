"use client";

import { ShieldCheck } from "lucide-react";
import Link from "next/link";
import { usePathname } from "next/navigation";
import type { ReactNode } from "react";

import { Button } from "@/components/ui/button";
import { EmptyState } from "@/components/ui/empty-state";
import { ApiError } from "@/lib/api/client";
import { useWorkspace } from "@/lib/queries";

/** True when the workspace refuses this session until two-factor sign-in is used. */
export function needsTwoFactor(error: unknown): boolean {
  return error instanceof ApiError && error.code === "workspace_requires_mfa";
}

/**
 * Shows why a workspace cannot be opened instead of letting every page fail:
 * workspaces can require two-factor sign-in, and sessions without it are refused.
 * The account page stays reachable so the member can turn it on.
 */
export function WorkspaceGate({ children }: { children: ReactNode }) {
  const workspace = useWorkspace();
  const pathname = usePathname();
  if (!needsTwoFactor(workspace.error) || pathname.startsWith("/account")) return children;
  return (
    <EmptyState
      icon={ShieldCheck}
      title="This workspace requires two-factor sign-in"
      description="Turn on two-factor sign-in for your account, then sign out and sign in again with a code to open this workspace."
      action={
        <Button asChild>
          <Link href="/account">Set up two-factor sign-in</Link>
        </Button>
      }
    />
  );
}
