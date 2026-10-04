"use client";

import { Laptop, LogOut, ShieldCheck } from "lucide-react";
import QRCode from "qrcode";
import { useEffect, useState, type FormEvent } from "react";

import { KeyReveal } from "@/components/api-keys/key-reveal";
import { PageHeader } from "@/components/page-header";
import { ErrorAlert, NoticeAlert } from "@/components/ui/alert";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardBody, CardHeader } from "@/components/ui/card";
import { Dialog, DialogContent, DialogTrigger } from "@/components/ui/dialog";
import { Field } from "@/components/ui/field";
import { Input } from "@/components/ui/input";
import { Spinner } from "@/components/ui/spinner";
import { Table, Td, Th } from "@/components/ui/table";
import {
  useChangePassword,
  useMfaDisable,
  useMfaEnable,
  useMfaSetup,
  useRecoveryCodes,
  useRevokeOtherSessions,
  useRevokeSession,
  useSessions,
  useUpdateAccount,
} from "@/lib/account-queries";
import type { AuthSessionInfo } from "@/lib/api/client";
import { errorMessage } from "@/lib/api/errors";
import { useMe } from "@/lib/queries";
import { formatDateTime } from "@/lib/utils";

export default function AccountPage() {
  const me = useMe();
  const user = me.data?.user;
  if (!user) return null;
  return (
    <>
      <PageHeader title="Your account" description={"Signed in as " + user.email} />
      <div className="flex flex-col gap-6">
        <ProfileCard key={user.display_name} name={user.display_name} email={user.email} />
        <PasswordCard hasPassword={user.has_password ?? true} ssoLinked={user.sso_linked ?? false} />
        <TwoFactorCard enabled={user.mfa_enabled ?? false} hasPassword={user.has_password ?? true} />
        <SessionsCard />
      </div>
    </>
  );
}

function ProfileCard({ name: initial, email }: { name: string; email: string }) {
  const [name, setName] = useState(initial);
  const update = useUpdateAccount();
  const dirty = name.trim() !== initial && name.trim().length > 0;
  return (
    <Card>
      <CardHeader title="Profile" description="How you appear to other members." />
      <CardBody>
        <form
          className="flex flex-col gap-4"
          onSubmit={(e) => {
            e.preventDefault();
            update.mutate(name.trim());
          }}
        >
          {update.error ? <ErrorAlert>{errorMessage(update.error)}</ErrorAlert> : null}
          <Field label="Name" htmlFor="account-name">
            <Input id="account-name" value={name} maxLength={120} onChange={(e) => setName(e.target.value)} className="max-w-sm" />
          </Field>
          <Field label="Email" htmlFor="account-email" hint="Your email identifies your account and cannot be changed here.">
            <Input id="account-email" value={email} readOnly className="max-w-sm" />
          </Field>
          <div>
            <Button type="submit" disabled={!dirty} loading={update.isPending}>
              Save
            </Button>
          </div>
        </form>
      </CardBody>
    </Card>
  );
}

