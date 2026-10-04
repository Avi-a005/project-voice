"use client";

import { Rocket } from "lucide-react";
import { useState, type FormEvent } from "react";

import { ErrorAlert } from "@/components/ui/alert";
import { Button } from "@/components/ui/button";
import { Dialog, DialogContent, DialogTrigger } from "@/components/ui/dialog";
import { Field } from "@/components/ui/field";
import { Input } from "@/components/ui/input";
import { usePublishAgent } from "@/lib/agent-queries";
import { errorMessage } from "@/lib/api/errors";

export function PublishDialog({
  agentId,
  nextVersion,
  disabled,
  beforePublish,
}: {
  agentId: string;
  nextVersion: number;
  disabled: boolean;
  beforePublish: () => Promise<boolean>;
}) {
  const publish = usePublishAgent(agentId);
  const [open, setOpen] = useState(false);
  const [note, setNote] = useState("");

  async function onSubmit(e: FormEvent) {
    e.preventDefault();
    if (!(await beforePublish())) return;
    const ok = await publish.mutateAsync(note.trim()).then(
      () => true,
      () => false,
    );
    if (ok) {
      setNote("");
      setOpen(false);
    }
  }

  return (
    <Dialog
      open={open}
      onOpenChange={(next) => {
        setOpen(next);
        if (!next) publish.reset();
      }}
    >
      <DialogTrigger asChild>
        <Button disabled={disabled}>
          <Rocket /> Publish
        </Button>
      </DialogTrigger>
      <DialogContent
        title={"Publish version " + nextVersion}
        description="Saves the current draft as an unchangeable version. You can restore any version later."
      >
        <form onSubmit={onSubmit} className="flex flex-col gap-4">
          {publish.error ? <ErrorAlert>{errorMessage(publish.error)}</ErrorAlert> : null}
          <Field label="What changed? (optional)" htmlFor="publish-note">
            <Input
              id="publish-note"
              maxLength={300}
              value={note}
              placeholder="Shorter greeting, new opening hours"
              onChange={(e) => setNote(e.target.value)}
            />
          </Field>
          <Button type="submit" loading={publish.isPending}>
            {"Publish v" + nextVersion}
          </Button>
        </form>
      </DialogContent>
    </Dialog>
  );
}
