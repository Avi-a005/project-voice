"use client";

import { CircleDollarSign, Compass, Pencil, RefreshCw, Trash2 } from "lucide-react";
import { useState } from "react";

import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import type { Credential, Provider } from "@/lib/api/client";
import { errorMessage } from "@/lib/api/errors";
import { useDeleteCredential, useTestCredential } from "@/lib/provider-queries";
import { formatDateTime, formatRelative } from "@/lib/utils";
import { CredentialStatusBadge } from "./credential-status";
import { EditCredentialDialog } from "./edit-credential-dialog";
import { ExploreDialog } from "./explore-dialog";
import { PricesDialog } from "./prices-dialog";
import { KIND_SHORT, ProviderTile } from "./provider-tile";

export function CredentialRow({
  credential,
  provider,
  canManage,
}: {
  credential: Credential;
  provider: Provider | undefined;
  canManage: boolean;
}) {
  const test = useTestCredential();
  const remove = useDeleteCredential();
  const [exploring, setExploring] = useState(false);
  const [editing, setEditing] = useState(false);
  const [pricing, setPricing] = useState(false);
  const failed = credential.last_test_ok === false;
  const actionError = test.error ?? remove.error;

  function onDelete() {
    const message =
      "Delete " + credential.label + "? Anything using it will stop working. This cannot be undone.";
    if (window.confirm(message)) remove.mutate(credential.id);
  }

  return (
    <li className="flex flex-wrap items-start gap-4 border-b border-border px-5 py-4 last:border-b-0">
      <ProviderTile name={provider?.name ?? credential.provider} />
      <div className="min-w-0 flex-1">
        <div className="flex flex-wrap items-center gap-2">
          <p className="font-medium">{credential.label}</p>
          <CredentialStatusBadge credential={credential} />
          {credential.kinds.map((k) => (
            <Badge key={k}>{KIND_SHORT[k]}</Badge>
          ))}
        </div>
        <p className="mt-0.5 text-[12px] text-muted">
          {provider?.name ?? credential.provider}
          {credential.secret_hint ? (
            <span className="font-mono">{" · key ending " + credential.secret_hint}</span>
          ) : null}
          {credential.config.base_url ? (
            <span className="font-mono">{" · " + String(credential.config.base_url)}</span>
          ) : null}
        </p>
        <p
          className={"mt-1 text-[12px] " + (failed ? "text-danger" : "text-subtle")}
          title={formatDateTime(credential.last_tested_at)}
        >
          {credential.last_tested_at
            ? (failed ? credential.last_test_message + " · " : "Checked ") +
              formatRelative(credential.last_tested_at)
            : "Run a test to verify this credential."}
        </p>
        {actionError ? (
          <p className="mt-1 text-[12px] text-danger">{errorMessage(actionError)}</p>
        ) : null}
      </div>
      <div className="flex items-center gap-1">
        <Button variant="secondary" size="sm" onClick={() => test.mutate(credential.id)} loading={test.isPending}>
          {test.isPending ? null : <RefreshCw />} Test
        </Button>
        <Button variant="secondary" size="sm" onClick={() => setExploring(true)}>
          <Compass /> Explore
        </Button>
        {canManage ? (
          <>
            {provider?.price_fields.length ? (
              <Button variant="ghost" size="icon" aria-label={"Prices for " + credential.label} onClick={() => setPricing(true)}>
                <CircleDollarSign />
              </Button>
            ) : null}
            <Button variant="ghost" size="icon" aria-label={"Edit " + credential.label} onClick={() => setEditing(true)}>
              <Pencil />
            </Button>
            <Button
              variant="ghost"
              size="icon"
              aria-label={"Delete " + credential.label}
              onClick={onDelete}
              disabled={remove.isPending}
            >
              <Trash2 />
            </Button>
          </>
        ) : null}
      </div>
      {exploring ? (
        <ExploreDialog
          credential={credential}
          provider={provider}
          open={exploring}
          onOpenChange={setExploring}
        />
      ) : null}
      {pricing && provider ? (
        <PricesDialog credential={credential} provider={provider} open={pricing} onOpenChange={setPricing} />
      ) : null}
      {editing ? (
        <EditCredentialDialog
          credential={credential}
          provider={provider}
          open={editing}
          onOpenChange={setEditing}
        />
      ) : null}
    </li>
  );
}
