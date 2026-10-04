"use client";

import { Eye, FileText, Globe, RefreshCw, Tags, Trash2, Type } from "lucide-react";
import { useState, type FormEvent } from "react";

import { ErrorAlert } from "@/components/ui/alert";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Dialog, DialogContent } from "@/components/ui/dialog";
import { Field } from "@/components/ui/field";
import { Input, Select } from "@/components/ui/input";
import { Spinner } from "@/components/ui/spinner";
import type { KnowledgeDocument } from "@/lib/api/client";
import { errorMessage } from "@/lib/api/errors";
import {
  useDeleteDocument,
  useKnowledgeDocument,
  useKnowledgeDocuments,
  useReindexDocument,
  useUpdateDocument,
} from "@/lib/knowledge-queries";
import { REFRESH_CHOICES, parseTags, refreshLabel } from "@/lib/knowledge";
import { formatRelative } from "@/lib/utils";

const SOURCE_ICON = { upload: FileText, text: Type, url: Globe } as const;

export function formatSize(bytes: number): string {
  if (bytes < 1024) return bytes + " B";
  if (bytes < 1024 * 1024) return Math.round(bytes / 1024) + " KB";
  return (bytes / (1024 * 1024)).toFixed(1) + " MB";
}

function StatusBadge({ document }: { document: KnowledgeDocument }) {
  if (document.status === "ready") return <Badge tone="success">Ready</Badge>;
  if (document.status === "failed") return <Badge tone="danger">Failed</Badge>;
  return (
    <Badge tone="signal">
      <Spinner className="size-3" /> Indexing
    </Badge>
  );
}

export function DocumentsList({ kbId, canEdit }: { kbId: string; canEdit: boolean }) {
  const documents = useKnowledgeDocuments(kbId);
  const remove = useDeleteDocument(kbId);
  const reindex = useReindexDocument(kbId);
  const [viewing, setViewing] = useState<string | null>(null);
  const [editing, setEditing] = useState<KnowledgeDocument | null>(null);

  if (documents.isPending) {
    return (
      <div className="grid place-items-center py-10 text-muted">
        <Spinner />
      </div>
    );
  }
  if (documents.isError) return <ErrorAlert>{errorMessage(documents.error)}</ErrorAlert>;
  if (documents.data.length === 0) {
    return <p className="px-5 py-8 text-center text-[13px] text-muted">No documents yet. Add files, text or a web page above.</p>;
  }
  return (
    <>
      {remove.error || reindex.error ? (
        <div className="p-3">
          <ErrorAlert>{errorMessage(remove.error ?? reindex.error)}</ErrorAlert>
        </div>
      ) : null}
      <ul aria-label="Documents">
        {documents.data.map((d) => {
          const Icon = SOURCE_ICON[d.source as keyof typeof SOURCE_ICON] ?? FileText;
          return (
            <li key={d.id} className="flex flex-wrap items-center gap-3 border-b border-border px-5 py-3 last:border-b-0">
              <Icon className="size-4 text-muted" aria-hidden />
              <div className="min-w-0 flex-1">
                <div className="flex flex-wrap items-center gap-2">
                  <span className="truncate text-[13px] font-medium">{d.title}</span>
                  <StatusBadge document={d} />
                  {(d.tags ?? []).map((t) => (
                    <Badge key={t}>{t}</Badge>
                  ))}
                </div>
                <p className="truncate text-[12px] text-muted">
                  {[
                    d.status === "ready" ? d.chunk_count + " passages" : null,
                    formatSize(d.size_bytes),
                    d.source_ref,
                    refreshLabel(d.refresh_hours),
                    "added " + formatRelative(d.created_at),
                  ]
                    .filter(Boolean)
                    .join(" · ")}
                </p>
                {d.error ? <p className="text-[12px] text-danger">{d.error}</p> : null}
              </div>
              <Button variant="ghost" size="icon" aria-label={"View " + d.title} onClick={() => setViewing(d.id)}>
                <Eye />
              </Button>
              {canEdit ? (
                <>
                  <Button variant="ghost" size="icon" aria-label={"Settings of " + d.title} onClick={() => setEditing(d)}>
                    <Tags />
                  </Button>
                  <Button variant="ghost" size="icon" aria-label={"Re-index " + d.title} onClick={() => reindex.mutate(d.id)}>
                    <RefreshCw />
                  </Button>
                  <Button
                    variant="ghost"
                    size="icon"
                    aria-label={"Delete " + d.title}
                    onClick={() => window.confirm("Delete " + d.title + "?") && remove.mutate(d.id)}
                  >
                    <Trash2 />
                  </Button>
                </>
              ) : null}
            </li>
          );
        })}
      </ul>
      {viewing ? <DocumentViewer kbId={kbId} documentId={viewing} onClose={() => setViewing(null)} /> : null}
      {editing ? <DocumentSettings kbId={kbId} document={editing} onClose={() => setEditing(null)} /> : null}
    </>
  );
}

