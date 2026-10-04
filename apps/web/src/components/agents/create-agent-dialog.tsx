"use client";

import { FileText, Plus } from "lucide-react";
import { useRouter } from "next/navigation";
import { useState, type FormEvent } from "react";

import { ErrorAlert } from "@/components/ui/alert";
import { Button } from "@/components/ui/button";
import { Dialog, DialogContent, DialogTrigger } from "@/components/ui/dialog";
import { Field } from "@/components/ui/field";
import { Input } from "@/components/ui/input";
import { useAgentTemplates, useCreateAgent } from "@/lib/agent-queries";
import { errorMessage } from "@/lib/api/errors";
import { cn } from "@/lib/utils";

const BLANK = "__blank__";

export function CreateAgentDialog() {
  const router = useRouter();
  const templates = useAgentTemplates();
  const create = useCreateAgent();
  const [open, setOpen] = useState(false);
  const [name, setName] = useState("");
  const [template, setTemplate] = useState<string>("receptionist");

  async function onSubmit(e: FormEvent) {
    e.preventDefault();
    const agent = await create
      .mutateAsync({ name: name.trim(), template: template === BLANK ? null : template })
      .catch(() => null);
    if (agent) {
      setOpen(false);
      router.push("/agents/" + agent.id);
    }
  }

  const options = [
    ...(templates.data ?? []).map((t) => ({ slug: t.slug, name: t.name, description: t.description })),
    { slug: BLANK, name: "Blank agent", description: "Start from empty instructions." },
  ];

  return (
    <Dialog
      open={open}
      onOpenChange={(next) => {
        setOpen(next);
        if (!next) create.reset();
      }}
    >
      <DialogTrigger asChild>
        <Button>
          <Plus /> New agent
        </Button>
      </DialogTrigger>
      <DialogContent
        className="max-w-lg"
        title="New agent"
        description="Pick a starting point. Every section can be edited afterwards."
      >
        <form onSubmit={onSubmit} className="flex flex-col gap-4">
          {create.error ? <ErrorAlert>{errorMessage(create.error)}</ErrorAlert> : null}
          <Field label="Agent name" htmlFor="agent-name" hint="The agent introduces itself with this name.">
            <Input
              id="agent-name"
              required
              autoFocus
              maxLength={80}
              placeholder="Ava"
              value={name}
              onChange={(e) => setName(e.target.value)}
            />
          </Field>
          <fieldset>
            <legend className="mb-1.5 text-[13px] font-medium">Start from</legend>
            <div className="grid gap-2 sm:grid-cols-2">
              {options.map((option) => (
                <label
                  key={option.slug}
                  className={cn(
                    "flex cursor-pointer flex-col gap-0.5 rounded-md border px-3 py-2.5 transition-colors",
                    template === option.slug
                      ? "border-signal bg-signal-soft"
                      : "border-border hover:bg-surface-2",
                  )}
                >
                  <input
                    type="radio"
                    name="template"
                    value={option.slug}
                    checked={template === option.slug}
                    onChange={() => setTemplate(option.slug)}
                    className="sr-only"
                  />
                  <span className="flex items-center gap-1.5 text-[13px] font-medium">
                    <FileText className="size-3.5 text-muted" aria-hidden /> {option.name}
                  </span>
                  <span className="text-[12px] text-muted">{option.description}</span>
                </label>
              ))}
            </div>
          </fieldset>
          <Button type="submit" loading={create.isPending} disabled={!name.trim()}>
            Create agent
          </Button>
        </form>
      </DialogContent>
    </Dialog>
  );
}
