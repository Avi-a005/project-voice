"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

import { api, unwrap } from "./api/client";
import { keys as baseKeys } from "./queries";
import { useActiveWorkspace } from "./workspace-context";

export const webhookKeys = {
  all: (ws: string) => ["webhooks", ws] as const,
  types: (ws: string) => ["webhooks", ws, "types"] as const,
  list: (ws: string) => ["webhooks", ws, "list"] as const,
  deliveries: (ws: string, id: string) => ["webhooks", ws, "deliveries", id] as const,
};

export function useEventTypes() {
  const { workspaceId } = useActiveWorkspace();
  return useQuery({
    queryKey: webhookKeys.types(workspaceId),
    queryFn: () => unwrap(api.GET("/v1/webhooks/event-types")),
    staleTime: 10 * 60_000,
  });
}

export function useWebhooks() {
  const { workspaceId } = useActiveWorkspace();
  return useQuery({ queryKey: webhookKeys.list(workspaceId), queryFn: () => unwrap(api.GET("/v1/webhooks")) });
}

/** Recent deliveries; polls while any is waiting to be sent. */
export function useDeliveries(id: string) {
  const { workspaceId } = useActiveWorkspace();
  return useQuery({
    queryKey: webhookKeys.deliveries(workspaceId, id),
    queryFn: () =>
      unwrap(
        api.GET("/v1/webhooks/{webhook_id}/deliveries", {
          params: { path: { webhook_id: id }, query: { limit: 25 } },
        }),
      ),
    refetchInterval: (query) =>
      (query.state.data ?? []).some((d) => d.status === "pending" || d.status === "delivering") ? 3000 : false,
  });
}

function useWebhookMutation<TVars, TData>(fn: (vars: TVars) => Promise<TData>) {
  const client = useQueryClient();
  const { workspaceId } = useActiveWorkspace();
  return useMutation({
    mutationFn: fn,
    onSuccess: async () => {
      await Promise.all([
        client.invalidateQueries({ queryKey: webhookKeys.all(workspaceId) }),
        client.invalidateQueries({ queryKey: baseKeys.audit(workspaceId) }),
      ]);
    },
  });
}

export function useCreateWebhook() {
  return useWebhookMutation((body: { url: string; description: string; events: string[]; agent_ids: string[] }) =>
    unwrap(api.POST("/v1/webhooks", { body })),
  );
}

export function useUpdateWebhook(id: string) {
  return useWebhookMutation((body: { enabled?: boolean; events?: string[]; agent_ids?: string[]; url?: string; description?: string }) =>
    unwrap(api.PATCH("/v1/webhooks/{webhook_id}", { params: { path: { webhook_id: id } }, body })),
  );
}

export function useDeleteWebhook() {
  return useWebhookMutation((id: string) =>
    unwrap(api.DELETE("/v1/webhooks/{webhook_id}", { params: { path: { webhook_id: id } } })),
  );
}

export function useRotateSecret() {
  return useWebhookMutation((id: string) =>
    unwrap(api.POST("/v1/webhooks/{webhook_id}/rotate-secret", { params: { path: { webhook_id: id } } })),
  );
}

export function useSendTest() {
  return useWebhookMutation((id: string) =>
    unwrap(api.POST("/v1/webhooks/{webhook_id}/test", { params: { path: { webhook_id: id } } })),
  );
}

export function useRedeliver() {
  return useWebhookMutation((id: string) =>
    unwrap(api.POST("/v1/webhook-deliveries/{delivery_id}/redeliver", { params: { path: { delivery_id: id } } })),
  );
}
