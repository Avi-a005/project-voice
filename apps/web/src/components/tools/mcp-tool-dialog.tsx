"use client";

import { RefreshCw } from "lucide-react";
import { useState, type FormEvent } from "react";

import { ErrorAlert } from "@/components/ui/alert";
import { Button } from "@/components/ui/button";
import { Dialog, DialogContent } from "@/components/ui/dialog";
import { Field } from "@/components/ui/field";
import { Input, Select } from "@/components/ui/input";
import { Textarea } from "@/components/ui/textarea";
import type { Tool } from "@/lib/api/client";
import { errorMessage } from "@/lib/api/errors";
import { useCreateTool, useDiscoverTool, useStdioServers, useUpdateTool } from "@/lib/tool-queries";
import { formatHeaders, parseHeaders } from "@/lib/tools";
import { McpSignIn } from "./mcp-sign-in";
import { EMPTY_SECRETS, SecretHeadersField, secretChanges, type SecretEdit } from "./secret-headers-field";

type Transport = "http" | "stdio";

export interface McpConfig {
  transport?: Transport;
  url?: string | null;
  server?: string | null;
  headers?: Record<string, string>;
  timeout_secs?: number;
  tools?: { name: string; description: string }[];
  enabled_tools?: string[];
  confirm_tools?: string[];
  oauth?: { connected?: boolean; connected_at?: string | null; issuer?: string | null } | null;
}

/** Identity of the server: discovered tools are kept only while it stays the same. */
export function mcpEndpoint(transport: Transport, url: string, server: string): string {
  return transport === "http" ? url.trim() : "stdio:" + server;
}

