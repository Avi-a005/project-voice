import { render, screen } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { ApiError, toProblem } from "@/lib/api/client";

const state = { pathname: "/agents", error: null as unknown };
vi.mock("next/navigation", () => ({ usePathname: () => state.pathname }));
vi.mock("@/lib/queries", () => ({ useWorkspace: () => ({ error: state.error }) }));

const { WorkspaceGate } = await import("./workspace-gate");

const required = new ApiError(
  toProblem(403, { detail: "This workspace requires two-factor sign-in.", code: "workspace_requires_mfa" }),
);

describe("WorkspaceGate", () => {
  beforeEach(() => {
    state.pathname = "/agents";
    state.error = null;
  });

  it("shows the page normally", () => {
    render(<WorkspaceGate>page content</WorkspaceGate>);
    expect(screen.getByText("page content")).toBeInTheDocument();
  });

  it("explains a workspace that requires two-factor sign-in", () => {
    state.error = required;
    render(<WorkspaceGate>page content</WorkspaceGate>);
    expect(screen.queryByText("page content")).not.toBeInTheDocument();
    expect(screen.getByRole("heading", { name: /requires two-factor sign-in/ })).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Set up two-factor sign-in" })).toHaveAttribute("href", "/account");
  });

  it("keeps the account page reachable", () => {
    state.error = required;
    state.pathname = "/account";
    render(<WorkspaceGate>account page</WorkspaceGate>);
    expect(screen.getByText("account page")).toBeInTheDocument();
  });

  it("leaves other errors to the page", () => {
    state.error = new ApiError(toProblem(500, { detail: "boom" }));
    render(<WorkspaceGate>page content</WorkspaceGate>);
    expect(screen.getByText("page content")).toBeInTheDocument();
  });
});