function PasswordCard({ hasPassword, ssoLinked }: { hasPassword: boolean; ssoLinked: boolean }) {
  const [current, setCurrent] = useState("");
  const [next, setNext] = useState("");
  const change = useChangePassword();
  const [done, setDone] = useState<string | null>(null);

  async function onSubmit(e: FormEvent) {
    e.preventDefault();
    setDone(null);
    const result = await change
      .mutateAsync({ current_password: hasPassword ? current : null, new_password: next })
      .catch(() => null);
    if (result) {
      setCurrent("");
      setNext("");
      setDone(
        "Password saved." +
          (result.other_sessions_signed_out
            ? " " + result.other_sessions_signed_out + " other session(s) were signed out."
            : ""),
      );
    }
  }

  return (
    <Card>
      <CardHeader
        title="Password"
        description={
          hasPassword
            ? "Changing it signs out your other sessions."
            : "You sign in with single sign-on. Set a password to also sign in with email and password."
        }
      />
      <CardBody>
        <form onSubmit={onSubmit} className="flex flex-col gap-4">
          {change.error ? <ErrorAlert>{errorMessage(change.error)}</ErrorAlert> : null}
          {done ? <NoticeAlert>{done}</NoticeAlert> : null}
          {hasPassword ? (
            <Field label="Current password" htmlFor="current-password">
              <Input
                id="current-password"
                type="password"
                autoComplete="current-password"
                value={current}
                onChange={(e) => setCurrent(e.target.value)}
                className="max-w-sm"
              />
            </Field>
          ) : null}
          <Field label="New password" htmlFor="new-password" hint="At least 12 characters.">
            <Input
              id="new-password"
              type="password"
              autoComplete="new-password"
              value={next}
              maxLength={128}
              onChange={(e) => setNext(e.target.value)}
              className="max-w-sm"
            />
          </Field>
          <div className="flex items-center gap-3">
            <Button type="submit" loading={change.isPending} disabled={next.length < 12 || (hasPassword && !current)}>
              {hasPassword ? "Change password" : "Set password"}
            </Button>
            {ssoLinked ? <Badge>Linked to single sign-on</Badge> : null}
          </div>
        </form>
      </CardBody>
    </Card>
  );
}

function TwoFactorCard({ enabled, hasPassword }: { enabled: boolean; hasPassword: boolean }) {
  // Kept here: turning two-factor on refreshes the account, which swaps the panels below.
  const [codes, setCodes] = useState<string[] | null>(null);
  return (
    <Card>
      <CardHeader
        title="Two-factor sign-in"
        description="After your password, enter a code from an authenticator app (Aegis, Google Authenticator, 1Password, Bitwarden...)."
        actions={
          enabled ? (
            <Badge tone="success">
              <ShieldCheck className="size-3.5" aria-hidden /> On
            </Badge>
          ) : (
            <Badge>Off</Badge>
          )
        }
      />
      <CardBody>
        {codes ? (
          <RecoveryCodes codes={codes} onDone={() => setCodes(null)} />
        ) : enabled ? (
          <MfaManage hasPassword={hasPassword} onCodes={setCodes} />
        ) : (
          <MfaEnrol onCodes={setCodes} />
        )}
      </CardBody>
    </Card>
  );
}

function RecoveryCodes({ codes, onDone }: { codes: string[]; onDone: () => void }) {
  return (
    <div className="flex flex-col gap-3">
      <NoticeAlert>
        Save these recovery codes somewhere safe. Each one signs you in once if you lose your phone. They are not shown again.
      </NoticeAlert>
      <KeyReveal secret={codes.join("\n")} onDone={onDone} noun="recovery codes" copyLabel="Copy recovery codes" />
    </div>
  );
}

