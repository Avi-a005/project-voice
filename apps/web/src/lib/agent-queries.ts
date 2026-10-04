"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

import { api, unwrap, type AgentConfig } from "./api/client";
import { keys as baseKeys } from "./queries";
import { useActiveWorkspace } from "./workspace-context";
import { useDebounced } from "./use-debounced";
import type { Workflow } from "./workflow";

export const agentKeys = {
  templates: ["agent-templates"] as const,
  list: (ws: string) => ["agents", ws] as const,
  detail: (ws: string, id: string) => ["agent", ws, id] as const,
  versions: (ws: string, id: string) => ["agent-versions", ws, id] as const,
  conversations: (ws: string, id: string) => ["agent-conversations", ws, id] as const,
};

export function useAgentTemplates() {
  return useQuery({
    queryKey: agentKeys.templates,
    queryFn: () => unwrap(api.GET("/v1/agent-templates")),
    staleTime: Infinity,
  });
}

export function useAgents() {
  const { workspaceId } = useActiveWorkspace();
  return useQuery({
    queryKey: agentKeys.list(workspaceId),
    queryFn: () => unwrap(api.GET("/v1/agents")),
  });
}

export function useAgent(id: string) {
  const { workspaceId } = useActiveWorkspace();
  return useQuery({
    queryKey: agentKeys.detail(workspaceId, id),
    queryFn: () =>
      unwrap(api.GET("/v1/agents/{agent_id}", { params: { path: { agent_id: id } } })),
  });
}

export function useAgentVersions(id: string) {
  const { workspaceId } = useActiveWorkspace();
  return useQuery({
    queryKey: agentKeys.versions(workspaceId, id),
    queryFn: () =>
      unwrap(api.GET("/v1/agents/{agent_id}/versions", { params: { path: { agent_id: id } } })),
  });
}

function useAgentMutation<TVars, TData>(id: string | null, fn: (vars: TVars) => Promise<TData>) {
  const client = useQueryClient();
  const { workspaceId } = useActiveWorkspace();
  return useMutation({
    mutationFn: fn,
    onSuccess: async (data) => {
      const tasks = [
        client.invalidateQueries({ queryKey: agentKeys.list(workspaceId) }),
        client.invalidateQueries({ queryKey: baseKeys.audit(workspaceId) }),
      ];
      if (id) {
        tasks.push(client.invalidateQueries({ queryKey: agentKeys.versions(workspaceId, id) }));
        const looksLikeAgent = data && typeof data === "object" && "config" in data && "id" in data;
        if (looksLikeAgent) client.setQueryData(agentKeys.detail(workspaceId, id), data);
        else tasks.push(client.invalidateQueries({ queryKey: agentKeys.detail(workspaceId, id) }));
      }
      await Promise.all(tasks);
    },
  });
}

export function useCreateAgent() {
  return useAgentMutation(null, (body: { name: string; description?: string; template?: string | null }) =>
    unwrap(api.POST("/v1/agents", { body: { ...body, description: body.description ?? "" } })),
  );
}

export function useUpdateAgent(id: string) {
  return useAgentMutation(id, (body: { name?: string; description?: string; config?: AgentConfig }) =>
    unwrap(api.PATCH("/v1/agents/{agent_id}", { params: { path: { agent_id: id } }, body })),
  );
}

export function usePublishAgent(id: string) {
  return useAgentMutation(id, (note: string) =>
    unwrap(api.POST("/v1/agents/{agent_id}/publish", { params: { path: { agent_id: id } }, body: { note } })),
  );
}

export function useRestoreVersion(id: string) {
  return useAgentMutation(id, (version: number) =>
    unwrap(
      api.POST("/v1/agents/{agent_id}/versions/{version}/restore", {
        params: { path: { agent_id: id, version } },
      }),
    ),
  );
}

export function useDeleteAgent(id: string) {
  return useAgentMutation(null, () =>
    unwrap(api.DELETE("/v1/agents/{agent_id}", { params: { path: { agent_id: id } } })),
  );
}

export function usePromptPreview(id: string) {
  return useMutation({
    mutationFn: (body: { version?: number | null; variables?: Record<string, string> }) =>
      unwrap(api.POST("/v1/agents/{agent_id}/prompt-preview", { params: { path: { agent_id: id } }, body })),
  });
}

export function useStartConversation(id: string) {
  return useMutation({
    mutationFn: (body: { version?: number | null; variables?: Record<string, string> }) =>
      unwrap(api.POST("/v1/agents/{agent_id}/conversations", { params: { path: { agent_id: id } }, body })),
  });
}

export function useStartVoiceSession(id: string) {
  return useMutation({
    mutationFn: (body: { version?: number | null; variables?: Record<string, string> }) =>
      unwrap(api.POST("/v1/agents/{agent_id}/voice-sessions", { params: { path: { agent_id: id } }, body })),
  });
}

/** Live workflow checks (same rules the API applies when publishing and starting). */
export function useWorkflowIssues(agentId: string, workflow: Workflow, enabled: boolean) {
  const { workspaceId } = useActiveWorkspace();
  const body = useDebounced(JSON.stringify(workflow), 400);
  return useQuery({
    queryKey: ["workflow-issues", workspaceId, agentId, body],
    queryFn: () =>
      unwrap(
        api.POST("/v1/agents/{agent_id}/workflow/validate", {
          params: { path: { agent_id: agentId } },
          body: { workflow: JSON.parse(body) },
        }),
      ),
    enabled,
    placeholderData: (previous) => previous,
  });
}