function DocumentViewer({ kbId, documentId, onClose }: { kbId: string; documentId: string; onClose: () => void }) {
  const document = useKnowledgeDocument(kbId, documentId);
  return (
    <Dialog open onOpenChange={(open) => !open && onClose()}>
      <DialogContent className="max-w-2xl" title={document.data?.title ?? "Document"} description="The text that was extracted and indexed.">
        {document.isPending ? (
          <Spinner />
        ) : document.isError ? (
          <ErrorAlert>{errorMessage(document.error)}</ErrorAlert>
        ) : (
          <div className="flex flex-col gap-2">
            <pre className="max-h-[60vh] overflow-auto whitespace-pre-wrap rounded bg-surface-2 p-3 text-[12px]">
              {document.data.text_preview}
            </pre>
            {document.data.text_length > document.data.text_preview.length ? (
              <p className="text-[12px] text-muted">
                {"Showing the first " + document.data.text_preview.length + " of " + document.data.text_length + " characters."}
              </p>
            ) : null}
          </div>
        )}
      </DialogContent>
    </Dialog>
  );
}

function DocumentSettings({
  kbId,
  document,
  onClose,
}: {
  kbId: string;
  document: KnowledgeDocument;
  onClose: () => void;
}) {
  const update = useUpdateDocument(kbId);
  const [title, setTitle] = useState(document.title);
  const [tags, setTags] = useState((document.tags ?? []).join(", "));
  const [refresh, setRefresh] = useState(document.refresh_hours ?? 0);
  const choices = REFRESH_CHOICES.some((c) => c.hours === refresh)
    ? REFRESH_CHOICES
    : [...REFRESH_CHOICES, { hours: refresh, label: "Every " + refresh + " hours" }];

  async function onSubmit(e: FormEvent) {
    e.preventDefault();
    const ok = await update
      .mutateAsync({
        id: document.id,
        title: title.trim(),
        tags: parseTags(tags),
        ...(document.source === "url" ? { refresh_hours: refresh } : {}),
      })
      .then(() => true, () => false);
    if (ok) onClose();
  }

  return (
    <Dialog open onOpenChange={(open) => !open && onClose()}>
      <DialogContent title="Document settings">
        <form onSubmit={onSubmit} className="flex flex-col gap-4">
          {update.error ? <ErrorAlert>{errorMessage(update.error)}</ErrorAlert> : null}
          <Field label="Title" htmlFor="doc-edit-title">
            <Input id="doc-edit-title" required maxLength={300} value={title} onChange={(e) => setTitle(e.target.value)} />
          </Field>
          <Field label="Tags" htmlFor="doc-edit-tags" hint="Comma-separated. Agents can search only some tags.">
            <Input id="doc-edit-tags" value={tags} onChange={(e) => setTags(e.target.value)} />
          </Field>
          {document.source === "url" ? (
            <Field label="Import again" htmlFor="doc-edit-refresh">
              <Select id="doc-edit-refresh" value={refresh} onChange={(e) => setRefresh(Number(e.target.value))}>
                {choices.map((c) => (
                  <option key={c.hours} value={c.hours}>
                    {c.label}
                  </option>
                ))}
              </Select>
            </Field>
          ) : null}
          <Button type="submit" loading={update.isPending} disabled={!title.trim()}>
            Save
          </Button>
        </form>
      </DialogContent>
    </Dialog>
  );
}
