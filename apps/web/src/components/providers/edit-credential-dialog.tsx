"use client";

import { useState, type FormEvent } from "react";

import { ErrorAlert } from "@/components/ui/alert";
import { Button } from "@/components/ui/button";
import { Dialog, DialogContent } from "@/components/ui/dialog";
import { Field } from "@/components/ui/field";
import { Input } from "@/components/ui/input";
import type { Credential, Provider } from "@/lib/api/client";
import { errorMessage } from "@/lib/api/errors";
import { useTestCredential, useUpdateCredential } from "@/lib/provider-queries";
import { CredentialFields } from "./credential-fields";

/** Rename, change settings, or rotate secrets. Empty secret inputs keep the stored value. */
export function EditCredentialDialog({
  credential,
  provider,
  open,
  onOpenChange,
}: {
  credential: Credential;
  provider: Provider | undefined;
  open: boolean;
  onOpenChange: (open: boolean) => void;
}) {
  const [label, setLabel] = useState(credential.label);
  const [values, setValues] = useState<Record<string, string>>(() =>
    Object.fromEntries(Object.entries(credential.config).map(([k, v]) => [k, String(v)])),
  );
  const update = useUpdateCredential();
  const test = useTestCredential();

  async function onSubmit(e: FormEvent) {
    e.preventDefault();
    const changed = Object.fromEntries(
      Object.entries(values).filter(
        ([name, v]) => v.trim() !== "" && String(credential.config[name] ?? "") !== v.trim(),
      ),
    );
    const body = {
      id: credential.id,
      ...(label.trim() !== credential.label ? { label: label.trim() } : {}),
      ...(Object.keys(changed).length ? { values: changed } : {}),
    };
    const ok = await update.mutateAsync(body).then(() => true, () => false);
    if (!ok) return;
    if (Object.keys(changed).length) test.mutate(credential.id);
    onOpenChange(false);
  }

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent
        title={"Edit " + credential.label}
        description="Enter a new key to rotate it. The previous key is discarded immediately."
      >
        <form onSubmit={onSubmit} className="flex flex-col gap-4">
          {update.error ? <ErrorAlert>{errorMessage(update.error)}</ErrorAlert> : null}
          <Field label="Label" htmlFor="edit-credential-label">
            <Input
              id="edit-credential-label"
              required
              maxLength={80}
              value={label}
              onChange={(e) => setLabel(e.target.value)}
            />
          </Field>
          {provider ? (
            <CredentialFields
              idPrefix="edit-credential"
              fields={provider.fields}
              values={values}
              secretsOptional
              onChange={(name, value) => setValues((v) => ({ ...v, [name]: value }))}
            />
          ) : null}
          <div className="flex justify-end gap-2">
            <Button type="button" variant="secondary" onClick={() => onOpenChange(false)}>
              Cancel
            </Button>
            <Button type="submit" loading={update.isPending}>
              Save changes
            </Button>
          </div>
        </form>
      </DialogContent>
    </Dialog>
  );
}
