import { describe, expect, it } from "vitest";
import { statusMeta, tagLabel, tagMeta } from "./tags";

describe("tagMeta", () => {
  it("returns registered Chinese labels and colors", () => {
    expect(tagMeta("run_status", "running")).toMatchObject({ label: "训练中", color: "cyan" });
    expect(tagMeta("run_status", "completed")).toMatchObject({ label: "已完成", color: "lime" });
    expect(tagMeta("disk_status", "ok")).toMatchObject({ label: "正常", color: "lime" });
    expect(tagMeta("disk_status", "warning")).toMatchObject({ label: "空间不足", color: "yellow" });
    expect(tagMeta("disk_status", "critical")).toMatchObject({ label: "空间严重不足", color: "rose" });
  });

  it("trims and lowercases values before lookup", () => {
    expect(tagMeta("run_status", "  RUNNING ")).toMatchObject({ label: "训练中", color: "cyan" });
    expect(tagMeta("run_status", "Completed")).toMatchObject({ label: "已完成", color: "lime" });
  });

  it("uses a stable fallback for unknown values", () => {
    const first = tagMeta("run_status", "custom_state");
    const second = tagMeta("run_status", "custom_state");
    expect(first.label).toBe("custom state");
    expect(first.variant).toBe("caption");
    expect(second.color).toBe(first.color);
    expect(first.color).toBeTruthy();
  });

  it("preserves Chinese fallback labels and handles empty values", () => {
    expect(tagMeta("run_tag", "自定义标签")).toMatchObject({ label: "自定义标签", variant: "caption" });
    expect(tagMeta("run_tag", null).label).toBe("—");
    expect(tagMeta("run_tag", "").label).toBe("—");
  });

  it("exposes labels through tagLabel", () => {
    expect(tagLabel("user_role", "admin")).toBe("管理员");
    expect(tagLabel("paper_status", "reading")).toBe("在读");
  });
});

describe("statusMeta", () => {
  it("looks up status labels across run, dataset, model and account domains", () => {
    expect(statusMeta("running").label).toBe("训练中");
    expect(statusMeta("needs_gt").label).toBe("缺少真值");
    expect(statusMeta("unavailable").label).toBe("环境未就绪");
    expect(statusMeta("active").label).toBe("启用");
  });

  it("falls back to a neutral label for unknown statuses", () => {
    expect(statusMeta("archived")).toMatchObject({ label: "archived", color: "neutral" });
  });
});
