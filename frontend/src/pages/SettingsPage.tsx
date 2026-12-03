import { useQuery, useQueryClient } from "@tanstack/react-query";
import {
  Database,
  HardDrive,
  RefreshCw,
  Server,
  Settings as SettingsIcon,
  Trash2,
} from "lucide-react";
import { useState } from "react";
import { Link } from "react-router-dom";
import { toast } from "sonner";
import { api } from "../api/client";
import { Chip, InfoRow, PageHeader, Panel, Spinner, StatusBadge } from "../components/ui";
import { formatBytes, formatDate } from "../lib/format";

export default function SettingsPage() {
  const queryClient = useQueryClient();
  const [busy, setBusy] = useState(false);
  const { data, isLoading } = useQuery({ queryKey: ["system"], queryFn: api.system });
  const { data: comparisons } = useQuery({ queryKey: ["comparisons"], queryFn: api.comparisons });

  const sync = async () => {
    setBusy(true);
    try {
      await api.syncModels();
      toast.success("模型库已同步");
      queryClient.invalidateQueries({ queryKey: ["models"] });
    } catch (error) {
      toast.error("同步失败", { description: (error as Error).message });
    } finally {
      setBusy(false);
    }
  };

  const removeComparison = async (id: number) => {
    if (!window.confirm("删除这条对比记录？")) return;
    try {
      await api.deleteComparison(id);
      toast.success("对比记录已删除");
      queryClient.invalidateQueries({ queryKey: ["comparisons"] });
    } catch (error) {
      toast.error("删除失败", { description: (error as Error).message });
    }
  };

  if (isLoading || !data) {
    return (
      <div className="flex h-[60vh] items-center justify-center gap-2 text-sm text-slate-500">
        <Spinner /> 读取系统信息…
      </div>
    );
  }

  return (
    <div className="fade-in page-stack">
      <PageHeader
        eyebrow="System"
        title="系统设置"
        subtitle="平台运行状态、对象存储、GPU 与路径信息。配置修改请编辑项目根目录下的 .env 后重启服务。"
        actions={
          <button className="btn" onClick={sync} disabled={busy}>
            {busy ? <Spinner className="h-3.5 w-3.5" /> : <RefreshCw size={15} />}
            同步模型库
          </button>
        }
      />

      <div className="grid gap-5 xl:grid-cols-2">
        <Panel className="p-4">
          <div className="mb-3 flex items-center gap-2 text-sm font-semibold text-slate-100">
            <Server size={15} className="text-cyan-300" /> 平台
          </div>
          <InfoRow label="应用" value={`${data.app} v${data.version}`} />
          <InfoRow label="API" value={`http://${data.settings.api_host}:${data.settings.api_port}`} />
          <InfoRow label="文档" value={<a className="text-cyan-200" href="/api/docs" target="_blank">/api/docs</a>} />
          <InfoRow label="并发任务" value={String(data.settings.max_concurrent_runs)} />
          <InfoRow label="默认设备" value={String(data.settings.default_device)} />
          <InfoRow label="模型运行时" value={String(data.settings.model_runtime)} />
          <InfoRow label="容器镜像" value={String(data.settings.docker_image)} />
          <InfoRow label="源数据目录" value={String(data.settings.dataset_source_root)} />
          <InfoRow label="对比模型根目录" value={String(data.settings.external_repos_root)} />
          <div className="mt-3 grid grid-cols-4 gap-2 text-center">
            <Stat label="数据集" value={data.counts.datasets} />
            <Stat label="实验" value={data.counts.runs} />
            <Stat label="模型" value={data.counts.models} />
            <Stat label="实验组" value={data.counts.groups} />
          </div>
        </Panel>

        <Panel className="p-4">
          <div className="mb-3 flex items-center justify-between">
            <div className="flex items-center gap-2 text-sm font-semibold text-slate-100">
              <HardDrive size={15} className="text-emerald-300" /> 对象存储
            </div>
            <StatusBadge status={data.storage.backend.ready ? "ready" : "failed"} />
          </div>
          <InfoRow label="后端" value={data.storage.backend.backend} />
          <InfoRow label="Endpoint" value={data.storage.backend.detail} />
          <InfoRow label="对象数" value={data.storage.object_count.toLocaleString()} />
          <InfoRow label="对象体积" value={formatBytes(data.storage.object_bytes)} />
          <InfoRow label="SQLite" value={formatBytes(data.storage.database_bytes)} />
          <InfoRow label="磁盘剩余" value={formatBytes(data.storage.disk.free)} />
          <div className="mt-3 space-y-1 rounded-lg border border-line/60 bg-panel2/30 p-2.5 text-[10px] leading-5 text-slate-500">
            {Object.entries(data.storage.paths).map(([key, value]) => (
              <div key={key} className="flex justify-between gap-2">
                <span>{key}</span>
                <span className="mono truncate text-slate-400" title={value}>{value}</span>
              </div>
            ))}
          </div>
        </Panel>
      </div>

      <Panel className="p-4">
        <div className="mb-3 flex items-center gap-2 text-sm font-semibold text-slate-100">
          <SettingsIcon size={15} className="text-slate-300" /> GPU
        </div>
        <div className="grid gap-3 md:grid-cols-2">
          {data.gpus.length ? (
            data.gpus.map((gpu) => (
              <div key={gpu.index} className="rounded-xl border border-line/60 bg-panel2/30 p-3">
                <div className="flex items-center justify-between text-xs text-slate-200">
                  <span>GPU {gpu.index} · {gpu.name}</span>
                  <span className="mono text-[10px] text-emerald-200">{Math.round((gpu.memory_used_mb / gpu.memory_total_mb) * 100)}%</span>
                </div>
                <div className="mono mt-1 text-[10px] text-slate-500">
                  {Math.round(gpu.memory_used_mb / 1024)} / {Math.round(gpu.memory_total_mb / 1024)} GB · util {gpu.utilization}% · {gpu.temperature_c}°C
                </div>
              </div>
            ))
          ) : (
            <div className="text-sm text-slate-500">未检测到 GPU。</div>
          )}
        </div>
      </Panel>

      <div className="grid gap-5 xl:grid-cols-2">
        <Panel className="p-4">
          <div className="mb-3 flex items-center gap-2 text-sm font-semibold text-slate-100">
            <Database size={15} className="text-cyan-300" /> 数据维护
          </div>
          <p className="text-[11px] leading-6 text-slate-400">
            所有数据集、checkpoint、分类图、日志、split 文件都存放在对象存储中；SQLite 只保存元数据、指标和索引。
            新增数据请使用「数据集」页面上传，或执行：
          </p>
          <pre className="mono mt-2 rounded-lg border border-line/60 bg-ink/60 p-3 text-[10px] leading-5 text-cyan-200/80">
{`source ~/miniconda3/etc/profile.d/conda.sh
conda activate hsi-platform
python scripts/ingest_all_datasets.py`}
          </pre>
        </Panel>

        <Panel className="p-4">
          <div className="mb-3 flex items-center justify-between">
            <div className="text-sm font-semibold text-slate-100">已保存的对比</div>
            <Chip tone="slate">{comparisons?.length || 0}</Chip>
          </div>
          {comparisons?.length ? (
            <div className="max-h-[240px] space-y-1 overflow-auto">
              {comparisons.map((item: any) => (
                <div key={item.id} className="flex items-center gap-2 rounded-lg border border-line/50 bg-panel2/30 px-2.5 py-2">
                  <Link to={`/compare/${item.id}`} className="min-w-0 flex-1 truncate text-[11px] text-slate-300 hover:text-cyan-200">
                    {item.name}
                  </Link>
                  <span className="text-[9px] text-slate-600">{formatDate(item.created_at)}</span>
                  <button className="btn btn-ghost btn-sm text-rose-300" onClick={() => removeComparison(item.id)}>
                    <Trash2 size={12} />
                  </button>
                </div>
              ))}
            </div>
          ) : (
            <div className="text-[11px] text-slate-500">暂无保存的对比。</div>
          )}
        </Panel>
      </div>
    </div>
  );
}

function Stat({ label, value }: { label: string; value: number }) {
  return (
    <div className="rounded-lg border border-line/60 bg-panel2/30 p-2">
      <div className="mono text-base text-slate-200">{value}</div>
      <div className="text-[9px] text-slate-500">{label}</div>
    </div>
  );
}
