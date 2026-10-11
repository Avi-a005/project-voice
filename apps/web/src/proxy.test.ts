import { describe, expect, it } from "vitest";

import { contentSecurityPolicy, voiceSocketOrigin } from "./proxy";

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

  it("allows the voice WebSocket where the voice client opens it", () => {
    // Development: the dashboard on :3000 calls the API on :8000 directly.
    const dev = contentSecurityPolicy("n", "localhost:3000", true, false);
    expect(dev).toContain("connect-src 'self' ws://localhost:3000 ws://127.0.0.1:8000");
    // Behind the proxy the voice socket is on this host.
    expect(voiceSocketOrigin("voice.example.com", undefined)).toBeNull();
    expect(voiceSocketOrigin("172.16.70.201:3000", undefined)).toBe("ws://127.0.0.1:8000");
    // A separately configured voice origin wins.
    expect(voiceSocketOrigin("voice.example.com", "wss://rt.example.com/")).toBe("wss://rt.example.com");
    const split = contentSecurityPolicy("n", "voice.example.com", false, true, "wss://rt.example.com");
    expect(split).toContain("connect-src 'self' wss://voice.example.com wss://rt.example.com");
  });
});
