import { useEffect, useState, type ReactNode } from "react";
import { Link } from "react-router-dom";
import { RiArrowDownLine, RiArrowUpDownLine, RiArrowUpLine } from "@remixicon/react";
import type { RunSummary } from "@/types";
import { Checkbox } from "@/components/base/checkbox/checkbox";
import { Table, TableBody, TableCell, TableColumn, TableHeader, TableRow } from "@/components/base/table/table";
import { StatusChip } from "./ui";
import { ColumnPicker } from "./ColumnPicker";
import { formatDateTime, formatDuration, formatMetric } from "@/lib/format";

export type RunsSortKey =
  | "name" | "model" | "dataset" | "owner" | "status"
  | "oa" | "aa" | "kappa"
  | "seed" | "duration" | "created_at";

export interface RunsSort {
  key: RunsSortKey;
  dir: "asc" | "desc";
}

type ColumnKey =
  | "model" | "dataset" | "owner" | "status"
  | "oa" | "aa" | "kappa"
  | "seed" | "notes" | "duration" | "created_at";

interface ColumnDef {
  key: ColumnKey;
  label: string;
  sort?: RunsSortKey;
  align?: "left" | "right";
  compact?: boolean;
}

const COLUMNS: ColumnDef[] = [
  { key: "model", label: "模型", sort: "model", compact: true },
  { key: "dataset", label: "数据集", sort: "dataset", compact: true },
  { key: "owner", label: "用户", sort: "owner" },
  { key: "status", label: "状态", sort: "status", compact: true },
  { key: "oa", label: "OA", sort: "oa", align: "right", compact: true },
  { key: "aa", label: "AA", sort: "aa", align: "right" },
  { key: "kappa", label: "Kappa", sort: "kappa", align: "right" },
  { key: "seed", label: "种子", sort: "seed", compact: true },
  { key: "notes", label: "备注" },
  { key: "duration", label: "耗时", sort: "duration", align: "right" },
  { key: "created_at", label: "创建", sort: "created_at", align: "right" },
];

const DESC_FIRST: RunsSortKey[] = ["oa", "aa", "kappa", "seed", "duration", "created_at"];
const STORAGE_KEY = "hsi:run-columns";

// oxlint-disable-next-line react/only-export-components -- sort helper is exported alongside the table for pages and tests
export function defaultSortDirection(key: RunsSortKey): "asc" | "desc" {
  return DESC_FIRST.includes(key) ? "desc" : "asc";
}

function defaultVisible(): Record<ColumnKey, boolean> {
  return Object.fromEntries(COLUMNS.map((column) => [column.key, true])) as Record<ColumnKey, boolean>;
}

