import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";

import type { Credential, ProviderField } from "@/lib/api/client";
import { ApiError } from "@/lib/api/client";
import { fetchSpeechPreview } from "@/lib/provider-queries";
import { CredentialFields } from "./credential-fields";
import { credentialStatus } from "./credential-status";
import { ProviderTile } from "./provider-tile";

const base: Credential = {
  id: "c1",
  provider: "openai",
  label: "OpenAI",
  kinds: ["llm"],
  config: {},
  secret_hint: "abcd",
  created_by_user_id: null,
  created_at: "2026-01-01T00:00:00Z",
  updated_at: "2026-01-01T00:00:00Z",
  last_tested_at: null,
  last_test_ok: null,
  last_test_message: null,
  prices: {},
};

afterEach(() => vi.restoreAllMocks());

describe("credentialStatus", () => {
  it("maps test results to labels", () => {
    expect(credentialStatus(base).label).toBe("Not tested");
    expect(credentialStatus({ ...base, last_test_ok: true }).tone).toBe("success");
    expect(credentialStatus({ ...base, last_test_ok: false }).label).toBe("Failed");
  });
});

describe("ProviderTile", () => {
  it("renders a neutral monogram", () => {
    const { container } = render(<ProviderTile name="OpenAI-compatible LLM" />);
    expect(container.textContent).toBe("OC");
  });
});

describe("CredentialFields", () => {
  const fields: ProviderField[] = [
    { name: "base_url", label: "Base URL", secret: false, required: true, input: "url", placeholder: null, help: "Root URL" },
    { name: "api_key", label: "API key", secret: true, required: true, input: "password", placeholder: null, help: null },
  ];

  it("renders typed inputs and reports changes", async () => {
    const user = userEvent.setup();
    const onChange = vi.fn();
    render(<CredentialFields idPrefix="t" fields={fields} values={{}} onChange={onChange} />);
    const key = screen.getByLabelText("API key");
    expect(key).toHaveAttribute("type", "password");
    expect(key).toHaveAttribute("autocomplete", "new-password");
    expect(screen.getByLabelText("Base URL")).toHaveAttribute("type", "url");
    await user.type(key, "x");
    expect(onChange).toHaveBeenCalledWith("api_key", "x");
  });

  it("marks secrets optional when editing", () => {
    render(<CredentialFields idPrefix="t" fields={fields} values={{}} onChange={() => {}} secretsOptional />);
    const key = screen.getByLabelText("API key (optional)");
    expect(key).not.toBeRequired();
    expect(key).toHaveAttribute("placeholder", "Leave empty to keep current");
  });
});

describe("fetchSpeechPreview", () => {
  it("returns audio blobs", async () => {
    vi.spyOn(globalThis, "fetch").mockResolvedValue(
      new Response("mp3", { status: 200, headers: { "content-type": "audio/mpeg" } }),
    );
    const blob = await fetchSpeechPreview("c1", { text: "hi", voice: "v" });
    expect(await blob.text()).toBe("mp3");
  });

  it("turns problem+json errors into ApiError", async () => {
    vi.spyOn(globalThis, "fetch").mockResolvedValue(
      new Response(JSON.stringify({ status: 502, code: "provider_auth", detail: "Invalid API key" }), {
        status: 502,
        headers: { "content-type": "application/problem+json" },
      }),
    );
    const error = await fetchSpeechPreview("c1", { text: "hi", voice: "v" }).catch((e: unknown) => e);
    expect(error).toBeInstanceOf(ApiError);
    expect((error as ApiError).code).toBe("provider_auth");
    expect((error as ApiError).message).toBe("Invalid API key");
  });
});
