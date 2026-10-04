import { describe, expect, it } from "vitest";

import { appendAgentText, markInterrupted, type Line } from "@/components/agents/voice-panel";
import { closeReason, voiceSocketUrl } from "./voice-client";

describe("voiceSocketUrl", () => {
  it("uses same-origin /api with wss behind HTTPS", () => {
    const url = voiceSocketUrl("/v1/voice/ws", "a b", { protocol: "https:", host: "voice.example", port: "" });
    expect(url).toBe("wss://voice.example/api/v1/voice/ws?token=a%20b");
  });

  it("talks to the API directly from the dev server", () => {
    const url = voiceSocketUrl("/v1/voice/ws", "t", { protocol: "http:", host: "localhost:3000", port: "3000" });
    expect(url).toBe("ws://127.0.0.1:8000/v1/voice/ws?token=t");
  });
});

describe("closeReason", () => {
  it("explains server close codes", () => {
    expect(closeReason(4401)).toMatch(/expired/);
    expect(closeReason(4429)).toMatch(/Too many calls/);
    expect(closeReason(1000)).toBeUndefined();
  });
});

describe("live transcript", () => {
  it("streams agent text into one line until interrupted", () => {
    let lines: Line[] = [{ role: "user", text: "Hi" }];
    lines = appendAgentText(lines, "Hello ");
    lines = appendAgentText(lines, "there.");
    expect(lines).toEqual([
      { role: "user", text: "Hi" },
      { role: "agent", text: "Hello there." },
    ]);
    lines = markInterrupted(lines);
    expect(lines[1]?.interrupted).toBe(true);
    lines = appendAgentText(lines, "New reply");
    expect(lines).toHaveLength(3);
  });

  it("ignores interruptions when the user spoke last", () => {
    const lines: Line[] = [{ role: "user", text: "Wait" }];
    expect(markInterrupted(lines)).toBe(lines);
  });
});
