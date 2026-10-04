import createClient, { type Middleware } from "openapi-fetch";

import type { components, paths } from "./schema";

export type Schemas = components["schemas"];
export type Me = Schemas["MeResponse"];
export type Membership = Schemas["WorkspaceMembership"];
export type Workspace = Schemas["WorkspaceOut"];
export type Member = Schemas["MemberOut"];
export type ApiKey = Schemas["ApiKeyOut"];
export type ApiKeyCreated = Schemas["ApiKeyCreated"];
export type AuditEntry = Schemas["AuditLogOut"];
export type Role = Membership["role"];
export type Provider = Schemas["ProviderOut"];
export type ProviderField = Schemas["ProviderFieldOut"];
export type ProviderKind = Schemas["ProviderKind"];
export type Credential = Schemas["CredentialOut"];
export type CredentialTestResult = Schemas["CredentialTestResult"];
export type ModelOption = Schemas["ModelOut"];
export type Voice = Schemas["VoiceOut"];
export type AgentConfig = Schemas["AgentConfig"];
export type Agent = Schemas["AgentOut"];
export type AgentSummary = Schemas["AgentSummary"];
export type AgentTemplate = Schemas["AgentTemplateOut"];
export type AgentVersion = Schemas["AgentVersionOut"];
export type PromptPreview = Schemas["PromptPreviewOut"];
export type Conversation = Schemas["ConversationOut"];
export type ChatMessage = Schemas["MessageOut"];
export type Tool = Schemas["ToolOut"];
export type ToolFunction = Schemas["ToolFunctionOut"];
export type ToolTestResult = Schemas["ToolTestResult"];
export type ToolExecution = Schemas["ToolExecutionOut"];
export type KnowledgeBase = Schemas["KnowledgeBaseOut"];
export type KnowledgeDocument = Schemas["DocumentOut"];
export type KnowledgeDocumentDetail = Schemas["DocumentDetail"];
export type SearchHit = Schemas["SearchHitOut"];
export type PhoneNumber = Schemas["PhoneNumberOut"];
export type OwnedNumber = Schemas["OwnedNumberOut"];
export type PhoneCall = Schemas["CallOut"];
export type Campaign = Schemas["CampaignOut"];
export type CampaignContact = Schemas["ContactOut"];
export type TelephonySetup = Schemas["TelephonySetupOut"];
export type Analytics = Schemas["AnalyticsOut"];
export type Webhook = Schemas["WebhookOut"];
export type WebhookDelivery = Schemas["DeliveryOut"];
export type AuthOptions = Schemas["AuthOptionsOut"];
export type LoginResult = Schemas["LoginResponse"];
export type Invitation = Schemas["InvitationOut"];
export type InvitationIssued = Schemas["InvitationIssued"];
export type InvitationPreview = Schemas["InvitationPreview"];
export type AuthSessionInfo = Schemas["SessionOut"];

/** Active workspace id, for requests made outside openapi-fetch (streaming). */
export function getActiveWorkspaceId(): string | null {
  return activeWorkspaceId;
}

/** RFC 9457 problem details as returned by the API. */
export interface Problem {
  status: number;
  code: string;
  detail: string;
  request_id?: string | null;
  errors?: { loc: (string | number)[]; msg: string }[];
}

export class ApiError extends Error {
  readonly status: number;
  readonly code: string;
  readonly requestId?: string | null;

  constructor(problem: Problem) {
    super(problem.detail);
    this.name = "ApiError";
    this.status = problem.status;
    this.code = problem.code;
    this.requestId = problem.request_id;
  }
}

export function toProblem(status: number, body: unknown): Problem {
  if (body && typeof body === "object" && "detail" in body && typeof body.detail === "string") {
    const b = body as Partial<Problem>;
    return {
      status,
      code: b.code ?? "error",
      detail: b.detail ?? "Request failed",
      request_id: b.request_id,
      errors: b.errors,
    };
  }
  return { status, code: "network_error", detail: "The server returned an unexpected response." };
}

/** Workspace selected in the UI; sent on every request as X-Workspace-Id. */
let activeWorkspaceId: string | null = null;

export function setActiveWorkspaceId(id: string | null) {
  activeWorkspaceId = id;
}

const workspaceHeader: Middleware = {
  onRequest({ request }) {
    if (activeWorkspaceId) request.headers.set("X-Workspace-Id", activeWorkspaceId);
    return request;
  },
};

// Same-origin: /api is proxied to the API (Next rewrites in dev, Caddy in Docker).
const baseUrl = (typeof window === "undefined" ? "" : window.location.origin) + "/api";
export const api = createClient<paths>({
  baseUrl,
  credentials: "same-origin",
  // Resolve fetch per call (not at import) so instrumentation and tests can wrap it.
  fetch: (request) => globalThis.fetch(request),
});
api.use(workspaceHeader);

/** Unwraps an openapi-fetch result, throwing ApiError on failure. */
export async function unwrap<T>(
  promise: Promise<{ data?: T; error?: unknown; response: Response }>,
): Promise<T> {
  const { data, error, response } = await promise;
  if (!response.ok) throw new ApiError(toProblem(response.status, error));
  return data as T;
}
