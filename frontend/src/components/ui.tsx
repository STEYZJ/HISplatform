import type { ReactNode } from "react";
import { Chip, type ChipColor } from "@/components/base/badges/chip";
import { Table, TableBody, TableCell, TableColumn, TableHeader, TableRow } from "@/components/base/table/table";
import { cx } from "@/utils/cx";

export function Surface({ children, className, id }: { children: ReactNode; className?: string; id?: string }) {
  return <section id={id} className={cx("rounded-2xl bg-background-secondary-default p-5", className)}>{children}</section>;
}

export function SectionHeader({
  title,
  subtitle,
  actions,
  className,
}: {
  title: ReactNode;
  subtitle?: ReactNode;
  actions?: ReactNode;
  className?: string;
}) {
  return (
    <div className={cx("flex w-full flex-wrap items-start justify-between gap-3", className)}>
      <div className="min-w-0">
        <h2 className="text-title-3-semibold text-text-primary">{title}</h2>
        {subtitle && <p className="mt-0.5 text-body-regular text-text-tertiary">{subtitle}</p>}
      </div>
      {actions && <div className="flex shrink-0 flex-wrap items-center gap-2">{actions}</div>}
    </div>
  );
}

const STATUS: Record<string, { label: string; color: ChipColor }> = {
  queued: { label: "排队中", color: "neutral" },
  starting: { label: "启动中", color: "blue" },
  running: { label: "训练中", color: "cyan" },
  cancelling: { label: "取消中", color: "yellow" },
  completed: { label: "已完成", color: "lime" },
  failed: { label: "失败", color: "rose" },
  cancelled: { label: "已取消", color: "gray" },
  ready: { label: "就绪", color: "lime" },
  needs_gt: { label: "缺少真值", color: "yellow" },
  ingesting: { label: "入库中", color: "blue" },
  unavailable: { label: "环境未就绪", color: "rose" },
  unknown: { label: "未检测", color: "neutral" },
};

export function StatusChip({ status, className }: { status: string; className?: string }) {
  const meta = STATUS[status] || { label: status || "未知", color: "neutral" as ChipColor };
  return <Chip color={meta.color} variant="bold" className={className}>{meta.label}</Chip>;
}

export function EmptyState({
  icon,
  title,
  description,
  action,
  className,
}: {
  icon?: ReactNode;
  title: string;
  description?: string;
  action?: ReactNode;
  className?: string;
}) {
  return (
    <div className={cx("flex min-h-[220px] flex-col items-center justify-center rounded-2xl bg-background-primary-default/40 px-6 py-10 text-center", className)}>
      {icon && <div className="mb-3 flex size-12 items-center justify-center rounded-2xl bg-background-primary-default text-foreground-icon-secondary">{icon}</div>}
      <div className="text-body-large-medium text-text-primary">{title}</div>
      {description && <p className="mt-1 max-w-md text-body-regular text-text-tertiary">{description}</p>}
      {action && <div className="mt-4">{action}</div>}
    </div>
  );
}

export function KeyValue({ label, value }: { label: string; value: ReactNode }) {
  return (
    <div className="flex items-start justify-between gap-4 py-1.5">
      <span className="text-body-regular text-text-tertiary">{label}</span>
      <span className="max-w-[68%] break-all text-right text-body-medium text-text-primary">{value}</span>
    </div>
  );
}

export interface KeyValueItem {
  label: string;
  value: ReactNode;
  mono?: boolean;
  wrap?: boolean;
}

export function KeyValueTable({ items, ariaLabel = "详情" }: { items: KeyValueItem[]; ariaLabel?: string }) {
  return (
    <Table aria-label={ariaLabel} size="sm">
      <TableHeader>
        <TableColumn isRowHeader>字段</TableColumn>
        <TableColumn className="text-right">值</TableColumn>
      </TableHeader>
      <TableBody>
        {items.map((item) => (
          <TableRow key={item.label} id={item.label}>
            <TableCell className="whitespace-nowrap text-text-tertiary">{item.label}</TableCell>
            <TableCell className="text-right text-body-medium text-text-primary">
              <span className={cx(item.mono && "font-mono text-caption-1-medium", item.wrap ? "break-all whitespace-normal" : "whitespace-nowrap")}>
                {item.value}
              </span>
            </TableCell>
          </TableRow>
        ))}
      </TableBody>
    </Table>
  );
}

export function MetricValue({ value, suffix = "%" }: { value: unknown; suffix?: string }) {
  if (value === null || value === undefined || Number.isNaN(Number(value))) {
    return <span className="text-text-tertiary">—</span>;
  }
  return (
    <span className="tabular-nums">
      {Number(value).toFixed(2)}
      <span className="ms-0.5 text-body-regular text-text-tertiary">{suffix}</span>
    </span>
  );
}
