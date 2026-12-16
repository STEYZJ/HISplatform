import { describe, expect, it } from "vitest";
import type { StorageInfo } from "@/types";
import { diskLevel, diskPercentUsed, diskWarnings } from "./storage";

function storage(overrides: Partial<StorageInfo> = {}): StorageInfo {
  return {
    backend: { backend: "local", ready: true, detail: "ok" },
    database_bytes: 1024,
    object_count: 2,
    object_bytes: 2048,
    disk: { total: 1000, used: 250, free: 750 },
    paths: {},
    ...overrides,
  };
}

describe("diskPercentUsed", () => {
  it("prefers the backend percent_used value and clamps it", () => {
    expect(diskPercentUsed({ total: 100, used: 10, free: 90, percent_used: 72.5 })).toBe(72.5);
    expect(diskPercentUsed({ total: 100, used: 10, free: 90, percent_used: 120 })).toBe(100);
    expect(diskPercentUsed({ total: 100, used: 10, free: 90, percent_used: -3 })).toBe(0);
  });

  it("falls back to used / total for old backends and guards zero totals", () => {
    expect(diskPercentUsed({ total: 100, used: 25, free: 75 })).toBe(25);
    expect(diskPercentUsed({ total: 0, used: 0, free: 0 })).toBe(0);
  });
});

describe("diskLevel", () => {
  it("returns the backend level when present", () => {
    expect(diskLevel({ total: 100, used: 95, free: 5, level: "warning" })).toBe("warning");
    expect(diskLevel({ total: 100, used: 95, free: 5, level: "critical" })).toBe("critical");
    expect(diskLevel({ total: 100, used: 95, free: 5, level: "ok" })).toBe("ok");
  });

  it("treats a missing level as ok for old backends", () => {
    expect(diskLevel({ total: 100, used: 95, free: 5 })).toBe("ok");
  });

  it("infers severity from thresholds when level is missing", () => {
    const thresholds = { warn_threshold_percent: 80, critical_threshold_percent: 90 };
    expect(diskLevel({ total: 100, used: 79, free: 21, ...thresholds })).toBe("ok");
    expect(diskLevel({ total: 100, used: 85, free: 15, ...thresholds })).toBe("warning");
    expect(diskLevel({ total: 100, used: 95, free: 5, ...thresholds })).toBe("critical");
  });
});

describe("diskWarnings", () => {
  it("uses backend warnings first and drops blanks", () => {
    const warnings = diskWarnings(storage({
      warnings: [" 磁盘快满了 ", "", "请清理缓存"],
      disk: { total: 100, used: 50, free: 50, level: "ok" },
    }));
    expect(warnings).toEqual(["磁盘快满了", "请清理缓存"]);
  });

  it("falls back to a clear Chinese message based on level", () => {
    expect(diskWarnings(storage({ disk: { total: 100, used: 50, free: 50, level: "ok" }, warnings: [] }))).toEqual([]);
    expect(diskWarnings(storage({ disk: { total: 100, used: 85, free: 15, level: "warning" } }))[0]).toContain("磁盘剩余空间不足");
    expect(diskWarnings(storage({ disk: { total: 100, used: 95, free: 5, level: "critical" } }))[0]).toContain("磁盘空间严重不足");
  });

  it("returns no warning for old backends without level or warnings", () => {
    expect(diskWarnings(storage())).toEqual([]);
  });
});
