import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";

import { SignupForm } from "./signup-form";

const replace = vi.fn();
vi.mock("next/navigation", () => ({ useRouter: () => ({ replace }) }));

function renderForm() {
  return render(
    <QueryClientProvider client={new QueryClient()}>
      <SignupForm />
    </QueryClientProvider>,
  );
}

const OPTIONS = { password_login: true, signup: true, sso: false, sso_display_name: null, email: false };

/** Answers the sign-in options request; `register` answers everything else. */
function mockFetch(register: () => Response) {
  return vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
    const url = input instanceof Request ? input.url : String(input);
    if (url.includes("/v1/auth/options")) {
      return new Response(JSON.stringify(OPTIONS), { headers: { "content-type": "application/json" } });
    }
    return register();
  });
}

function registerCalls(spy: ReturnType<typeof mockFetch>) {
  return spy.mock.calls.filter(([input]) =>
    (input instanceof Request ? input.url : String(input)).includes("/v1/auth/register"),
  );
}

afterEach(() => {
  vi.restoreAllMocks();
  replace.mockReset();
});

describe("SignupForm", () => {
  it("validates input before calling the API", async () => {
    const user = userEvent.setup();
    const fetchSpy = mockFetch(() => new Response(null, { status: 500 }));
    renderForm();

    await user.type(screen.getByLabelText("Work email"), "not-an-email");
    await user.type(screen.getByLabelText("Password"), "short");
    await user.click(screen.getByRole("button", { name: "Create account" }));

    expect(await screen.findByText("Enter your name")).toBeInTheDocument();
    expect(screen.getByText("Enter a valid email address")).toBeInTheDocument();
    expect(screen.getByText("Use at least 12 characters")).toBeInTheDocument();
    expect(screen.getByLabelText("Password")).toHaveAttribute("aria-invalid", "true");
    expect(registerCalls(fetchSpy)).toHaveLength(0);
  });

  it("shows the API problem detail on failure", async () => {
    const user = userEvent.setup();
    mockFetch(
      () =>
        new Response(JSON.stringify({ detail: "An account with this email already exists", code: "email_taken", status: 409 }), {
          status: 409,
          headers: { "content-type": "application/problem+json" },
        }),
    );
    renderForm();

    await user.type(screen.getByLabelText("Name"), "Ada");
    await user.type(screen.getByLabelText("Work email"), "ada@example.com");
    await user.type(screen.getByLabelText("Password"), "a-very-long-password");
    await user.click(screen.getByRole("button", { name: "Create account" }));

    expect(await screen.findByRole("alert")).toHaveTextContent("already exists");
    expect(replace).not.toHaveBeenCalled();
  });
});

describe("SignupForm with an invitation", () => {
  it("joins the inviting workspace with the invited email", async () => {
    const user = userEvent.setup();
    const fetchSpy = mockFetch(
      () =>
        new Response(JSON.stringify({ principal_type: "user", workspaces: [] }), {
          status: 201,
          headers: { "content-type": "application/json" },
        }),
    );
    render(
      <QueryClientProvider client={new QueryClient()}>
        <SignupForm invitation={{ token: "tok", email: "grace@example.com", workspaceName: "Acme" }} />
      </QueryClientProvider>,
    );
    expect(screen.getByRole("heading", { name: "Join Acme" })).toBeInTheDocument();
    expect(screen.getByLabelText("Work email")).toHaveValue("grace@example.com");
    expect(screen.queryByLabelText("Workspace name")).not.toBeInTheDocument();
    await user.type(screen.getByLabelText("Name"), "Grace");
    await user.type(screen.getByLabelText("Password"), "a-very-long-password");
    await user.click(screen.getByRole("button", { name: "Create account and join" }));
    await vi.waitFor(() => expect(replace).toHaveBeenCalledWith("/"));
    const [request] = registerCalls(fetchSpy)[0]!;
    const body = await (request as Request).json();
    expect(body).toMatchObject({ email: "grace@example.com", invitation_token: "tok" });
  });
});
