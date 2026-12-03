import { Link } from "react-router-dom";
import type { RunSummary } from "../types";
import { cn, formatDuration, formatMetric, metricTone, statusMeta, timeAgo } from "../lib/format";
import { StatusBadge } from "./ui";

export function RunTable({
  runs,
  selected,
  onToggle,
  compact = false,
}: {
  runs: RunSummary[];
  selected?: Set<number>;
  onToggle?: (id: number) => void;
  compact?: boolean;
}) {
  if (!runs.length) {
    return (
      <div className="flex flex-col items-center justify-center px-6 py-12 text-center text-sm text-slate-500">
        暂无实验记录
      </div>
    );
  }
  return (
    <div className="table-wrap border-0">
      <table className="data-table">
        <thead>
          <tr>
            {onToggle && <th className="w-8" />}
            <th>实验</th>
            <th>模型 / 数据集</th>
            <th>状态</th>
            <th className="text-right">OA</th>
            <th className="text-right">AA</th>
            <th className="text-right">Kappa</th>
            <th>Seed</th>
            {!compact && <th>Stage</th>}
            <th className="text-right">耗时</th>
            <th className="text-right">创建</th>
          </tr>
        </thead>
        <tbody>
          {runs.map((run) => {
            const meta = statusMeta(run.status);
            return (
              <tr key={run.id} className="group">
                {onToggle && (
                  <td>
                    <input
                      type="checkbox"
                      className="h-3.5 w-3.5 accent-cyan-400"
                      checked={selected?.has(run.id) || false}
                      onChange={(event) => {
                        event.stopPropagation();
                        onToggle(run.id);
                      }}
                      onClick={(event) => event.stopPropagation()}
                    />
                  </td>
                )}
                <td>
                  <Link to={`/runs/${run.id}`} className="block">
                    <div className="flex items-center gap-2">
                      <span className="mono text-[11px] text-slate-500">#{run.id}</span>
                      <span className="max-w-[260px] truncate text-[13px] font-medium text-slate-200 group-hover:text-cyan-200">
                        {run.name}
                      </span>
                      {run.kind === "inference" && (
                        <span className="chip border-violet-500/30 bg-violet-500/10 text-violet-200">推理</span>
                      )}
                    </div>
                    {!compact && (
                      <div className="mt-0.5 text-[11px] text-slate-500">
                        {run.device} · {run.split_fingerprint ? run.split_fingerprint.slice(0, 8) : "no split"}
                      </div>
                    )}
                  </Link>
                </td>
                <td>
                  <div className="text-[12px] text-slate-300">{run.model?.name || "—"}</div>
                  <div className="text-[11px] text-slate-500">
                    {run.dataset?.slug || "—"}
                    {run.dataset?.version ? ` v${run.dataset.version}` : ""}
                  </div>
                </td>
                <td>
                  <StatusBadge status={run.status} />
                  {run.status === "failed" && run.error && (
                    <div className="mt-1 max-w-[180px] truncate text-[10px] text-rose-300/80" title={run.error}>
                      {run.error}
                    </div>
                  )}
                </td>
                <td className={cn("mono text-right text-[12px]", metricTone(run.metrics?.oa))}>
                  {formatMetric(run.metrics?.oa)}
                </td>
                <td className={cn("mono text-right text-[12px]", metricTone(run.metrics?.aa))}>
                  {formatMetric(run.metrics?.aa)}
                </td>
                <td className={cn("mono text-right text-[12px]", metricTone(run.metrics?.kappa))}>
                  {formatMetric(run.metrics?.kappa)}
                </td>
                <td className="mono text-[12px] text-slate-300">{run.seed}</td>
                {!compact && <td className="text-[11px] text-slate-400">{run.stage || "—"}</td>}
                <td className="mono text-right text-[11px] text-slate-400">{formatDuration(run.duration_sec)}</td>
                <td className="text-right text-[11px] text-slate-500">{timeAgo(run.created_at)}</td>
              </tr>
            );
          })}
        </tbody>
      </table>
    </div>
  );
}
