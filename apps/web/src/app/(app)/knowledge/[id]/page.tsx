"use client";

import { ArrowLeft, RefreshCw, Trash2 } from "lucide-react";
import Link from "next/link";
import { useParams, useRouter } from "next/navigation";

import { AddDocuments } from "@/components/knowledge/add-documents";
import { DocumentsList } from "@/components/knowledge/documents-list";
import { SearchTester } from "@/components/knowledge/search-tester";
import { ErrorAlert } from "@/components/ui/alert";
import { Button } from "@/components/ui/button";
import { Card } from "@/components/ui/card";
import { Spinner } from "@/components/ui/spinner";
import { errorMessage } from "@/lib/api/errors";
import { useDeleteKnowledgeBase, useKnowledgeBase, useReindexKnowledgeBase } from "@/lib/knowledge-queries";
import { atLeast } from "@/lib/roles";
import { useActiveWorkspace } from "@/lib/workspace-context";

export default function KnowledgeBasePage() {
  const params = useParams<{ id: string }>();
  const router = useRouter();
  const { current } = useActiveWorkspace();
  const kb = useKnowledgeBase(params.id);
  const remove = useDeleteKnowledgeBase();
  const reindex = useReindexKnowledgeBase();
  const canEdit = atLeast(current.role, "member");
  const canManage = atLeast(current.role, "admin");

  if (kb.isPending) {
    return (
      <div className="grid place-items-center py-20 text-muted">
        <Spinner />
      </div>
    );
  }
  if (kb.isError) return <ErrorAlert>{errorMessage(kb.error)}</ErrorAlert>;
  const base = kb.data;
  return (
    <div className="flex flex-col gap-5">
      <Link href="/knowledge" className="flex items-center gap-1 text-[13px] text-muted hover:text-text">
        <ArrowLeft className="size-3.5" aria-hidden /> Knowledge
      </Link>
      <header className="flex flex-wrap items-start justify-between gap-3">
        <div>
          <h1 className="text-xl font-semibold">{base.name}</h1>
          <p className="text-[13px] text-muted">{base.description}</p>
          <p className="mt-1 font-mono text-[12px] text-subtle">
            {base.embedding_model + " · " + (base.dimensions ?? "?") + " dimensions · " + base.documents + " documents · " + base.chunks + " passages"}
          </p>
        </div>
        {canManage ? (
          <div className="flex gap-1">
            <Button variant="secondary" size="sm" loading={reindex.isPending} onClick={() => reindex.mutate(base.id)}>
              {reindex.isPending ? null : <RefreshCw />} Re-index all
            </Button>
            <Button
              variant="ghost"
              size="sm"
              onClick={async () => {
                if (!window.confirm("Delete " + base.name + " and all its documents? Agents using it lose access.")) return;
                await remove.mutateAsync(base.id).catch(() => null);
                router.push("/knowledge");
              }}
            >
              <Trash2 /> Delete
            </Button>
          </div>
        ) : null}
      </header>
      {remove.error || reindex.error ? <ErrorAlert>{errorMessage(remove.error ?? reindex.error)}</ErrorAlert> : null}
      <div className="grid gap-5 xl:grid-cols-[minmax(0,1fr)_420px]">
        <div className="flex flex-col gap-4">
          {canEdit ? <AddDocuments kbId={base.id} /> : null}
          <Card>
            <DocumentsList kbId={base.id} canEdit={canEdit} />
          </Card>
        </div>
        <SearchTester kbId={base.id} />
      </div>
    </div>
  );
}
