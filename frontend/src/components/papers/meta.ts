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

export function parseTagsInput(value: string): string[] {
  return value
    .split(/[,，]/)
    .map((item) => item.trim())
    .filter(Boolean);
}

export function tagsToInput(tags: string[] | undefined): string {
  return (tags || []).join(", ");
}
