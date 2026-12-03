import { useQuery, useQueryClient } from "@tanstack/react-query";
import {
  ArrowLeft,
  Download,
  GitCompareArrows,
  Image as ImageIcon,
  Layers3,
  Save,
  TriangleAlert,
} from "lucide-react";
import { useEffect, useMemo, useState } from "react";
import { Link, useNavigate, useParams, useSearchParams } from "react-router-dom";
import { toast } from "sonner";
import { api } from "../api/client";
import { ConfusionMatrix, MetricChart, PerClassHeatmap } from "../components/charts";
import { ImageLightbox } from "../components/ImageLightbox";
import { RunTable } from "../components/RunTable";
import { Chip, EmptyState, PageHeader, Panel, Spinner } from "../components/ui";
import { formatMetric, shortFingerprint } from "../lib/format";
import type { ComparisonPayload } from "../types";

export default function ComparePage() {
  const { id } = useParams();
  const comparisonId = Number(id) || null;
  const [searchParams, setSearchParams] = useSearchParams();
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const runIds = useMemo(
    () => (searchParams.get("runs") || "").split(",").map(Number).filter((value) => Number.isFinite(value) && value > 0),
    [searchParams],
  );
  const groupIds = useMemo(
    () => (searchParams.get("groups") || "").split(",").map(Number).filter((value) => Number.isFinite(value) && value > 0),
    [searchParams],
  );
  const [metric, setMetric] = useState<"oa" | "aa" | "kappa" | "loss">("oa");
  const [phase, setPhase] = useState("test");
  const [pickerRuns, setPickerRuns] = useState<Set<number>>(new Set());
  const [pickerGroups, setPickerGroups] = useState<Set<number>>(new Set());

  const { data: availableRuns } = useQuery({
    queryKey: ["runs", "compare-picker"],
    queryFn: () => api.runs({ limit: 200, status: "completed" }),
    enabled: !comparisonId && !runIds.length && !groupIds.length,
  });
  const { data: availableGroups } = useQuery({
    queryKey: ["groups"],
    queryFn: api.groups,
    enabled: !comparisonId && !runIds.length && !groupIds.length,
  });

  const { data: payload, isLoading } = useQuery({
    queryKey: ["comparison-preview", comparisonId, runIds.join(","), groupIds.join(",")],
    queryFn: () => {
      if (comparisonId) return api.comparison(comparisonId);
      return api.previewComparison({ name: "preview", run_ids: runIds, group_ids: groupIds, options: {} });
    },
    enabled: Boolean(comparisonId || runIds.length || groupIds.length),
  });

  useEffect(() => {
    setPhase("test");
  }, [runIds.join(","), groupIds.join(","), comparisonId]);

  const chartSeries = useMemo(() => {
    if (!payload) return [];
    return Object.entries(payload.series || {}).map(([runId, phases]) => {
      const points = phases[phase]?.length ? phases[phase] : phases.test || phases.val || phases.train || [];
      const run = payload.runs.find((item) => String(item.id) === runId);
      return {
        id: runId,
        label: run ? `#${run.id} ${run.model?.name || ""} seed ${run.seed}` : `#${runId}`,
        points,
      };
    });
  }, [payload, phase]);

  const startCompare = () => {
    const params = new URLSearchParams();
    if (pickerRuns.size) params.set("runs", Array.from(pickerRuns).join(","));
    if (pickerGroups.size) params.set("groups", Array.from(pickerGroups).join(","));
    if (!pickerRuns.size && !pickerGroups.size) {
      toast.error("至少选择一个实验或实验组");
      return;
    }
    setSearchParams(params);
  };

  const save = async () => {
    if (!payload) return;
    const name = window.prompt("保存对比名称", `对比 ${new Date().toLocaleString("zh-CN")}`);
    if (!name) return;
    try {
      const saved = await api.saveComparison({ name, run_ids: runIds, group_ids: groupIds, options: {} });
      toast.success("对比已保存");
      queryClient.invalidateQueries({ queryKey: ["comparisons"] });
      navigate(`/compare/${saved.id}`);
    } catch (error) {
      toast.error("保存失败", { description: (error as Error).message });
    }
  };

  if (!comparisonId && !runIds.length && !groupIds.length) {
    return (
      <div className="fade-in page-stack">
        <PageHeader
          eyebrow="Compare"
          title="对比中心"
          subtitle="选择实验或实验组，比较最终指标、训练曲线、逐类精度、混淆矩阵、分类图和配置差异。"
        />
        <div className="grid gap-5 xl:grid-cols-[1.4fr_1fr]">
          <Panel className="overflow-hidden">
            <div className="flex items-center justify-between border-b border-line/60 px-4 py-3">
              <div className="flex items-center gap-2 text-sm font-semibold text-slate-100">
                <GitCompareArrows size={15} className="text-cyan-300" /> 选择实验
              </div>
              <span className="text-[10px] text-slate-500">最多 8 个</span>
            </div>
            {availableRuns?.items?.length ? (
              <RunTable
                runs={availableRuns.items.slice(0, 80)}
                selected={pickerRuns}
                onToggle={(runId) =>
                  setPickerRuns((prev) => {
                    const next = new Set(prev);
                    if (next.has(runId)) next.delete(runId);
                    else if (next.size < 8) next.add(runId);
                    return next;
                  })
                }
              />
            ) : (
              <EmptyState
                title="没有可对比的已完成实验"
                description="先完成至少两个实验，再回到这里做指标、曲线和分类图对比。"
                action={
                  <Link className="btn btn-primary" to="/runs/new">
                    新建实验
                  </Link>
                }
              />
            )}
          </Panel>
          <div className="space-y-5">
            <Panel className="overflow-hidden">
              <div className="border-b border-line/60 px-4 py-3 text-sm font-semibold text-slate-100">选择实验组</div>
              {availableGroups?.length ? (
                <div className="max-h-[420px] divide-y divide-line/40 overflow-auto">
                  {availableGroups.map((group) => (
                    <label key={group.id} className="flex cursor-pointer items-center gap-3 px-4 py-3 hover:bg-slate-800/30">
                      <input
                        type="checkbox"
                        className="h-3.5 w-3.5 accent-cyan-400"
                        checked={pickerGroups.has(group.id)}
                        onChange={() => {
                          setPickerGroups((prev) => {
                            const next = new Set(prev);
                            if (next.has(group.id)) next.delete(group.id);
                            else if (next.size < 4) next.add(group.id);
                            return next;
                          });
                        }}
                      />
                      <div className="min-w-0 flex-1">
                        <div className="truncate text-[12px] text-slate-200">{group.name}</div>
                        <div className="text-[10px] text-slate-500">
                          {group.run_count} runs · OA {formatMetric(group.aggregate.oa?.mean)} ± {formatMetric(group.aggregate.oa?.std)}
                        </div>
                      </div>
                    </label>
                  ))}
                </div>
              ) : (
                <div className="px-4 py-8 text-center text-xs text-slate-500">暂无实验组</div>
              )}
            </Panel>
            <button
              className="btn btn-primary w-full"
              onClick={startCompare}
              disabled={pickerRuns.size + pickerGroups.size === 0}
            >
              <GitCompareArrows size={15} /> 开始对比 ({pickerRuns.size + pickerGroups.size})
            </button>
            <Panel className="p-4">
              <div className="mb-2 flex items-center gap-2 text-xs font-semibold text-slate-300">
                <Layers3 size={13} className="text-cyan-300" /> 已保存的对比
              </div>
              <SavedComparisons />
            </Panel>
          </div>
        </div>
      </div>
    );
  }

  if (isLoading || !payload) {
    return (
      <div className="flex h-[60vh] items-center justify-center gap-2 text-sm text-slate-500">
        <Spinner /> 生成对比…
      </div>
    );
  }

  const rows = payload.summary_table || [];
  const baseline = rows[0];
  const phaseOptions = Array.from(
    new Set(
      Object.values(payload.series || {}).flatMap((phases) => Object.keys(phases)),
    ),
  );

  return (
    <div className="fade-in page-stack">
      <div className="flex items-center justify-between">
        <button className="btn btn-ghost btn-sm" onClick={() => navigate("/compare")}>
          <ArrowLeft size={14} /> 对比中心
        </button>
        <div className="flex flex-wrap gap-2">
          {payload.comparison && (
            <>
              <a className="btn btn-sm" href={api.comparisonExportUrl(payload.comparison.id, "csv")}>
                <Download size={13} /> CSV
              </a>
              <a className="btn btn-sm" href={api.comparisonExportUrl(payload.comparison.id, "markdown")}>
                <Download size={13} /> Markdown
              </a>
            </>
          )}
          {!payload.comparison && (
            <button className="btn btn-sm" onClick={save}>
              <Save size={13} /> 保存对比
            </button>
          )}
        </div>
      </div>

      <PageHeader
        eyebrow={payload.comparison ? "Saved Comparison" : "Comparison"}
        title={payload.comparison?.name || "实验对比"}
        subtitle={`${payload.runs.length} 个 run · ${payload.split_fingerprints.length} 个 split 指纹 · ${payload.config_diff.length} 个参数差异`}
      />

      {payload.warnings?.length > 0 && (
        <div className="rounded-xl border border-amber/25 bg-amber/5 p-3">
          <div className="flex items-center gap-2 text-xs font-medium text-amber-200">
            <TriangleAlert size={14} /> 对比警告
          </div>
          <ul className="mt-1 space-y-1 text-[11px] text-amber-200/70">
            {payload.warnings.map((warning, index) => (
              <li key={index}>· {warning}</li>
            ))}
          </ul>
        </div>
      )}

      <Panel className="overflow-hidden">
        <div className="border-b border-line/60 px-4 py-3 text-sm font-semibold text-slate-100">最终指标</div>
        <div className="table-wrap border-0">
          <table className="data-table min-w-[760px]">
            <thead>
              <tr>
                <th>Run</th>
                <th>Model</th>
                <th>Dataset</th>
                <th>Seed</th>
                <th className="text-right">OA</th>
                <th className="text-right">Δ OA</th>
                <th className="text-right">AA</th>
                <th className="text-right">Kappa</th>
                <th className="text-right">Best epoch</th>
              </tr>
            </thead>
            <tbody>
              {rows.map((row, index) => (
                <tr key={row.run_id}>
                  <td>
                    <Link to={`/runs/${row.run_id}`} className="text-[12px] text-slate-200 hover:text-cyan-200">
                      {row.label}
                    </Link>
                  </td>
                  <td className="text-[11px] text-slate-400">{row.model}</td>
                  <td className="text-[11px] text-slate-400">{row.dataset}</td>
                  <td className="mono text-[11px] text-slate-400">{row.seed}</td>
                  <td className="mono text-right text-[12px] text-cyan-200">{formatMetric(row.oa)}</td>
                  <td className="mono text-right text-[11px] text-slate-400">
                    {index === 0 || row.oa === null || baseline?.oa === null
                      ? "—"
                      : `${(Number(row.oa) - Number(baseline.oa)).toFixed(2)}`}
                  </td>
                  <td className="mono text-right text-[12px] text-slate-300">{formatMetric(row.aa)}</td>
                  <td className="mono text-right text-[12px] text-slate-300">{formatMetric(row.kappa)}</td>
                  <td className="mono text-right text-[11px] text-slate-400">{row.best_epoch ?? "—"}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </Panel>

      <div className="grid gap-5 xl:grid-cols-[1.55fr_1fr]">
        <Panel className="p-4">
          <div className="mb-3 flex flex-wrap items-center justify-between gap-2">
            <div className="text-sm font-semibold text-slate-100">训练曲线</div>
            <div className="flex flex-wrap gap-1">
              {(["oa", "aa", "kappa", "loss"] as const).map((item) => (
                <button
                  key={item}
                  className={`btn btn-sm ${metric === item ? "border-cyan/40 bg-cyan/10 text-cyan-200" : "btn-ghost"}`}
                  onClick={() => setMetric(item)}
                >
                  {item.toUpperCase()}
                </button>
              ))}
              <select className="select ml-1 w-24 py-1 text-[11px]" value={phase} onChange={(event) => setPhase(event.target.value)}>
                {phaseOptions.map((item) => (
                  <option key={item} value={item}>
                    {item}
                  </option>
                ))}
              </select>
            </div>
          </div>
          <MetricChart series={chartSeries} metric={metric} height={320} />
        </Panel>
        <Panel className="p-4">
          <div className="mb-3 flex items-center justify-between">
            <div className="text-sm font-semibold text-slate-100">逐类精度</div>
            <span className="text-[10px] text-slate-500">{payload.per_class.classes.length} 类</span>
          </div>
          <PerClassHeatmap classes={payload.per_class.classes} rows={payload.per_class.rows} />
        </Panel>
      </div>

      <Panel className="p-4">
        <div className="mb-3 text-sm font-semibold text-slate-100">配置差异</div>
        {payload.config_diff.length ? (
          <div className="table-wrap border-0">
            <table className="data-table min-w-[700px]">
              <thead>
                <tr>
                  <th>参数</th>
                  {rows.map((row) => (
                    <th key={row.run_id} className="text-right">{row.label}</th>
                  ))}
                </tr>
              </thead>
              <tbody>
                {payload.config_diff.map((diff) => (
                  <tr key={diff.key}>
                    <td className="mono text-[11px] text-cyan-200">{diff.key}</td>
                    {rows.map((row) => (
                      <td key={row.run_id} className="mono text-right text-[11px] text-slate-300">
                        {formatValue(diff.values[String(row.run_id)])}
                      </td>
                    ))}
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        ) : (
          <div className="text-sm text-slate-500">所选实验的参数完全一致。</div>
        )}
      </Panel>

      <div className="grid gap-5 xl:grid-cols-2">
        <Panel className="p-4">
          <div className="mb-3 flex items-center gap-2 text-sm font-semibold text-slate-100">
            <ImageIcon size={15} className="text-cyan-300" /> 分类图对比
          </div>
          <div className="grid gap-3 sm:grid-cols-2">
            {rows.map((row) => (
              <div key={row.run_id}>
                <ImageLightbox src={row.map_url || null} alt={row.label} className="aspect-square" caption={row.label} />
              </div>
            ))}
          </div>
        </Panel>
        <Panel className="p-4">
          <div className="mb-3 text-sm font-semibold text-slate-100">混淆矩阵</div>
          <div className="grid gap-4 sm:grid-cols-2">
            {payload.runs.map((run) => {
              const matrix = (run.metrics as any)?.confusion_matrix;
              if (!matrix?.length) return null;
              return (
                <div key={run.id} className="rounded-lg border border-line/50 bg-panel2/30 p-2">
                  <div className="mb-1 truncate text-[10px] text-slate-400">{run.name}</div>
                  <ConfusionMatrix matrix={matrix} classNames={run.dataset?.class_names || []} />
                </div>
              );
            })}
          </div>
        </Panel>
      </div>

      {payload.groups?.length > 0 && (
        <Panel className="p-4">
          <div className="mb-3 text-sm font-semibold text-slate-100">实验组聚合</div>
          <div className="grid gap-3 md:grid-cols-2">
            {payload.groups.map((group) => (
              <div key={group.id} className="rounded-xl border border-line/60 bg-panel2/30 p-3">
                <div className="flex items-center justify-between">
                  <div className="text-[12px] text-slate-200">{group.name}</div>
                  <Chip tone="cyan">{group.run_count} runs</Chip>
                </div>
                <div className="mt-2 grid grid-cols-3 gap-2 text-center text-[10px]">
                  {(["oa", "aa", "kappa"] as const).map((key) => (
                    <div key={key} className="rounded-lg border border-line/50 p-2">
                      <div className="mono text-sm text-cyan-200">{formatMetric(group.aggregate[key]?.mean)}</div>
                      <div className="text-slate-500">{key} ± {formatMetric(group.aggregate[key]?.std)}</div>
                    </div>
                  ))}
                </div>
              </div>
            ))}
          </div>
        </Panel>
      )}

      <div className="text-[10px] text-slate-600">
        split fingerprints: {payload.split_fingerprints.map((fingerprint) => shortFingerprint(fingerprint)).join(" · ") || "—"}
      </div>
    </div>
  );
}

function formatValue(value: unknown): string {
  if (value === null || value === undefined) return "—";
  if (typeof value === "object") return JSON.stringify(value);
  return String(value);
}

function SavedComparisons() {
  const { data } = useQuery({ queryKey: ["comparisons"], queryFn: api.comparisons });
  if (!data?.length) return <div className="text-[11px] text-slate-500">暂无保存的对比。</div>;
  return (
    <div className="space-y-1">
      {data.slice(0, 8).map((item: any) => (
        <Link key={item.id} to={`/compare/${item.id}`} className="flex items-center justify-between rounded-lg border border-line/50 bg-panel2/30 px-2.5 py-2 text-[11px] text-slate-300 transition hover:border-cyan/30">
          <span className="truncate">{item.name}</span>
          <span className="text-[9px] text-slate-600">{item.run_ids?.length || 0} runs</span>
        </Link>
      ))}
    </div>
  );
}
