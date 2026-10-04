"use client";

import { useState, type FormEvent } from "react";

import { ErrorAlert } from "@/components/ui/alert";
import { Button } from "@/components/ui/button";
import { Dialog, DialogContent } from "@/components/ui/dialog";
import { Field } from "@/components/ui/field";
import { Input } from "@/components/ui/input";
import { errorMessage } from "@/lib/api/errors";
import { useCreateWorkspace } from "@/lib/queries";
import { useActiveWorkspace } from "@/lib/workspace-context";

export function CreateWorkspaceDialog({
  open,
  onOpenChange,
}: {
  open: boolean;
  onOpenChange: (open: boolean) => void;
}) {
  const [name, setName] = useState("");
  const create = useCreateWorkspace();
  const { switchTo } = useActiveWorkspace();

  async function onSubmit(event: FormEvent) {
    event.preventDefault();
    const workspace = await create.mutateAsync(name.trim()).catch(() => null);
    if (workspace) {
      switchTo(workspace.id);
      setName("");
      onOpenChange(false);
    }
  }

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent
        title="New workspace"
        description="Workspaces isolate agents, credentials and members."
      >
        <form onSubmit={onSubmit} className="flex flex-col gap-4">
          {create.error ? <ErrorAlert>{errorMessage(create.error)}</ErrorAlert> : null}
          <Field label="Name" htmlFor="new-workspace-name">
            <Input
              id="new-workspace-name"
              value={name}
              maxLength={80}
              autoFocus
              onChange={(e) => setName(e.target.value)}
            />
          </Field>
          <div className="flex justify-end gap-2">
            <Button type="button" variant="secondary" onClick={() => onOpenChange(false)}>
              Cancel
            </Button>
            <Button type="submit" loading={create.isPending} disabled={!name.trim()}>
              Create workspace
            </Button>
          </div>
        </form>
      </DialogContent>
    </Dialog>
  );
}
