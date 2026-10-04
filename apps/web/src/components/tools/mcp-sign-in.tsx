"use client";

import { LogIn, LogOut } from "lucide-react";
import { useState } from "react";

import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import type { Tool } from "@/lib/api/client";
import { errorMessage } from "@/lib/api/errors";
import { useDisconnectOAuth, useStartOAuth } from "@/lib/tool-queries";
import { formatDateTime } from "@/lib/utils";

interface OAuthState {
  connected?: boolean;
  connected_at?: string | null;
  issuer?: string | null;
}

/** OAuth sign-in for a remote MCP server: the browser goes to the server sign-in page
 * and comes back to the Tools page. Tokens are stored encrypted and refreshed automatically. */
export function McpSignIn({ tool, onChanged }: { tool: Tool; onChanged: (tool: Tool) => void }) {
  const oauth = ((tool.config as { oauth?: OAuthState | null }).oauth ?? null) as OAuthState | null;
  const start = useStartOAuth();
  const disconnect = useDisconnectOAuth();
  const [clientId, setClientId] = useState("");
  const [clientSecret, setClientSecret] = useState("");
  const [scopes, setScopes] = useState("");
  const error = start.error ?? disconnect.error;

  async function signIn() {
    const result = await start
      .mutateAsync({
        id: tool.id,
        client_id: clientId.trim() || null,
        client_secret: clientSecret || null,
        scopes: scopes.trim() || null,
      })
      .catch(() => null);
    if (result) window.location.assign(result.authorization_url);
  }

  return (
    <section aria-label="Sign-in" className="flex flex-col gap-2 rounded-md border border-border p-3">
      <div className="flex flex-wrap items-center gap-2">
        <span className="text-[13px] font-medium">Sign-in (OAuth)</span>
        {oauth?.connected ? <Badge tone="success">Signed in</Badge> : <Badge>Not signed in</Badge>}
        <span className="ml-auto flex gap-1">
          {oauth?.connected ? (
            <Button
              type="button"
              variant="ghost"
              size="sm"
              loading={disconnect.isPending}
              onClick={async () => {
                const updated = await disconnect.mutateAsync(tool.id).catch(() => null);
                if (updated) onChanged(updated);
              }}
            >
              <LogOut /> Sign out
            </Button>
          ) : null}
          <Button type="button" variant="secondary" size="sm" loading={start.isPending} onClick={signIn}>
            <LogIn /> {oauth?.connected ? "Sign in again" : "Sign in"}
          </Button>
        </span>
      </div>
      <p className="text-[12px] text-muted">
        {oauth?.connected
          ? "Signed in with " + (oauth.issuer ?? "the server") + (oauth.connected_at ? " on " + formatDateTime(oauth.connected_at) : "") + ". Tokens refresh automatically."
          : "For servers that require an account. You will be sent to the server sign-in page and brought back here."}
      </p>
      <details>
        <summary className="cursor-pointer text-[12px] text-muted">Use my own OAuth app (if the server has no automatic registration)</summary>
        <div className="mt-2 grid gap-2 sm:grid-cols-3">
          <Input aria-label="Client ID" placeholder="Client ID" value={clientId} onChange={(e) => setClientId(e.target.value)} />
          <Input
            aria-label="Client secret"
            type="password"
            autoComplete="off"
            placeholder="Client secret (optional)"
            value={clientSecret}
            onChange={(e) => setClientSecret(e.target.value)}
          />
          <Input aria-label="Scopes" placeholder="Scopes (optional)" value={scopes} onChange={(e) => setScopes(e.target.value)} />
        </div>
      </details>
      {error ? <p className="text-[12px] text-danger">{errorMessage(error)}</p> : null}
    </section>
  );
}
