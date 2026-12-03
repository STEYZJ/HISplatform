import { useQuery } from "@tanstack/react-query";
import { useMemo, useState } from "react";
import { Link, useSearchParams } from "react-router-dom";
import { RiGitMergeLine, RiPlayListLine, RiSearchLine } from "@remixicon/react";
import { api } from "@/lib/api";
import { AppFrame } from "@/src/layout/AppFrame";
import { Button } from "@/components/base/buttons/button";
import { Input } from "@/components/base/input/input";
import { Checkbox } from "@/components/base/checkbox/checkbox";
import { Chip } from "@/components/base/badges/chip";
import { Heatmap, MetricChart } from "@/src/components/charts";
import { EmptyState, SectionHeader, Surface } from "@/src/components/ui";
import { formatMetric } from "@/lib/format";

export default function ComparePage() {
  const [params, setParams] = useSearchParams();
  const initialRuns = useMemo(() => (params.get("runs") || "").split(",").map(Number).filter(Boolean), [params]);
  const [selected, setSelected] = useState<number[]>(initialRuns);
  const [metric, setMetric] = useState<"oa" | "aa" | "kappa" | "loss">("oa");
  const [query, setQuery] = useState("");
  const { data: available } = useQuery({
    queryKey: ["runs", "compare", query],
    queryFn: () => api.runs({ status: "completed", q: query || undefined, limit: 200 }),
  });
  const { data: payload, isLoading } = useQuery({
    queryKey: ["comparison-preview", selected],
    queryFn: () => api.previewComparison({ name: "preview", run_ids: selected, group_ids: [], options: {} }),
    enabled: selected.length >= 2,
  });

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
      actions={<Button leadingIcon={RiGitMergeLine} disabled={selected.length < 2} onClick={() => setParams({ runs: selected.join(",") })}>开始对比 ({selected.length})</Button>}
    >
      {!payload ? (
        <div className="grid gap-4 xl:grid-cols-[minmax(0,1fr)_360px]">
          <Surface>
            <SectionHeader title="选择实验" subtitle="勾选 2–8 个已完成实验" actions={<span className="text-caption-1-medium text-text-tertiary">{available ? `${available.total} 个匹配 · 显示 ${available.items.length}` : ""}</span>} />
            <Input
              aria-label="搜索可对比实验"
              placeholder="搜索实验名称、模型或数据集"
              className="mt-3"
              value={query}
              onChange={setQuery}
              leadingIcon={RiSearchLine}
            />
            <div className="mt-3 flex max-h-[480px] flex-col divide-y divide-border-secondary overflow-auto">
              {(available?.items || []).map((run) => (
                <label key={run.id} className="flex cursor-pointer items-center gap-3 py-3">
                  <Checkbox isSelected={selected.includes(run.id)} onChange={(checked) => setSelected((prev) => checked ? [...prev, run.id] : prev.filter((id) => id !== run.id))} aria-label={run.name} />
                  <span className="min-w-0 flex-1">
                    <span className="block truncate text-body-medium text-text-primary">#{run.id} {run.name}</span>
                    <span className="block text-caption-2-regular text-text-tertiary">{run.model?.name} · {run.dataset?.slug} · 种子 {run.seed}</span>
                  </span>
                  <span className="font-mono text-body-medium text-text-primary">{formatMetric(run.metrics?.oa)}</span>
                </label>
              ))}
              {!available?.items.length && <EmptyState icon={<RiPlayListLine className="size-6" />} title="没有可对比的已完成实验" description="先完成至少两个实验。" action={<Link to="/runs/new"><Button variant="secondary">新建实验</Button></Link>} />}
            </div>
          </Surface>
          <Surface>
            <SectionHeader title="已选实验" subtitle="2–8 个" />
            <div className="mt-3 flex flex-wrap gap-1.5">
              {selected.map((id) => <Chip key={id} color="blue">#{id}</Chip>)}
              {!selected.length && <span className="text-body-regular text-text-tertiary">尚未选择</span>}
            </div>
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
            <div className="mt-3 overflow-x-auto">
              <table className="w-full min-w-[760px] text-left">
                <thead className="text-caption-1-medium text-text-tertiary">
                  <tr><th className="py-2">实验</th><th>模型</th><th>数据集</th><th className="text-right">OA</th><th className="text-right">AA</th><th className="text-right">Kappa</th><th className="text-right">最佳轮次</th></tr>
                </thead>
                <tbody className="divide-y divide-border-secondary text-body-regular">
                  {rows.map((row: any) => (
                    <tr key={row.run_id}>
                      <td className="py-3 text-text-primary">{row.label}</td>
                      <td className="text-text-secondary">{row.model}</td>
                      <td className="text-text-secondary">{row.dataset}</td>
                      <td className="text-right font-mono text-text-primary">{formatMetric(row.oa)}</td>
                      <td className="text-right font-mono text-text-secondary">{formatMetric(row.aa)}</td>
                      <td className="text-right font-mono text-text-secondary">{formatMetric(row.kappa)}</td>
                      <td className="text-right font-mono text-text-tertiary">{row.best_epoch ?? "—"}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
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
            <div className="mt-3 overflow-x-auto">
              <table className="w-full min-w-[700px] text-left">
                <thead className="text-caption-1-medium text-text-tertiary"><tr><th className="py-2">参数</th>{rows.map((row: any) => <th key={row.run_id} className="text-right">{row.label}</th>)}</tr></thead>
                <tbody className="divide-y divide-border-secondary text-body-regular">
                  {payload.config_diff.map((diff) => (
                    <tr key={diff.key}>
                      <td className="py-2 font-mono text-caption-1-medium text-accent-400">{diff.key}</td>
                      {rows.map((row: any) => <td key={row.run_id} className="text-right font-mono text-caption-1-medium text-text-secondary">{String(diff.values[String(row.run_id)] ?? "—")}</td>)}
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </Surface>
        </div>
      )}
    </AppFrame>
  );
}
