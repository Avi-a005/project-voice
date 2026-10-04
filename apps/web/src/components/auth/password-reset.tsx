"use client";

import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import { useState, type FormEvent } from "react";

import { ErrorAlert, NoticeAlert } from "@/components/ui/alert";
import { Button } from "@/components/ui/button";
import { Field } from "@/components/ui/field";
import { Input } from "@/components/ui/input";
import { api, unwrap } from "@/lib/api/client";
import { errorMessage } from "@/lib/api/errors";

/** Step 1: ask for a reset link by email. */
export function ForgotPasswordForm() {
  const [email, setEmail] = useState("");
  const [sent, setSent] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [pending, setPending] = useState(false);

  async function onSubmit(e: FormEvent) {
    e.preventDefault();
    setError(null);
    setPending(true);
    try {
      await unwrap(api.POST("/v1/auth/password-reset", { body: { email: email.trim() } }));
      setSent(true);
    } catch (err) {
      setError(errorMessage(err));
    } finally {
      setPending(false);
    }
  }

  return (
    <form onSubmit={onSubmit} className="flex flex-col gap-4">
      <div className="mb-2">
        <h1 className="text-xl font-semibold tracking-tight">Reset your password</h1>
        <p className="mt-1 text-[13px] text-muted">
          Enter your account email. If it has an account, we send a link that works once for an hour.
        </p>
      </div>
      {error ? <ErrorAlert>{error}</ErrorAlert> : null}
      {sent ? (
        <NoticeAlert>Check your inbox for the reset link.</NoticeAlert>
      ) : (
        <>
          <Field label="Email" htmlFor="reset-email">
            <Input
              id="reset-email"
              type="email"
              autoComplete="email"
              autoFocus
              required
              value={email}
              onChange={(e) => setEmail(e.target.value)}
            />
          </Field>
          <Button type="submit" size="lg" loading={pending} disabled={!email.trim()}>
            Send reset link
          </Button>
        </>
      )}
      <Link href="/login" className="text-center text-[13px] text-muted underline-offset-4 hover:underline">
        Back to sign in
      </Link>
    </form>
  );
}

/** Step 2: the link from the email (`/reset-password?token=...`). */
export function ResetPasswordForm() {
  const router = useRouter();
  const token = useSearchParams().get("token") ?? "";
  const [password, setPassword] = useState("");
  const [confirm, setConfirm] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [pending, setPending] = useState(false);
  const mismatch = confirm.length > 0 && confirm !== password;

  async function onSubmit(e: FormEvent) {
    e.preventDefault();
    setError(null);
    setPending(true);
    try {
      await unwrap(api.POST("/v1/auth/password-reset/confirm", { body: { token, password } }));
      router.replace("/login?reset=1");
    } catch (err) {
      setError(errorMessage(err));
    } finally {
      setPending(false);
    }
  }

  if (!token) {
    return <ErrorAlert>This reset link is incomplete. Open the link from the email again.</ErrorAlert>;
  }
  return (
    <form onSubmit={onSubmit} className="flex flex-col gap-4">
      <div className="mb-2">
        <h1 className="text-xl font-semibold tracking-tight">Choose a new password</h1>
        <p className="mt-1 text-[13px] text-muted">Every device signed in to your account is signed out.</p>
      </div>
      {error ? <ErrorAlert>{error}</ErrorAlert> : null}
      <Field label="New password" htmlFor="new-password" hint="At least 12 characters.">
        <Input
          id="new-password"
          type="password"
          autoComplete="new-password"
          autoFocus
          minLength={12}
          maxLength={128}
          value={password}
          onChange={(e) => setPassword(e.target.value)}
        />
      </Field>
      <Field label="Repeat the password" htmlFor="confirm-password" error={mismatch ? "The passwords differ" : undefined}>
        <Input
          id="confirm-password"
          type="password"
          autoComplete="new-password"
          value={confirm}
          onChange={(e) => setConfirm(e.target.value)}
        />
      </Field>
      <Button type="submit" size="lg" loading={pending} disabled={password.length < 12 || password !== confirm}>
        Set new password
      </Button>
    </form>
  );
}
