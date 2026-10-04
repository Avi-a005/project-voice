import { describe, expect, it } from "vitest";

import {
  callStatus,
  callingHours,
  cleanNumber,
  csvHasPhoneColumn,
  csvRowCount,
  formatDuration,
  isActiveCall,
  looksInternational,
  minutesToTime,
  timeToMinutes,
} from "./phone";

describe("phone helpers", () => {
  it("formats call durations", () => {
    expect(formatDuration(null)).toBe("");
    expect(formatDuration(5)).toBe("0:05");
    expect(formatDuration(65)).toBe("1:05");
    expect(formatDuration(3609)).toBe("1:00:09");
  });

  it("converts calling hours", () => {
    expect(minutesToTime(9 * 60 + 5)).toBe("09:05");
    expect(minutesToTime(1440)).toBe("00:00");
    expect(timeToMinutes("09:30")).toBe(570);
    expect(timeToMinutes("24:00")).toBeNull();
    expect(timeToMinutes("nine")).toBeNull();
    expect(callingHours(540, 1200, "Asia/Kolkata")).toBe("09:00 to 20:00 (Asia/Kolkata)");
    expect(callingHours(0, 0, "UTC")).toBe("Any time (UTC)");
  });

  it("recognizes international numbers", () => {
    expect(cleanNumber("+1 (415) 555-0100")).toBe("+14155550100");
    expect(looksInternational("+1 (415) 555-0100")).toBe(true);
    expect(looksInternational("4155550100")).toBe(false);
    expect(looksInternational("+0123456789")).toBe(false);
  });

  it("knows active and final call states", () => {
    expect(isActiveCall("ringing")).toBe(true);
    expect(isActiveCall("completed")).toBe(false);
    expect(callStatus("no_answer")).toEqual({ label: "No answer", tone: "neutral" });
    expect(callStatus("weird").label).toBe("weird");
  });

  it("previews contact CSVs", () => {
    const csv = "﻿Phone,name\n+14155550001,Ann\n\n+14155550002,Bo\n";
    expect(csvHasPhoneColumn(csv)).toBe(true);
    expect(csvRowCount(csv)).toBe(2);
    expect(csvHasPhoneColumn("name\nAnn")).toBe(false);
    expect(csvRowCount("")).toBe(0);
  });
});
