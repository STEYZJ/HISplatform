import { RiErrorWarningLine } from "@remixicon/react";
import type { StorageInfo } from "@/types";
import { diskLevel, diskWarnings } from "@/lib/storage";
import { cx } from "@/utils/cx";

/** 磁盘水位告警条：warning 用黄色状态色，critical 用红色状态色。 */
export function DiskWarning({ storage, className }: { storage: StorageInfo; className?: string }) {
  const level = diskLevel(storage.disk);
  const warnings = diskWarnings(storage);
  if (!warnings.length) return null;

  return (
    <div
      role="alert"
      className={cx(
        "flex items-start gap-2 rounded-xl px-3 py-2.5 text-caption-1-medium",
        level === "critical"
          ? "bg-status-rose-background text-status-rose-text"
          : "bg-status-yellow-background text-status-yellow-text",
        className,
      )}
    >
      <RiErrorWarningLine className="mt-0.5 size-4 shrink-0" aria-hidden />
      <div className="flex min-w-0 flex-col gap-0.5">
        {warnings.map((warning) => (
          <span key={warning} className="break-words">{warning}</span>
        ))}
      </div>
    </div>
  );
}
