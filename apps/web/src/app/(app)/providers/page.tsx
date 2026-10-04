"use client";

import { Cable, ShieldCheck } from "lucide-react";

import { PageHeader } from "@/components/page-header";
import { AddCredentialDialog } from "@/components/providers/add-credential-dialog";
import { CredentialRow } from "@/components/providers/credential-row";
import { ErrorAlert } from "@/components/ui/alert";
import { Card } from "@/components/ui/card";
import { EmptyState } from "@/components/ui/empty-state";
import { Spinner } from "@/components/ui/spinner";
import { errorMessage } from "@/lib/api/errors";
import { useCredentials, useProviderCatalog } from "@/lib/provider-queries";
import { atLeast } from "@/lib/roles";
import { useActiveWorkspace } from "@/lib/workspace-context";

export default function ProvidersPage() {
  const { current } = useActiveWorkspace();
  const credentials = useCredentials();
  const catalog = useProviderCatalog();
  const canManage = atLeast(current.role, "admin");
  const providers = new Map(catalog.data?.map((p) => [p.slug, p]) ?? []);

  return (
    <>
      <PageHeader
        title="Providers"
        description="Connect the model, speech, voice and phone services your agents use."
        actions={canManage ? <AddCredentialDialog /> : null}
      />
      <Card>
        {credentials.isPending ? (
          <div className="grid place-items-center py-12 text-muted">
            <Spinner />
          </div>
        ) : credentials.isError ? (
          <div className="p-5">
            <ErrorAlert>{errorMessage(credentials.error)}</ErrorAlert>
          </div>
        ) : credentials.data.length === 0 ? (
          <EmptyState
            icon={Cable}
            title="No providers connected"
            description={
              canManage
                ? "Add an API key for a model, transcription or voice provider to get started."
                : "An admin needs to connect a provider for this workspace."
            }
            action={canManage ? <AddCredentialDialog /> : undefined}
          />
        ) : (
          <ul>
            {credentials.data.map((c) => (
              <CredentialRow
                key={c.id}
                credential={c}
                provider={providers.get(c.provider)}
                canManage={canManage}
              />
            ))}
          </ul>
        )}
      </Card>
      <p className="mt-4 flex items-center gap-1.5 text-[12px] text-muted">
        <ShieldCheck className="size-3.5" aria-hidden />
        Keys are encrypted at rest with per-credential keys and are never sent back to the browser.
      </p>
    </>
  );
}
