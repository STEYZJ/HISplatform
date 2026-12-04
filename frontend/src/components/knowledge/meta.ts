import type { KnowledgeNodeType } from "@/types";

export const KNOWLEDGE_TYPE_META: Record<
  KnowledgeNodeType,
  { label: string; color: string }
> = {
  paper: { label: "论文", color: "var(--color-chart-1)" },
  author: { label: "作者", color: "var(--color-chart-4)" },
  venue: { label: "期刊 / 会议", color: "var(--color-chart-2)" },
  tag: { label: "标签", color: "var(--color-chart-6)" },
  keyword: { label: "关键词", color: "var(--color-chart-3)" },
  year: { label: "年份", color: "var(--color-chart-8)" },
  partition: { label: "分区", color: "var(--color-chart-5)" },
};

export const KNOWLEDGE_TYPES: KnowledgeNodeType[] = [
  "paper",
  "author",
  "venue",
  "tag",
  "keyword",
  "year",
  "partition",
];

export function shortLabel(value: string, max = 26): string {
  const text = String(value || "").trim();
  return text.length > max ? `${text.slice(0, max)}…` : text;
}
