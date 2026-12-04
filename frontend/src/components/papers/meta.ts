import type { PaperStatus } from "@/types";

export const PAPER_STATUS_OPTIONS: { id: PaperStatus; label: string }[] = [
  { id: "unread", label: "待读" },
  { id: "reading", label: "在读" },
  { id: "read", label: "已读" },
];

export const PAPER_SORT_OPTIONS = [
  { id: "recent", label: "最近添加" },
  { id: "title", label: "标题 A→Z" },
  { id: "year", label: "发表年份" },
] as const;

export const PAPER_PARTITION_OPTIONS = [
  { id: "none", label: "未分区" },
  { id: "1区", label: "中科院 1 区" },
  { id: "2区", label: "中科院 2 区" },
  { id: "3区", label: "中科院 3 区" },
  { id: "4区", label: "中科院 4 区" },
  { id: "会议", label: "会议" },
  { id: "预印本", label: "预印本" },
] as const;

export function parseTagsInput(value: string): string[] {
  return value
    .split(/[,，]/)
    .map((item) => item.trim())
    .filter(Boolean);
}

export function tagsToInput(tags: string[] | undefined): string {
  return (tags || []).join(", ");
}
