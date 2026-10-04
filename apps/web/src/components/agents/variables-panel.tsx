"use client";

import { Plus, Trash2 } from "lucide-react";

import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Table, Td, Th } from "@/components/ui/table";
import type { EditableConfig as AgentConfig } from "@/lib/agent-config";

const BUILT_INS: [string, string][] = [
  ["current_date", "Today, in the agent timezone"],
  ["current_time", "Time of day, in the agent timezone"],
  ["timezone", "The agent timezone"],
  ["agent_name", "The agent name"],
];

export const VARIABLE_NAME = /^[a-z][a-z0-9_]{0,39}$/;

export function VariablesPanel({
  config,
  onChange,
  disabled,
}: {
  config: AgentConfig;
  onChange: (config: AgentConfig) => void;
  disabled: boolean;
}) {
  const variables = config.variables;
  const update = (index: number, patch: Partial<AgentConfig["variables"][number]>) =>
    onChange({
      ...config,
      variables: variables.map((v, i) => (i === index ? { ...v, ...patch } : v)),
    });

  return (
    <div className="flex flex-col gap-5">
      <p className="text-[13px] text-muted">
        Variables fill in details per conversation, for example a business name or the caller name. Insert
        them in instructions as <code className="font-mono text-[12px]">{"{{name}}"}</code>. The default
        is used unless a conversation provides a value.
      </p>
      <div className="rounded-lg border border-border">
        <Table>
          <thead>
            <tr>
              <Th>Name</Th>
              <Th>Default value</Th>
              <Th>Description</Th>
              <Th>
                <span className="sr-only">Remove</span>
              </Th>
            </tr>
          </thead>
          <tbody>
            {variables.map((v, index) => {
              const invalid = !VARIABLE_NAME.test(v.name);
              return (
                <tr key={index}>
                  <Td>
                    <Input
                      aria-label="Variable name"
                      aria-invalid={invalid}
                      value={v.name}
                      disabled={disabled}
                      onChange={(e) => update(index, { name: e.target.value.toLowerCase() })}
                      className="font-mono text-[12px]"
                    />
                  </Td>
                  <Td>
                    <Input
                      aria-label="Default value"
                      value={v.default ?? ""}
                      disabled={disabled}
                      onChange={(e) => update(index, { default: e.target.value })}
                    />
                  </Td>
                  <Td>
                    <Input
                      aria-label="Description"
                      value={v.description ?? ""}
                      disabled={disabled}
                      onChange={(e) => update(index, { description: e.target.value })}
                    />
                  </Td>
                  <Td>
                    <Button
                      variant="ghost"
                      size="icon"
                      aria-label={"Remove variable " + v.name}
                      disabled={disabled}
                      onClick={() => onChange({ ...config, variables: variables.filter((_, i) => i !== index) })}
                    >
                      <Trash2 />
                    </Button>
                  </Td>
                </tr>
              );
            })}
          </tbody>
        </Table>
        <div className="p-3">
          <Button
            variant="secondary"
            size="sm"
            disabled={disabled || variables.length >= 50}
            onClick={() =>
              onChange({ ...config, variables: [...variables, { name: "", default: "", description: "" }] })
            }
          >
            <Plus /> Add variable
          </Button>
        </div>
      </div>
      <div>
        <h3 className="mb-2 text-[13px] font-semibold">Built-in variables</h3>
        <ul className="grid gap-1 text-[13px] text-muted sm:grid-cols-2">
          {BUILT_INS.map(([name, description]) => (
            <li key={name}>
              <code className="font-mono text-[12px] text-text">{"{{" + name + "}}"}</code> {description}
            </li>
          ))}
        </ul>
      </div>
    </div>
  );
}
