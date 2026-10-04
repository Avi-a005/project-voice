"use client";

import { useQuery, useQueryClient } from "@tanstack/react-query";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { useState } from "react";

import { ErrorAlert } from "@/components/ui/alert";
import { Button } from "@/components/ui/button";
import { Spinner } from "@/components/ui/spinner";
import { useAuthOptions } from "@/lib/account-queries";
import { api, unwrap } from "@/lib/api/client";
import { errorMessage } from "@/lib/api/errors";
import { keys, useMe } from "@/lib/queries";
import { useSignOut } from "@/lib/use-sign-out";
import { storeWorkspace } from "@/lib/workspace-storage";
import { ssoStartUrl } from "./login-form";
import { SignupForm } from "./signup-form";

export function InvitationAccept({ token }: { token: string }) {
  const router = useRouter();
  const queryClient = useQueryClient();
  const me = useMe();
  const options = useAuthOptions();
  const signOut = useSignOut();
  const [error, setError] = useState<string | null>(null);
  const [pending, setPending] = useState(false);
  const preview = useQuery({
    queryKey: ["invitation-link", token],
    queryFn: () => unwrap(api.GET("/v1/invitation-links/{token}", { params: { path: { token } } })),
    retry: false,
  });
  const here = "/invite/" + token;

  if (preview.isPending || me.isPending) {
    return (
      <div className="grid place-items-center py-10 text-muted">
        <Spinner />
      </div>
    );
  }
  if (preview.isError) {
    return (
      <div className="flex flex-col gap-4">
        <h1 className="text-xl font-semibold tracking-tight">Invitation unavailable</h1>
        <ErrorAlert>{errorMessage(preview.error)}</ErrorAlert>
        <p className="text-[13px] text-muted">Ask the person who invited you to send a new invitation.</p>
      </div>
    );
  }

  const invite = preview.data;
  const user = me.data?.user ?? null;
  const heading = (
    <div className="mb-2">
      <h1 className="text-xl font-semibold tracking-tight">Join {invite.workspace_name}</h1>
      <p className="mt-1 text-[13px] text-muted">
        {(invite.inviter_name ?? "A workspace admin") + " invited " + invite.email + " as " + invite.role + "."}
      </p>
    </div>
  );

  async function accept() {
    setError(null);
    setPending(true);
    try {
      const joined = await unwrap(
        api.POST("/v1/invitation-links/{token}/accept", { params: { path: { token } } }),
      );
      storeWorkspace(joined.workspace_id);
      await queryClient.invalidateQueries({ queryKey: keys.me });
      router.replace("/");
    } catch (err) {
      setError(errorMessage(err));
    } finally {
      setPending(false);
    }
  }

  if (user) {
    const matches = user.email === invite.email;
    return (
      <div className="flex flex-col gap-4">
        {heading}
        {error ? <ErrorAlert>{error}</ErrorAlert> : null}
        {matches ? (
          <Button size="lg" onClick={accept} loading={pending}>
            Accept invitation
          </Button>
        ) : (
          <>
            <ErrorAlert>
              {"You are signed in as " + user.email + ". This invitation is for " + invite.email + "."}
            </ErrorAlert>
            <Button variant="secondary" onClick={() => signOut(here)}>
              Sign out and continue
            </Button>
          </>
        )}
      </div>
    );
  }

  if (invite.account_exists || !options.data?.password_login) {
    return (
      <div className="flex flex-col gap-4">
        {heading}
        <p className="text-[13px] text-muted">
          {invite.account_exists
            ? "Sign in as " + invite.email + " to accept."
            : "Sign in with your organization account (" + invite.email + ") to accept."}
        </p>
        {options.data?.sso ? (
          <Button asChild size="lg" variant={options.data.password_login ? "secondary" : "primary"}>
            <a href={ssoStartUrl(here)}>Continue with {options.data.sso_display_name}</a>
          </Button>
        ) : null}
        {options.data?.password_login ? (
          <Button asChild size="lg">
            <Link href={"/login?next=" + encodeURIComponent(here)}>Sign in</Link>
          </Button>
        ) : null}
      </div>
    );
  }

  return <SignupForm invitation={{ token, email: invite.email, workspaceName: invite.workspace_name }} />;
}
