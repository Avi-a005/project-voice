import type { Metadata } from "next";

import { InvitationAccept } from "@/components/auth/invitation-accept";

export const metadata: Metadata = { title: "Invitation" };

export default async function InvitePage({ params }: { params: Promise<{ token: string }> }) {
  const { token } = await params;
  return <InvitationAccept token={token} />;
}
