import { describe, expect, it } from "vitest";

import { ApiError, toProblem } from "./api/client";
import { errorMessage } from "./api/errors";
import { describeDetails } from "./audit";
import { safeNextPath } from "./redirect";
import { atLeast } from "./roles";
import { formatRelative } from "./utils";
import { pickWorkspace } from "./workspace-context";

describe("safeNextPath", () => {
  it("allows relative paths", () => {
    expect(safeNextPath("/settings/members?x=1")).toBe("/settings/members?x=1");
  });
  it.each([
    null,
    "",
    "https://evil.example",
    "//evil.example",
    "/\\evil.example",
    "/a\\b",
    "javascript:x",
    "/\t/evil.example",
    "/\n/evil.example",
    "/\r\n/evil.example",
    "/\u0000/evil.example",
  ])(
    "rejects %j",
    (value) => expect(safeNextPath(value)).toBe("/"),
  );
});

describe("toProblem / errorMessage", () => {
  it("parses RFC 9457 bodies", () => {
    const problem = toProblem(409, { detail: "Taken", code: "email_taken", request_id: "r1" });
    const error = new ApiError(problem);
    expect(error.code).toBe("email_taken");
    expect(errorMessage(error)).toBe("Taken");
  });
  it("handles non-problem bodies and rate limits", () => {
    expect(toProblem(502, "<html>").code).toBe("network_error");
    expect(errorMessage(new ApiError(toProblem(429, { detail: "x" })))).toMatch(/Too many/);
    expect(errorMessage(new TypeError("fetch failed"))).toMatch(/reach the server/);
  });
});

describe("pickWorkspace", () => {
  const ws = [
    { id: "a", name: "A", slug: "a", role: "owner" as const },
    { id: "b", name: "B", slug: "b", role: "viewer" as const },
  ];
  it("prefers the stored workspace when still a member", () => {
    expect(pickWorkspace(ws, "b").id).toBe("b");
  });
  it("falls back to the first membership", () => {
    expect(pickWorkspace(ws, "gone").id).toBe("a");
    expect(pickWorkspace(ws, null).id).toBe("a");
  });
});

describe("helpers", () => {
  it("orders roles", () => {
    expect(atLeast("admin", "member")).toBe(true);
    expect(atLeast("member", "admin")).toBe(false);
  });
  it("formats relative times", () => {
    const now = Date.parse("2026-01-01T12:00:00Z");
    expect(formatRelative(null)).toBe("Never");
    expect(formatRelative("2026-01-01T11:59:50Z", now)).toBe("just now");
    expect(formatRelative("2026-01-01T10:00:00Z", now)).toMatch(/2 hours ago/);
  });
  it("describes audit details", () => {
    expect(describeDetails({ name: "ci", role: "admin" })).toBe("name: ci · role: admin");
    expect(describeDetails({})).toBe("");
  });
});
