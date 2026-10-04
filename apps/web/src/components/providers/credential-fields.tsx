"use client";

import { Field } from "@/components/ui/field";
import { Input } from "@/components/ui/input";
import { Textarea } from "@/components/ui/textarea";
import type { ProviderField } from "@/lib/api/client";

/** Renders inputs for a provider's catalog fields. Secret inputs never autofill. */
export function CredentialFields({
  fields,
  values,
  onChange,
  idPrefix,
  secretsOptional = false,
}: {
  fields: ProviderField[];
  values: Record<string, string>;
  onChange: (name: string, value: string) => void;
  idPrefix: string;
  secretsOptional?: boolean;
}) {
  return (
    <>
      {fields.map((field) => {
        const id = idPrefix + "-" + field.name;
        const required = field.required && !(secretsOptional && field.secret);
        return (
          <Field
            key={field.name}
            label={field.label + (required ? "" : " (optional)")}
            htmlFor={id}
            hint={field.help ?? undefined}
          >
            {field.input === "multiline" ? (
              <Textarea
                id={id}
                rows={4}
                spellCheck={false}
                required={required}
                placeholder={
                  field.secret && secretsOptional
                    ? "Leave empty to keep current"
                    : (field.placeholder ?? undefined)
                }
                value={values[field.name] ?? ""}
                onChange={(e) => onChange(field.name, e.target.value)}
                className="font-mono text-[12px]"
              />
            ) : (
              <Input
                id={id}
                type={
                  field.input === "password"
                    ? "password"
                    : field.input === "url"
                      ? "url"
                      : "text"
                }
                autoComplete={field.secret ? "new-password" : "off"}
                spellCheck={false}
                required={required}
                placeholder={
                  field.placeholder ??
                  (field.secret && secretsOptional
                    ? "Leave empty to keep current"
                    : undefined)
                }
                value={values[field.name] ?? ""}
                onChange={(e) => onChange(field.name, e.target.value)}
                className="font-mono text-[13px]"
              />
            )}
          </Field>
        );
      })}
    </>
  );
}
