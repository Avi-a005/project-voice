"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

import { api, unwrap, type Role } from "./api/client";
import { keys } from "./queries";
import { useActiveWorkspace } from "./workspace-context";

export const accountKeys = {
  options: ["auth-options"] as const,
  sessions: ["account-sessions"] as const,
  invitations: (id: string) => ["invitations", id] as const,
};

/** Sign-in methods of this instance (public). */
export function useAuthOptions() {
  return useQuery({
    queryKey: accountKeys.options,
    queryFn: () => unwrap(api.GET("/v1/auth/options")),
    staleTime: 5 * 60_000,
  });
}

export function useSessions() {
  return useQuery({
    queryKey: accountKeys.sessions,
    queryFn: () => unwrap(api.GET("/v1/account/sessions")),
  });
}

function useAccountMutation<TVars, TData>(fn: (vars: TVars) => Promise<TData>) {
  const client = useQueryClient();
  return useMutation({
    mutationFn: fn,
    onSuccess: async () => {
      await Promise.all([
        client.invalidateQueries({ queryKey: keys.me }),
        client.invalidateQueries({ queryKey: accountKeys.sessions }),
      ]);
    },
  });
}

export const useRevokeSession = () =>
  useAccountMutation((id: string) =>
    unwrap(api.DELETE("/v1/account/sessions/{session_id}", { params: { path: { session_id: id } } })),
  );
export const useRevokeOtherSessions = () =>
  useAccountMutation(() => unwrap(api.POST("/v1/account/sessions/revoke-others")));
export const useUpdateAccount = () =>
  useAccountMutation((display_name: string) => unwrap(api.PATCH("/v1/account", { body: { display_name } })));
export const useChangePassword = () =>
  useAccountMutation((body: { current_password: string | null; new_password: string }) =>
    unwrap(api.POST("/v1/account/password", { body })),
  );
export const useMfaSetup = () => useAccountMutation(() => unwrap(api.POST("/v1/account/mfa/setup")));
export const useMfaEnable = () =>
  useAccountMutation((code: string) => unwrap(api.POST("/v1/account/mfa/enable", { body: { code } })));
export const useMfaDisable = () =>
  useAccountMutation((body: { password: string | null; code: string | null; recovery_code: string | null }) =>
    unwrap(api.POST("/v1/account/mfa/disable", { body })),
  );
export const useRecoveryCodes = () =>
  useAccountMutation((code: string) => unwrap(api.POST("/v1/account/mfa/recovery-codes", { body: { code } })));

// --- Invitations (workspace admins) ---------------------------------------------

export function useInvitations(enabled: boolean) {
  const { workspaceId } = useActiveWorkspace();
  return useQuery({
    queryKey: accountKeys.invitations(workspaceId),
    queryFn: () => unwrap(api.GET("/v1/invitations")),
    enabled,
  });
}

function useInvitationMutation<TVars, TData>(fn: (vars: TVars) => Promise<TData>) {
  const client = useQueryClient();
  const { workspaceId } = useActiveWorkspace();
  return useMutation({
    mutationFn: fn,
    onSuccess: async () => {
      await Promise.all([
        client.invalidateQueries({ queryKey: accountKeys.invitations(workspaceId) }),
        client.invalidateQueries({ queryKey: keys.audit(workspaceId) }),
      ]);
    },
  });
}

export const useInvite = () =>
  useInvitationMutation((body: { email: string; role: Role }) => unwrap(api.POST("/v1/invitations", { body })));
export const useResendInvitation = () =>
  useInvitationMutation((id: string) =>
    unwrap(api.POST("/v1/invitations/{invitation_id}/resend", { params: { path: { invitation_id: id } } })),
  );
export const useRevokeInvitation = () =>
  useInvitationMutation((id: string) =>
    unwrap(api.DELETE("/v1/invitations/{invitation_id}", { params: { path: { invitation_id: id } } })),
  );
