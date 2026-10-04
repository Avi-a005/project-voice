"use client";

import { Check, Copy, UserPlus } from "lucide-react";
import { useRouter } from "next/navigation";
import { useState, type FormEvent } from "react";

import { ErrorAlert, NoticeAlert } from "@/components/ui/alert";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardHeader } from "@/components/ui/card";
import { Dialog, DialogContent, DialogTrigger } from "@/components/ui/dialog";
import { Field } from "@/components/ui/field";
import { Input, Select } from "@/components/ui/input";
import { Spinner } from "@/components/ui/spinner";
import { Table, Td, Th } from "@/components/ui/table";
import { useInvitations, useInvite, useResendInvitation, useRevokeInvitation } from "@/lib/account-queries";
import type { InvitationIssued, Member, Role } from "@/lib/api/client";
import { errorMessage } from "@/lib/api/errors";
import { useChangeRole, useMe, useMembers, useRemoveMember } from "@/lib/queries";
import { ROLE_DESCRIPTIONS, ROLES, atLeast } from "@/lib/roles";
import { formatDateTime } from "@/lib/utils";
import { useActiveWorkspace } from "@/lib/workspace-context";

/** Roles the current user may assign (mirrors API rules). */
function assignableRoles(actor: Role): Role[] {
  return ROLES.filter((r) => (r === "owner" ? actor === "owner" : atLeast(actor, r)));
}

export default function MembersPage() {
  const { current } = useActiveWorkspace();
  const members = useMembers();
  const canManage = atLeast(current.role, "admin");

  return (
    <div className="flex flex-col gap-6">
    <Card>
      <CardHeader
        title="Members"
        description="People with access to this workspace."
        actions={canManage ? <InviteDialog actorRole={current.role} /> : null}
      />
      {members.isPending ? (
        <div className="grid place-items-center py-10 text-muted">
          <Spinner />
        </div>
      ) : members.isError ? (
        <div className="p-5">
          <ErrorAlert>{errorMessage(members.error)}</ErrorAlert>
        </div>
      ) : (
        <Table>
          <thead>
            <tr>
              <Th>Member</Th>
              <Th>Role</Th>
              <Th>Joined</Th>
              <Th className="text-right">
                <span className="sr-only">Actions</span>
              </Th>
            </tr>
          </thead>
          <tbody>
            {members.data.map((m) => (
              <MemberRow key={m.user_id} member={m} actorRole={current.role} />
            ))}
          </tbody>
        </Table>
      )}
    </Card>
    {canManage ? <InvitationsCard /> : null}
    </div>
  );
}

function MemberRow({ member, actorRole }: { member: Member; actorRole: Role }) {
  const router = useRouter();
  const me = useMe();
  const changeRole = useChangeRole();
  const remove = useRemoveMember();
  const isSelf = me.data?.user?.id === member.user_id;
  const canManage =
    !isSelf && atLeast(actorRole, "admin") && (member.role !== "owner" || actorRole === "owner");
  const error = changeRole.error ?? remove.error;

  async function onRemove() {
    const verb = isSelf ? "Leave this workspace?" : "Remove " + member.display_name + "?";
    if (!window.confirm(verb)) return;
    const ok = await remove.mutateAsync(member.user_id).then(() => true, () => false);
    if (ok && isSelf) router.replace("/");
  }

  return (
    <tr>
      <Td>
        <p className="font-medium">
          {member.display_name} {isSelf ? <Badge>You</Badge> : null}
        </p>
        <p className="text-[12px] text-muted">{member.email}</p>
        {error ? <p className="mt-1 text-[12px] text-danger">{errorMessage(error)}</p> : null}
      </Td>
      <Td>
        {canManage ? (
          <Select
            aria-label={"Role for " + member.display_name}
            value={member.role}
            disabled={changeRole.isPending}
            onChange={(e) =>
              changeRole.mutate({ userId: member.user_id, role: e.target.value as Role })
            }
            className="h-8 capitalize"
          >
            {assignableRoles(actorRole).map((r) => (
              <option key={r} value={r}>
                {r}
              </option>
            ))}
          </Select>
        ) : (
          <Badge tone={member.role === "owner" ? "signal" : "neutral"}>{member.role}</Badge>
        )}
      </Td>
      <Td className="text-muted">{formatDateTime(member.joined_at)}</Td>
      <Td className="text-right">
        {canManage || isSelf ? (
          <Button variant="ghost" size="sm" onClick={onRemove} loading={remove.isPending}>
            {isSelf ? "Leave" : "Remove"}
          </Button>
        ) : null}
      </Td>
    </tr>
  );
}

