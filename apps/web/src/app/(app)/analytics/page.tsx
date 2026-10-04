"use client";

import { useQuery } from "@tanstack/react-query";
import { Info } from "lucide-react";
import Link from "next/link";
import { useState, type ReactNode } from "react";

import { BarChart } from "@/components/analytics/bar-chart";
import { BudgetCard, ExportUsageButton } from "@/components/analytics/budget-card";
import { PageHeader } from "@/components/page-header";
import { ErrorAlert } from "@/components/ui/alert";
import { Badge } from "@/components/ui/badge";
import { Card, CardHeader } from "@/components/ui/card";
import { Select } from "@/components/ui/input";
import { Spinner } from "@/components/ui/spinner";
import { Table, Td, Th } from "@/components/ui/table";
import { useAgents } from "@/lib/agent-queries";
import {
  CHANNELS,
  KIND_LABEL,
  channelCounts,
  formatCost,
  formatCount,
  formatMs,
  formatPercent,
  shortDate,
  usageAmount,
  viewerTimezone,
} from "@/lib/analytics";
import { api, unwrap, type Analytics } from "@/lib/api/client";
import { errorMessage } from "@/lib/api/errors";
import { cn } from "@/lib/utils";
import { useActiveWorkspace } from "@/lib/workspace-context";

const RANGES = [7, 30, 90] as const;

function Stat({ label, value, detail }: { label: string; value: ReactNode; detail?: ReactNode }) {
  return (
    <Card className="px-4 py-3">
      <span className="block text-[11px] font-semibold uppercase tracking-wide text-subtle">{label}</span>
      <span className="mt-0.5 block text-2xl font-semibold tabular-nums">{value}</span>
      {detail ? <span className="block text-[12px] text-muted">{detail}</span> : null}
    </Card>
  );
}

export default function AnalyticsPage() {
  const { workspaceId } = useActiveWorkspace();
  const [days, setDays] = useState<(typeof RANGES)[number]>(30);
  const [agentId, setAgentId] = useState("");
  const agents = useAgents();
  const timezone = viewerTimezone();
  const report = useQuery({
    queryKey: ["analytics", workspaceId, days, agentId, timezone],
    queryFn: () =>
      unwrap(
        api.GET("/v1/analytics", {
          params: { query: { days, timezone, agent_id: agentId || undefined } },
        }),
      ),
    placeholderData: (previous) => previous,
    staleTime: 0, // reports change with every conversation and price edit
  });

  const filters = (
    <div className="flex flex-wrap items-center gap-2">
      <div role="radiogroup" aria-label="Time range" className="flex rounded-md border border-border bg-surface p-0.5">
        {RANGES.map((r) => (
          <button
            key={r}
            type="button"
            role="radio"
            aria-checked={days === r}
            onClick={() => setDays(r)}
            className={cn(
              "rounded-sm px-2.5 py-1 text-[13px]",
              days === r ? "bg-signal-soft font-medium text-signal" : "text-muted hover:text-text",
            )}
          >
            {"Last " + r + " days"}
          </button>
        ))}
      </div>
      <Select aria-label="Agent" className="h-8 w-48" value={agentId} onChange={(e) => setAgentId(e.target.value)}>
        <option value="">All agents</option>
        {(agents.data ?? []).map((a) => (
          <option key={a.id} value={a.id}>
            {a.name}
          </option>
        ))}
      </Select>
      <ExportUsageButton days={days} timezone={timezone} />
    </div>
  );

  return (
    <>
      <PageHeader
        title="Analytics"
        description={"Activity, response times, calls, tool use and estimated costs. Days follow your time zone (" + timezone + ")."}
        actions={filters}
      />
      <div className="mb-6">
        <BudgetCard />
      </div>
      {report.isPending ? (
        <div className="grid place-items-center py-16 text-muted">
          <Spinner />
        </div>
      ) : report.isError ? (
        <ErrorAlert>{errorMessage(report.error)}</ErrorAlert>
      ) : (
        <Report data={report.data} />
      )}
    </>
  );
}

