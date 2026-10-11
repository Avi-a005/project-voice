"use client";

import { useRouter } from "next/navigation";
import { useEffect, type ReactNode } from "react";

import { CommandPalette } from "@/components/shell/command-palette";
import { Sidebar } from "@/components/shell/sidebar";
import { WorkspaceGate } from "@/components/shell/workspace-gate";
import { Spinner } from "@/components/ui/spinner";
import { ApiError } from "@/lib/api/client";
import { errorMessage } from "@/lib/api/errors";
import { useMe } from "@/lib/queries";
import { WorkspaceProvider } from "@/lib/workspace-context";

export default function AppLayout({ children }: { children: ReactNode }) {
  const router = useRouter();
  const me = useMe();
  const unauthenticated = me.error instanceof ApiError && me.error.status === 401;

  useEffect(() => {
    if (unauthenticated) router.replace("/login");
  }, [unauthenticated, router]);

  if (me.isPending || unauthenticated) {
    return (
      <div className="grid min-h-dvh place-items-center text-muted">
        <Spinner />
      </div>
    );
  }
  if (me.isError) {
    return (
      <div className="grid min-h-dvh place-items-center p-6 text-center">
        <div>
          <p className="font-semibold">Unable to load your account</p>
          <p className="mt-1 text-[13px] text-muted">{errorMessage(me.error)}</p>
        </div>
      </div>
    );
  }
  if (me.data.workspaces.length === 0) {
    return (
      <div className="grid min-h-dvh place-items-center p-6 text-center">
        <div className="max-w-sm">
          <p className="font-semibold">You are not a member of any workspace</p>
          <p className="mt-1 text-[13px] text-muted">
            Ask a workspace admin to invite your email, {me.data.user?.email}, then open the
            link in the invitation.
          </p>
        </div>
      </div>
    );
  }

  return (
    <WorkspaceProvider memberships={me.data.workspaces}>
      <div className="flex min-h-dvh">
        <Sidebar me={me.data} />
        <main className="h-dvh flex-1 overflow-y-auto">
          <div className="mx-auto w-full max-w-5xl px-8 py-8">
            <WorkspaceGate>{children}</WorkspaceGate>
          </div>
        </main>
      </div>
      <CommandPalette />
    </WorkspaceProvider>
  );
}
