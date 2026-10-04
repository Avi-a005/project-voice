"use client";

import { KeyRound, Users } from "lucide-react";
import Link from "next/link";
import { useSyncExternalStore } from "react";

import { PageHeader } from "@/components/page-header";
import { Button } from "@/components/ui/button";
import { Card, CardBody, CardHeader } from "@/components/ui/card";
import { Spinner } from "@/components/ui/spinner";
import { useWorkspace } from "@/lib/queries";
import { atLeast } from "@/lib/roles";
import { formatDateTime } from "@/lib/utils";
import { useActiveWorkspace } from "@/lib/workspace-context";

const subscribeNoop = () => () => {};

function useOrigin(): string {
  return useSyncExternalStore(
    subscribeNoop,
    () => window.location.origin,
    () => "",
  );
}

export default function OverviewPage() {
  const { current } = useActiveWorkspace();
  const workspace = useWorkspace();
  const origin = useOrigin();
  const canManageKeys = atLeast(current.role, "admin");

  return (
    <>
      <PageHeader title={current.name} description="Workspace overview" />

      <div className="grid gap-4 sm:grid-cols-3">
        <Stat label="Members" value={workspace.data?.member_count} />
        <Stat label="Your role" value={current.role} capitalize />
        <Stat label="Created" value={workspace.data ? formatDateTime(workspace.data.created_at) : undefined} />
      </div>

      <Card className="mt-6">
        <CardHeader
          title="Connect with the API"
          description="Authenticate requests with a workspace API key. Keys are bound to this workspace."
          actions={
            canManageKeys ? (
              <Button variant="secondary" asChild>
                <Link href="/settings/api-keys">
                  <KeyRound /> Manage keys
                </Link>
              </Button>
            ) : null
          }
        />
        <CardBody>
          <pre className="overflow-x-auto rounded-md border border-border bg-surface-2 p-3 font-mono text-[12px] leading-relaxed">
            <code>
              {"curl " + (origin || "https://your-host") + "/api/v1/auth/me \\\n"}
              {'  -H "Authorization: Bearer $PV_API_KEY"'}
            </code>
          </pre>
          <p className="mt-3 text-[13px] text-muted">
            Interactive API reference is served by the API at <code className="font-mono">/docs</code>{" "}
            in development.
          </p>
        </CardBody>
      </Card>

      <Card className="mt-6">
        <CardHeader title="Team" description="Workspace members and their roles." />
        <CardBody className="flex items-center justify-between gap-4">
          <p className="text-[13px] text-muted">
            Add teammates who already have an account, and assign viewer, member, admin or owner
            access.
          </p>
          <Button variant="secondary" asChild>
            <Link href="/settings/members">
              <Users /> Members
            </Link>
          </Button>
        </CardBody>
      </Card>
    </>
  );
}

function Stat({
  label,
  value,
  capitalize,
}: {
  label: string;
  value: string | number | undefined;
  capitalize?: boolean;
}) {
  return (
    <Card className="px-5 py-4">
      <p className="text-[11px] font-semibold uppercase tracking-wide text-subtle">{label}</p>
      <p className={"mt-1.5 text-lg font-semibold " + (capitalize ? "capitalize" : "")}>
        {value === undefined ? <Spinner className="text-muted" /> : value}
      </p>
    </Card>
  );
}
