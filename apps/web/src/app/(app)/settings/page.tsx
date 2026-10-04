"use client";

import { useRouter } from "next/navigation";
import { useState, type FormEvent } from "react";

import { ErrorAlert } from "@/components/ui/alert";
import { Button } from "@/components/ui/button";
import { Card, CardBody, CardHeader } from "@/components/ui/card";
import { Dialog, DialogContent, DialogTrigger } from "@/components/ui/dialog";
import { Field } from "@/components/ui/field";
import { Input } from "@/components/ui/input";
import { Textarea } from "@/components/ui/textarea";
import { errorMessage } from "@/lib/api/errors";
import { useDeleteWorkspace, useRenameWorkspace, useRequireMfa, useToolHosts, useWorkspace } from "@/lib/queries";
import { atLeast } from "@/lib/roles";
import { useActiveWorkspace } from "@/lib/workspace-context";

export default function GeneralSettingsPage() {
  const { current } = useActiveWorkspace();
  return (
    <div className="flex flex-col gap-6">
      <RenameCard key={current.id} canEdit={atLeast(current.role, "admin")} />
      <SecurityCard canEdit={atLeast(current.role, "admin")} />
      <ToolHostsCard canEdit={atLeast(current.role, "admin")} />
      {current.role === "owner" ? <DangerZone /> : null}
    </div>
  );
}

function RenameCard({ canEdit }: { canEdit: boolean }) {
  const { current } = useActiveWorkspace();
  const [name, setName] = useState(current.name);
  const rename = useRenameWorkspace();
  const dirty = name.trim() !== current.name && name.trim().length > 0;

  async function onSubmit(e: FormEvent) {
    e.preventDefault();
    await rename.mutateAsync(name.trim()).catch(() => undefined);
  }

  return (
    <Card>
      <CardHeader title="Workspace" description="Name and identifier of this workspace." />
      <CardBody>
        <form onSubmit={onSubmit} className="flex flex-col gap-4">
          {rename.error ? <ErrorAlert>{errorMessage(rename.error)}</ErrorAlert> : null}
          <Field
            label="Name"
            htmlFor="workspace-name"
            hint={canEdit ? undefined : "Only admins and owners can rename the workspace."}
          >
            <Input
              id="workspace-name"
              value={name}
              maxLength={80}
              disabled={!canEdit}
              onChange={(e) => setName(e.target.value)}
              className="max-w-sm"
            />
          </Field>
          <Field label="Workspace ID" htmlFor="workspace-id" hint="Send as the X-Workspace-Id header with session auth.">
            <Input id="workspace-id" value={current.id} readOnly className="max-w-sm font-mono text-[12px]" />
          </Field>
          {canEdit ? (
            <div>
              <Button type="submit" loading={rename.isPending} disabled={!dirty}>
                Save changes
              </Button>
            </div>
          ) : null}
        </form>
      </CardBody>
    </Card>
  );
}

function SecurityCard({ canEdit }: { canEdit: boolean }) {
  const workspace = useWorkspace();
  const requireMfa = useRequireMfa();
  const value = workspace.data?.require_mfa ?? false;
  return (
    <Card>
      <CardHeader
        title="Sign-in security"
        description="Members must sign in with two-factor (an authenticator app) or single sign-on to open this workspace. API keys are not affected."
      />
      <CardBody className="flex flex-col gap-3">
        {requireMfa.error ? <ErrorAlert>{errorMessage(requireMfa.error)}</ErrorAlert> : null}
        <label className="flex items-center gap-2 text-[13px]">
          <input
            type="checkbox"
            checked={value}
            disabled={!canEdit || workspace.isPending || requireMfa.isPending}
            onChange={(e) => requireMfa.mutate(e.target.checked)}
          />
          Require two-factor sign-in
        </label>
        <p className="text-[12px] text-muted">
          Turn on two-factor for your own account first (Your account, in the sidebar). Members without it see a
          message asking them to turn it on.
        </p>
      </CardBody>
    </Card>
  );
}

function ToolHostsCard({ canEdit }: { canEdit: boolean }) {
  const workspace = useWorkspace();
  const save = useToolHosts();
  const saved = (workspace.data?.tool_allowed_hosts ?? []).join("\n");
  const [text, setText] = useState<string | null>(null);
  const value = text ?? saved;
  return (
    <Card>
      <CardHeader
        title="Tool destinations"
        description="Hosts that agent tools (HTTP tools and MCP servers) may call. Empty: any public host."
      />
      <CardBody>
        <form
          className="flex flex-col gap-3"
          onSubmit={async (e) => {
            e.preventDefault();
            const hosts = value
              .split(/[\s,]+/)
              .map((h) => h.trim())
              .filter(Boolean);
            const ok = await save.mutateAsync(hosts).then(() => true, () => false);
            if (ok) setText(null);
          }}
        >
          {save.error ? <ErrorAlert>{errorMessage(save.error)}</ErrorAlert> : null}
          <Field
            label="Allowed hosts"
            htmlFor="tool-hosts"
            hint="One per line: api.example.com, or *.example.com for its subdomains. Calls to other hosts are blocked."
          >
            <Textarea
              id="tool-hosts"
              rows={3}
              disabled={!canEdit}
              value={value}
              onChange={(e) => setText(e.target.value)}
              className="max-w-sm font-mono text-[12px]"
            />
          </Field>
          {canEdit ? (
            <div>
              <Button type="submit" loading={save.isPending} disabled={value === saved}>
                Save
              </Button>
            </div>
          ) : null}
        </form>
      </CardBody>
    </Card>
  );
}

function DangerZone() {
  const router = useRouter();
  const { current } = useActiveWorkspace();
  const [confirm, setConfirm] = useState("");
  const remove = useDeleteWorkspace();

  async function onDelete(e: FormEvent) {
    e.preventDefault();
    const ok = await remove.mutateAsync().then(() => true, () => false);
    if (ok) router.replace("/");
  }

  return (
    <Card className="border-danger/40">
      <CardHeader
        title="Delete workspace"
        description="Permanently deletes this workspace, its members list and API keys. This cannot be undone."
        actions={
          <Dialog>
            <DialogTrigger asChild>
              <Button variant="danger">Delete workspace</Button>
            </DialogTrigger>
            <DialogContent
              title={"Delete " + current.name + "?"}
              description="All API keys stop working immediately."
            >
              <form onSubmit={onDelete} className="flex flex-col gap-4">
                {remove.error ? <ErrorAlert>{errorMessage(remove.error)}</ErrorAlert> : null}
                <Field label={"Type " + current.name + " to confirm"} htmlFor="confirm-delete">
                  <Input id="confirm-delete" value={confirm} onChange={(e) => setConfirm(e.target.value)} autoComplete="off" />
                </Field>
                <Button type="submit" variant="danger" loading={remove.isPending} disabled={confirm !== current.name}>
                  Delete permanently
                </Button>
              </form>
            </DialogContent>
          </Dialog>
        }
      />
    </Card>
  );
}
