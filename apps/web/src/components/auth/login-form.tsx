"use client";

import { zodResolver } from "@hookform/resolvers/zod";
import { useQueryClient } from "@tanstack/react-query";
import { KeyRound } from "lucide-react";
import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import { useState, type FormEvent } from "react";
import { useForm } from "react-hook-form";
import { z } from "zod";

import { ErrorAlert, NoticeAlert } from "@/components/ui/alert";
import { Button } from "@/components/ui/button";
import { Field, errorId } from "@/components/ui/field";
import { Input } from "@/components/ui/input";
import { useAuthOptions } from "@/lib/account-queries";
import { api, unwrap } from "@/lib/api/client";
import { errorMessage } from "@/lib/api/errors";
import { keys } from "@/lib/queries";
import { safeNextPath } from "@/lib/redirect";

const schema = z.object({
  email: z.email("Enter a valid email address"),
  password: z.string().min(1, "Enter your password").max(128),
});
type Values = z.infer<typeof schema>;

/** Messages for `?sso_error=` codes set by the single sign-on callback. */
const SSO_ERRORS: Record<string, string> = {
  email_not_verified: "Your sign-in provider has not verified your email address.",
  domain_not_allowed: "Accounts from your email domain cannot sign in here.",
  no_account: "There is no account for your email yet. Ask an admin for an invitation.",
  already_linked: "This account is already linked to a different sign-in identity.",
  account_disabled: "This account is disabled.",
  state_mismatch: "The sign-in started in another browser tab or expired. Try again.",
  expired: "The sign-in took too long. Try again.",
};

export function ssoStartUrl(next: string): string {
  return "/api/v1/auth/sso/start?next=" + encodeURIComponent(next);
}

export function LoginForm() {
  const router = useRouter();
  const params = useSearchParams();
  const queryClient = useQueryClient();
  const options = useAuthOptions();
  const next = safeNextPath(params.get("next"));
  const [serverError, setServerError] = useState<string | null>(null);
  const [mfaToken, setMfaToken] = useState<string | null>(null);
  const {
    register,
    handleSubmit,
    formState: { errors, isSubmitting },
  } = useForm<Values>({ resolver: zodResolver(schema) });

  const ssoError = params.get("sso_error");
  const ssoMessage = ssoError
    ? (SSO_ERRORS[ssoError] ?? "Single sign-on failed: " + (params.get("detail") ?? ssoError))
    : null;

  const onSubmit = handleSubmit(async (values) => {
    setServerError(null);
    try {
      const result = await unwrap(api.POST("/v1/auth/login", { body: values }));
      if (result.mfa_required && result.mfa_token) {
        setMfaToken(result.mfa_token);
        return;
      }
      queryClient.setQueryData(keys.me, result);
      router.replace(next);
    } catch (error) {
      setServerError(errorMessage(error));
    }
  });

  if (mfaToken) {
    return (
      <MfaStep
        token={mfaToken}
        onRestart={() => setMfaToken(null)}
        onDone={(me) => {
          queryClient.setQueryData(keys.me, me);
          router.replace(next);
        }}
      />
    );
  }

  const passwordLogin = options.data?.password_login ?? true;
  return (
    <div className="flex flex-col gap-4">
      <div className="mb-2">
        <h1 className="text-xl font-semibold tracking-tight">Sign in</h1>
        <p className="mt-1 text-[13px] text-muted">Welcome back. Use your workspace account.</p>
      </div>
      {ssoMessage ? <ErrorAlert>{ssoMessage}</ErrorAlert> : null}
      {params.get("reset") ? <NoticeAlert>Your password was changed. Sign in with the new one.</NoticeAlert> : null}
      {options.data?.sso ? (
        <Button asChild size="lg" variant={passwordLogin ? "secondary" : "primary"}>
          <a href={ssoStartUrl(next)}>
            <KeyRound /> Continue with {options.data.sso_display_name}
          </a>
        </Button>
      ) : null}
      {options.data?.sso && passwordLogin ? (
        <div className="flex items-center gap-3 text-[12px] text-subtle">
          <span className="h-px flex-1 bg-border" /> or <span className="h-px flex-1 bg-border" />
        </div>
      ) : null}
      {passwordLogin ? (
        <form onSubmit={onSubmit} noValidate className="flex flex-col gap-4">
          {serverError ? <ErrorAlert>{serverError}</ErrorAlert> : null}
          <Field label="Email" htmlFor="email" error={errors.email?.message}>
            <Input
              id="email"
              type="email"
              autoComplete="email"
              autoFocus
              aria-invalid={!!errors.email}
              aria-describedby={errors.email ? errorId("email") : undefined}
              {...register("email")}
            />
          </Field>
          <Field label="Password" htmlFor="password" error={errors.password?.message}>
            <Input
              id="password"
              type="password"
              autoComplete="current-password"
              aria-invalid={!!errors.password}
              aria-describedby={errors.password ? errorId("password") : undefined}
              {...register("password")}
            />
          </Field>
          {options.data?.email ? (
            <Link
              href="/forgot-password"
              className="-mt-2 self-end text-[12px] text-muted underline-offset-4 hover:text-text hover:underline"
            >
              Forgot password?
            </Link>
          ) : null}
          <Button type="submit" size="lg" loading={isSubmitting} className="mt-2">
            Sign in
          </Button>
        </form>
      ) : null}
      {options.data?.signup ? (
        <p className="text-center text-[13px] text-muted">
          New here?{" "}
          <Link href="/signup" className="font-medium text-text underline-offset-4 hover:underline">
            Create an account
          </Link>
        </p>
      ) : null}
    </div>
  );
}

