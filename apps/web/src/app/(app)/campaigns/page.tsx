"use client";

import { ChevronRight, Megaphone } from "lucide-react";
import Link from "next/link";

import { PageHeader } from "@/components/page-header";
import { CreateCampaignDialog } from "@/components/phone/create-campaign-dialog";
import { ErrorAlert } from "@/components/ui/alert";
import { Badge } from "@/components/ui/badge";
import { Card } from "@/components/ui/card";
import { EmptyState } from "@/components/ui/empty-state";
import { Spinner } from "@/components/ui/spinner";
import { errorMessage } from "@/lib/api/errors";
import { CAMPAIGN_STATUS } from "@/lib/phone";
import { useCampaigns } from "@/lib/phone-queries";
import { atLeast } from "@/lib/roles";
import { useActiveWorkspace } from "@/lib/workspace-context";

export default function CampaignsPage() {
  const { current } = useActiveWorkspace();
  const campaigns = useCampaigns();
  const canManage = atLeast(current.role, "admin");
  return (
    <>
      <PageHeader
        title="Campaigns"
        description="Outbound calling: an agent works through a list of contacts, with retries and calling hours."
        actions={canManage ? <CreateCampaignDialog /> : null}
      />
      <Card>
        {campaigns.isPending ? (
          <div className="grid place-items-center py-12 text-muted">
            <Spinner />
          </div>
        ) : campaigns.isError ? (
          <div className="p-5">
            <ErrorAlert>{errorMessage(campaigns.error)}</ErrorAlert>
          </div>
        ) : campaigns.data.length === 0 ? (
          <EmptyState
            icon={Megaphone}
            title="No campaigns yet"
            description={canManage ? "Create a campaign, add contacts, then start calling." : "An admin needs to create a campaign."}
            action={canManage ? <CreateCampaignDialog /> : undefined}
          />
        ) : (
          <ul>
            {campaigns.data.map((c) => {
              const status = CAMPAIGN_STATUS[c.status] ?? { label: c.status, tone: "neutral" as const };
              const total = c.contacts.pending + c.contacts.calling + c.contacts.done + c.contacts.failed + c.contacts.canceled;
              return (
                <li key={c.id} className="border-b border-border last:border-b-0">
                  <Link href={"/campaigns/" + c.id} className="flex items-center gap-4 px-5 py-4 hover:bg-surface-2">
                    <Megaphone className="size-4 text-muted" aria-hidden />
                    <span className="min-w-0 flex-1 font-medium">{c.name}</span>
                    <span className="text-[12px] text-muted">
                      {c.contacts.done + " of " + total + " reached"}
                      {c.contacts.failed ? ", " + c.contacts.failed + " not reached" : ""}
                    </span>
                    <Badge tone={status.tone}>{status.label}</Badge>
                    <ChevronRight className="size-4 text-subtle" aria-hidden />
                  </Link>
                </li>
              );
            })}
          </ul>
        )}
      </Card>
    </>
  );
}
