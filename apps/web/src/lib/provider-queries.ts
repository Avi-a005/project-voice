"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

import { ApiError, api, toProblem, unwrap, type ProviderKind } from "./api/client";
import { keys as baseKeys } from "./queries";
import { useActiveWorkspace } from "./workspace-context";

export const providerKeys = {
  catalog: ["providers"] as const,
  credentials: (ws: string) => ["credentials", ws] as const,
  models: (ws: string, id: string, kind: ProviderKind) => ["credential-models", ws, id, kind] as const,
  voices: (ws: string, id: string) => ["credential-voices", ws, id] as const,
};

export function useProviderCatalog() {
  return useQuery({
    queryKey: providerKeys.catalog,
    queryFn: () => unwrap(api.GET("/v1/providers")),
    staleTime: Infinity,
  });
}

export function useCredentials() {
  const { workspaceId } = useActiveWorkspace();
  return useQuery({
    queryKey: providerKeys.credentials(workspaceId),
    queryFn: () => unwrap(api.GET("/v1/credentials")),
  });
}

export function useCredentialModels(id: string, kind: ProviderKind, enabled: boolean) {
  const { workspaceId } = useActiveWorkspace();
  return useQuery({
    queryKey: providerKeys.models(workspaceId, id, kind),
    queryFn: () =>
      unwrap(
        api.GET("/v1/credentials/{credential_id}/models", {
          params: { path: { credential_id: id }, query: { kind } },
        }),
      ),
    enabled,
    staleTime: 5 * 60_000,
  });
}

export function useCredentialVoices(id: string, enabled: boolean) {
  const { workspaceId } = useActiveWorkspace();
  return useQuery({
    queryKey: providerKeys.voices(workspaceId, id),
    queryFn: () =>
      unwrap(
        api.GET("/v1/credentials/{credential_id}/voices", {
          params: { path: { credential_id: id } },
        }),
      ),
    enabled,
    staleTime: 5 * 60_000,
  });
}

function useCredentialMutation<TVars, TData>(fn: (vars: TVars) => Promise<TData>) {
  const client = useQueryClient();
  const { workspaceId } = useActiveWorkspace();
  return useMutation({
    mutationFn: fn,
    onSuccess: async () => {
      await Promise.all([
        client.invalidateQueries({ queryKey: providerKeys.credentials(workspaceId) }),
        client.invalidateQueries({ queryKey: baseKeys.audit(workspaceId) }),
        client.invalidateQueries({ queryKey: ["analytics", workspaceId] }),
      ]);
    },
  });
}

export function useCreateCredential() {
  return useCredentialMutation(
    (body: { provider: string; label: string; values: Record<string, string> }) =>
      unwrap(api.POST("/v1/credentials", { body })),
  );
}

export function useUpdateCredential() {
  return useCredentialMutation(
    ({ id, ...body }: { id: string; label?: string; values?: Record<string, string> }) =>
      unwrap(
        api.PATCH("/v1/credentials/{credential_id}", {
          params: { path: { credential_id: id } },
          body,
        }),
      ),
  );
}

export function useDeleteCredential() {
  return useCredentialMutation((id: string) =>
    unwrap(api.DELETE("/v1/credentials/{credential_id}", { params: { path: { credential_id: id } } })),
  );
}

export function useSetPrices() {
  return useCredentialMutation(({ id, prices }: { id: string; prices: Record<string, number | null> }) =>
    unwrap(
      api.PUT("/v1/credentials/{credential_id}/prices", {
        params: { path: { credential_id: id } },
        body: { prices },
      }),
    ),
  );
}

export function useTestCredential() {
  return useCredentialMutation((id: string) =>
    unwrap(api.POST("/v1/credentials/{credential_id}/test", { params: { path: { credential_id: id } } })),
  );
}

/** Fetches a TTS preview as an audio Blob (binary response, so not JSON-unwrapped). */
export async function fetchSpeechPreview(
  id: string,
  body: { text: string; voice: string; model?: string | null },
): Promise<Blob> {
  const { data, error, response } = await api.POST("/v1/credentials/{credential_id}/speech", {
    params: { path: { credential_id: id } },
    body,
    parseAs: "blob",
  });
  if (!response.ok) {
    // Error bodies are problem+json even though success bodies are audio.
    let problem: unknown = error;
    if (error instanceof Blob) {
      try {
        problem = JSON.parse(await error.text());
      } catch {
        problem = null;
      }
    }
    throw new ApiError(toProblem(response.status, problem));
  }
  return data as unknown as Blob;
}
