"use client";

import { Plus } from "lucide-react";
import { useRouter } from "next/navigation";
import { useState, type FormEvent } from "react";

import { ErrorAlert } from "@/components/ui/alert";
import { Button } from "@/components/ui/button";
import { Dialog, DialogContent, DialogTrigger } from "@/components/ui/dialog";
import { Field } from "@/components/ui/field";
import { Input, Select } from "@/components/ui/input";
import { errorMessage } from "@/lib/api/errors";
import { useCreateKnowledgeBase } from "@/lib/knowledge-queries";
import { useCredentialModels, useCredentials, useProviderCatalog } from "@/lib/provider-queries";

export function CreateBaseDialog() {
  const router = useRouter();
  const [open, setOpen] = useState(false);
  const [name, setName] = useState("");
  const [description, setDescription] = useState("");
  const [credentialId, setCredentialId] = useState("");
  const [model, setModel] = useState("");
  const [chunkSize, setChunkSize] = useState("1200");
  const credentials = useCredentials();
  const catalog = useProviderCatalog();
  const create = useCreateKnowledgeBase();
  const embedding = (credentials.data ?? []).filter((c) => c.kinds.includes("embedding"));
  const models = useCredentialModels(credentialId, "embedding", Boolean(credentialId));

  function choose(id: string) {
    setCredentialId(id);
    const credential = embedding.find((c) => c.id === id);
    const provider = catalog.data?.find((p) => p.slug === credential?.provider);
    setModel(provider?.kinds.find((k) => k.kind === "embedding")?.default_model ?? "");
  }

  async function onSubmit(e: FormEvent) {
    e.preventDefault();
    const size = Number(chunkSize) || 1200;
    const created = await create
      .mutateAsync({
        name: name.trim(),
        description: description.trim(),
        credential_id: credentialId,
        embedding_model: model.trim(),
        chunk_size: size,
        chunk_overlap: Math.round(size / 8),
      })
      .catch(() => null);
    if (created) {
      setOpen(false);
      router.push("/knowledge/" + created.id);
    }
  }

  return (
    <Dialog open={open} onOpenChange={setOpen}>
      <DialogTrigger asChild>
        <Button>
          <Plus /> New knowledge base
        </Button>
      </DialogTrigger>
      <DialogContent
        className="max-w-lg"
        title="New knowledge base"
        description="Documents are split into passages and embedded with the model you choose. A test sentence is embedded now to check it works."
      >
        <form onSubmit={onSubmit} className="flex flex-col gap-4">
          {create.error ? <ErrorAlert>{errorMessage(create.error)}</ErrorAlert> : null}
          <Field label="Name" htmlFor="kb-name">
            <Input id="kb-name" required maxLength={80} value={name} onChange={(e) => setName(e.target.value)} />
          </Field>
          <Field label="Description (optional)" htmlFor="kb-description" hint="Tells the model what it can find here.">
            <Input id="kb-description" maxLength={500} value={description} onChange={(e) => setDescription(e.target.value)} />
          </Field>
          <Field
            label="Embedding provider"
            htmlFor="kb-provider"
            hint={embedding.length ? undefined : "Connect OpenAI, Gemini or an OpenAI-compatible server (Ollama) first."}
          >
            <Select id="kb-provider" required value={credentialId} onChange={(e) => choose(e.target.value)}>
              <option value="">Choose a provider</option>
              {embedding.map((c) => (
                <option key={c.id} value={c.id}>
                  {c.label}
                </option>
              ))}
            </Select>
          </Field>
          <Field label="Embedding model" htmlFor="kb-model" hint="For Ollama, e.g. qwen3-embedding:0.6b (pull it with Ollama first).">
            <Input
              id="kb-model"
              required
              list="kb-model-options"
              className="font-mono"
              disabled={!credentialId}
              value={model}
              onChange={(e) => setModel(e.target.value)}
            />
            <datalist id="kb-model-options">
              {(models.data ?? []).map((m) => (
                <option key={m.id} value={m.id} />
              ))}
            </datalist>
          </Field>
          <Field label="Passage size (characters)" htmlFor="kb-chunk" hint="Smaller passages are more precise; larger ones give more context.">
            <Input id="kb-chunk" type="number" min={300} max={4000} value={chunkSize} onChange={(e) => setChunkSize(e.target.value)} />
          </Field>
          <div className="flex justify-end gap-2">
            <Button type="button" variant="ghost" onClick={() => setOpen(false)}>
              Cancel
            </Button>
            <Button type="submit" loading={create.isPending} disabled={!credentialId || !model.trim() || !name.trim()}>
              Create
            </Button>
          </div>
        </form>
      </DialogContent>
    </Dialog>
  );
}