function InviteDialog({ actorRole }: { actorRole: Role }) {
  const [open, setOpen] = useState(false);
  const [email, setEmail] = useState("");
  const [role, setRole] = useState<Role>("member");
  const [issued, setIssued] = useState<InvitationIssued | null>(null);
  const invite = useInvite();

  async function onSubmit(e: FormEvent) {
    e.preventDefault();
    const result = await invite.mutateAsync({ email: email.trim(), role }).catch(() => null);
    if (result) {
      setEmail("");
      setIssued(result);
    }
  }

  return (
    <Dialog
      open={open}
      onOpenChange={(o) => {
        setOpen(o);
        if (!o) {
          invite.reset();
          setIssued(null);
        }
      }}
    >
      <DialogTrigger asChild>
        <Button>
          <UserPlus /> Invite
        </Button>
      </DialogTrigger>
      <DialogContent
        title={issued ? "Invitation created" : "Invite someone"}
        description={
          issued
            ? undefined
            : "They get a link to join this workspace. New people create an account from the link."
        }
      >
        {issued ? (
          <InvitationLink invitation={issued} onDone={() => setOpen(false)} />
        ) : (
          <form onSubmit={onSubmit} className="flex flex-col gap-4">
            {invite.error ? <ErrorAlert>{errorMessage(invite.error)}</ErrorAlert> : null}
            <Field label="Email" htmlFor="invite-email">
              <Input
                id="invite-email"
                type="email"
                required
                autoFocus
                value={email}
                onChange={(e) => setEmail(e.target.value)}
              />
            </Field>
            <Field label="Role" htmlFor="invite-role" hint={ROLE_DESCRIPTIONS[role]}>
              <Select
                id="invite-role"
                value={role}
                onChange={(e) => setRole(e.target.value as Role)}
                className="capitalize"
              >
                {assignableRoles(actorRole).map((r) => (
                  <option key={r} value={r}>
                    {r}
                  </option>
                ))}
              </Select>
            </Field>
            <Button type="submit" loading={invite.isPending} disabled={!email.trim()}>
              Send invitation
            </Button>
          </form>
        )}
      </DialogContent>
    </Dialog>
  );
}

/** The link of a new invitation, with what happened to the email. */
function InvitationLink({ invitation, onDone }: { invitation: InvitationIssued; onDone: () => void }) {
  const [copied, setCopied] = useState(false);
  return (
    <div className="flex flex-col gap-4">
      {invitation.email_sent_at ? (
        <NoticeAlert>{"Emailed to " + invitation.email + "."}</NoticeAlert>
      ) : (
        <ErrorAlert>
          {"Not emailed: " +
            (invitation.email_error ?? "email is not set up.") +
            " Send the link to " +
            invitation.email +
            " yourself."}
        </ErrorAlert>
      )}
      <Field label="Invitation link" htmlFor="invite-link" hint="Works once, for the invited email only.">
        <div className="flex gap-2">
          <Input id="invite-link" readOnly value={invitation.url} className="font-mono text-[12px]" />
          <Button
            variant="secondary"
            size="icon"
            aria-label="Copy invitation link"
            onClick={() =>
              navigator.clipboard.writeText(invitation.url).then(
                () => setCopied(true),
                () => setCopied(false),
              )
            }
          >
            {copied ? <Check className="text-success" /> : <Copy />}
          </Button>
        </div>
      </Field>
      <Button onClick={onDone}>Done</Button>
    </div>
  );
}

function InvitationsCard() {
  const invitations = useInvitations(true);
  const resend = useResendInvitation();
  const revoke = useRevokeInvitation();
  const [resent, setResent] = useState<InvitationIssued | null>(null);
  if (!invitations.data?.length && !invitations.isError && !resent) return null;
  const error = resend.error ?? revoke.error ?? invitations.error;
  return (
    <Card>
      <CardHeader title="Open invitations" description="People who have not accepted yet." />
      {error ? (
        <div className="px-5 pt-4">
          <ErrorAlert>{errorMessage(error)}</ErrorAlert>
        </div>
      ) : null}
      {resent ? (
        <div className="p-5">
          <InvitationLink invitation={resent} onDone={() => setResent(null)} />
        </div>
      ) : null}
      <Table aria-label="Open invitations">
        <thead>
          <tr>
            <Th>Email</Th>
            <Th>Role</Th>
            <Th>Expires</Th>
            <Th className="text-right">
              <span className="sr-only">Actions</span>
            </Th>
          </tr>
        </thead>
        <tbody>
          {(invitations.data ?? []).map((inv) => (
            <tr key={inv.id}>
              <Td>
                <p className="font-medium">{inv.email}</p>
                <p className="text-[12px] text-muted">
                  {inv.email_sent_at ? "Emailed " + formatDateTime(inv.email_sent_at) : "Not emailed: share the link"}
                </p>
              </Td>
              <Td>
                <Badge>{inv.role}</Badge>
              </Td>
              <Td className="text-muted">{formatDateTime(inv.expires_at)}</Td>
              <Td className="text-right">
                <Button
                  variant="ghost"
                  size="sm"
                  disabled={resend.isPending}
                  onClick={async () => {
                    const result = await resend.mutateAsync(inv.id).catch(() => null);
                    if (result) setResent(result);
                  }}
                >
                  Resend
                </Button>
                <Button
                  variant="ghost"
                  size="sm"
                  disabled={revoke.isPending}
                  onClick={() => {
                    if (window.confirm("Revoke the invitation for " + inv.email + "?")) revoke.mutate(inv.id);
                  }}
                >
                  Revoke
                </Button>
              </Td>
            </tr>
          ))}
        </tbody>
      </Table>
    </Card>
  );
}
