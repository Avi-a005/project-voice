"use client";

import { useQuery } from "@tanstack/react-query";
import { useState } from "react";

import { Card, CardHeader } from "@/components/ui/card";
import { Select } from "@/components/ui/input";
import { Table, Td, Th } from "@/components/ui/table";
import { api, unwrap } from "@/lib/api/client";
import type { Workflow } from "@/lib/workflow";
import { useActiveWorkspace } from "@/lib/workspace-context";

function nodeLabel(graph: Workflow, id: string): string {
  const node = graph.nodes.find((n) => n.id === id);
  return node ? node.name || node.type : "(deleted step)";
}

function edgeLabel(graph: Workflow, id: string): string {
  const edge = graph.edges.find((e) => e.id === id);
  if (!edge) return "(deleted exit)";
  return nodeLabel(graph, edge.source) + " → " + nodeLabel(graph, edge.target) + (edge.label ? " (" + edge.label + ")" : "");
}

/** How recent conversations moved through the workflow, step by step. */
export function WorkflowInsights({ agentId, graph }: { agentId: string; graph: Workflow }) {
  const { workspaceId } = useActiveWorkspace();
  const [days, setDays] = useState(30);
  const report = useQuery({
    queryKey: ["workflow-insights", workspaceId, agentId, days],
    queryFn: () =>
      unwrap(
        api.GET("/v1/agents/{agent_id}/workflow/insights", {
          params: { path: { agent_id: agentId }, query: { days } },
        }),
      ),
    staleTime: 0,
  });
  const data = report.data;
  return (
    <Card>
      <CardHeader
        title="How conversations went"
        description={
          data
            ? data.conversations +
              " conversations used the workflow, " +
              data.ended +
              " reached an end step."
            : "Steps reached and exits taken in recent conversations."
        }
        actions={
          <Select aria-label="Period" className="h-8 w-36" value={days} onChange={(e) => setDays(Number(e.target.value))}>
            <option value={7}>Last 7 days</option>
            <option value={30}>Last 30 days</option>
            <option value={90}>Last 90 days</option>
          </Select>
        }
      />
      {data && data.conversations > 0 ? (
        <div className="flex flex-col gap-4 pb-4">
          <Table aria-label="Steps">
            <thead>
              <tr>
                <Th>Step</Th>
                <Th className="text-right">Reached</Th>
                <Th className="text-right">Stopped here</Th>
                <Th className="text-right">Ended here</Th>
                <Th className="text-right">Problems</Th>
              </tr>
            </thead>
            <tbody>
              {[...data.nodes]
                .sort((a, b) => b.reached - a.reached)
                .map((n) => (
                  <tr key={n.node_id}>
                    <Td>{nodeLabel(graph, n.node_id)}</Td>
                    <Td className="text-right tabular-nums">
                      {n.reached + (n.entries > n.reached ? " (" + n.entries + " visits)" : "")}
                    </Td>
                    <Td className="text-right tabular-nums">{n.stopped_here || "-"}</Td>
                    <Td className="text-right tabular-nums">{n.ended_here || "-"}</Td>
                    <Td className="text-right tabular-nums text-danger">{n.errors + n.tool_failures || ""}</Td>
                  </tr>
                ))}
            </tbody>
          </Table>
          {data.edges.length ? (
            <Table aria-label="Exits taken">
              <thead>
                <tr>
                  <Th>Exit</Th>
                  <Th className="text-right">Taken</Th>
                </tr>
              </thead>
              <tbody>
                {data.edges.map((e) => (
                  <tr key={e.edge_id}>
                    <Td>{edgeLabel(graph, e.edge_id)}</Td>
                    <Td className="text-right tabular-nums">{e.taken}</Td>
                  </tr>
                ))}
              </tbody>
            </Table>
          ) : null}
          {data.errors.length ? (
            <ul className="px-5 text-[12px] text-danger">
              {data.errors.map((e) => (
                <li key={e.message}>{e.count + " × " + e.message}</li>
              ))}
            </ul>
          ) : null}
        </div>
      ) : (
        <p className="px-5 pb-4 text-[13px] text-muted">
          {report.isPending ? "Loading..." : "No conversations used the workflow in this period."}
        </p>
      )}
    </Card>
  );
}
