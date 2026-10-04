"use client";

import { KeyRound, Plus } from "lucide-react";
import { useState, type FormEvent } from "react";

import { KeyReveal } from "@/components/api-keys/key-reveal";
import { ErrorAlert } from "@/components/ui/alert";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardHeader } from "@/components/ui/card";
import { Dialog, DialogContent, DialogTrigger } from "@/components/ui/dialog";
import { EmptyState } from "@/components/ui/empty-state";
import { Field } from "@/components/ui/field";
import { Input, Select } from "@/components/ui/input";
import { Spinner } from "@/components/ui/spinner";
import { Table, Td, Th } from "@/components/ui/table";
import type { ApiKey, Role } from "@/lib/api/client";
import { errorMessage } from "@/lib/api/errors";
import { useApiKeys, useCreateApiKey, useRevokeApiKey } from "@/lib/queries";
import { ROLE_DESCRIPTIONS, atLeast } from "@/lib/roles";
import { formatDateTime, formatRelative } from "@/lib/utils";
import { useActiveWorkspace } from "@/lib/workspace-context";

type KeyRole = Exclude<Role, "owner">;
const KEY_ROLES: KeyRole[] = ["viewer", "member", "admin"];
const EXPIRY_OPTIONS = [
  { label: "Never", days: null },
  { label: "30 days", days: 30 },
  { label: "90 days", days: 90 },
  { label: "1 year", days: 365 },
] as const;

function keyStatus(key: ApiKey): { label: string; tone: "success" | "danger" | "neutral" } {
  if (key.revoked_at) return { label: "Revoked", tone: "danger" };
  if (key.expires_at && new Date(key.expires_at).getTime() <= Date.now()) {
    return { label: "Expired", tone: "neutral" };
  }
  return { label: "Active", tone: "success" };
}

export default function ApiKeysPage() {
  const keys = useApiKeys();
  return (
    <Card>
      <CardHeader
        title="API keys"
        description="Keys authenticate programmatic access to this workspace and act with the role you assign."
        actions={<CreateKeyDialog />}
      />
      {keys.isPending ? (
        <div className="grid place-items-center py-10 text-muted">
          <Spinner />
        </div>
      ) : keys.isError ? (
        <div className="p-5">
          <ErrorAlert>{errorMessage(keys.error)}</ErrorAlert>
        </div>
      ) : keys.data.length === 0 ? (
        <EmptyState
          icon={KeyRound}
          title="No API keys yet"
          description="Create a key to call the API from your services, scripts or CI."
        />
      ) : (
        <Table>
          <thead>
            <tr>
              <Th>Name</Th>
              <Th>Key</Th>
              <Th>Role</Th>
              <Th>Last used</Th>
              <Th>Expires</Th>
              <Th>Status</Th>
              <Th className="text-right">
                <span className="sr-only">Actions</span>
              </Th>
            </tr>
          </thead>
          <tbody>
            {keys.data.map((key) => (
              <KeyRow key={key.id} apiKey={key} />
            ))}
          </tbody>
        </Table>
      )}
    </Card>
  );
}

function KeyRow({ apiKey }: { apiKey: ApiKey }) {
  const revoke = useRevokeApiKey();
  const status = keyStatus(apiKey);

  function onRevoke() {
    if (window.confirm("Revoke " + apiKey.name + "? Requests using it will fail immediately.")) {
      revoke.mutate(apiKey.id);
    }
  }

  return (
    <tr className={apiKey.revoked_at ? "opacity-60" : undefined}>
      <Td className="font-medium">
        {apiKey.name}
        {revoke.error ? (
          <p className="text-[12px] font-normal text-danger">{errorMessage(revoke.error)}</p>
        ) : null}
      </Td>
      <Td>
        <code className="font-mono text-[12px] text-muted">{"pv_..._" + apiKey.prefix + "_..."}</code>
      </Td>
      <Td className="capitalize">{apiKey.role}</Td>
      <Td className="text-muted" title={formatDateTime(apiKey.last_used_at)}>
        {formatRelative(apiKey.last_used_at)}
      </Td>
      <Td className="text-muted">{apiKey.expires_at ? formatDateTime(apiKey.expires_at) : "Never"}</Td>
      <Td>
        <Badge tone={status.tone}>{status.label}</Badge>
      </Td>
      <Td className="text-right">
        {apiKey.revoked_at ? null : (
          <Button variant="ghost" size="sm" onClick={onRevoke} loading={revoke.isPending}>
            Revoke
          </Button>
        )}
      </Td>
    </tr>
  );
}

function CreateKeyDialog() {
  const { current } = useActiveWorkspace();
  const create = useCreateApiKey();
  const [open, setOpen] = useState(false);
  const [name, setName] = useState("");
  const [role, setRole] = useState<KeyRole>("member");
  const [expiry, setExpiry] = useState<number | null>(90);
  const [secret, setSecret] = useState<string | null>(null);
  const roles = KEY_ROLES.filter((r) => atLeast(current.role, r));

  function reset() {
    setName("");
    setRole("member");
    setExpiry(90);
    setSecret(null);
    create.reset();
  }

  async function onSubmit(e: FormEvent) {
    e.preventDefault();
    const created = await create
      .mutateAsync({ name: name.trim(), role, expires_in_days: expiry })
      .catch(() => null);
    if (created) setSecret(created.key);
  }

  return (
    <Dialog
      open={open}
      onOpenChange={(o) => {
        setOpen(o);
        if (!o) reset();
      }}
    >
      <DialogTrigger asChild>
        <Button>
          <Plus /> Create key
        </Button>
      </DialogTrigger>
      <DialogContent
        title={secret ? "Your new API key" : "Create API key"}
        description={secret ? undefined : "Give the key a name that says where it is used."}
      >
        {secret ? (
          <KeyReveal secret={secret} onDone={() => setOpen(false)} />
        ) : (
          <form onSubmit={onSubmit} className="flex flex-col gap-4">
            {create.error ? <ErrorAlert>{errorMessage(create.error)}</ErrorAlert> : null}
            <Field label="Name" htmlFor="key-name">
              <Input
                id="key-name"
                required
                autoFocus
                maxLength={80}
                placeholder="production-backend"
                value={name}
                onChange={(e) => setName(e.target.value)}
              />
            </Field>
            <div className="grid grid-cols-2 gap-3">
              <Field label="Role" htmlFor="key-role" hint={ROLE_DESCRIPTIONS[role]}>
                <Select
                  id="key-role"
                  value={role}
                  onChange={(e) => setRole(e.target.value as KeyRole)}
                  className="capitalize"
                >
                  {roles.map((r) => (
                    <option key={r} value={r}>
                      {r}
                    </option>
                  ))}
                </Select>
              </Field>
              <Field label="Expires" htmlFor="key-expiry">
                <Select
                  id="key-expiry"
                  value={expiry === null ? "never" : String(expiry)}
                  onChange={(e) => setExpiry(e.target.value === "never" ? null : Number(e.target.value))}
                >
                  {EXPIRY_OPTIONS.map((o) => (
                    <option key={o.label} value={o.days === null ? "never" : String(o.days)}>
                      {o.label}
                    </option>
                  ))}
                </Select>
              </Field>
            </div>
            <Button type="submit" loading={create.isPending} disabled={!name.trim()}>
              Create key
            </Button>
          </form>
        )}
      </DialogContent>
    </Dialog>
  );
}
