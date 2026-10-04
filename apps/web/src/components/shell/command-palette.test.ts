import { describe, expect, it } from "vitest";

import { filterCommands } from "./command-palette";

const commands = [
  { label: "API keys", keywords: "token credentials" },
  { label: "Members", keywords: "team roles" },
  { label: "Toggle theme", keywords: "dark light" },
];

describe("filterCommands", () => {
  it("returns everything for an empty query", () => {
    expect(filterCommands(commands, "  ")).toHaveLength(3);
  });
  it("matches labels and keywords case-insensitively", () => {
    expect(filterCommands(commands, "TEAM").map((c) => c.label)).toEqual(["Members"]);
    expect(filterCommands(commands, "api tok").map((c) => c.label)).toEqual(["API keys"]);
  });
  it("requires every term to match", () => {
    expect(filterCommands(commands, "dark team")).toEqual([]);
  });
});
