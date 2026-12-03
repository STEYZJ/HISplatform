import type { ReactNode } from "react";
import { Link } from "react-router-dom";
import { RiArrowDownLine, RiArrowUpDownLine, RiArrowUpLine } from "@remixicon/react";
import type { RunSummary } from "@/types";
import { Table, TableBody, TableCell, TableColumn, TableHeader, TableRow } from "@/components/base/table/table";
import { StatusChip } from "./ui";
import { Tag } from "./Tag";
import { formatDateTime, formatDuration, formatMetric } from "@/lib/format";

export type RunsSortKey =
  | "name" | "model" | "owner" | "status"
  | "oa" | "aa" | "kappa"
  | "seed" | "stage" | "duration" | "created_at";

export interface RunsSort {
  key: RunsSortKey;
  dir: "asc" | "desc";
}

const DESC_FIRST: RunsSortKey[] = ["oa", "aa", "kappa", "seed", "duration", "created_at"];

export function defaultSortDirection(key: RunsSortKey): "asc" | "desc" {
  return DESC_FIRST.includes(key) ? "desc" : "asc";
}

function SortHeader({
  id,
  label,
  sort,
  onSortChange,
  align = "left",
}: {
  id: RunsSortKey;
  label: ReactNode;
  sort?: RunsSort;
  onSortChange: (key: RunsSortKey) => void;
  align?: "left" | "right";
}) {
  const active = sort?.key === id;
  const Icon = !active ? RiArrowUpDownLine : sort.dir === "asc" ? RiArrowUpLine : RiArrowDownLine;
  return (
    <button
      type="button"
      onClick={() => onSortChange(id)}
      className={`inline-flex w-full cursor-pointer items-center gap-1 whitespace-nowrap text-text-tertiary transition-colors hover:text-text-primary ${align === "right" ? "justify-end" : ""} ${active ? "text-text-primary" : ""}`}
    >
      {label}
      <Icon className="size-3.5 shrink-0" aria-hidden />
    </button>
  );
}

export function RunsTable({
  runs,
  compact = false,
  sort,
  onSortChange,
}: {
  runs: RunSummary[];
  compact?: boolean;
  sort?: RunsSort;
  onSortChange?: (key: RunsSortKey) => void;
}) {
  const header = (id: RunsSortKey, label: ReactNode, align: "left" | "right" = "left") => (
    onSortChange
      ? <SortHeader id={id} label={label} sort={sort} onSortChange={onSortChange} align={align} />
      : label
  );
  return (
    <Table aria-label="实验列表" size={compact ? "md" : "sm"} containerClassName="w-full">
      <TableHeader>
        <TableColumn isRowHeader>{header("name", "实验")}</TableColumn>
        <TableColumn>{header("model", "模型 / 数据集")}</TableColumn>
        {!compact && <TableColumn>{header("owner", "用户")}</TableColumn>}
        <TableColumn>{header("status", "状态")}</TableColumn>
        <TableColumn className="text-right">{header("oa", "OA", "right")}</TableColumn>
        {!compact && <TableColumn className="text-right">{header("aa", "AA", "right")}</TableColumn>}
        {!compact && <TableColumn className="text-right">{header("kappa", "Kappa", "right")}</TableColumn>}
        <TableColumn>{header("seed", "种子")}</TableColumn>
        {!compact && <TableColumn>{header("stage", "阶段 / 标签 / 备注")}</TableColumn>}
        {!compact && <TableColumn className="text-right">{header("duration", "耗时", "right")}</TableColumn>}
        {!compact && <TableColumn className="text-right">{header("created_at", "创建", "right")}</TableColumn>}
      </TableHeader>
      <TableBody>
        {runs.map((run) => (
          <TableRow key={run.id} id={String(run.id)}>
            <TableCell>
              <Link to={`/runs/${run.id}`} className="flex min-w-0 flex-col">
                <span className="truncate text-body-medium text-text-primary hover:text-accent-400">
                  <span className="me-1.5 font-mono text-caption-1-medium text-text-tertiary">#{run.id}</span>
                  {run.name}
                </span>
                <span className="text-caption-2-regular text-text-tertiary">{run.tmux_session ? `${run.device} · tmux ${run.tmux_session}` : run.device}</span>
              </Link>
            </TableCell>
            <TableCell>
              <div className="text-body-regular text-text-secondary">{run.model?.name || "—"}</div>
              <div className="text-caption-2-regular text-text-tertiary">
                {run.dataset?.slug || "—"}{run.dataset?.version ? ` v${run.dataset.version}` : ""}
              </div>
            </TableCell>
            {!compact && <TableCell className="text-caption-1-medium text-text-secondary">{run.owner?.display_name || "—"}</TableCell>}
            <TableCell><StatusChip status={run.status} /></TableCell>
            <TableCell className="text-right font-mono text-body-regular tabular-nums text-text-primary">{formatMetric(run.metrics?.oa)}</TableCell>
            {!compact && <TableCell className="text-right font-mono text-body-regular tabular-nums text-text-secondary">{formatMetric(run.metrics?.aa)}</TableCell>}
            {!compact && <TableCell className="text-right font-mono text-body-regular tabular-nums text-text-secondary">{formatMetric(run.metrics?.kappa)}</TableCell>}
            <TableCell className="font-mono text-caption-1-medium text-text-secondary">{run.seed}</TableCell>
            {!compact && (
              <TableCell className="max-w-[200px]">
                <div className="truncate text-caption-1-medium text-text-secondary" title={run.stage || "—"}>{run.stage || "—"}</div>
                {run.tags.length > 0 && <div className="flex flex-wrap gap-1">{run.tags.map((tag) => <Tag key={tag} domain="run_tag" value={tag} />)}</div>}
                {run.notes && <div className="truncate text-caption-2-regular text-text-tertiary" title={run.notes}>{run.notes}</div>}
              </TableCell>
            )}
            {!compact && <TableCell className="text-right text-caption-1-medium text-text-tertiary">{formatDuration(run.duration_sec)}</TableCell>}
            {!compact && <TableCell className="whitespace-nowrap text-right text-caption-1-medium text-text-tertiary">{formatDateTime(run.created_at)}</TableCell>}
          </TableRow>
        ))}
      </TableBody>
    </Table>
  );
}
