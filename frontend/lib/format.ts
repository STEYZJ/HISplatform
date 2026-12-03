import clsx from "clsx";

export const cn = clsx;

export function formatMetric(value: unknown, digits = 2): string {
  if (value === null || value === undefined || Number.isNaN(Number(value))) return "—";
  return Number(value).toFixed(digits);
}

export function formatPercent(value: unknown, digits = 2): string {
  if (value === null || value === undefined || Number.isNaN(Number(value))) return "—";
  return `${Number(value).toFixed(digits)}%`;
}

export function formatBytes(bytes: number | null | undefined): string {
  const value = Number(bytes || 0);
  if (value < 1024) return `${value} B`;
  const units = ["KB", "MB", "GB", "TB"];
  let current = value / 1024;
  for (const unit of units) {
    if (current < 1024 || unit === "TB") return `${current.toFixed(1)} ${unit}`;
    current /= 1024;
  }
  return `${current.toFixed(1)} TB`;
}

export function formatDuration(seconds: number | null | undefined): string {
  if (seconds === null || seconds === undefined) return "—";
  const value = Number(seconds);
  if (!Number.isFinite(value)) return "—";
  if (value < 60) return `${value.toFixed(1)}s`;
  if (value < 3600) return `${Math.floor(value / 60)}m ${Math.floor(value % 60)}s`;
  return `${Math.floor(value / 3600)}h ${Math.floor((value % 3600) / 60)}m`;
}

export function formatDate(value: string | null | undefined): string {
  if (!value) return "—";
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return value;
  return date.toLocaleString("zh-CN", {
    year: "numeric",
    month: "2-digit",
    day: "2-digit",
    hour: "2-digit",
    minute: "2-digit",
  });
}

export function formatDateTime(value: string | null | undefined): string {
  if (!value) return "—";
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return value;
  return date.toLocaleString("zh-CN", {
    year: "numeric",
    month: "2-digit",
    day: "2-digit",
    hour: "2-digit",
    minute: "2-digit",
    second: "2-digit",
  });
}

export function timeAgo(value: string | null | undefined): string {
  if (!value) return "—";
  const date = new Date(value).getTime();
  if (Number.isNaN(date)) return value;
  const seconds = Math.max(0, Math.floor((Date.now() - date) / 1000));
  if (seconds < 60) return `${seconds}s 前`;
  if (seconds < 3600) return `${Math.floor(seconds / 60)}m 前`;
  if (seconds < 86400) return `${Math.floor(seconds / 3600)}h 前`;
  return `${Math.floor(seconds / 86400)}d 前`;
}

export function shortFingerprint(value: string | null | undefined): string {
  if (!value) return "—";
  return value.slice(0, 10);
}

export function statusMeta(status: string): { label: string; className: string; dot: string } {
  switch (status) {
    case "queued":
      return { label: "排队中", className: "border-slate-500/30 bg-slate-500/10 text-slate-300", dot: "bg-slate-400" };
    case "starting":
      return { label: "启动中", className: "border-cyan/30 bg-cyan/10 text-cyan-200", dot: "bg-cyan" };
    case "running":
      return { label: "训练中", className: "border-cyan/40 bg-cyan/10 text-cyan-200", dot: "bg-cyan animate-pulse" };
    case "cancelling":
      return { label: "取消中", className: "border-amber/30 bg-amber/10 text-amber-200", dot: "bg-amber" };
    case "completed":
      return { label: "已完成", className: "border-mint/30 bg-mint/10 text-emerald-200", dot: "bg-mint" };
    case "failed":
      return { label: "失败", className: "border-rose-500/30 bg-rose-500/10 text-rose-200", dot: "bg-rose-400" };
    case "cancelled":
      return { label: "已取消", className: "border-slate-500/30 bg-slate-500/10 text-slate-400", dot: "bg-slate-500" };
    case "ready":
      return { label: "就绪", className: "border-mint/30 bg-mint/10 text-emerald-200", dot: "bg-mint" };
    case "unavailable":
      return { label: "环境未就绪", className: "border-rose-500/30 bg-rose-500/10 text-rose-200", dot: "bg-rose-400" };
    default:
      return { label: status || "未知", className: "border-line bg-panel2 text-slate-300", dot: "bg-slate-400" };
  }
}

export function metricTone(value: number | null | undefined): string {
  if (value === null || value === undefined) return "text-slate-400";
  if (value >= 95) return "text-emerald-300";
  if (value >= 90) return "text-cyan-300";
  if (value >= 80) return "text-amber-300";
  return "text-rose-300";
}

export function initials(name: string): string {
  return name
    .split(/\s+/)
    .slice(0, 2)
    .map((part) => part[0])
    .join("")
    .toUpperCase();
}
