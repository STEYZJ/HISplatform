import { describe, expect, it } from "vitest";
import {
  PAPER_PARTITION_OPTIONS,
  PAPER_SORT_OPTIONS,
  PAPER_STATUS_OPTIONS,
  parseTagsInput,
  tagsToInput,
} from "./meta";

describe("parseTagsInput", () => {
  it("splits on Chinese and English commas, trims and drops empty items", () => {
    expect(parseTagsInput(" 机器学习, 高光谱，遥感 ,, 分类 ")).toEqual([
      "机器学习",
      "高光谱",
      "遥感",
      "分类",
    ]);
  });

  it("returns an empty list for blank input", () => {
    expect(parseTagsInput("")).toEqual([]);
    expect(parseTagsInput(" , ， ")).toEqual([]);
  });

  it("keeps spaces inside a tag", () => {
    expect(parseTagsInput("remote sensing, deep learning")).toEqual([
      "remote sensing",
      "deep learning",
    ]);
  });
});

describe("tagsToInput", () => {
  it("joins tags for editing and handles missing tags", () => {
    expect(tagsToInput(undefined)).toBe("");
    expect(tagsToInput([])).toBe("");
    expect(tagsToInput(["a", "b"])).toBe("a, b");
  });

  it("round-trips through parseTagsInput", () => {
    expect(parseTagsInput(tagsToInput(["机器学习", "遥感"]))).toEqual(["机器学习", "遥感"]);
  });
});

describe("paper option constants", () => {
  it("exposes the three reading statuses with unique ids", () => {
    expect(PAPER_STATUS_OPTIONS.map((item) => item.id)).toEqual(["unread", "reading", "read"]);
    expect(PAPER_STATUS_OPTIONS.every((item) => item.label.length > 0)).toBe(true);
  });

  it("exposes sort and partition options matching the backend values", () => {
    expect(PAPER_SORT_OPTIONS.map((item) => item.id)).toEqual(["recent", "title", "year"]);
    const partitionIds = PAPER_PARTITION_OPTIONS.map((item) => item.id);
    expect(partitionIds).toContain("1区");
    expect(partitionIds).toContain("会议");
    expect(new Set(partitionIds).size).toBe(partitionIds.length);
  });
});
