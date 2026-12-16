import type { DiskInfo, DiskLevel, StorageInfo } from "@/types";

const DISK_LEVELS: DiskLevel[] = ["ok", "warning", "critical"];

function clampPercent(value: number): number {
  return Math.min(100, Math.max(0, value));
}

/** 磁盘已用百分比。优先使用后端字段，旧后端缺失时按 used/total 回退。 */
export function diskPercentUsed(disk: DiskInfo): number {
  if (typeof disk.percent_used === "number" && Number.isFinite(disk.percent_used)) {
    return clampPercent(disk.percent_used);
  }
  if (!Number.isFinite(disk.total) || disk.total <= 0) return 0;
  return clampPercent((disk.used / disk.total) * 100);
}

/**
 * 归一化磁盘水位状态。旧后端没有 level 时返回 ok（或在有阈值时按阈值推断），
 * 避免把 undefined 当成异常状态显示告警。
 */
export function diskLevel(disk: DiskInfo): DiskLevel {
  if (disk.level && DISK_LEVELS.includes(disk.level)) return disk.level;
  const percent = diskPercentUsed(disk);
  if (typeof disk.critical_threshold_percent === "number" && percent >= disk.critical_threshold_percent) {
    return "critical";
  }
  if (typeof disk.warn_threshold_percent === "number" && percent >= disk.warn_threshold_percent) {
    return "warning";
  }
  return "ok";
}

/** 汇总需要展示的中文告警文案；后端有 warnings 时优先使用，并按 level 兜底。 */
export function diskWarnings(storage: StorageInfo): string[] {
  const warnings = (storage.warnings || []).map((item) => item.trim()).filter(Boolean);
  if (warnings.length) return warnings;
  const level = diskLevel(storage.disk);
  if (level === "critical") {
    return ["磁盘空间严重不足，请立即清理或扩容，避免训练、上传和日志写入失败。"];
  }
  if (level === "warning") {
    return ["磁盘剩余空间不足，请及时清理或扩容。"];
  }
  return [];
}
