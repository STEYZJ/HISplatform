import { afterEach, describe, expect, it, vi } from "vitest";
import {
  formatBytes,
  formatDuration,
  formatMetric,
  formatPercent,
  initials,
  metricTone,
  shortFingerprint,
  statusMeta,
  timeAgo,
} from "./format";

describe("formatBytes", () => {
  it("formats bytes below 1 KB as whole bytes", () => {
    expect(formatBytes(0)).toBe("0 B");
    expect(formatBytes(512)).toBe("512 B");
    expect(formatBytes(1023)).toBe("1023 B");
  });

  it("switches units at 1024 boundaries", () => {
    expect(formatBytes(1024)).toBe("1.0 KB");
    expect(formatBytes(1024 * 1024)).toBe("1.0 MB");
    expect(formatBytes(1024 ** 3)).toBe("1.0 GB");
    expect(formatBytes(1024 ** 4)).toBe("1.0 TB");
  });

  it("treats null and undefined as zero", () => {
    expect(formatBytes(null)).toBe("0 B");
    expect(formatBytes(undefined)).toBe("0 B");
  });
});

describe("formatMetric / formatPercent", () => {
  it("returns a placeholder for missing or non-numeric values", () => {
    expect(formatMetric(null)).toBe("—");
    expect(formatMetric(undefined)).toBe("—");
    expect(formatMetric("not-a-number")).toBe("—");
    expect(formatPercent(Number.NaN)).toBe("—");
  });

  it("respects the digit count and numeric strings", () => {
    expect(formatMetric("12.345")).toBe("12.35");
    expect(formatMetric(12.345, 1)).toBe("12.3");
    expect(formatMetric(0)).toBe("0.00");
    expect(formatPercent(95.5)).toBe("95.50%");
    expect(formatPercent("99.9", 1)).toBe("99.9%");
  });
});

describe("formatDuration", () => {
  it("returns a placeholder for missing or non-finite input", () => {
    expect(formatDuration(null)).toBe("—");
    expect(formatDuration(undefined)).toBe("—");
    expect(formatDuration(Number.POSITIVE_INFINITY)).toBe("—");
  });

  it("switches from seconds to minutes and hours", () => {
    expect(formatDuration(0)).toBe("0.0s");
    expect(formatDuration(59.94)).toBe("59.9s");
    expect(formatDuration(60)).toBe("1m 0s");
    expect(formatDuration(3599)).toBe("59m 59s");
    expect(formatDuration(3600)).toBe("1h 0m");
    expect(formatDuration(90061)).toBe("25h 1m");
  });
});

describe("timeAgo", () => {
  afterEach(() => {
    vi.useRealTimers();
  });

  it("formats relative time across second/minute/hour/day boundaries", () => {
    vi.useFakeTimers();
    vi.setSystemTime(new Date("2026-01-02T00:00:00Z"));
    expect(timeAgo("2026-01-02T00:00:00Z")).toBe("0s 前");
    expect(timeAgo("2026-01-01T23:59:00Z")).toBe("1m 前");
    expect(timeAgo("2026-01-01T23:00:00Z")).toBe("1h 前");
    expect(timeAgo("2025-12-31T00:00:00Z")).toBe("2d 前");
  });

  it("handles missing and invalid timestamps", () => {
    expect(timeAgo(null)).toBe("—");
    expect(timeAgo("not-a-date")).toBe("not-a-date");
  });
});

describe("misc formatters", () => {
  it("shortens fingerprints", () => {
    expect(shortFingerprint(null)).toBe("—");
    expect(shortFingerprint("0123456789abcdef")).toBe("0123456789");
  });

  it("builds initials from up to two words", () => {
    expect(initials("Ada Lovelace")).toBe("AL");
    expect(initials("single")).toBe("S");
    expect(initials("one two three")).toBe("OT");
  });

  it("maps metric values to semantic tones at thresholds", () => {
    expect(metricTone(null)).toBe("text-slate-400");
    expect(metricTone(95)).toBe("text-emerald-300");
    expect(metricTone(90)).toBe("text-cyan-300");
    expect(metricTone(80)).toBe("text-amber-300");
    expect(metricTone(79.9)).toBe("text-rose-300");
  });

  it("resolves known status labels and falls back for unknown values", () => {
    expect(statusMeta("running").label).toBe("训练中");
    expect(statusMeta("failed").label).toBe("失败");
    expect(statusMeta("custom-status").label).toBe("custom-status");
  });
});