function MfaEnrol({ onCodes }: { onCodes: (codes: string[]) => void }) {
  const setup = useMfaSetup();
  const enable = useMfaEnable();
  const [qr, setQr] = useState<string | null>(null);
  const [code, setCode] = useState("");

  useEffect(() => {
    if (!setup.data) return;
    let cancelled = false;
    QRCode.toDataURL(setup.data.otpauth_uri, { margin: 1, width: 180 })
      .then((url) => {
        if (!cancelled) setQr(url);
      })
      .catch(() => setQr(null));
    return () => {
      cancelled = true;
    };
  }, [setup.data]);

  if (!setup.data) {
    return (
      <div className="flex flex-col gap-3">
        {setup.error ? <ErrorAlert>{errorMessage(setup.error)}</ErrorAlert> : null}
        <div>
          <Button onClick={() => setup.mutate()} loading={setup.isPending}>
            Set up two-factor sign-in
          </Button>
        </div>
      </div>
    );
  }
  return (
    <form
      className="flex flex-col gap-4"
      onSubmit={async (e) => {
        e.preventDefault();
        const result = await enable.mutateAsync(code.trim()).catch(() => null);
        if (result) onCodes(result.recovery_codes);
      }}
    >
      <p className="text-[13px]">1. Scan this QR code with your authenticator app, or type the key.</p>
      <div className="flex flex-wrap items-center gap-4">
        {qr ? (
          // eslint-disable-next-line @next/next/no-img-element -- data URL generated in the browser
          <img src={qr} alt="QR code for your authenticator app" width={180} height={180} className="rounded-md border border-border bg-white" />
        ) : (
          <Spinner />
        )}
        <code data-testid="mfa-secret" className="select-all break-all rounded-md border border-border bg-surface-2 px-3 py-2 font-mono text-[12px]">
          {setup.data.secret}
        </code>
      </div>
      <p className="text-[13px]">2. Enter the 6-digit code the app shows.</p>
      {enable.error ? <ErrorAlert>{errorMessage(enable.error)}</ErrorAlert> : null}
      <Field label="Code" htmlFor="mfa-enable-code">
        <Input
          id="mfa-enable-code"
          inputMode="numeric"
          autoComplete="one-time-code"
          maxLength={7}
          value={code}
          onChange={(e) => setCode(e.target.value)}
          className="max-w-[10rem] font-mono tracking-widest"
        />
      </Field>
      <div>
        <Button type="submit" loading={enable.isPending} disabled={code.trim().length < 6}>
          Turn on
        </Button>
      </div>
    </form>
  );
}

function MfaManage({ hasPassword, onCodes }: { hasPassword: boolean; onCodes: (codes: string[]) => void }) {
  const regenerate = useRecoveryCodes();
  const [code, setCode] = useState("");
  return (
    <div className="flex flex-col gap-4">
      <form
        className="flex flex-wrap items-end gap-3"
        onSubmit={async (e) => {
          e.preventDefault();
          const result = await regenerate.mutateAsync(code.trim()).catch(() => null);
          if (result) {
            setCode("");
            onCodes(result.recovery_codes);
          }
        }}
      >
        <Field label="Code from your app" htmlFor="mfa-regen-code">
          <Input
            id="mfa-regen-code"
            inputMode="numeric"
            maxLength={7}
            value={code}
            onChange={(e) => setCode(e.target.value)}
            className="w-40 font-mono tracking-widest"
          />
        </Field>
        <Button type="submit" variant="secondary" loading={regenerate.isPending} disabled={code.trim().length < 6}>
          New recovery codes
        </Button>
        <DisableMfaDialog hasPassword={hasPassword} />
      </form>
      {regenerate.error ? <ErrorAlert>{errorMessage(regenerate.error)}</ErrorAlert> : null}
    </div>
  );
}

function DisableMfaDialog({ hasPassword }: { hasPassword: boolean }) {
  const [open, setOpen] = useState(false);
  const [password, setPassword] = useState("");
  const [code, setCode] = useState("");
  const disable = useMfaDisable();
  const isRecovery = code.includes("-") || /[a-z]/i.test(code);

  return (
    <Dialog
      open={open}
      onOpenChange={(o) => {
        setOpen(o);
        if (!o) disable.reset();
      }}
    >
      <DialogTrigger asChild>
        <Button type="button" variant="ghost">
          Turn off
        </Button>
      </DialogTrigger>
      <DialogContent title="Turn off two-factor sign-in?" description="Your account will be protected by your password only.">
        <form
          className="flex flex-col gap-4"
          onSubmit={async (e) => {
            e.preventDefault();
            const ok = await disable
              .mutateAsync({
                password: hasPassword ? password : null,
                code: isRecovery ? null : code.trim(),
                recovery_code: isRecovery ? code.trim() : null,
              })
              .then(() => true, () => false);
            if (ok) setOpen(false);
          }}
        >
          {disable.error ? <ErrorAlert>{errorMessage(disable.error)}</ErrorAlert> : null}
          {hasPassword ? (
            <Field label="Password" htmlFor="mfa-off-password">
              <Input id="mfa-off-password" type="password" value={password} onChange={(e) => setPassword(e.target.value)} />
            </Field>
          ) : null}
          <Field label="Code from your app (or a recovery code)" htmlFor="mfa-off-code">
            <Input id="mfa-off-code" value={code} onChange={(e) => setCode(e.target.value)} className="font-mono" />
          </Field>
          <Button type="submit" variant="danger" loading={disable.isPending} disabled={!code.trim() || (hasPassword && !password)}>
            Turn off
          </Button>
        </form>
      </DialogContent>
    </Dialog>
  );
}

