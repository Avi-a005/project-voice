"use client";

import { createContext, useCallback, useContext, useMemo, useState, type ReactNode } from "react";

import { setActiveWorkspaceId, type Membership } from "./api/client";
import { readStoredWorkspace, storeWorkspace } from "./workspace-storage";

interface WorkspaceContextValue {
  workspaceId: string;
  current: Membership;
  memberships: Membership[];
  switchTo: (id: string) => void;
}

const WorkspaceContext = createContext<WorkspaceContextValue | null>(null);

export function pickWorkspace(memberships: Membership[], preferred: string | null): Membership {
  const match = preferred ? memberships.find((m) => m.id === preferred) : undefined;
  return match ?? memberships[0]!;
}

/** Provides the active workspace. Requires at least one membership. */
export function WorkspaceProvider({
  memberships,
  children,
}: {
  memberships: Membership[];
  children: ReactNode;
}) {
  const [preferred, setPreferred] = useState<string | null>(() => readStoredWorkspace());
  const current = pickWorkspace(memberships, preferred);

  // Set synchronously so the very first request of this render carries the header.
  setActiveWorkspaceId(current.id);

  const switchTo = useCallback((id: string) => {
    storeWorkspace(id);
    setPreferred(id);
  }, []);

  const value = useMemo(
    () => ({ workspaceId: current.id, current, memberships, switchTo }),
    [current, memberships, switchTo],
  );
  return <WorkspaceContext.Provider value={value}>{children}</WorkspaceContext.Provider>;
}

export function useActiveWorkspace(): WorkspaceContextValue {
  const value = useContext(WorkspaceContext);
  if (!value) throw new Error("useActiveWorkspace must be used inside WorkspaceProvider");
  return value;
}
