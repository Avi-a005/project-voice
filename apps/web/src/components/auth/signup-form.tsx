"use client";

import { zodResolver } from "@hookform/resolvers/zod";
import { useQueryClient } from "@tanstack/react-query";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { useState } from "react";
import { useForm } from "react-hook-form";
import { z } from "zod";

import { ErrorAlert } from "@/components/ui/alert";
import { Button } from "@/components/ui/button";
import { Field, errorId } from "@/components/ui/field";
import { Input } from "@/components/ui/input";
import { useAuthOptions } from "@/lib/account-queries";
import { api, unwrap } from "@/lib/api/client";
import { errorMessage } from "@/lib/api/errors";
import { keys } from "@/lib/queries";

// Mirrors the API's validation (apps/api/app/schemas/auth.py).
export const signupSchema = z.object({
  display_name: z.string().trim().min(1, "Enter your name").max(120),
  email: z.email("Enter a valid email address"),
  password: z
    .string()
    .min(12, "Use at least 12 characters")
    .max(128, "Use at most 128 characters"),
  workspace_name: z.string().trim().max(80).optional(),
});
type Values = z.infer<typeof signupSchema>;

export interface SignupInvitation {
  token: string;
  email: string;
  workspaceName: string;
}

export function SignupForm({ invitation }: { invitation?: SignupInvitation }) {
  const router = useRouter();
  const queryClient = useQueryClient();
  const options = useAuthOptions();
  const [serverError, setServerError] = useState<string | null>(null);
  const {
    register,
    handleSubmit,
    formState: { errors, isSubmitting },
  } = useForm<Values>({
    resolver: zodResolver(signupSchema),
    defaultValues: invitation ? { email: invitation.email } : undefined,
  });

  const onSubmit = handleSubmit(async ({ workspace_name, ...rest }) => {
    setServerError(null);
    try {
      const me = await unwrap(
        api.POST("/v1/auth/register", {
          body: invitation
            ? { ...rest, invitation_token: invitation.token }
            : { ...rest, workspace_name: workspace_name || null },
        }),
      );
      queryClient.setQueryData(keys.me, me);
      router.replace("/");
    } catch (error) {
      setServerError(errorMessage(error));
    }
  });

  const describedBy = (name: keyof Values) => (errors[name] ? errorId(name) : undefined);

  if (!invitation && options.data && !options.data.signup) {
    return (
      <div className="flex flex-col gap-4">
        <h1 className="text-xl font-semibold tracking-tight">Sign-up is closed</h1>
        <p className="text-[13px] text-muted">
          Accounts on this instance are created by invitation. Ask a workspace admin to invite your email.
        </p>
        <Link href="/login" className="text-[13px] font-medium underline-offset-4 hover:underline">
          Sign in
        </Link>
      </div>
    );
  }

  return (
    <form onSubmit={onSubmit} noValidate className="flex flex-col gap-4">
      <div className="mb-2">
        <h1 className="text-xl font-semibold tracking-tight">
          {invitation ? "Join " + invitation.workspaceName : "Create your account"}
        </h1>
        <p className="mt-1 text-[13px] text-muted">
          {invitation
            ? "Create your account to accept the invitation."
            : "You will own a new workspace. Invite teammates from settings."}
        </p>
      </div>
      {serverError ? <ErrorAlert>{serverError}</ErrorAlert> : null}
      <Field label="Name" htmlFor="display_name" error={errors.display_name?.message}>
        <Input
          id="display_name"
          autoComplete="name"
          autoFocus
          aria-invalid={!!errors.display_name}
          aria-describedby={describedBy("display_name")}
          {...register("display_name")}
        />
      </Field>
      <Field label="Work email" htmlFor="email" error={errors.email?.message}>
        <Input
          id="email"
          type="email"
          autoComplete="email"
          readOnly={!!invitation}
          aria-invalid={!!errors.email}
          aria-describedby={describedBy("email")}
          {...register("email")}
        />
      </Field>
      <Field
        label="Password"
        htmlFor="password"
        error={errors.password?.message}
        hint="At least 12 characters. A passphrase works well."
      >
        <Input
          id="password"
          type="password"
          autoComplete="new-password"
          aria-invalid={!!errors.password}
          aria-describedby={describedBy("password")}
          {...register("password")}
        />
      </Field>
      {invitation ? null : (
        <Field
          label="Workspace name"
          htmlFor="workspace_name"
          error={errors.workspace_name?.message}
          hint="Optional. You can rename it later."
        >
          <Input id="workspace_name" placeholder="Acme Voice Lab" {...register("workspace_name")} />
        </Field>
      )}
      <Button type="submit" size="lg" loading={isSubmitting} className="mt-2">
        {invitation ? "Create account and join" : "Create account"}
      </Button>
      <p className="text-center text-[13px] text-muted">
        Already have an account?{" "}
        <Link href="/login" className="font-medium text-text underline-offset-4 hover:underline">
          Sign in
        </Link>
      </p>
    </form>
  );
}
