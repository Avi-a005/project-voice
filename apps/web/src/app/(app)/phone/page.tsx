"use client";

import { AlertTriangle } from "lucide-react";

import { PageHeader } from "@/components/page-header";
import { AddNumberDialog } from "@/components/phone/add-number-dialog";
import { CallDialog } from "@/components/phone/call-dialog";
import { CallsTable } from "@/components/phone/calls-table";
import { NumbersList } from "@/components/phone/numbers-list";
import { ErrorAlert } from "@/components/ui/alert";
import { Card, CardHeader } from "@/components/ui/card";
import { Spinner } from "@/components/ui/spinner";
import { errorMessage } from "@/lib/api/errors";
import { useCalls, usePhoneNumbers, useTelephonySetup } from "@/lib/phone-queries";
import { atLeast } from "@/lib/roles";
import { useActiveWorkspace } from "@/lib/workspace-context";

function Loading() {
  return (
    <div className="grid place-items-center py-12 text-muted">
      <Spinner />
    </div>
  );
}

export default function PhonePage() {
  const { current } = useActiveWorkspace();
  const numbers = usePhoneNumbers();
  const calls = useCalls();
  const setup = useTelephonySetup();
  const canManage = atLeast(current.role, "admin");
  const canCall = atLeast(current.role, "member");

  return (
    <>
      <PageHeader
        title="Phone"
        description="Phone numbers your agents answer, and calls they make."
        actions={
          <div className="flex gap-2">
            {canCall ? <CallDialog numbers={numbers.data ?? []} /> : null}
            {canManage ? <AddNumberDialog /> : null}
          </div>
        }
      />
      {setup.data && !setup.data.reachable ? (
        <div
          role="status"
          className="mb-4 flex items-start gap-2 rounded-md border border-border bg-surface-2 px-3 py-2 text-[13px]"
        >
          <AlertTriangle className="mt-0.5 size-4 shrink-0 text-muted" aria-hidden />
          <div>
            <span className="font-medium">{"Phone providers cannot reach " + setup.data.public_url + ". "}</span>
            <span className="text-muted">{setup.data.message}</span>
          </div>
        </div>
      ) : null}
      <Card className="mb-6">
        <CardHeader title="Numbers" />
        {numbers.isPending ? (
          <Loading />
        ) : numbers.isError ? (
          <div className="p-5">
            <ErrorAlert>{errorMessage(numbers.error)}</ErrorAlert>
          </div>
        ) : (
          <NumbersList numbers={numbers.data} canManage={canManage} />
        )}
      </Card>
      <Card>
        <CardHeader title="Recent calls" />
        {calls.isPending ? (
          <Loading />
        ) : calls.isError ? (
          <div className="p-5">
            <ErrorAlert>{errorMessage(calls.error)}</ErrorAlert>
          </div>
        ) : (
          <CallsTable calls={calls.data} canCall={canCall} />
        )}
      </Card>
    </>
  );
}
