"use client";

import {
  useInfiniteQuery,
  useMutation,
  useQuery,
  useQueryClient,
  type QueryKey,
} from "@tanstack/react-query";

import { api, unwrap, type Role } from "./api/client";
import { useActiveWorkspace } from "./workspace-context";

export const keys = {
  me: ["me"] as const,
  workspace: (id: string) => ["workspace", id] as const,
  members: (id: string) => ["members", id] as const,
  apiKeys: (id: string) => ["api-keys", id] as const,
  audit: (id: string) => ["audit", id] as const,
};

export function useMe() {
  return useQuery({
    queryKey: keys.me,
    queryFn: () => unwrap(api.GET("/v1/auth/me")),
    retry: false,
    staleTime: 60_000,
  });
}

function useWorkspaceId(): string {
  const { workspaceId } = useActiveWorkspace();
  return workspaceId;
}

export function useWorkspace() {
  const id = useWorkspaceId();
  return useQuery({
    queryKey: keys.workspace(id),
    queryFn: () => unwrap(api.GET("/v1/workspace")),
  });
}

export function useMembers() {
  const id = useWorkspaceId();
  return useQuery({ queryKey: keys.members(id), queryFn: () => unwrap(api.GET("/v1/members")) });
}

export function useApiKeys() {
  const id = useWorkspaceId();
  return useQuery({ queryKey: keys.apiKeys(id), queryFn: () => unwrap(api.GET("/v1/api-keys")) });
}

export function useAuditLog() {
  const id = useWorkspaceId();
  return useInfiniteQuery({
    queryKey: keys.audit(id),
    initialPageParam: undefined as string | undefined,
    queryFn: ({ pageParam }) =>
      unwrap(api.GET("/v1/audit-logs", { params: { query: { limit: 50, cursor: pageParam } } })),
    getNextPageParam: (page) => page.next_cursor ?? undefined,
  });
}

/** Mutation that invalidates the given query keys on success. */
function useInvalidatingMutation<TVars, TData>(
  fn: (vars: TVars) => Promise<TData>,
  invalidate: (workspaceId: string) => QueryKey[],
) {
  const client = useQueryClient();
  const id = useWorkspaceId();
  return useMutation({
    mutationFn: fn,
    onSuccess: async () => {
      await Promise.all(invalidate(id).map((queryKey) => client.invalidateQueries({ queryKey })));
    },
  });
}

export function useRenameWorkspace() {
  return useInvalidatingMutation(
    (name: string) => unwrap(api.PATCH("/v1/workspace", { body: { name } })),
    (id) => [keys.workspace(id), keys.me, keys.audit(id)],
  );
}

export function useRequireMfa() {
  return useInvalidatingMutation(
    (require_mfa: boolean) => unwrap(api.PATCH("/v1/workspace", { body: { require_mfa } })),
    (id) => [keys.workspace(id), keys.audit(id)],
  );
}

export function useToolHosts() {
  return useInvalidatingMutation(
    (tool_allowed_hosts: string[]) => unwrap(api.PATCH("/v1/workspace", { body: { tool_allowed_hosts } })),
    (id) => [keys.workspace(id), keys.audit(id)],
  );
}

export function useDeleteWorkspace() {
  return useInvalidatingMutation(
    () => unwrap(api.DELETE("/v1/workspace")),
    () => [keys.me],
  );
}

export function useCreateWorkspace() {
  return useInvalidatingMutation(
    (name: string) => unwrap(api.POST("/v1/workspaces", { body: { name } })),
    () => [keys.me],
  );
}

export function useChangeRole() {
  return useInvalidatingMutation(
    ({ userId, role }: { userId: string; role: Role }) =>
      unwrap(
        api.PATCH("/v1/members/{user_id}", {
          params: { path: { user_id: userId } },
          body: { role },
        }),
      ),
    (id) => [keys.members(id), keys.audit(id)],
  );
}

export function useRemoveMember() {
  return useInvalidatingMutation(
    (userId: string) =>
      unwrap(api.DELETE("/v1/members/{user_id}", { params: { path: { user_id: userId } } })),
    (id) => [keys.members(id), keys.workspace(id), keys.audit(id), keys.me],
  );
}

export function useCreateApiKey() {
  return useInvalidatingMutation(
    (body: { name: string; role: Exclude<Role, "owner">; expires_in_days?: number | null }) =>
      unwrap(api.POST("/v1/api-keys", { body })),
    (id) => [keys.apiKeys(id), keys.audit(id)],
  );
}

export function useRevokeApiKey() {
  return useInvalidatingMutation(
    (keyId: string) =>
      unwrap(api.DELETE("/v1/api-keys/{key_id}", { params: { path: { key_id: keyId } } })),
    (id) => [keys.apiKeys(id), keys.audit(id)],
  );
}
