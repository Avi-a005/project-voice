"use client";

import { Play } from "lucide-react";
import { useState, type FormEvent } from "react";

import { ErrorAlert } from "@/components/ui/alert";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Dialog, DialogContent } from "@/components/ui/dialog";
import { Field } from "@/components/ui/field";
import { Select } from "@/components/ui/input";
import { Textarea } from "@/components/ui/textarea";
import type { Tool } from "@/lib/api/client";
import { errorMessage } from "@/lib/api/errors";
import { useTestTool } from "@/lib/tool-queries";
import { STATUS_LABEL, exampleArguments, statusTone, type JsonSchema } from "@/lib/tools";

export function TestToolDialog({
  tool,
  open,
  onOpenChange,
}: {
  tool: Tool;
  open: boolean;
  onOpenChange: (open: boolean) => void;
}) {
  const first = tool.functions[0];
  const [fn, setFn] = useState(first?.name ?? "");
  const [args, setArgs] = useState(JSON.stringify(exampleArguments((first?.parameters ?? {}) as JsonSchema), null, 2));
  const [problem, setProblem] = useState<string | null>(null);
  const test = useTestTool();
  const result = test.data;

  function choose(name: string) {
    setFn(name);
    const picked = tool.functions.find((f) => f.name === name);
    setArgs(JSON.stringify(exampleArguments((picked?.parameters ?? {}) as JsonSchema), null, 2));
    test.reset();
  }

  function onSubmit(e: FormEvent) {
    e.preventDefault();
    setProblem(null);
    let parsed: unknown;
    try {
      parsed = JSON.parse(args || "{}");
    } catch {
      setProblem("Arguments must be valid JSON.");
      return;
    }
    if (typeof parsed !== "object" || parsed === null || Array.isArray(parsed)) {
      setProblem("Arguments must be a JSON object.");
      return;
    }
    test.mutate({ id: tool.id, function: fn || null, arguments: parsed as Record<string, unknown> });
  }

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent
        className="max-w-xl"
        title={"Test " + tool.name}
        description="Runs the real tool with these arguments, exactly as the model would. The call is recorded."
      >
        <form onSubmit={onSubmit} className="flex flex-col gap-4">
          {problem || test.error ? <ErrorAlert>{problem ?? errorMessage(test.error)}</ErrorAlert> : null}
          {tool.functions.length > 1 ? (
            <Field label="Function" htmlFor="test-function">
              <Select id="test-function" value={fn} onChange={(e) => choose(e.target.value)}>
                {tool.functions.map((f) => (
                  <option key={f.name} value={f.name}>
                    {f.name}
                  </option>
                ))}
              </Select>
            </Field>
          ) : null}
          <Field label="Arguments (JSON)" htmlFor="test-arguments">
            <Textarea
              id="test-arguments"
              rows={6}
              className="font-mono text-[12px]"
              value={args}
              onChange={(e) => setArgs(e.target.value)}
            />
          </Field>
          <div className="flex justify-end">
            <Button type="submit" loading={test.isPending} disabled={!fn}>
              {test.isPending ? null : <Play />} Run
            </Button>
          </div>
          {result ? (
            <section aria-label="Result" className="flex flex-col gap-2 rounded-md border border-border p-3">
              <div className="flex flex-wrap items-center gap-2 text-[12px] text-muted">
                <Badge tone={statusTone(result.status)}>{STATUS_LABEL[result.status] ?? result.status}</Badge>
                <span className="font-mono">{result.duration_ms + " ms"}</span>
                {result.http_status ? <span className="font-mono">{"HTTP " + result.http_status}</span> : null}
              </div>
              {result.error ? <p className="text-[12px] text-danger">{result.error}</p> : null}
              <p className="text-[12px] text-subtle">What the model receives:</p>
              <pre className="max-h-64 overflow-auto whitespace-pre-wrap break-all rounded bg-surface-2 p-2 font-mono text-[12px]">
                {result.content}
              </pre>
            </section>
          ) : null}
        </form>
      </DialogContent>
    </Dialog>
  );
}
