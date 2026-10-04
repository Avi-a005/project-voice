"use client";

import { FileSearch } from "lucide-react";
import { useState } from "react";

import { ErrorAlert } from "@/components/ui/alert";
import { Button } from "@/components/ui/button";
import { Dialog, DialogContent, DialogTrigger } from "@/components/ui/dialog";
import { Spinner } from "@/components/ui/spinner";
import { usePromptPreview } from "@/lib/agent-queries";
import { errorMessage } from "@/lib/api/errors";

export function PromptDialog({ agentId, unsaved }: { agentId: string; unsaved: boolean }) {
  const preview = usePromptPreview(agentId);
  const [open, setOpen] = useState(false);

  return (
    <Dialog
      open={open}
      onOpenChange={(next) => {
        setOpen(next);
        if (next) preview.mutate({});
      }}
    >
      <DialogTrigger asChild>
        <Button variant="secondary">
          <FileSearch /> View final prompt
        </Button>
      </DialogTrigger>
      <DialogContent
        className="max-w-2xl"
        title="Final prompt"
        description={
          "Exactly what the model receives for the saved draft, with default variable values." +
          (unsaved ? " Unsaved edits are not included." : "")
        }
      >
        {preview.isPending ? (
          <div className="grid place-items-center py-10 text-muted">
            <Spinner />
          </div>
        ) : preview.isError ? (
          <ErrorAlert>{errorMessage(preview.error)}</ErrorAlert>
        ) : preview.data ? (
          <div className="flex flex-col gap-3">
            {preview.data.undefined_variables.length ? (
              <ErrorAlert>
                {"Undefined variables: " + preview.data.undefined_variables.join(", ") + ". Define them or remove them."}
              </ErrorAlert>
            ) : null}
            {preview.data.warnings.map((w) => (
              <p key={w} className="rounded-md bg-signal-soft px-3 py-2 text-[12px]">
                {w}
              </p>
            ))}
            {preview.data.first_message ? (
              <div>
                <h3 className="mb-1 text-[12px] font-semibold uppercase tracking-wide text-subtle">Opening line</h3>
                <p className="rounded-md border border-border bg-surface-2 px-3 py-2 text-[13px]">
                  {preview.data.first_message}
                </p>
              </div>
            ) : null}
            <div>
              <h3 className="mb-1 text-[12px] font-semibold uppercase tracking-wide text-subtle">System prompt</h3>
              <pre className="max-h-[50vh] overflow-auto whitespace-pre-wrap rounded-md border border-border bg-surface-2 p-3 font-mono text-[12px] leading-relaxed">
                {preview.data.system_prompt}
              </pre>
            </div>
          </div>
        ) : null}
      </DialogContent>
    </Dialog>
  );
}
