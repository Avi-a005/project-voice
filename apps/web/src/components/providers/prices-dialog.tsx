"use client";

import { useState, type FormEvent } from "react";

import { ErrorAlert } from "@/components/ui/alert";
import { Button } from "@/components/ui/button";
import { Dialog, DialogContent } from "@/components/ui/dialog";
import { Field } from "@/components/ui/field";
import { Input } from "@/components/ui/input";
import type { Credential, Provider } from "@/lib/api/client";
import { errorMessage } from "@/lib/api/errors";
import { useSetPrices } from "@/lib/provider-queries";

/** Prices (USD) used to estimate costs on the Analytics page. */
export function PricesDialog({
  credential,
  provider,
  open,
  onOpenChange,
}: {
  credential: Credential;
  provider: Provider;
  open: boolean;
  onOpenChange: (open: boolean) => void;
}) {
  const [values, setValues] = useState<Record<string, string>>(() =>
    Object.fromEntries(provider.price_fields.map((f) => [f.name, credential.prices[f.name]?.toString() ?? ""])),
  );
  const save = useSetPrices();
  const invalid = Object.values(values).some((v) => v.trim() !== "" && !(Number(v) >= 0));

  async function onSubmit(e: FormEvent) {
    e.preventDefault();
    const prices = Object.fromEntries(
      Object.entries(values).map(([name, v]) => [name, v.trim() === "" ? null : Number(v)]),
    );
    const saved = await save.mutateAsync({ id: credential.id, prices }).catch(() => null);
    if (saved) onOpenChange(false);
  }

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent
        title={"Prices for " + credential.label}
        description="Used to estimate costs on the Analytics page, in US dollars. Leave empty if unknown; enter 0 for free or self-hosted services. Changing a price updates past reports too."
      >
        <form onSubmit={onSubmit} className="flex flex-col gap-4">
          {save.error ? <ErrorAlert>{errorMessage(save.error)}</ErrorAlert> : null}
          {provider.price_fields.map((f) => (
            <Field key={f.name} label={f.label + " (" + f.unit + ")"} htmlFor={"price-" + f.name}>
              <Input
                id={"price-" + f.name}
                inputMode="decimal"
                placeholder="Not set"
                className="font-mono"
                value={values[f.name] ?? ""}
                onChange={(e) => setValues((v) => ({ ...v, [f.name]: e.target.value }))}
              />
            </Field>
          ))}
          <div className="flex justify-end gap-2">
            <Button type="button" variant="ghost" onClick={() => onOpenChange(false)}>
              Cancel
            </Button>
            <Button type="submit" loading={save.isPending} disabled={invalid}>
              Save prices
            </Button>
          </div>
        </form>
      </DialogContent>
    </Dialog>
  );
}