function describeAgent(agent: string | null): string {
  if (!agent) return "Unknown device";
  const browser = /Edg\//.test(agent)
    ? "Edge"
    : /Firefox\//.test(agent)
      ? "Firefox"
      : /Chrome\//.test(agent)
        ? "Chrome"
        : /Safari\//.test(agent)
          ? "Safari"
          : null;
  const os = /Windows/.test(agent)
    ? "Windows"
    : /Android/.test(agent)
      ? "Android"
      : /iPhone|iPad/.test(agent)
        ? "iOS"
        : /Mac OS X/.test(agent)
          ? "macOS"
          : /Linux/.test(agent)
            ? "Linux"
            : null;
  return browser && os ? browser + " on " + os : agent.slice(0, 60);
}

const METHOD_LABEL: Record<string, string> = { password: "Password", mfa: "Two-factor", sso: "Single sign-on" };

function SessionsCard() {
  const sessions = useSessions();
  const revoke = useRevokeSession();
  const revokeOthers = useRevokeOtherSessions();
  const others = (sessions.data ?? []).filter((s) => !s.current).length;
  return (
    <Card>
      <CardHeader
        title="Sessions"
        description="Browsers signed in to your account."
        actions={
          others > 0 ? (
            <Button variant="secondary" onClick={() => revokeOthers.mutate()} loading={revokeOthers.isPending}>
              <LogOut /> Sign out other sessions
            </Button>
          ) : null
        }
      />
      {sessions.isPending ? (
        <div className="grid place-items-center py-8 text-muted">
          <Spinner />
        </div>
      ) : sessions.isError ? (
        <div className="p-5">
          <ErrorAlert>{errorMessage(sessions.error)}</ErrorAlert>
        </div>
      ) : (
        <Table aria-label="Sessions">
          <thead>
            <tr>
              <Th>Device</Th>
              <Th>Signed in with</Th>
              <Th>Last active</Th>
              <Th className="text-right">
                <span className="sr-only">Actions</span>
              </Th>
            </tr>
          </thead>
          <tbody>
            {sessions.data.map((s: AuthSessionInfo) => (
              <tr key={s.id}>
                <Td>
                  <p className="flex items-center gap-2 font-medium">
                    <Laptop className="size-4 text-muted" aria-hidden /> {describeAgent(s.user_agent)}
                    {s.current ? <Badge tone="signal">This browser</Badge> : null}
                  </p>
                  <p className="text-[12px] text-muted">
                    {(s.ip_address ?? "unknown address") + " · since " + formatDateTime(s.created_at)}
                  </p>
                </Td>
                <Td>{METHOD_LABEL[s.auth_method] ?? s.auth_method}</Td>
                <Td className="text-muted">{s.last_seen_at ? formatDateTime(s.last_seen_at) : "-"}</Td>
                <Td className="text-right">
                  {s.current ? null : (
                    <Button variant="ghost" size="sm" onClick={() => revoke.mutate(s.id)} disabled={revoke.isPending}>
                      Sign out
                    </Button>
                  )}
                </Td>
              </tr>
            ))}
          </tbody>
        </Table>
      )}
    </Card>
  );
}
