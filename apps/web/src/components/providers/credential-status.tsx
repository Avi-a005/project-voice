import { Badge } from "@/components/ui/badge";
import type { Credential } from "@/lib/api/client";

export function credentialStatus(credential: Credential): {
  label: string;
  tone: "success" | "danger" | "neutral";
} {
  if (credential.last_test_ok === true) return { label: "Verified", tone: "success" };
  if (credential.last_test_ok === false) return { label: "Failed", tone: "danger" };
  return { label: "Not tested", tone: "neutral" };
}

export function CredentialStatusBadge({ credential }: { credential: Credential }) {
  const status = credentialStatus(credential);
  return <Badge tone={status.tone}>{status.label}</Badge>;
}
