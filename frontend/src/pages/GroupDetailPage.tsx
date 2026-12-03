import { useQuery } from "@tanstack/react-query";
import { ArrowLeft, GitCompareArrows, Layers3 } from "lucide-react";
import { Link, useNavigate, useParams } from "react-router-dom";
import { api } from "../api/client";
import { MetricChart } from "../components/charts";
import { RunTable } from "../components/RunTable";
import { Chip, MetricCard, PageHeader, Panel, Spinner } from "../components/ui";
import { formatMetric, metricTone } from "../lib/format";

export default function GroupDetailPage() {
  const { id } = useParams();
  const groupId = Number(id);
  const navigate = useNavigate();
  const { data: group, isLoading } = useQuery({
    queryKey: ["group", groupId],
    queryFn: () => api.group(groupId),
    enabled: Number.isFinite(groupId),
    refetchInterval: (queryData) =>
      queryData.state.data?.runs?.some((run) => ["running", "starting", "queued"].includes(run.status)) ? 5000 : false,
  });

  if (isLoading || !group) {
    return (
      <div className="flex h-[60vh] items-center justify-center gap-2 text-sm text-slate-500">
        <Spinner /> 加载实验组…
      </div>
    );
  }

  const series = group.runs
    .filter((run) => run.status === "completed")
    .map((run) => ({
      id: run.id,
      label: `seed ${run.seed} · OA ${formatMetric(run.metrics?.oa)}`,
      points: [],
    }));

  return (
    <div className="fade-in page-stack">
      <button className="btn btn-ghost btn-sm" onClick={() => navigate("/runs")}>
        <ArrowLeft size={14} /> 实验列表
      </button>
      <PageHeader
        eyebrow="Run Group"
        title={group.name}
        subtitle={`${group.model?.name || "—"} · ${group.run_count} 个重复实验 · seeds ${group.seeds.join(", ")}`}
        actions={
          <Link className="btn btn-primary" to={`/compare?groups=${group.id}`}>
            <GitCompareArrows size={15} /> 对比这个实验组
          </Link>
        }
      />

      <div className="grid gap-3 sm:grid-cols-3">
        {(["oa", "aa", "kappa"] as const).map((metric) => (
          <MetricCard
            key={metric}
            label={`${metric.toUpperCase()} mean`}
            value={formatMetric(group.aggregate[metric]?.mean)}
            unit="%"
            tone={metricTone(group.aggregate[metric]?.mean)}
            hint={`std ${formatMetric(group.aggregate[metric]?.std)} · min ${formatMetric(group.aggregate[metric]?.min)} · max ${formatMetric(group.aggregate[metric]?.max)}`}
          />
        ))}
      </div>

      <div className="grid gap-5 xl:grid-cols-[1.4fr_1fr]">
        <Panel className="p-4">
          <div className="mb-3 flex items-center justify-between">
            <div className="text-sm font-semibold text-slate-100">组内实验</div>
            <Chip tone="slate">{group.runs.length} runs</Chip>
          </div>
          <RunTable runs={group.runs} />
        </Panel>
        <Panel className="p-4">
          <div className="mb-3 text-sm font-semibold text-slate-100">配置</div>
          <div className="mb-2 flex flex-wrap gap-1">
            <Chip tone="cyan">stage {group.stage || "—"}</Chip>
            <Chip tone="slate">{group.dataset ? `version ${group.dataset.version}` : "—"}</Chip>
          </div>
          <pre className="mono max-h-[360px] overflow-auto rounded-lg border border-line/60 bg-ink/60 p-3 text-[10px] leading-5 text-slate-300">
            {JSON.stringify(group.base_params || {}, null, 2)}
          </pre>
        </Panel>
      </div>

      <Panel className="p-4">
        <div className="mb-3 flex items-center gap-2 text-sm font-semibold text-slate-100">
          <Layers3 size={15} className="text-cyan-300" /> 实验组说明
        </div>
        <p className="text-[12px] leading-6 text-slate-400">
          同一模型、同一数据集、同一 split 下的多个 seed 运行会自动形成一个实验组。对比页会用组内均值 ± 标准差展示，
          并保留每个 seed 的独立曲线与产物。{group.notes ? `备注：${group.notes}` : ""}
        </p>
      </Panel>
    </div>
  );
}
