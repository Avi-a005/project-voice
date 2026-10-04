import { describe, expect, it } from "vitest";

import { contentSecurityPolicy } from "./proxy";

describe("contentSecurityPolicy", () => {
  it("allows only this origin, nonce scripts and the voice WebSocket", () => {
    const csp = contentSecurityPolicy("abc123", "voice.example.com", false);
    expect(csp).toContain("script-src 'self' 'nonce-abc123' 'strict-dynamic'");
    expect(csp).not.toContain("unsafe-eval");
    expect(csp).toContain("connect-src 'self' wss://voice.example.com");
    expect(csp).not.toContain("ws://");
    expect(csp).toContain("frame-ancestors 'none'");
    expect(csp).toContain("object-src 'none'");
    expect(csp).toContain("upgrade-insecure-requests");
  });

  it("relaxes only what development needs", () => {
    const csp = contentSecurityPolicy("n", "localhost:3000", true, false);
    expect(csp).toContain("'unsafe-eval'");
    expect(csp).toContain("ws://localhost:3000");
    expect(csp).not.toContain("upgrade-insecure-requests");
  });
});
