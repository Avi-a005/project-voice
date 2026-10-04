"use client";

import { Search } from "lucide-react";
import { useState, type FormEvent } from "react";

import { ErrorAlert } from "@/components/ui/alert";
import { Button } from "@/components/ui/button";
import { Card } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { errorMessage } from "@/lib/api/errors";
import { parseTags } from "@/lib/knowledge";
import { useSearchKnowledge } from "@/lib/knowledge-queries";

/** Ask a question and see which passages an agent would get. */
export function SearchTester({ kbId }: { kbId: string }) {
  const searchKb = useSearchKnowledge(kbId);
  const [query, setQuery] = useState("");
  const [tags, setTags] = useState("");
  function onSubmit(e: FormEvent) {
    e.preventDefault();
    if (query.trim()) searchKb.mutate({ query: query.trim(), tags: parseTags(tags) });
  }
  const result = searchKb.data;
  return (
    <Card className="flex flex-col gap-3 p-4">
      <h2 className="text-sm font-semibold">Try a question</h2>
      <form onSubmit={onSubmit} className="flex gap-2">
        <Input
          aria-label="Question"
          placeholder="e.g. Are you open on Saturday?"
          value={query}
          onChange={(e) => setQuery(e.target.value)}
        />
        <Input
          aria-label="Only tags"
          placeholder="tags (optional)"
          className="w-40"
          value={tags}
          onChange={(e) => setTags(e.target.value)}
        />
        <Button type="submit" loading={searchKb.isPending} disabled={!query.trim()}>
          {searchKb.isPending ? null : <Search />} Search
        </Button>
      </form>
      {searchKb.error ? <ErrorAlert>{errorMessage(searchKb.error)}</ErrorAlert> : null}
      {result ? (
        <div className="flex flex-col gap-2" aria-label="Search results">
          <p className="font-mono text-[11px] text-subtle">
            {"embedding " + result.embed_ms + " ms · search " + result.search_ms + " ms"}
          </p>
          {result.hits.length === 0 ? <p className="text-[13px] text-muted">No matching passages.</p> : null}
          {result.hits.map((hit, index) => (
            <div key={hit.chunk_id} className="rounded-md border border-border p-3">
              <p className="text-[12px] font-medium">
                {index + 1 + ". " + hit.title + (hit.heading ? " > " + hit.heading : "")}
                {hit.similarity !== null && hit.similarity !== undefined ? (
                  <span className="ml-2 font-mono text-[11px] text-subtle">{"similarity " + hit.similarity.toFixed(2)}</span>
                ) : (
                  <span className="ml-2 text-[11px] text-subtle">keyword match</span>
                )}
              </p>
              <p className="mt-1 line-clamp-4 whitespace-pre-wrap text-[12px] text-muted">{hit.content}</p>
            </div>
          ))}
        </div>
      ) : null}
    </Card>
  );
}
