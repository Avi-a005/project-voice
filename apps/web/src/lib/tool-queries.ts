"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

import { api, unwrap, type Schemas } from "./api/client";
import { keys as baseKeys } from "./queries";
import { useActiveWorkspace } from "./workspace-context";

export const toolKeys = {
  tools: (ws: string) => ["tools", ws] as const,
  executions: (ws: string, toolId?: string, conversationId?: string) =>
    ["tool-executions", ws, toolId ?? "", conversationId ?? ""] as const,
};

export type ToolCreateBody = Schemas["ToolCreate"];
export type ToolUpdateBody = Schemas["ToolUpdate"];

export function useTools(enabled = true) {
  const { workspaceId } = useActiveWorkspace();
  return useQuery({
    queryKey: toolKeys.tools(workspaceId),
    queryFn: () => unwrap(api.GET("/v1/tools")),
    enabled,
  });
}

export function useToolExecutions(filter: { toolId?: string; conversationId?: string } = {}) {
  const { workspaceId } = useActiveWorkspace();
  return useQuery({
    queryKey: toolKeys.executions(workspaceId, filter.toolId, filter.conversationId),
    queryFn: () =>
      unwrap(
        api.GET("/v1/tool-executions", {
          params: {
            query: {
              tool_id: filter.toolId ?? null,
              conversation_id: filter.conversationId ?? null,
              limit: 50,
            },
          },
        }),
      ),
  });
}

function useToolMutation<TVars, TData>(fn: (vars: TVars) => Promise<TData>) {
  const client = useQueryClient();
  const { workspaceId } = useActiveWorkspace();
  return useMutation({
    mutationFn: fn,
    onSuccess: async () => {
      await Promise.all([
        client.invalidateQueries({ queryKey: toolKeys.tools(workspaceId) }),
        client.invalidateQueries({ queryKey: ["tool-executions", workspaceId] }),
        client.invalidateQueries({ queryKey: baseKeys.audit(workspaceId) }),
      ]);
    },
  });
}

export function useCreateTool() {
  return useToolMutation((body: ToolCreateBody) => unwrap(api.POST("/v1/tools", { body })));
}

export function useUpdateTool() {
  return useToolMutation(({ id, ...body }: ToolUpdateBody & { id: string }) =>
    unwrap(api.PATCH("/v1/tools/{tool_id}", { params: { path: { tool_id: id } }, body })),
  );
}

export function useDeleteTool() {
  return useToolMutation((id: string) =>
    unwrap(api.DELETE("/v1/tools/{tool_id}", { params: { path: { tool_id: id } } })),
  );
}

export function useDiscoverTool() {
  return useToolMutation((id: string) =>
    unwrap(api.POST("/v1/tools/{tool_id}/discover", { params: { path: { tool_id: id } } })),
  );
}

export function useTestTool() {
  return useToolMutation(
    ({ id, ...body }: { id: string; function?: string | null; arguments: Record<string, unknown> }) =>
      unwrap(api.POST("/v1/tools/{tool_id}/test", { params: { path: { tool_id: id } }, body })),
  );
}

export function useStdioServers(enabled = true) {
  const { workspaceId } = useActiveWorkspace();
  return useQuery({
    queryKey: ["stdio-servers", workspaceId],
    queryFn: () => unwrap(api.GET("/v1/tools/stdio-servers")),
    enabled,
    staleTime: 5 * 60_000,
  });
}

export function useStartOAuth() {
  return useToolMutation(
    ({ id, ...body }: { id: string; client_id?: string | null; client_secret?: string | null; scopes?: string | null }) =>
      unwrap(api.POST("/v1/tools/{tool_id}/oauth/start", { params: { path: { tool_id: id } }, body })),
  );
}

export function useDisconnectOAuth() {
  return useToolMutation((id: string) =>
    unwrap(api.POST("/v1/tools/{tool_id}/oauth/disconnect", { params: { path: { tool_id: id } } })),
  );
}
