"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Download } from "lucide-react";
import { useState, type FormEvent } from "react";

import { ErrorAlert } from "@/components/ui/alert";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardBody, CardHeader } from "@/components/ui/card";
import { Dialog, DialogContent, DialogTrigger } from "@/components/ui/dialog";
import { Field } from "@/components/ui/field";
import { Input } from "@/components/ui/input";
import { formatCost } from "@/lib/analytics";
import { api, getActiveWorkspaceId, unwrap, type Schemas } from "@/lib/api/client";
import { errorMessage } from "@/lib/api/errors";
import { atLeast } from "@/lib/roles";
import { useActiveWorkspace } from "@/lib/workspace-context";

type Budget = Schemas["BudgetOut"];

const LIMIT_LABEL: Record<string, string> = {
  cost: "Cost",
  conversations: "Conversations",
  call_minutes: "Phone minutes",
};

function describe(limit: Budget["limits"][number]): string {
  if (limit.limit === "cost") return formatCost(limit.used) + " of " + formatCost(limit.max);
  return Math.round(limit.used).toLocaleString() + " of " + limit.max.toLocaleString();
}

export function BudgetCard() {
  const { workspaceId, current } = useActiveWorkspace();
  const budget = useQuery({
    queryKey: ["budget", workspaceId],
    queryFn: () => unwrap(api.GET("/v1/usage/budget")),
    staleTime: 0,
  });
  if (!budget.data) return null;
  const data = budget.data;
  return (
    <Card>
      <CardHeader
        title={"Monthly limits · " + data.period}
        description={
          data.limits.length
            ? "Usage this calendar month (UTC) against the workspace's limits."
            : "No limits set. Set a monthly cost, conversation or phone-minute limit to get alerts."
        }
        actions={
          <div className="flex items-center gap-2">
            {data.blocked ? <Badge tone="danger">New conversations blocked</Badge> : null}
            {atLeast(current.role, "admin") ? <BudgetDialog budget={data} /> : null}
          </div>
        }
      />
      {data.limits.length ? (
        <CardBody className="flex flex-col gap-3">
          {data.limits.map((l) => (
            <div key={l.limit}>
              <div className="flex justify-between text-[13px]">
                <span>{LIMIT_LABEL[l.limit] ?? l.limit}</span>
                <span className="tabular-nums text-muted">{describe(l) + " · " + Math.round(l.percent) + "%"}</span>
              </div>
              <div
                className="mt-1 h-1.5 overflow-hidden rounded-full bg-surface-2"
                role="meter"
                aria-label={(LIMIT_LABEL[l.limit] ?? l.limit) + " used"}
                aria-valuemin={0}
                aria-valuemax={100}
                aria-valuenow={Math.min(100, Math.round(l.percent))}
              >
                <div
                  className={"h-full rounded-full " + (l.percent >= 100 ? "bg-danger" : l.percent >= 80 ? "bg-danger/60" : "bg-signal")}
                  style={{ width: Math.min(100, l.percent) + "%" }}
                />
              </div>
            </div>
          ))}
          {data.unpriced.length ? (
            <p className="text-[12px] text-muted">
              {"Not in the cost (no price set): " + data.unpriced.join(", ") + "."}
            </p>
          ) : null}
        </CardBody>
      ) : null}
    </Card>
  );
}

function numberOrNull(value: string): number | null {
  const n = Number(value);
  return value.trim() && Number.isFinite(n) && n > 0 ? n : null;
}

