import { describe, expect, it } from "vitest";

import { channelCounts, formatCost, formatMs, formatPercent, niceTicks, usageAmount } from "./analytics";

describe("analytics helpers", () => {
  it("groups channels into text, voice and phone", () => {
    expect(channelCounts({ playground: 2, api: 1, voice: 3, phone: 4 })).toEqual({ text: 3, voice: 3, phone: 4 });
    expect(channelCounts({})).toEqual({ text: 0, voice: 0, phone: 0 });
  });

  it("formats latency, rates and money", () => {
    expect(formatMs(null)).toBe("No data");
    expect(formatMs(850)).toBe("850 ms");
    expect(formatMs(1432)).toBe("1.43 s");
    expect(formatPercent(0.333)).toBe("33%");
    expect(formatCost(0)).toBe("$0.00");
    expect(formatCost(0.000112)).toBe("$0.00011");
    expect(formatCost(0.00005)).toBe("$0.00005");
    expect(formatCost(2.5)).toBe("$2.50");
  });

  it("makes round axis ticks that cover the maximum", () => {
    expect(niceTicks(0)).toEqual([0, 1]);
    expect(niceTicks(7)).toEqual([0, 2, 4, 6, 8]);
    expect(niceTicks(100)).toEqual([0, 25, 50, 75, 100]);
    const ticks = niceTicks(0.0031);
    expect(ticks[0]).toBe(0);
    expect(ticks[ticks.length - 1]).toBeGreaterThanOrEqual(0.0031);
  });

  it("describes usage quantities", () => {
    const base = { input_tokens: 1200, output_tokens: 300, characters: 5000, seconds: 90 };
    expect(usageAmount({ ...base, kind: "llm" })).toBe("1,200 in / 300 out tokens");
    expect(usageAmount({ ...base, kind: "stt" })).toBe("1.5 min of audio");
    expect(usageAmount({ ...base, kind: "telephony" })).toBe("1.5 min of calls");
    expect(usageAmount({ ...base, kind: "tts" })).toBe("5,000 characters");
  });
});
