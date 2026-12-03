import { Link } from "react-router-dom";
import type { RunSummary } from "@/types";
import { Table, TableBody, TableCell, TableColumn, TableHeader, TableRow } from "@/components/base/table/table";
import { StatusChip } from "./ui";
import { formatMetric, formatDuration, timeAgo } from "@/lib/format";

export function RunsTable({ runs, compact = false }: { runs: RunSummary[]; compact?: boolean }) {
  return (
    <Table aria-label="实验列表" containerClassName="w-full">
      <TableHeader>
        <TableColumn isRowHeader>实验</TableColumn>
        <TableColumn>模型 / 数据集</TableColumn>
        {!compact && <TableColumn>用户</TableColumn>}
        <TableColumn>状态</TableColumn>
        <TableColumn className="text-right">OA</TableColumn>
        {!compact && <TableColumn className="text-right">AA</TableColumn>}
        {!compact && <TableColumn className="text-right">Kappa</TableColumn>}
        <TableColumn>种子</TableColumn>
        {!compact && <TableColumn>阶段 / 标签 / 备注</TableColumn>}
        {!compact && <TableColumn className="text-right">耗时</TableColumn>}
        {!compact && <TableColumn className="text-right">创建</TableColumn>}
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
              <TableCell className="max-w-[240px]">
                <div className="truncate text-caption-1-medium text-text-secondary" title={run.stage || "—"}>{run.stage || "—"}</div>
                {run.tags.length > 0 && <div className="truncate text-caption-2-regular text-text-tertiary" title={run.tags.join("、")}>{run.tags.join(" · ")}</div>}
                {run.notes && <div className="truncate text-caption-2-regular text-text-tertiary" title={run.notes}>{run.notes}</div>}
              </TableCell>
            )}
            {!compact && <TableCell className="text-right text-caption-1-medium text-text-tertiary">{formatDuration(run.duration_sec)}</TableCell>}
            {!compact && <TableCell className="text-right text-caption-1-medium text-text-tertiary">{timeAgo(run.created_at)}</TableCell>}
          </TableRow>
        ))}
      </TableBody>
    </Table>
  );
}