function MfaStep({
  token,
  onDone,
  onRestart,
}: {
  token: string;
  onDone: (me: unknown) => void;
  onRestart: () => void;
}) {
  const [useRecovery, setUseRecovery] = useState(false);
  const [value, setValue] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [pending, setPending] = useState(false);

  async function onSubmit(e: FormEvent) {
    e.preventDefault();
    setError(null);
    setPending(true);
    try {
      const me = await unwrap(
        api.POST("/v1/auth/mfa/verify", {
          body: useRecovery
            ? { mfa_token: token, recovery_code: value.trim() }
            : { mfa_token: token, code: value.trim() },
        }),
      );
      onDone(me);
    } catch (err) {
      setError(errorMessage(err));
      setValue("");
    } finally {
      setPending(false);
    }
  }

  return (
    <form onSubmit={onSubmit} className="flex flex-col gap-4">
      <div className="mb-2">
        <h1 className="text-xl font-semibold tracking-tight">Two-factor sign-in</h1>
        <p className="mt-1 text-[13px] text-muted">
          {useRecovery
            ? "Enter one of the recovery codes you saved when you turned on two-factor sign-in."
            : "Enter the 6-digit code from your authenticator app."}
        </p>
      </div>
      {error ? <ErrorAlert>{error}</ErrorAlert> : null}
      <Field label={useRecovery ? "Recovery code" : "Code"} htmlFor="mfa-code">
        <Input
          id="mfa-code"
          autoFocus
          autoComplete="one-time-code"
          inputMode={useRecovery ? "text" : "numeric"}
          maxLength={useRecovery ? 32 : 7}
          value={value}
          onChange={(e) => setValue(e.target.value)}
          className="font-mono tracking-widest"
        />
      </Field>
      <Button type="submit" size="lg" loading={pending} disabled={!value.trim()}>
        Verify
      </Button>
      <div className="flex justify-between text-[12px] text-muted">
        <button
          type="button"
          className="underline-offset-4 hover:text-text hover:underline"
          onClick={() => {
            setUseRecovery(!useRecovery);
            setValue("");
          }}
        >
          {useRecovery ? "Use the authenticator app" : "Use a recovery code"}
        </button>
        <button type="button" className="underline-offset-4 hover:text-text hover:underline" onClick={onRestart}>
          Start over
        </button>
      </div>
    </form>
  );
}
