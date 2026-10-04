"use client";

import { ArrowLeft, ExternalLink, Plus } from "lucide-react";
import { useState, type FormEvent } from "react";

import { ErrorAlert } from "@/components/ui/alert";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Dialog, DialogContent, DialogTrigger } from "@/components/ui/dialog";
import { Field } from "@/components/ui/field";
import { Input } from "@/components/ui/input";
import { Spinner } from "@/components/ui/spinner";
import type { Provider } from "@/lib/api/client";
import { errorMessage } from "@/lib/api/errors";
import { useCreateCredential, useProviderCatalog, useTestCredential } from "@/lib/provider-queries";
import { CredentialFields } from "./credential-fields";
import { KIND_SHORT, ProviderTile } from "./provider-tile";

export function AddCredentialDialog() {
  const [open, setOpen] = useState(false);
  const [provider, setProvider] = useState<Provider | null>(null);

  return (
    <Dialog
      open={open}
      onOpenChange={(next) => {
        setOpen(next);
        if (!next) setProvider(null);
      }}
    >
      <DialogTrigger asChild>
        <Button>
          <Plus /> Add provider
        </Button>
      </DialogTrigger>
      <DialogContent
        className="max-w-lg"
        title={provider ? "Connect " + provider.name : "Add a provider"}
        description={
          provider
            ? "Keys are encrypted at rest and never shown again after saving."
            : "Choose a service. You can connect several, including more than one of the same provider."
        }
      >
        {provider ? (
          <CredentialForm
            provider={provider}
            onBack={() => setProvider(null)}
            onDone={() => {
              setOpen(false);
              setProvider(null);
            }}
          />
        ) : (
          <ProviderPicker onPick={setProvider} />
        )}
      </DialogContent>
    </Dialog>
  );
}

function ProviderPicker({ onPick }: { onPick: (provider: Provider) => void }) {
  const catalog = useProviderCatalog();
  if (catalog.isPending) {
    return (
      <div className="grid place-items-center py-8 text-muted">
        <Spinner />
      </div>
    );
  }
  if (catalog.isError) return <ErrorAlert>{errorMessage(catalog.error)}</ErrorAlert>;
  return (
    <ul className="-mx-1 grid max-h-[60vh] gap-1 overflow-y-auto">
      {catalog.data.map((p) => (
        <li key={p.slug}>
          <button
            type="button"
            onClick={() => onPick(p)}
            className="flex w-full items-center gap-3 rounded-md px-2 py-2 text-left hover:bg-surface-2"
          >
            <ProviderTile name={p.name} />
            <span className="min-w-0 flex-1">
              <span className="block text-[13px] font-medium">{p.name}</span>
              <span className="block truncate text-[12px] text-muted">{p.description}</span>
            </span>
            <span className="flex gap-1">
              {p.kinds.map((k) => (
                <Badge key={k.kind}>{KIND_SHORT[k.kind]}</Badge>
              ))}
            </span>
          </button>
        </li>
      ))}
    </ul>
  );
}

function CredentialForm({
  provider,
  onBack,
  onDone,
}: {
  provider: Provider;
  onBack: () => void;
  onDone: () => void;
}) {
  const [label, setLabel] = useState(provider.name);
  const [values, setValues] = useState<Record<string, string>>({});
  const create = useCreateCredential();
  const test = useTestCredential();

  async function onSubmit(e: FormEvent) {
    e.preventDefault();
    const entered = Object.fromEntries(
      Object.entries(values).filter(([, v]) => v.trim() !== ""),
    );
    const created = await create
      .mutateAsync({ provider: provider.slug, label: label.trim(), values: entered })
      .catch(() => null);
    if (!created) return;
    // Verify right away so the list shows a real status; failures are shown there.
    test.mutate(created.id);
    onDone();
  }

  return (
    <form onSubmit={onSubmit} className="flex flex-col gap-4">
      {create.error ? <ErrorAlert>{errorMessage(create.error)}</ErrorAlert> : null}
      <Field label="Label" htmlFor="credential-label" hint="Shown when choosing providers for agents.">
        <Input
          id="credential-label"
          required
          maxLength={80}
          value={label}
          onChange={(e) => setLabel(e.target.value)}
        />
      </Field>
      <CredentialFields
        idPrefix="new-credential"
        fields={provider.fields}
        values={values}
        onChange={(name, value) => setValues((v) => ({ ...v, [name]: value }))}
      />
      <a
        href={provider.docs_url}
        target="_blank"
        rel="noreferrer noopener"
        className="inline-flex items-center gap-1 text-[12px] text-muted hover:text-text"
      >
        {provider.name} API documentation <ExternalLink className="size-3" aria-hidden />
      </a>
      <div className="flex justify-between gap-2">
        <Button type="button" variant="ghost" onClick={onBack}>
          <ArrowLeft /> Back
        </Button>
        <Button type="submit" loading={create.isPending} disabled={!label.trim()}>
          Save and test
        </Button>
      </div>
    </form>
  );
}
