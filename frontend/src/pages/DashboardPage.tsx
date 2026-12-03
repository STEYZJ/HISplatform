import { useQuery, useQueryClient } from "@tanstack/react-query";
import {
  Activity,
  Boxes,
  Database,
  FlaskConical,
  HardDrive,
  Layers3,
  Plus,
  RefreshCw,
  Server,
  Sparkles,
  Thermometer,
} from "lucide-react";
import { Link, useNavigate } from "react-router-dom";
import { toast } from "sonner";
import { api } from "../api/client";
import { RunTable } from "../components/RunTable";
import { EmptyState, MetricCard, PageHeader, Panel, Progress, Spinner, StatusBadge } from "../components/ui";
import { formatBytes, formatMetric, metricTone, timeAgo } from "../lib/format";
import { useState } from "react";

export default function DashboardPage() {
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const [ingesting, setIngesting] = useState(false);
  const { data, isLoading } = useQuery({
    queryKey: ["dashboard"],
    queryFn: api.dashboard,
    refetchInterval: 10000,
  });

  const ingest = async () => {
    if (!window.confirm("从配置的源数据目录扫描并复制全部数据集到平台对象存储？这可能需要几分钟。")) return;
    setIngesting(true);
    try {
      const result = await api.ingestDatasets();
      const ok = result.results.filter((item) => item.status === "ok").length;
      const skipped = result.results.filter((item) => item.status === "skipped").length;
      toast.success("数据集扫描完成", { description: `新增 ${ok}，跳过 ${skipped}` });
      queryClient.invalidateQueries();
    } catch (error) {
      toast.error("扫描失败", { description: (error as Error).message });
    } finally {
      setIngesting(false);
    }
  };

  if (isLoading || !data) {
    return (
      <div className="flex h-[60vh] items-center justify-center gap-3 text-sm text-slate-400">
        <Spinner /> 正在读取平台状态…
      </div>
    );
  }
  const counts = data.counts;
  const storage = data.storage;

  return (
    <div className="fade-in space-y-6">
      <PageHeader
        eyebrow="Overview"
        title="高光谱分类实验平台"
        subtitle="数据集、模型、训练、结果与对比统一在一个工作区里。对象存储保存全部数据文件，SQLite 保存索引与指标。"
        actions={
          <>
            <button className="btn" onClick={ingest} disabled={ingesting}>
              {ingesting ? <Spinner className="h-3.5 w-3.5" /> : <Database size={15} />}
              从源目录入库
            </button>
            <button className="btn btn-primary" onClick={() => navigate("/runs/new")}>
              <Plus size={15} /> 新建实验
            </button>
          </>
        }
      />

      <div className="grid gap-3 sm:grid-cols-2 xl:grid-cols-4">
        <MetricCard
          label="数据集"
          value={counts.datasets}
          hint={`${counts.dataset_versions} 个版本`}
          icon={<Database size={16} />}
          accent="linear-gradient(90deg, transparent, #34d39988, transparent)"
        />
        <MetricCard
          label="模型"
          value={counts.models}
          hint={`${counts.models} 个适配器 · ${counts.model_assets ?? 0} 个训练资产`}
          icon={<Boxes size={16} />}
          accent="linear-gradient(90deg, transparent, #22d3ee88, transparent)"
        />
        <MetricCard
          label="实验"
          value={counts.runs}
          hint={`${counts.completed} 完成 · ${counts.failed} 失败`}
          icon={<FlaskConical size={16} />}
          accent="linear-gradient(90deg, transparent, #a78bfa88, transparent)"
        />
        <MetricCard
          label="运行中 / 排队"
          value={`${counts.running} / ${counts.queued}`}
          hint="调度器最多并发 1 个任务"
          icon={<Activity size={16} />}
          tone={counts.running ? "text-cyan-300" : "text-white"}
          accent="linear-gradient(90deg, transparent, #fbbf2488, transparent)"
        />
      </div>

      <div className="grid gap-5 xl:grid-cols-[1.55fr_1fr]">
        <Panel className="overflow-hidden">
          <div className="flex items-center justify-between border-b border-line/60 px-4 py-3">
            <div>
              <div className="text-sm font-semibold text-slate-100">最近实验</div>
              <div className="text-[11px] text-slate-500">最新的训练与推理记录</div>
            </div>
            <Link to="/runs" className="btn btn-ghost btn-sm">
              查看全部
            </Link>
          </div>
          {data.recent_runs.length ? (
            <RunTable runs={data.recent_runs} compact />
          ) : (
            <div className="flex min-h-[420px] flex-col items-center justify-center px-6 text-center">
              <div className="mb-3 flex h-12 w-12 items-center justify-center rounded-xl border border-line bg-panel2 text-slate-400">
                <FlaskConical size={22} />
              </div>
              <div className="text-[15px] font-medium text-slate-200">还没有实验记录</div>
              <div className="mt-1 max-w-sm text-[12px] leading-6 text-slate-500">
                创建第一个实验后，最新的训练与推理会出现在这里。
              </div>
              <Link className="btn btn-primary mt-4" to="/runs/new">
                <Plus size={14} /> 新建实验
              </Link>
            </div>
          )}
        </Panel>

        <div className="space-y-5">
          <Panel className="p-4">
            <div className="mb-3 flex items-center justify-between">
              <div className="flex items-center gap-2 text-sm font-semibold text-slate-100">
                <Server size={15} className="text-cyan-300" /> GPU
              </div>
              <span className="text-[10px] text-slate-500">{data.gpus.length} 张</span>
            </div>
            <div className="space-y-3">
              {data.gpus.length ? (
                data.gpus.map((gpu) => {
                  const percent = gpu.memory_total_mb ? (gpu.memory_used_mb / gpu.memory_total_mb) * 100 : 0;
                  return (
                    <div key={gpu.index} className="rounded-xl border border-line/60 bg-panel2/40 p-3">
                      <div className="flex items-center justify-between">
                        <div className="text-xs text-slate-300">
                          <span className="mono mr-1 text-slate-500">GPU {gpu.index}</span>
                          {gpu.name}
                        </div>
                        <span className="mono text-[10px] text-slate-400">{Math.round(percent)}%</span>
                      </div>
                      <Progress value={percent} className="mt-2" />
                      <div className="mt-2 flex items-center justify-between text-[10px] text-slate-500">
                        <span className="mono">
                          {Math.round(gpu.memory_used_mb / 1024)} / {Math.round(gpu.memory_total_mb / 1024)} GB
                        </span>
                        <span className="flex items-center gap-2">
                          <span className="flex items-center gap-1">
                            <Thermometer size={10} /> {gpu.temperature_c}°C
                          </span>
                          <span>util {gpu.utilization}%</span>
                        </span>
                      </div>
                    </div>
                  );
                })
              ) : (
                <div className="rounded-xl border border-dashed border-line p-4 text-center text-xs text-slate-500">
                  未检测到 NVIDIA GPU
                </div>
              )}
            </div>
          </Panel>

          <Panel className="p-4">
            <div className="mb-3 flex items-center justify-between">
              <div className="flex items-center gap-2 text-sm font-semibold text-slate-100">
                <HardDrive size={15} className="text-emerald-300" /> 存储
              </div>
              <StatusBadge status={storage.backend.ready ? "ready" : "failed"} />
            </div>
            <div className="grid grid-cols-2 gap-3">
              <div className="rounded-lg border border-line/60 bg-panel2/40 p-3">
                <div className="text-[10px] uppercase tracking-wider text-slate-500">对象存储</div>
                <div className="mt-1 text-sm text-slate-200">{storage.backend.backend}</div>
                <div className="mt-0.5 truncate text-[10px] text-slate-500" title={storage.backend.detail}>
                  {storage.backend.detail || "—"}
                </div>
              </div>
              <div className="rounded-lg border border-line/60 bg-panel2/40 p-3">
                <div className="text-[10px] uppercase tracking-wider text-slate-500">对象 / 体积</div>
                <div className="mono mt-1 text-sm text-slate-200">{storage.object_count}</div>
                <div className="mt-0.5 text-[10px] text-slate-500">{formatBytes(storage.object_bytes)}</div>
              </div>
            </div>
            <div className="mt-3">
              <div className="mb-1 flex justify-between text-[10px] text-slate-500">
                <span>平台盘剩余</span>
                <span className="mono">{formatBytes(storage.disk.free)}</span>
              </div>
              <Progress value={storage.disk.total ? (storage.disk.used / storage.disk.total) * 100 : 0} />
            </div>
          </Panel>
        </div>
      </div>

      <div className="grid gap-5 xl:grid-cols-2">
        <Panel className="overflow-hidden">
          <div className="flex items-center justify-between border-b border-line/60 px-4 py-3">
            <div className="flex items-center gap-2 text-sm font-semibold text-slate-100">
              <Sparkles size={15} className="text-amber-300" /> 最佳结果
            </div>
            <span className="text-[10px] text-slate-500">按 final/best OA 排序</span>
          </div>
          {data.best_runs.length ? (
            <div className="divide-y divide-line/40">
              {data.best_runs.map((run, index) => (
                <Link key={run.id} to={`/runs/${run.id}`} className="flex items-center gap-3 px-4 py-3 transition hover:bg-slate-800/30">
                  <span className="mono w-5 text-center text-[11px] text-slate-500">{index + 1}</span>
                  <div className="min-w-0 flex-1">
                    <div className="truncate text-[13px] text-slate-200">{run.name}</div>
                    <div className="text-[10px] text-slate-500">
                      {run.model?.name} · {run.dataset?.slug} · seed {run.seed}
                    </div>
                  </div>
                  <div className={`mono text-sm font-semibold ${metricTone(run.metrics?.oa)}`}>
                    {formatMetric(run.metrics?.oa)}
                  </div>
                  <span className="text-[10px] text-slate-600">{timeAgo(run.created_at)}</span>
                </Link>
              ))}
            </div>
          ) : (
            <EmptyState icon={<Layers3 size={20} />} title="还没有完成的实验" description="创建第一个实验后，这里会展示 OA 最高的结果。" />
          )}
        </Panel>

        <Panel className="overflow-hidden">
          <div className="flex items-center justify-between border-b border-line/60 px-4 py-3">
            <div className="flex items-center gap-2 text-sm font-semibold text-slate-100">
              <Activity size={15} className="text-cyan-300" /> 当前队列
            </div>
            <button className="btn btn-ghost btn-sm" onClick={() => queryClient.invalidateQueries({ queryKey: ["dashboard"] })}>
              <RefreshCw size={12} /> 刷新
            </button>
          </div>
          {data.running_runs.length ? (
            <div className="divide-y divide-line/40">
              {data.running_runs.map((run) => (
                <Link key={run.id} to={`/runs/${run.id}`} className="flex items-center gap-3 px-4 py-3 hover:bg-slate-800/30">
                  <StatusBadge status={run.status} />
                  <div className="min-w-0 flex-1">
                    <div className="truncate text-[13px] text-slate-200">{run.name}</div>
                    <div className="text-[10px] text-slate-500">
                      {run.model?.name} · {run.device}
                    </div>
                  </div>
                  <span className="mono text-[10px] text-slate-500">{timeAgo(run.started_at)}</span>
                </Link>
              ))}
            </div>
          ) : (
            <div className="flex flex-col items-center justify-center px-6 py-12 text-center">
              <div className="mb-2 flex h-10 w-10 items-center justify-center rounded-xl border border-line bg-panel2 text-slate-500">
                <FlaskConical size={18} />
              </div>
              <div className="text-sm text-slate-300">队列空闲</div>
              <div className="mt-1 text-[11px] text-slate-500">新建实验后会自动进入调度队列</div>
            </div>
          )}
        </Panel>
      </div>
    </div>
  );
}
