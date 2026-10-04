"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

import { ApiError, api, getActiveWorkspaceId, toProblem, unwrap } from "./api/client";
import { keys as baseKeys } from "./queries";
import { useActiveWorkspace } from "./workspace-context";

export const knowledgeKeys = {
  bases: (ws: string) => ["knowledge-bases", ws] as const,
  base: (ws: string, id: string) => ["knowledge-base", ws, id] as const,
  documents: (ws: string, id: string) => ["knowledge-documents", ws, id] as const,
};

export function useKnowledgeBases(enabled = true) {
  const { workspaceId } = useActiveWorkspace();
  return useQuery({
    queryKey: knowledgeKeys.bases(workspaceId),
    queryFn: () => unwrap(api.GET("/v1/knowledge-bases")),
    enabled,
  });
}

export function useKnowledgeBase(id: string) {
  const { workspaceId } = useActiveWorkspace();
  return useQuery({
    queryKey: knowledgeKeys.base(workspaceId, id),
    queryFn: () => unwrap(api.GET("/v1/knowledge-bases/{kb_id}", { params: { path: { kb_id: id } } })),
  });
}

/** Documents of a base; polls while any is still being indexed. */
export function useKnowledgeDocuments(id: string) {
  const { workspaceId } = useActiveWorkspace();
  return useQuery({
    queryKey: knowledgeKeys.documents(workspaceId, id),
    queryFn: () =>
      unwrap(api.GET("/v1/knowledge-bases/{kb_id}/documents", { params: { path: { kb_id: id } } })),
    refetchInterval: (query) =>
      (query.state.data ?? []).some((d) => d.status === "pending" || d.status === "processing") ? 2000 : false,
  });
}

export function useKnowledgeDocument(kbId: string, documentId: string | null) {
  const { workspaceId } = useActiveWorkspace();
  return useQuery({
    queryKey: ["knowledge-document", workspaceId, kbId, documentId ?? ""],
    queryFn: () =>
      unwrap(
        api.GET("/v1/knowledge-bases/{kb_id}/documents/{document_id}", {
          params: { path: { kb_id: kbId, document_id: documentId ?? "" } },
        }),
      ),
    enabled: documentId !== null,
  });
}

function useKnowledgeMutation<TVars, TData>(fn: (vars: TVars) => Promise<TData>) {
  const client = useQueryClient();
  const { workspaceId } = useActiveWorkspace();
  return useMutation({
    mutationFn: fn,
    onSuccess: async () => {
      await Promise.all([
        client.invalidateQueries({ queryKey: ["knowledge-bases", workspaceId] }),
        client.invalidateQueries({ queryKey: ["knowledge-base", workspaceId] }),
        client.invalidateQueries({ queryKey: ["knowledge-documents", workspaceId] }),
        client.invalidateQueries({ queryKey: baseKeys.audit(workspaceId) }),
      ]);
    },
  });
}

export function useCreateKnowledgeBase() {
  return useKnowledgeMutation(
    (body: { name: string; description: string; credential_id: string; embedding_model: string; chunk_size: number; chunk_overlap: number }) =>
      unwrap(api.POST("/v1/knowledge-bases", { body })),
  );
}

export function useUpdateKnowledgeBase() {
  return useKnowledgeMutation(({ id, ...body }: { id: string; name?: string; description?: string }) =>
    unwrap(api.PATCH("/v1/knowledge-bases/{kb_id}", { params: { path: { kb_id: id } }, body })),
  );
}

export function useDeleteKnowledgeBase() {
  return useKnowledgeMutation((id: string) =>
    unwrap(api.DELETE("/v1/knowledge-bases/{kb_id}", { params: { path: { kb_id: id } } })),
  );
}

export function useReindexKnowledgeBase() {
  return useKnowledgeMutation((id: string) =>
    unwrap(api.POST("/v1/knowledge-bases/{kb_id}/reindex", { params: { path: { kb_id: id } } })),
  );
}

export function useAddTextDocument(kbId: string) {
  return useKnowledgeMutation((body: { title: string; text: string; tags?: string[] }) =>
    unwrap(api.POST("/v1/knowledge-bases/{kb_id}/documents/text", { params: { path: { kb_id: kbId } }, body })),
  );
}

export function useAddUrlDocument(kbId: string) {
  return useKnowledgeMutation((body: { url: string; title?: string | null; tags?: string[]; refresh_hours?: number | null }) =>
    unwrap(api.POST("/v1/knowledge-bases/{kb_id}/documents/url", { params: { path: { kb_id: kbId } }, body })),
  );
}

export function useDeleteDocument(kbId: string) {
  return useKnowledgeMutation((documentId: string) =>
    unwrap(
      api.DELETE("/v1/knowledge-bases/{kb_id}/documents/{document_id}", {
        params: { path: { kb_id: kbId, document_id: documentId } },
      }),
    ),
  );
}

export function useUpdateDocument(kbId: string) {
  return useKnowledgeMutation(
    ({ id, ...body }: { id: string; title?: string; tags?: string[]; refresh_hours?: number }) =>
      unwrap(
        api.PATCH("/v1/knowledge-bases/{kb_id}/documents/{document_id}", {
          params: { path: { kb_id: kbId, document_id: id } },
          body,
        }),
      ),
  );
}

export function useReindexDocument(kbId: string) {
  return useKnowledgeMutation((documentId: string) =>
    unwrap(
      api.POST("/v1/knowledge-bases/{kb_id}/documents/{document_id}/reindex", {
        params: { path: { kb_id: kbId, document_id: documentId } },
      }),
    ),
  );
}

/** Multipart upload (openapi-fetch does not build FormData bodies for us). */
export function useUploadDocument(kbId: string) {
  return useKnowledgeMutation(async (file: File) => {
    const form = new FormData();
    form.append("file", file);
    const headers: Record<string, string> = {};
    const workspaceId = getActiveWorkspaceId();
    if (workspaceId) headers["x-workspace-id"] = workspaceId;
    const response = await fetch("/api/v1/knowledge-bases/" + kbId + "/documents/upload", {
      method: "POST",
      credentials: "same-origin",
      headers,
      body: form,
    });
    if (!response.ok) {
      let problem: unknown = null;
      try {
        problem = await response.json();
      } catch {
        problem = null;
      }
      throw new ApiError(toProblem(response.status, problem));
    }
    return response.json();
  });
}

export function useSearchKnowledge(kbId: string) {
  return useMutation({
    mutationFn: (body: { query: string; top_k?: number; tags?: string[] }) =>
      unwrap(api.POST("/v1/knowledge-bases/{kb_id}/search", { params: { path: { kb_id: kbId } }, body: { top_k: 4, ...body } })),
  });
}