function Report({ data }: { data: Analytics }) {
  const currency = data.currency;
  const money = (v: number) => formatCost(v, currency);
  const daily = data.daily.map((d) => ({ label: shortDate(d.date), values: channelCounts(d.conversations) }));
  const costDaily = data.daily.map((d) => ({ label: shortDate(d.date), values: { cost: d.cost } }));
  const totals = channelCounts(data.conversations.by_channel);
  const unpriced = data.cost.unpriced;

  return (
    <div className="flex flex-col gap-6">
      <div className="grid grid-cols-2 gap-3 lg:grid-cols-4">
        <Stat
          label="Conversations"
          value={formatCount(data.conversations.total)}
          detail={CHANNELS.map((c) => totals[c.key] + " " + c.label.toLowerCase()).join(", ")}
        />
        <Stat
          label="Voice response time"
          value={formatMs(data.voice.voice_to_voice_p50_ms)}
          detail={
            data.voice.replies
              ? "Typical (median); 95% within " + formatMs(data.voice.voice_to_voice_p95_ms)
              : "No voice replies yet"
          }
        />
        <Stat
          label="Phone calls"
          value={formatCount(data.calls.total)}
          detail={data.calls.total ? data.calls.minutes + " min, " + formatPercent(data.calls.answer_rate) + " answered" : "No calls yet"}
        />
        <Stat
          label="Estimated cost"
          value={money(data.cost.total)}
          detail={unpriced.length ? "Some usage has no price yet" : "All usage priced"}
        />
      </div>

      {unpriced.length ? (
        <div role="status" className="flex items-start gap-2 rounded-md border border-border bg-surface-2 px-3 py-2 text-[13px]">
          <Info className="mt-0.5 size-4 shrink-0 text-muted" aria-hidden />
          <span>
            {"Not included in the cost: " + unpriced.join(", ") + ". Set prices on the "}
            <Link href="/providers" className="underline">
              Providers
            </Link>
            {" page (0 for free or self-hosted services)."}
          </span>
        </div>
      ) : null}

      <div className="grid gap-6 xl:grid-cols-2">
        <Card>
          <CardHeader title="Conversations per day" />
          <div className="p-4">
            <BarChart
              title="Conversations per day by channel"
              data={daily}
              series={CHANNELS.map(({ key, label, color }) => ({ key, label, color }))}
              formatValue={(v) => formatCount(Math.round(v))}
              emptyText="No conversations in this period"
            />
          </div>
        </Card>
        <Card>
          <CardHeader title="Estimated cost per day" description={"Priced usage only, in " + currency} />
          <div className="p-4">
            <BarChart
              title="Estimated cost per day"
              data={costDaily}
              series={[{ key: "cost", label: "Cost", color: "var(--series-1)" }]}
              formatValue={money}
              emptyText="No priced usage in this period"
            />
          </div>
        </Card>
      </div>

      <div className="grid gap-6 xl:grid-cols-2">
        <Card>
          <CardHeader title="Response times" description="Median per reply; voice includes the pause before the agent answers." />
          <Table>
            <tbody>
              <LatencyRow label="Voice: you stop talking to agent speaks" value={data.voice.voice_to_voice_p50_ms} p95={data.voice.voice_to_voice_p95_ms} />
              <LatencyRow label="Voice: speech-to-text" value={data.voice.stt_p50_ms} />
              <LatencyRow label="Voice: model first word" value={data.voice.llm_p50_ms} />
              <LatencyRow label="Voice: first audio after the first word" value={data.voice.tts_p50_ms} />
              <LatencyRow label="Text chat: first word" value={data.chat.first_word_p50_ms} p95={data.chat.first_word_p95_ms} />
              <tr>
                <Td className="text-muted">Voice replies cut off by the caller</Td>
                <Td className="text-right tabular-nums">{formatPercent(data.voice.interrupted_rate)}</Td>
              </tr>
              <tr>
                <Td className="text-muted">Text replies that failed</Td>
                <Td className="text-right tabular-nums">{data.chat.errors + " of " + data.chat.replies}</Td>
              </tr>
            </tbody>
          </Table>
        </Card>
        <Card>
          <CardHeader title="Tools" description={data.tools.calls ? data.tools.calls + " calls, " + formatPercent(data.tools.error_rate) + " failed" : "No tool calls in this period"} />
          {data.tools.functions.length ? (
            <Table>
              <thead>
                <tr>
                  <Th>Function</Th>
                  <Th className="text-right">Calls</Th>
                  <Th className="text-right">Failed</Th>
                  <Th className="text-right">Typical</Th>
                  <Th className="text-right">Slowest 5%</Th>
                </tr>
              </thead>
              <tbody>
                {data.tools.functions.map((f) => (
                  <tr key={f.name}>
                    <Td className="font-mono text-[12px]">{f.name}</Td>
                    <Td className="text-right tabular-nums">{f.calls}</Td>
                    <Td className="text-right tabular-nums">{f.errors}</Td>
                    <Td className="text-right tabular-nums">{formatMs(f.p50_ms)}</Td>
                    <Td className="text-right tabular-nums">{formatMs(f.p95_ms)}</Td>
                  </tr>
                ))}
              </tbody>
            </Table>
          ) : null}
        </Card>
      </div>

      <Card>
        <CardHeader title="Usage and cost by provider" description="Tokens, audio and phone minutes recorded for every conversation." />
        {data.usage.length ? (
          <Table>
            <thead>
              <tr>
                <Th>Service</Th>
                <Th>Provider</Th>
                <Th>Amount</Th>
                <Th className="text-right">Cost</Th>
              </tr>
            </thead>
            <tbody>
              {data.usage.map((u) => (
                <tr key={[u.credential_id, u.provider, u.kind, u.model].join("|")}>
                  <Td>{KIND_LABEL[u.kind] ?? u.kind}</Td>
                  <Td>
                    <span className="block">{u.credential_label ?? u.provider}</span>
                    {u.model ? <span className="block font-mono text-[11px] text-muted">{u.model}</span> : null}
                  </Td>
                  <Td className="tabular-nums">
                    {usageAmount(u)}
                    {u.estimated ? <Badge className="ml-2">Estimated</Badge> : null}
                  </Td>
                  <Td className="text-right tabular-nums">{u.cost === null ? <span className="text-muted">No price</span> : money(u.cost)}</Td>
                </tr>
              ))}
            </tbody>
          </Table>
        ) : (
          <p className="px-5 py-6 text-[13px] text-muted">No usage in this period.</p>
        )}
      </Card>

      <Card>
        <CardHeader title="Agents" />
        {data.agents.length ? (
          <Table>
            <thead>
              <tr>
                <Th>Agent</Th>
                <Th className="text-right">Conversations</Th>
                <Th className="text-right">Voice response</Th>
                <Th className="text-right">Estimated cost</Th>
              </tr>
            </thead>
            <tbody>
              {data.agents.map((a) => (
                <tr key={a.agent_id}>
                  <Td>
                    <Link href={"/agents/" + a.agent_id} className="hover:underline">
                      {a.name}
                    </Link>
                  </Td>
                  <Td className="text-right tabular-nums">{a.conversations}</Td>
                  <Td className="text-right tabular-nums">{formatMs(a.voice_to_voice_p50_ms)}</Td>
                  <Td className="text-right tabular-nums">
                    {money(a.cost)}
                    {a.cost_complete ? "" : " +"}
                  </Td>
                </tr>
              ))}
            </tbody>
          </Table>
        ) : (
          <p className="px-5 py-6 text-[13px] text-muted">No conversations in this period.</p>
        )}
      </Card>
    </div>
  );
}

function LatencyRow({ label, value, p95 }: { label: string; value: number | null; p95?: number | null }) {
  return (
    <tr>
      <Td className="text-muted">{label}</Td>
      <Td className="text-right tabular-nums">
        {formatMs(value)}
        {p95 !== undefined && p95 !== null ? <span className="ml-2 text-[12px] text-subtle">{"95%: " + formatMs(p95)}</span> : null}
      </Td>
    </tr>
  );
}
