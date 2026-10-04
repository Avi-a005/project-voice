"use client";

import { FileUp, Globe, Type } from "lucide-react";
import { useRef, useState, type DragEvent, type FormEvent } from "react";

import { ErrorAlert } from "@/components/ui/alert";
import { Button } from "@/components/ui/button";
import { Card } from "@/components/ui/card";
import { Field } from "@/components/ui/field";
import { Input, Select } from "@/components/ui/input";
import { Textarea } from "@/components/ui/textarea";
import { errorMessage } from "@/lib/api/errors";
import { REFRESH_CHOICES, parseTags } from "@/lib/knowledge";
import { useAddTextDocument, useAddUrlDocument, useUploadDocument } from "@/lib/knowledge-queries";
import { cn } from "@/lib/utils";

const ACCEPT = ".pdf,.docx,.html,.htm,.md,.markdown,.txt,.csv,.json,.png,.jpg,.jpeg,.tif,.tiff,.webp";
type Tab = "upload" | "text" | "url";

export function AddDocuments({ kbId }: { kbId: string }) {
  const [tab, setTab] = useState<Tab>("upload");
  const tabs: [Tab, string, typeof FileUp][] = [
    ["upload", "Upload files", FileUp],
    ["text", "Paste text", Type],
    ["url", "Web page", Globe],
  ];
  return (
    <Card className="p-4">
      <div role="tablist" aria-label="Add documents" className="mb-3 flex gap-1">
        {tabs.map(([key, label, Icon]) => (
          <button
            key={key}
            role="tab"
            type="button"
            aria-selected={tab === key}
            onClick={() => setTab(key)}
            className={cn(
              "flex items-center gap-1.5 rounded-sm px-2 py-1 text-[13px]",
              tab === key ? "bg-signal-soft font-medium text-signal" : "text-muted hover:text-text",
            )}
          >
            <Icon className="size-3.5" aria-hidden /> {label}
          </button>
        ))}
      </div>
      {tab === "upload" ? <UploadForm kbId={kbId} /> : tab === "text" ? <TextForm kbId={kbId} /> : <UrlForm kbId={kbId} />}
    </Card>
  );
}

function UploadForm({ kbId }: { kbId: string }) {
  const upload = useUploadDocument(kbId);
  const input = useRef<HTMLInputElement | null>(null);
  const [dragging, setDragging] = useState(false);
  const [results, setResults] = useState<{ name: string; error: string | null }[]>([]);

  async function send(files: FileList | File[]) {
    const list = Array.from(files);
    const outcome: { name: string; error: string | null }[] = [];
    for (const file of list) {
      const error = await upload
        .mutateAsync(file)
        .then(() => null)
        .catch((err: unknown) => errorMessage(err));
      outcome.push({ name: file.name, error });
    }
    setResults(outcome);
  }

  function onDrop(e: DragEvent) {
    e.preventDefault();
    setDragging(false);
    if (e.dataTransfer.files.length) void send(e.dataTransfer.files);
  }

  return (
    <div className="flex flex-col gap-2">
      <div
        onDragOver={(e) => {
          e.preventDefault();
          setDragging(true);
        }}
        onDragLeave={() => setDragging(false)}
        onDrop={onDrop}
        className={cn(
          "flex flex-col items-center gap-2 rounded-md border border-dashed px-4 py-6 text-center text-[13px]",
          dragging ? "border-signal bg-signal-soft" : "border-border-strong",
        )}
      >
        <FileUp className="size-5 text-muted" aria-hidden />
        <p>Drop files here, or</p>
        <Button type="button" variant="secondary" size="sm" loading={upload.isPending} onClick={() => input.current?.click()}>
          Choose files
        </Button>
        <p className="text-[12px] text-muted">PDF, Word, HTML, Markdown, text, CSV or JSON, up to 10 MB each.</p>
        <input
          ref={input}
          type="file"
          multiple
          accept={ACCEPT}
          aria-label="Files to upload"
          className="hidden"
          onChange={(e) => {
            if (e.target.files?.length) void send(e.target.files);
            e.target.value = "";
          }}
        />
      </div>
      {results.map((r) => (
        <p key={r.name} className={cn("text-[12px]", r.error ? "text-danger" : "text-success")}>
          {r.name + (r.error ? ": " + r.error : ": added, indexing")}
        </p>
      ))}
    </div>
  );
}

function TextForm({ kbId }: { kbId: string }) {
  const add = useAddTextDocument(kbId);
  const [title, setTitle] = useState("");
  const [text, setText] = useState("");
  const [tags, setTags] = useState("");
  async function onSubmit(e: FormEvent) {
    e.preventDefault();
    const done = await add.mutateAsync({ title: title.trim(), text, tags: parseTags(tags) }).catch(() => null);
    if (done) {
      setTitle("");
      setText("");
      setTags("");
    }
  }
  return (
    <form onSubmit={onSubmit} className="flex flex-col gap-3">
      {add.error ? <ErrorAlert>{errorMessage(add.error)}</ErrorAlert> : null}
      <Field label="Title" htmlFor="doc-title">
        <Input id="doc-title" required maxLength={300} value={title} onChange={(e) => setTitle(e.target.value)} />
      </Field>
      <Field label="Text" htmlFor="doc-text" hint="Use # headings to split topics; each passage remembers its heading.">
        <Textarea id="doc-text" required rows={8} value={text} onChange={(e) => setText(e.target.value)} />
      </Field>
      <TagsField id="doc-tags" value={tags} onChange={setTags} />
      <Button type="submit" className="self-end" loading={add.isPending} disabled={!title.trim() || !text.trim()}>
        Add text
      </Button>
    </form>
  );
}

function UrlForm({ kbId }: { kbId: string }) {
  const add = useAddUrlDocument(kbId);
  const [url, setUrl] = useState("https://");
  const [tags, setTags] = useState("");
  const [refresh, setRefresh] = useState(0);
  async function onSubmit(e: FormEvent) {
    e.preventDefault();
    const done = await add
      .mutateAsync({ url: url.trim(), tags: parseTags(tags), refresh_hours: refresh || null })
      .catch(() => null);
    if (done) {
      setUrl("https://");
      setTags("");
    }
  }
  return (
    <form onSubmit={onSubmit} className="flex flex-col gap-3">
      {add.error ? <ErrorAlert>{errorMessage(add.error)}</ErrorAlert> : null}
      <Field label="Page address" htmlFor="doc-url">
        <Input id="doc-url" type="url" required className="font-mono" value={url} onChange={(e) => setUrl(e.target.value)} />
      </Field>
      <Field label="Import again" htmlFor="doc-refresh" hint="A changed page is indexed again automatically.">
        <Select id="doc-refresh" value={refresh} onChange={(e) => setRefresh(Number(e.target.value))}>
          {REFRESH_CHOICES.map((c) => (
            <option key={c.hours} value={c.hours}>
              {c.label}
            </option>
          ))}
        </Select>
      </Field>
      <TagsField id="url-tags" value={tags} onChange={setTags} />
      <Button type="submit" className="self-end" loading={add.isPending}>
        Import page
      </Button>
    </form>
  );
}

export function TagsField({ id, value, onChange }: { id: string; value: string; onChange: (v: string) => void }) {
  return (
    <Field label="Tags (optional)" htmlFor={id} hint="Comma-separated, e.g. pricing, faq. Agents can search only some tags.">
      <Input id={id} value={value} onChange={(e) => onChange(e.target.value)} placeholder="pricing, faq" />
    </Field>
  );
}
