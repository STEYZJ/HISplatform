import { useQuery } from "@tanstack/react-query";
import { useMemo, useState } from "react";
import { Link, useSearchParams } from "react-router-dom";
import { RiGitMergeLine, RiPlayListLine } from "@remixicon/react";
import { api } from "@/lib/api";
import { AppFrame } from "@/src/layout/AppFrame";
import { Button } from "@/components/base/buttons/button";
import { Checkbox } from "@/components/base/checkbox/checkbox";
import { Table, TableBody, TableCell, TableColumn, TableHeader, TableRow } from "@/components/base/table/table";
import { Chip } from "@/components/base/badges/chip";
import { Heatmap, MetricChart } from "@/src/components/charts";
import { EMPTY_RUN_FILTERS, RunFilterBar, runFilterParams, type RunFilterState } from "@/src/components/RunFilterBar";
import { EmptyState, SectionHeader, Surface } from "@/src/components/ui";
import { formatMetric } from "@/lib/format";

const PAGE_SIZE = 50;

export default function ComparePage() {
  const [params, setParams] = useSearchParams();
  const initialRuns = useMemo(() => (params.get("runs") || "").split(",").map(Number).filter(Boolean), [params]);
  const started = Boolean(params.get("runs"));
  const [selected, setSelected] = useState<number[]>(initialRuns);
  const [metric, setMetric] = useState<"oa" | "aa" | "kappa" | "loss">("oa");
  const [filters, setFilters] = useState<RunFilterState>({ ...EMPTY_RUN_FILTERS, status: "completed" });
  const [page, setPage] = useState(0);
  const { data: available } = useQuery({
    queryKey: ["runs", "compare", filters, page],
    queryFn: () => api.runs(runFilterParams({ ...filters, status: "completed" }, PAGE_SIZE, page * PAGE_SIZE)),
  });
  const preview = useQuery({
    queryKey: ["comparison-preview", params.get("runs")],
    queryFn: () => api.previewComparison({ name: "preview", run_ids: initialRuns, group_ids: [], options: {} }),
    enabled: started && initialRuns.length >= 2,
  });
  const payload = started ? preview.data : undefined;
  const isLoading = started ? preview.isLoading : false;

  const series = useMemo(() => {
    if (!payload) return [];
    return Object.entries(payload.series).map(([runId, phases]) => {
      const points = phases.test?.length ? phases.test : phases.val || phases.train || [];
      const run = payload.runs.find((item) => String(item.id) === runId);
      return { id: runId, label: run ? `#${run.id} ${run.model?.name || ""} seed ${run.seed}` : `#${runId}`, points };
    });
  }, [payload]);
  const rows = payload?.summary_table || [];
  const hasCurves = series.some((item) => item.points.length > 1);

  return (
    <AppFrame
      title="对比中心"
      eyebrow="对比中心"
      actions={
        started ? (
          <Button variant="secondary" onClick={() => setParams({})}>重新选择</Button>
        ) : (
          <Button leadingIcon={RiGitMergeLine} disabled={selected.length < 2 || selected.length > 8} onClick={() => setParams({ runs: selected.join(",") })}>开始对比 ({selected.length})</Button>
        )
      }
    >
      {!payload ? (
        <div className="grid gap-4 xl:grid-cols-[minmax(0,1fr)_360px]">
          <Surface>
            <SectionHeader title="选择实验" subtitle="先选模型，再按数据集、日期、参数筛选；勾选 2–8 个" actions={<span className="text-caption-1-medium text-text-tertiary">{available ? `${available.total} 个匹配 · 显示 ${available.items.length}` : ""}</span>} />
            <div className="mt-3">
              <RunFilterBar filters={filters} onChange={(next) => { setFilters(next); setPage(0); }} showStatus={false} />
            </div>
            <div className="mt-3 flex max-h-[480px] flex-col divide-y divide-border-secondary overflow-auto">
              {(available?.items || []).map((run) => {
                const checked = selected.includes(run.id);
                return (
                  <label key={run.id} className={`flex items-center gap-3 rounded-xl px-2 py-3 transition ${!checked && selected.length >= 8 ? "opacity-45" : "cursor-pointer hover:bg-background-secondary-hover"}`}>
                    <Checkbox isSelected={checked} isDisabled={!checked && selected.length >= 8} onChange={(value) => setSelected((prev) => value ? [...prev, run.id] : prev.filter((id) => id !== run.id))} aria-label={run.name} />
                    <span className="min-w-0 flex-1">
                      <span className="block truncate text-body-medium text-text-primary">#{run.id} {run.name}</span>
                      <span className="block text-caption-2-regular text-text-tertiary">{run.model?.name} · {run.dataset?.name} · 种子 {run.seed}</span>
                    </span>
                    <span className="font-mono text-body-medium text-text-primary">{formatMetric(run.metrics?.oa)}</span>
                  </label>
                );
              })}
              {!available?.items.length && <EmptyState icon={<RiPlayListLine className="size-6" />} title="没有可对比的已完成实验" description="调整模型或筛选条件，或先完成实验。" action={<Link to="/runs/new"><Button variant="secondary">新建实验</Button></Link>} />}
            </div>
            {available?.items.length ? (
              <div className="mt-3 flex flex-wrap items-center justify-between gap-3 border-t border-border-secondary pt-3">
                <span className="text-caption-1-medium text-text-tertiary">
                  第 {page * PAGE_SIZE + 1}–{Math.min((page + 1) * PAGE_SIZE, available.total)} 条，共 {available.total} 条
                </span>
                <div className="flex items-center gap-2">
                  <Button size="small" variant="secondary" disabled={page === 0} onClick={() => setPage((value) => Math.max(0, value - 1))}>上一页</Button>
                  <span className="font-mono text-caption-1-medium text-text-tertiary">{page + 1} / {Math.max(1, Math.ceil(available.total / PAGE_SIZE))}</span>
                  <Button size="small" variant="secondary" disabled={page + 1 >= Math.ceil(available.total / PAGE_SIZE)} onClick={() => setPage((value) => value + 1)}>下一页</Button>
                </div>
              </div>
            ) : null}
          </Surface>
          <Surface>
            <SectionHeader title="已选实验" subtitle="2–8 个" />
            <div className="mt-3 flex flex-wrap gap-1.5">
              {selected.map((id) => (
                <button key={id} type="button" onClick={() => setSelected((prev) => prev.filter((item) => item !== id))} aria-label={`移除实验 #${id}`}>
                  <Chip color="blue">#{id} ×</Chip>
                </button>
              ))}
              {!selected.length && <span className="text-body-regular text-text-tertiary">尚未选择</span>}
            </div>
            {selected.length > 0 && (
              <Button size="small" variant="secondary" className="mt-3" onClick={() => setSelected([])}>清空选择</Button>
            )}
          </Surface>
        </div>
      ) : (
        <div className="flex flex-col gap-4">
          {payload.warnings.length > 0 && (
            <Surface className="border border-status-yellow-text/20 bg-status-yellow-background">
              <div className="text-body-medium text-status-yellow-text">{payload.warnings.join("；")}</div>
            </Surface>
          )}
          <Surface>
            <SectionHeader title="最终指标" subtitle={`${rows.length} 个实验 · ${payload.config_diff.length} 个参数差异`} />
            <div className="mt-3">
              <Table aria-label="最终指标" size="sm">
                <TableHeader>
                  <TableColumn isRowHeader>实验</TableColumn>
                  <TableColumn>模型</TableColumn>
                  <TableColumn>数据集</TableColumn>
                  <TableColumn className="text-right">OA</TableColumn>
                  <TableColumn className="text-right">AA</TableColumn>
                  <TableColumn className="text-right">Kappa</TableColumn>
                  <TableColumn className="text-right">最佳轮次</TableColumn>
                </TableHeader>
                <TableBody>
                  {rows.map((row: any) => (
                    <TableRow key={row.run_id} id={String(row.run_id)}>
                      <TableCell className="text-text-primary">{row.label}</TableCell>
                      <TableCell className="text-text-secondary">{row.model}</TableCell>
                      <TableCell className="text-text-secondary">{row.dataset}</TableCell>
                      <TableCell className="text-right font-mono text-text-primary">{formatMetric(row.oa)}</TableCell>
                      <TableCell className="text-right font-mono text-text-secondary">{formatMetric(row.aa)}</TableCell>
                      <TableCell className="text-right font-mono text-text-secondary">{formatMetric(row.kappa)}</TableCell>
                      <TableCell className="text-right font-mono text-text-tertiary">{row.best_epoch ?? "—"}</TableCell>
                    </TableRow>
                  ))}
                </TableBody>
              </Table>
            </div>
          </Surface>
          <div className="grid gap-4 xl:grid-cols-[minmax(0,1fr)_minmax(0,1fr)]">
            <Surface>
              <SectionHeader title="训练曲线" actions={<div className="flex gap-1">{(["oa", "aa", "kappa", "loss"] as const).map((item) => <Button key={item} size="small" variant={metric === item ? "primary" : "secondary"} onClick={() => setMetric(item)}>{item.toUpperCase()}</Button>)}</div>} />
              <div className="mt-3">
                {hasCurves ? (
                  <MetricChart series={series} metric={metric} height={320} />
                ) : (
                  <div className="flex h-[320px] flex-col items-center justify-center rounded-xl bg-background-primary-default/40 px-6 text-center">
                    <div className="text-body-large-medium text-text-primary">历史导入实验只有最终指标</div>
                    <p className="mt-1 max-w-sm text-body-regular text-text-tertiary">所选实验没有逐 epoch 记录；最终指标、逐类精度和配置差异仍可对比。</p>
                  </div>
                )}
              </div>
            </Surface>
            <Surface>
              <SectionHeader title="逐类精度" subtitle={`${payload.per_class.classes.length} 类`} />
              <div className="mt-3"><Heatmap classes={payload.per_class.classes} rows={payload.per_class.rows} /></div>
            </Surface>
          </div>
          <Surface>
            <SectionHeader title="配置差异" />
            <div className="mt-3">
              <Table aria-label="配置差异" size="sm">
                <TableHeader>
                  <TableColumn isRowHeader>参数</TableColumn>
                  {rows.map((row: any) => <TableColumn key={row.run_id} className="text-right">{row.label}</TableColumn>)}
                </TableHeader>
                <TableBody>
                  {payload.config_diff.map((diff) => (
                    <TableRow key={diff.key} id={diff.key}>
                      <TableCell className="font-mono text-caption-1-medium text-accent-400">{diff.key}</TableCell>
                      {rows.map((row: any) => <TableCell key={row.run_id} className="text-right font-mono text-caption-1-medium text-text-secondary">{String(diff.values[String(row.run_id)] ?? "—")}</TableCell>)}
                    </TableRow>
                  ))}
                </TableBody>
              </Table>
            </div>
          </Surface>
        </div>
      )}
    </AppFrame>
  );
}
