"use client";

import { BookOpen, ChevronRight } from "lucide-react";
import Link from "next/link";

import { CreateBaseDialog } from "@/components/knowledge/create-base-dialog";
import { PageHeader } from "@/components/page-header";
import { ErrorAlert } from "@/components/ui/alert";
import { Badge } from "@/components/ui/badge";
import { Card } from "@/components/ui/card";
import { EmptyState } from "@/components/ui/empty-state";
import { Spinner } from "@/components/ui/spinner";
import { errorMessage } from "@/lib/api/errors";
import { useKnowledgeBases } from "@/lib/knowledge-queries";
import { atLeast } from "@/lib/roles";
import { useActiveWorkspace } from "@/lib/workspace-context";

export default function KnowledgePage() {
  const { current } = useActiveWorkspace();
  const bases = useKnowledgeBases();
  const canManage = atLeast(current.role, "admin");
  return (
    <>
      <PageHeader
        title="Knowledge"
        description="Documents your agents answer from: upload files, paste text or import web pages."
        actions={canManage ? <CreateBaseDialog /> : null}
      />
      <Card>
        {bases.isPending ? (
          <div className="grid place-items-center py-12 text-muted">
            <Spinner />
          </div>
        ) : bases.isError ? (
          <div className="p-5">
            <ErrorAlert>{errorMessage(bases.error)}</ErrorAlert>
          </div>
        ) : bases.data.length === 0 ? (
          <EmptyState
            icon={BookOpen}
            title="No knowledge bases yet"
            description={
              canManage
                ? "Create one, add documents, then attach it to an agent."
                : "An admin needs to create a knowledge base."
            }
            action={canManage ? <CreateBaseDialog /> : undefined}
          />
        ) : (
          <ul>
            {bases.data.map((kb) => (
              <li key={kb.id} className="border-b border-border last:border-b-0">
                <Link href={"/knowledge/" + kb.id} className="flex items-center gap-4 px-5 py-4 hover:bg-surface-2">
                  <BookOpen className="size-4 text-muted" aria-hidden />
                  <span className="min-w-0 flex-1">
                    <span className="block font-medium">{kb.name}</span>
                    <span className="block truncate text-[12px] text-muted">{kb.description || kb.embedding_model}</span>
                  </span>
                  <span className="flex items-center gap-2 text-[12px] text-muted">
                    {kb.documents + " documents, " + kb.chunks + " passages"}
                    {kb.pending ? <Badge tone="signal">{kb.pending + " indexing"}</Badge> : null}
                    {kb.failed ? <Badge tone="danger">{kb.failed + " failed"}</Badge> : null}
                  </span>
                  <ChevronRight className="size-4 text-subtle" aria-hidden />
                </Link>
              </li>
            ))}
          </ul>
        )}
      </Card>
    </>
  );
}