export function McpToolDialog({
  tool,
  open,
  onOpenChange,
}: {
  tool?: Tool;
  open: boolean;
  onOpenChange: (open: boolean) => void;
}) {
  const [saved, setSaved] = useState<Tool | undefined>(tool);
  const config = (saved?.config ?? {}) as McpConfig;
  const [transport, setTransport] = useState<Transport>(config.transport ?? "http");
  const [name, setName] = useState(saved?.name ?? "");
  const [description, setDescription] = useState(saved?.description ?? "");
  const [url, setUrl] = useState(config.url ?? "https://");
  const [server, setServer] = useState(config.server ?? "");
  const [headers, setHeaders] = useState(formatHeaders(config.headers ?? {}));
  const [secrets, setSecrets] = useState<SecretEdit>(EMPTY_SECRETS);
  const [timeout, setTimeoutSecs] = useState(String(config.timeout_secs ?? 15));
  const [enabled, setEnabled] = useState<string[]>(config.enabled_tools ?? []);
  const [confirmTools, setConfirmTools] = useState<string[]>(config.confirm_tools ?? []);
  const [problem, setProblem] = useState<string | null>(null);
  const create = useCreateTool();
  const update = useUpdateTool();
  const discover = useDiscoverTool();
  const stdio = useStdioServers(open);
  const offered = config.tools ?? [];
  const busy = create.isPending || update.isPending || discover.isPending;
  const mutationError = create.error ?? update.error ?? discover.error;
  const failure = problem ?? (mutationError ? errorMessage(mutationError) : null);
  const savedEndpoint = saved
    ? mcpEndpoint(config.transport ?? "http", config.url ?? "", config.server ?? "")
    : null;

  async function runDiscovery(id: string) {
    const found = await discover.mutateAsync(id).catch(() => null);
    if (found) setSaved(found);
  }

  async function onSubmit(e: FormEvent) {
    e.preventDefault();
    setProblem(null);
    const parsed = parseHeaders(transport === "http" ? headers : "");
    if (parsed.error) {
      setProblem(parsed.error);
      return;
    }
    if (transport === "stdio" && !server) {
      setProblem("Choose a local server.");
      return;
    }
    const base =
      transport === "http"
        ? { transport, url: url.trim(), headers: parsed.headers, timeout_secs: Number(timeout) || 15 }
        : { transport, server, timeout_secs: Number(timeout) || 15 };
    const changes = transport === "http" ? secretChanges(secrets) : {};
    if (!saved) {
      const created = await create
        .mutateAsync({
          kind: "mcp",
          enabled: true,
          name: name.trim(),
          description: description.trim(),
          mcp: { ...base, enabled_tools: [] },
          secret_headers: Object.fromEntries(
            Object.entries(changes).filter((entry): entry is [string, string] => entry[1] !== null),
          ),
        })
        .catch(() => null);
      if (!created) return;
      setSaved(created);
      setSecrets(EMPTY_SECRETS);
      await runDiscovery(created.id);
      return;
    }
    const sameServer = mcpEndpoint(transport, url, server) === savedEndpoint;
    const updated = await update
      .mutateAsync({
        id: saved.id,
        name: name.trim(),
        description: description.trim(),
        mcp: {
          ...base,
          enabled_tools: sameServer ? enabled : [],
          confirm_tools: sameServer ? confirmTools.filter((n) => enabled.includes(n)) : [],
        },
        secret_headers: Object.keys(changes).length ? changes : null,
      })
      .catch(() => null);
    if (!updated) return;
    setSecrets(EMPTY_SECRETS);
    if (sameServer) onOpenChange(false);
    else {
      setSaved(updated);
      setEnabled([]);
      await runDiscovery(updated.id);
    }
  }

  const localServers = stdio.data ?? [];
  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent
        className="max-w-2xl"
        title={saved ? "MCP server " + saved.name : "Connect an MCP server"}
        description="Only the tools you enable are offered to the model."
      >
        <form onSubmit={onSubmit} className="flex max-h-[70vh] flex-col gap-4 overflow-y-auto pr-1">
          {failure ? <ErrorAlert>{failure}</ErrorAlert> : null}
          <div role="radiogroup" aria-label="Server type" className="grid gap-2 sm:grid-cols-2">
            {(
              [
                ["http", "Remote server", "Streamable HTTP endpoint, optional sign-in"],
                ["stdio", "Local server", "Started on this host; chosen from the list your operator allows"],
              ] as const
            ).map(([value, label, hint]) => (
              <label
                key={value}
                className={
                  "flex cursor-pointer flex-col rounded-md border px-3 py-2 " +
                  (transport === value ? "border-signal bg-signal-soft" : "border-border")
                }
              >
                <span className="flex items-center gap-2 text-[13px] font-medium">
                  <input
                    type="radio"
                    name="mcp-transport"
                    value={value}
                    checked={transport === value}
                    onChange={() => setTransport(value)}
                  />
                  {label}
                </span>
                <span className="text-[12px] text-muted">{hint}</span>
              </label>
            ))}
          </div>
          <div className="grid gap-4 sm:grid-cols-2">
            <Field label="Name" htmlFor="mcp-name" hint="Prefix for its tools, e.g. crm becomes crm__search.">
              <Input
                id="mcp-name"
                required
                className="font-mono"
                pattern="[a-z][a-z0-9_]{1,39}"
                value={name}
                onChange={(e) => setName(e.target.value)}
              />
            </Field>
            <Field label="Timeout (seconds)" htmlFor="mcp-timeout">
              <Input id="mcp-timeout" type="number" min={1} max={30} value={timeout} onChange={(e) => setTimeoutSecs(e.target.value)} />
            </Field>
          </div>
          {transport === "http" ? (
            <Field label="Server URL" htmlFor="mcp-url" hint="The MCP endpoint, usually ending in /mcp.">
              <Input id="mcp-url" required className="font-mono" value={url} onChange={(e) => setUrl(e.target.value)} />
            </Field>
          ) : (
            <Field
              label="Local server"
              htmlFor="mcp-server"
              hint={
                localServers.length
                  ? "Servers are defined by the operator in MCP_STDIO_CONFIG."
                  : "No local servers are configured. The operator lists them in MCP_STDIO_CONFIG."
              }
            >
              <Select id="mcp-server" value={server} onChange={(e) => setServer(e.target.value)} disabled={!localServers.length}>
                <option value="">Choose a server</option>
                {localServers.map((s) => (
                  <option key={s.name} value={s.name}>
                    {s.name + (s.description ? " - " + s.description : "")}
                  </option>
                ))}
              </Select>
            </Field>
          )}
          <Field label="Description (optional)" htmlFor="mcp-description">
            <Input id="mcp-description" maxLength={1000} value={description} onChange={(e) => setDescription(e.target.value)} />
          </Field>
          {transport === "http" ? (
            <>
              <Field label="Headers" htmlFor="mcp-headers" hint="Plain headers, one per line (Name: value).">
                <Textarea
                  id="mcp-headers"
                  rows={2}
                  className="font-mono text-[12px]"
                  value={headers}
                  onChange={(e) => setHeaders(e.target.value)}
                />
              </Field>
              <SecretHeadersField stored={saved?.secret_header_names ?? []} value={secrets} onChange={setSecrets} />
              {saved && config.transport !== "stdio" ? <McpSignIn tool={saved} onChanged={setSaved} /> : null}
            </>
          ) : null}
          {saved ? (
            <section className="flex flex-col gap-2 rounded-md border border-border p-3">
              <div className="flex items-center justify-between">
                <span className="text-[13px] font-medium">
                  {offered.length ? "Tools offered by the server (" + offered.length + ")" : "No tools discovered yet"}
                </span>
                <Button type="button" variant="secondary" size="sm" loading={discover.isPending} onClick={() => runDiscovery(saved.id)}>
                  {discover.isPending ? null : <RefreshCw />} Refresh
                </Button>
              </div>
              <ul className="flex max-h-56 flex-col gap-1 overflow-y-auto">
                {offered.map((t) => (
                  <li key={t.name}>
                    <label className="flex items-start gap-2 rounded px-1 py-1 hover:bg-surface-2">
                      <input
                        type="checkbox"
                        className="mt-1"
                        checked={enabled.includes(t.name)}
                        onChange={(e) =>
                          setEnabled((list) => (e.target.checked ? [...list, t.name] : list.filter((n) => n !== t.name)))
                        }
                      />
                      <span className="min-w-0 flex-1">
                        <span className="block font-mono text-[12px]">{t.name}</span>
                        <span className="line-clamp-2 block text-[12px] text-muted">{t.description}</span>
                      </span>
                    </label>
                    {enabled.includes(t.name) ? (
                      <label className="ml-7 flex items-center gap-2 text-[12px] text-muted">
                        <input
                          type="checkbox"
                          aria-label={"Confirm before " + t.name}
                          checked={confirmTools.includes(t.name)}
                          onChange={(e) =>
                            setConfirmTools((list) =>
                              e.target.checked ? [...list, t.name] : list.filter((n) => n !== t.name),
                            )
                          }
                        />
                        Ask the caller to confirm first
                      </label>
                    ) : null}
                  </li>
                ))}
              </ul>
              <p className="text-[12px] text-subtle">Enable only what the agent needs; each enabled tool can be called by the model.</p>
            </section>
          ) : null}
          <div className="flex justify-end gap-2">
            <Button type="button" variant="ghost" onClick={() => onOpenChange(false)}>
              {saved ? "Close" : "Cancel"}
            </Button>
            <Button type="submit" loading={busy}>
              {saved ? "Save" : "Connect and discover"}
            </Button>
          </div>
        </form>
      </DialogContent>
    </Dialog>
  );
}