function loadVisible(): Record<ColumnKey, boolean> {
  try {
    const raw = window.localStorage.getItem(STORAGE_KEY);
    if (raw) return { ...defaultVisible(), ...JSON.parse(raw) };
  } catch {
    // ignore invalid local state
  }
  return defaultVisible();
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

function cellClass(column: ColumnDef) {
  return column.align === "right" ? "text-right" : undefined;
}

function renderCell(run: RunSummary, key: ColumnKey) {
  switch (key) {
    case "model":
      return <span className="text-body-regular text-text-secondary">{run.model?.name || "—"}</span>;
    case "dataset":
      return (
        <>
          <div className="text-body-regular text-text-secondary">{run.dataset?.name || "—"}</div>
          <div className="text-caption-2-regular text-text-tertiary">v{run.dataset?.version ?? "?"}</div>
        </>
      );
    case "owner":
      return <span className="text-caption-1-medium text-text-secondary">{run.owner?.username ? `@${run.owner.username}` : "—"}</span>;
    case "status":
      return <StatusChip domain="run_status" status={run.status} />;
    case "oa":
      return <span className="font-mono text-body-regular tabular-nums text-text-primary">{formatMetric(run.metrics?.oa)}</span>;
    case "aa":
      return <span className="font-mono text-body-regular tabular-nums text-text-secondary">{formatMetric(run.metrics?.aa)}</span>;
    case "kappa":
      return <span className="font-mono text-body-regular tabular-nums text-text-secondary">{formatMetric(run.metrics?.kappa)}</span>;
    case "seed":
      return <span className="font-mono text-caption-1-medium text-text-secondary">{run.seed}</span>;
    case "notes":
      return <span className="block max-w-[220px] truncate text-caption-1-medium text-text-tertiary" title={run.notes}>{run.notes || "—"}</span>;
    case "duration":
      return <span className="text-caption-1-medium text-text-tertiary">{formatDuration(run.duration_sec)}</span>;
    case "created_at":
      return <span className="whitespace-nowrap text-caption-1-medium text-text-tertiary">{formatDateTime(run.created_at)}</span>;
    default:
      return null;
  }
}

export function RunsTable({
  runs,
  compact = false,
  sort,
  onSortChange,
  selectable = false,
  selectedIds,
  onSelectionChange,
  toolbar,
}: {
  runs: RunSummary[];
  compact?: boolean;
  sort?: RunsSort;
  onSortChange?: (key: RunsSortKey) => void;
  selectable?: boolean;
  selectedIds?: Set<number>;
  onSelectionChange?: (ids: Set<number>) => void;
  toolbar?: ReactNode;
}) {
  const [visible, setVisible] = useState<Record<ColumnKey, boolean>>(loadVisible);
  const selected = selectedIds ?? new Set<number>();
  const selectedKeys = new Set([...selected].map(String));

  useEffect(() => {
    try {
      window.localStorage.setItem(STORAGE_KEY, JSON.stringify(visible));
    } catch {
      // ignore storage failures
    }
  }, [visible]);

  const shownColumns = compact ? COLUMNS.filter((column) => column.compact) : COLUMNS.filter((column) => visible[column.key]);
  const header = (id: RunsSortKey, label: ReactNode, align: "left" | "right" = "left") => (
    onSortChange
      ? <SortHeader id={id} label={label} sort={sort} onSortChange={onSortChange} align={align} />
      : label
  );

  return (
    <div className="flex flex-col gap-2">
      {!compact && (
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div className="flex flex-wrap items-center gap-2">{toolbar}</div>
          <ColumnPicker
            options={COLUMNS.map(({ key, label }) => ({ key, label }))}
            visible={visible}
            onChange={setVisible}
          />
        </div>
      )}
      <Table
        aria-label="实验列表"
        size={compact ? "md" : "sm"}
        containerClassName="w-full"
        selectionMode={selectable && !compact ? "multiple" : "none"}
        selectedKeys={selectedKeys}
        onSelectionChange={(keys) => {
          if (!onSelectionChange) return;
          const next = keys === "all"
            ? new Set(runs.map((run) => run.id))
            : new Set([...keys].map(Number));
          onSelectionChange(next);
        }}
      >
        <TableHeader>
          {selectable && !compact && (
            <TableColumn className="w-10">
              <Checkbox slot="selection" size="sm" aria-label="全选当前页实验" />
            </TableColumn>
          )}
          <TableColumn isRowHeader>{header("name", "实验")}</TableColumn>
          {shownColumns.map((column) => (
            <TableColumn key={column.key} className={column.align === "right" ? "text-right" : undefined}>
              {column.sort ? header(column.sort, column.label, column.align) : column.label}
            </TableColumn>
          ))}
        </TableHeader>
        <TableBody>
          {runs.map((run) => (
            <TableRow key={run.id} id={String(run.id)}>
              {selectable && !compact && (
                <TableCell>
                  <Checkbox slot="selection" size="sm" aria-label={`选择实验 #${run.id}`} />
                </TableCell>
              )}
              <TableCell>
                <Link to={`/runs/${run.id}`} className="flex min-w-0 flex-col">
                  <span className="truncate text-body-medium text-text-primary hover:text-accent-400">
                    <span className="me-1.5 font-mono text-caption-1-medium text-text-tertiary">#{run.id}</span>
                    {run.name}
                  </span>
                  <span className="text-caption-2-regular text-text-tertiary">{run.tmux_session ? `${run.device} · tmux ${run.tmux_session}` : run.device}</span>
                </Link>
              </TableCell>
              {shownColumns.map((column) => (
                <TableCell key={column.key} className={cellClass(column)}>
                  {renderCell(run, column.key)}
                </TableCell>
              ))}
            </TableRow>
          ))}
        </TableBody>
      </Table>
    </div>
  );
}
