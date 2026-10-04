"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

import { api, unwrap } from "./api/client";
import { isActiveCall } from "./phone";
import { keys as baseKeys } from "./queries";
import { useActiveWorkspace } from "./workspace-context";

export const phoneKeys = {
  all: (ws: string) => ["phone", ws] as const,
  setup: (ws: string) => ["phone", ws, "setup"] as const,
  numbers: (ws: string) => ["phone", ws, "numbers"] as const,
  owned: (ws: string, credentialId: string) => ["phone", ws, "owned", credentialId] as const,
  calls: (ws: string, campaignId?: string) => ["phone", ws, "calls", campaignId ?? ""] as const,
  campaigns: (ws: string) => ["phone", ws, "campaigns"] as const,
  campaign: (ws: string, id: string) => ["phone", ws, "campaign", id] as const,
  contacts: (ws: string, id: string) => ["phone", ws, "contacts", id] as const,
};

export function useTelephonySetup() {
  const { workspaceId } = useActiveWorkspace();
  return useQuery({
    queryKey: phoneKeys.setup(workspaceId),
    queryFn: () => unwrap(api.GET("/v1/telephony/setup")),
    staleTime: 60_000,
  });
}

export function usePhoneNumbers() {
  const { workspaceId } = useActiveWorkspace();
  return useQuery({
    queryKey: phoneKeys.numbers(workspaceId),
    queryFn: () => unwrap(api.GET("/v1/phone-numbers")),
  });
}

export function useOwnedNumbers(credentialId: string) {
  const { workspaceId } = useActiveWorkspace();
  return useQuery({
    queryKey: phoneKeys.owned(workspaceId, credentialId),
    queryFn: () =>
      unwrap(
        api.GET("/v1/credentials/{credential_id}/phone-numbers", {
          params: { path: { credential_id: credentialId } },
        }),
      ),
    enabled: Boolean(credentialId),
    retry: false,
  });
}

/** Recent calls; polls while a call is ringing or in progress. */
export function useCalls(campaignId?: string) {
  const { workspaceId } = useActiveWorkspace();
  return useQuery({
    queryKey: phoneKeys.calls(workspaceId, campaignId),
    queryFn: () =>
      unwrap(api.GET("/v1/calls", { params: { query: { limit: 50, campaign_id: campaignId } } })),
    refetchInterval: (query) => ((query.state.data ?? []).some((c) => isActiveCall(c.status)) ? 3000 : false),
  });
}

export function useCampaigns() {
  const { workspaceId } = useActiveWorkspace();
  return useQuery({
    queryKey: phoneKeys.campaigns(workspaceId),
    queryFn: () => unwrap(api.GET("/v1/campaigns")),
    refetchInterval: (query) => ((query.state.data ?? []).some((c) => c.status === "running") ? 5000 : false),
  });
}

export function useCampaign(id: string) {
  const { workspaceId } = useActiveWorkspace();
  return useQuery({
    queryKey: phoneKeys.campaign(workspaceId, id),
    queryFn: () => unwrap(api.GET("/v1/campaigns/{campaign_id}", { params: { path: { campaign_id: id } } })),
    refetchInterval: (query) => (query.state.data?.status === "running" ? 3000 : false),
  });
}

export function useContacts(id: string, running: boolean) {
  const { workspaceId } = useActiveWorkspace();
  return useQuery({
    queryKey: phoneKeys.contacts(workspaceId, id),
    queryFn: () =>
      unwrap(
        api.GET("/v1/campaigns/{campaign_id}/contacts", {
          params: { path: { campaign_id: id }, query: { limit: 500 } },
        }),
      ),
    refetchInterval: running ? 3000 : false,
  });
}

export function useConversation(id: string | null) {
  const { workspaceId } = useActiveWorkspace();
  return useQuery({
    queryKey: ["conversation", workspaceId, id ?? ""],
    queryFn: () =>
      unwrap(api.GET("/v1/conversations/{conversation_id}", { params: { path: { conversation_id: id ?? "" } } })),
    enabled: id !== null,
  });
}

function usePhoneMutation<TVars, TData>(fn: (vars: TVars) => Promise<TData>) {
  const client = useQueryClient();
  const { workspaceId } = useActiveWorkspace();
  return useMutation({
    mutationFn: fn,
    onSuccess: async () => {
      await Promise.all([
        client.invalidateQueries({ queryKey: phoneKeys.all(workspaceId) }),
        client.invalidateQueries({ queryKey: baseKeys.audit(workspaceId) }),
      ]);
    },
  });
}

export function useCreateNumber() {
  return usePhoneMutation(
    (body: {
      credential_id: string;
      number: string;
      label: string;
      provider_ref: string | null;
      inbound_agent_id: string | null;
    }) => unwrap(api.POST("/v1/phone-numbers", { body: { ...body, inbound_enabled: true } })),
  );
}

export function useUpdateNumber(id: string) {
  return usePhoneMutation(
    (body: { label?: string; inbound_agent_id?: string | null; inbound_enabled?: boolean }) =>
      unwrap(api.PATCH("/v1/phone-numbers/{number_id}", { params: { path: { number_id: id } }, body })),
  );
}

export function useDeleteNumber() {
  return usePhoneMutation((id: string) =>
    unwrap(api.DELETE("/v1/phone-numbers/{number_id}", { params: { path: { number_id: id } } })),
  );
}

export function useConnectNumber() {
  return usePhoneMutation((id: string) =>
    unwrap(api.POST("/v1/phone-numbers/{number_id}/connect", { params: { path: { number_id: id } } })),
  );
}

export function usePlaceCall() {
  return usePhoneMutation(
    (body: { agent_id: string; phone_number_id: string; to: string; variables: Record<string, string> }) =>
      unwrap(api.POST("/v1/calls", { body })),
  );
}

export function useHangUp() {
  return usePhoneMutation((id: string) =>
    unwrap(api.POST("/v1/calls/{call_id}/hangup", { params: { path: { call_id: id } } })),
  );
}

export interface CampaignForm {
  name: string;
  agent_id: string;
  phone_number_id: string;
  max_concurrent: number;
  max_attempts: number;
  retry_minutes: number;
  window_start: number;
  window_end: number;
  timezone: string;
  voicemail_action: "continue" | "hang_up" | "leave_message";
  voicemail_message: string;
}

export function useCreateCampaign() {
  return usePhoneMutation((body: CampaignForm) => unwrap(api.POST("/v1/campaigns", { body })));
}

export function useCampaignAction(id: string) {
  return usePhoneMutation((action: "start" | "pause" | "cancel") =>
    unwrap(
      api.POST("/v1/campaigns/{campaign_id}/{action}", { params: { path: { campaign_id: id, action } } }),
    ),
  );
}

export function useDeleteCampaign() {
  return usePhoneMutation((id: string) =>
    unwrap(api.DELETE("/v1/campaigns/{campaign_id}", { params: { path: { campaign_id: id } } })),
  );
}

export function useAddContacts(id: string) {
  return usePhoneMutation((csv: string) =>
    unwrap(api.POST("/v1/campaigns/{campaign_id}/contacts", { params: { path: { campaign_id: id } }, body: { csv } })),
  );
}