function BudgetDialog({ budget }: { budget: Budget }) {
  const { workspaceId } = useActiveWorkspace();
  const client = useQueryClient();
  const [open, setOpen] = useState(false);
  const [cost, setCost] = useState(budget.monthly_cost_limit?.toString() ?? "");
  const [conversations, setConversations] = useState(budget.monthly_conversation_limit?.toString() ?? "");
  const [minutes, setMinutes] = useState(budget.monthly_call_minutes_limit?.toString() ?? "");
  const [percents, setPercents] = useState(budget.alert_percents.join(", "));
  const [hard, setHard] = useState(budget.hard_limit);
  const save = useMutation({
    mutationFn: () =>
      unwrap(
        api.PUT("/v1/usage/budget", {
          body: {
            monthly_cost_limit: numberOrNull(cost),
            monthly_conversation_limit: numberOrNull(conversations),
            monthly_call_minutes_limit: numberOrNull(minutes),
            alert_percents: percents
              .split(",")
              .map((p) => Number(p.trim()))
              .filter((p) => Number.isInteger(p) && p > 0),
            hard_limit: hard,
          },
        }),
      ),
    onSuccess: async () => {
      await client.invalidateQueries({ queryKey: ["budget", workspaceId] });
      setOpen(false);
    },
  });

  return (
    <Dialog open={open} onOpenChange={(o) => (setOpen(o), o ? undefined : save.reset())}>
      <DialogTrigger asChild>
        <Button variant="secondary" size="sm">
          Edit limits
        </Button>
      </DialogTrigger>
      <DialogContent title="Monthly limits" description="Leave a limit empty for no limit. Months are calendar months in UTC.">
        <form
          className="flex flex-col gap-4"
          onSubmit={(e: FormEvent) => {
            e.preventDefault();
            save.mutate();
          }}
        >
          {save.error ? <ErrorAlert>{errorMessage(save.error)}</ErrorAlert> : null}
          <Field label="Cost (USD)" htmlFor="limit-cost" hint="From the prices set on each provider credential.">
            <Input id="limit-cost" inputMode="decimal" value={cost} onChange={(e) => setCost(e.target.value)} />
          </Field>
          <Field label="Conversations" htmlFor="limit-conversations">
            <Input id="limit-conversations" inputMode="numeric" value={conversations} onChange={(e) => setConversations(e.target.value)} />
          </Field>
          <Field label="Phone minutes" htmlFor="limit-minutes">
            <Input id="limit-minutes" inputMode="numeric" value={minutes} onChange={(e) => setMinutes(e.target.value)} />
          </Field>
          <Field label="Alert at (percent)" htmlFor="limit-alerts" hint="Admins get an email and a usage.threshold_reached webhook once per month at each.">
            <Input id="limit-alerts" value={percents} onChange={(e) => setPercents(e.target.value)} />
          </Field>
          <label className="flex items-start gap-2 text-[13px]">
            <input type="checkbox" className="mt-0.5" checked={hard} onChange={(e) => setHard(e.target.checked)} />
            <span>
              Hard limit
              <span className="block text-[12px] text-muted">
                Refuse new conversations and phone calls while a limit is reached. Calls in progress continue.
              </span>
            </span>
          </label>
          <Button type="submit" loading={save.isPending}>
            Save limits
          </Button>
        </form>
      </DialogContent>
    </Dialog>
  );
}

/** Downloads usage as CSV (needs the workspace header, so not a plain link). */
export function ExportUsageButton({ days, timezone }: { days: number; timezone: string }) {
  const [error, setError] = useState<string | null>(null);
  const [pending, setPending] = useState(false);
  async function download() {
    setError(null);
    setPending(true);
    try {
      const query = new URLSearchParams({ days: String(days), timezone });
      const response = await fetch("/api/v1/usage/export?" + query.toString(), {
        headers: { "x-workspace-id": getActiveWorkspaceId() ?? "" },
        credentials: "same-origin",
      });
      if (!response.ok) throw new Error("Export failed (HTTP " + response.status + ")");
      const url = URL.createObjectURL(await response.blob());
      const link = document.createElement("a");
      link.href = url;
      link.download =
        /filename="([^"]+)"/.exec(response.headers.get("content-disposition") ?? "")?.[1] ?? "usage.csv";
      link.click();
      URL.revokeObjectURL(url);
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    } finally {
      setPending(false);
    }
  }
  return (
    <span className="flex items-center gap-2">
      <Button variant="secondary" size="sm" onClick={download} loading={pending}>
        <Download /> Export CSV
      </Button>
      {error ? <span className="text-[12px] text-danger">{error}</span> : null}
    </span>
  );
}
