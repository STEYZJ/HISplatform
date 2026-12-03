import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useEffect, useState } from "react";
import { Link, useSearchParams } from "react-router-dom";
import { RiDatabase2Line, RiHardDrive2Line, RiRefreshLine, RiServerLine, RiSettings4Line } from "@remixicon/react";
import { api, toast } from "@/lib/api";
import { useAuth } from "@/src/auth/AuthContext";
import { AppFrame } from "@/src/layout/AppFrame";
import { Button } from "@/components/base/buttons/button";
import { Modal, ModalBody, ModalFooter, ModalHeader } from "@/components/base/modal/modal";
import { ProgressBar } from "@/components/base/progress/progress";
import { KeyValue, SectionHeader, StatusChip, Surface } from "@/src/components/ui";
import { formatBytes } from "@/lib/format";
import { UserManagement } from "@/src/components/UserManagement";
import { AccountSettings } from "@/src/components/AccountSettings";

const PATH_LABELS: Record<string, string> = {
  root: "根目录",
  var: "平台数据",
  cache: "缓存",
  work: "工作区",
};

export default function SettingsPage() {
  const queryClient = useQueryClient();
  const { canEdit } = useAuth();
  const [searchParams] = useSearchParams();
  const [selectedGpu, setSelectedGpu] = useState<number | null>(null);
  const { data } = useQuery({ queryKey: ["system"], queryFn: api.system });
  const { data: tmux } = useQuery({ queryKey: ["tmux"], queryFn: api.tmuxSessions, refetchInterval: 5000 });
  const gpuQuery = useQuery({
    queryKey: ["gpu", selectedGpu],
    queryFn: () => api.gpuDetail(selectedGpu as number),
    enabled: selectedGpu !== null,
    refetchInterval: selectedGpu !== null ? 5000 : false,
  });
  const gpuDetail = gpuQuery.data;

  useEffect(() => {
    if (!searchParams.get("users")) return;
    const timer = window.setTimeout(() => {
      document.getElementById("users")?.scrollIntoView({ behavior: "smooth", block: "start" });
    }, 150);
    return () => window.clearTimeout(timer);
  }, [searchParams]);
  if (!data) return <AppFrame title="系统设置" eyebrow="系统"><Surface><div className="py-16 text-center text-text-tertiary">读取系统信息…</div></Surface></AppFrame>;
  return (
    <AppFrame title="系统设置" eyebrow="系统" actions={canEdit ? <Button variant="secondary" leadingIcon={RiRefreshLine} onClick={async () => { await api.syncModels(); toast("模型库已同步"); queryClient.invalidateQueries(); }}>同步模型库</Button> : undefined}>
      <div className="grid gap-4 xl:grid-cols-2">
        <Surface>
          <SectionHeader title={<span className="inline-flex items-center gap-2"><RiServerLine className="size-5 text-accent-400" />平台</span>} />
          <div className="mt-2">
            <KeyValue label="应用" value={`${data.app} v${data.version}`} />
            <KeyValue label="API" value={`http://${data.settings.api_host}:${data.settings.api_port}`} />
            <KeyValue label="并发任务" value={String(data.settings.max_concurrent_runs)} />
            <KeyValue label="默认设备" value={String(data.settings.default_device)} />
            <KeyValue label="模型运行时" value={String(data.settings.model_runtime)} />
            <KeyValue label="容器镜像" value={String(data.settings.docker_image)} />
            <KeyValue label="源数据目录" value={String(data.settings.dataset_source_root)} />
            <KeyValue label="对比模型目录" value={String(data.settings.external_repos_root)} />
          </div>
          <div className="mt-4 grid grid-cols-4 gap-2">
            {[["数据集", data.counts.datasets], ["实验", data.counts.runs], ["模型", data.counts.models], ["资产", data.counts.model_assets]].map(([label, value]) => (
              <div key={String(label)} className="rounded-xl bg-background-primary-default p-3 text-center">
                <div className="font-mono text-title-3-semibold text-text-primary">{value}</div>
                <div className="text-caption-2-medium text-text-tertiary">{label}</div>
              </div>
            ))}
          </div>
        </Surface>

        <Surface>
          <SectionHeader title={<span className="inline-flex items-center gap-2"><RiHardDrive2Line className="size-5 text-accent-400" />对象存储</span>} actions={<StatusChip status={data.storage.backend.ready ? "ready" : "failed"} />} />
          <div className="mt-2">
            <KeyValue label="后端" value={data.storage.backend.backend} />
            <KeyValue label="访问端点" value={data.storage.backend.detail} />
            <KeyValue label="对象数" value={data.storage.object_count.toLocaleString()} />
            <KeyValue label="对象体积" value={formatBytes(data.storage.object_bytes)} />
            <KeyValue label="SQLite" value={formatBytes(data.storage.database_bytes)} />
            <KeyValue label="磁盘剩余" value={formatBytes(data.storage.disk.free)} />
          </div>
          <div className="mt-4">
            <div className="mb-1.5 flex justify-between text-caption-1-medium text-text-tertiary"><span>平台盘使用</span><span className="font-mono">{formatBytes(data.storage.disk.used)}</span></div>
            <ProgressBar aria-label="磁盘使用" value={data.storage.disk.used} minValue={0} maxValue={data.storage.disk.total} showValueLabel={false} />
          </div>
          <div className="mt-4 rounded-xl bg-background-primary-default p-3 text-caption-1-medium text-text-tertiary">
            {Object.entries(data.storage.paths).map(([key, value]) => <div key={key} className="flex justify-between gap-3"><span>{PATH_LABELS[key] || key}</span><span className="truncate font-mono text-text-secondary">{value}</span></div>)}
          </div>
        </Surface>
      </div>

      <Surface>
        <SectionHeader title={<span className="inline-flex items-center gap-2"><RiSettings4Line className="size-5 text-accent-400" />GPU</span>} subtitle={`${data.gpus.length} 张设备`} />
        <div className="mt-4 grid gap-3 md:grid-cols-2">
          {data.gpus.map((gpu) => (
            <button
              key={gpu.index}
              type="button"
              onClick={() => setSelectedGpu(gpu.index)}
              className="rounded-xl bg-background-primary-default p-3 text-left transition hover:bg-background-primary-hover hover:ring-1 hover:ring-border-secondary"
            >
              <div className="flex items-center justify-between text-body-regular text-text-primary"><span>GPU {gpu.index} · {gpu.name}</span><span className="font-mono text-caption-1-medium text-text-tertiary">{gpu.utilization}%</span></div>
              <ProgressBar aria-label={`GPU ${gpu.index}`} value={gpu.memory_used_mb} minValue={0} maxValue={gpu.memory_total_mb} showValueLabel={false} className="mt-2" />
              <div className="mt-1 flex justify-between font-mono text-caption-2-regular text-text-tertiary"><span>{Math.round(gpu.memory_used_mb / 1024)} / {Math.round(gpu.memory_total_mb / 1024)} GB</span><span>{gpu.temperature_c}°C</span></div>
              <div className="mt-1 text-caption-2-regular text-text-tertiary">点击查看进程与所属用户</div>
            </button>
          ))}
        </div>
      </Surface>

      <Surface>
        <SectionHeader
          title={<span className="inline-flex items-center gap-2"><RiServerLine className="size-5 text-accent-400" />tmux 会话</span>}
          subtitle={tmux?.available ? `${tmux.sessions.length} 个会话；断线不会中断实验` : "未检测到 tmux"}
        />
        <div className="mt-4 flex flex-col divide-y divide-border-secondary">
          {(tmux?.sessions || []).map((item) => (
            <div key={item.name} className="flex flex-wrap items-center gap-3 py-2.5">
              <span className="font-mono text-body-medium text-text-primary">{item.name}</span>
              <span className="text-caption-1-medium text-text-tertiary">{item.attached ? "已附加" : "后台运行"} · {item.windows} 窗口</span>
              <span className="ms-auto">
                {item.run_id ? (
                  <Link to={`/runs/${item.run_id}`} className="text-caption-1-medium text-accent-400 hover:underline">
                    run #{item.run_id} · {item.run_status}
                  </Link>
                ) : (
                  <span className="text-caption-1-medium text-text-tertiary">非平台会话</span>
                )}
              </span>
            </div>
          ))}
          {tmux?.available && !tmux.sessions.length && <div className="py-6 text-center text-body-regular text-text-tertiary">当前没有 tmux 会话。</div>}
        </div>
      </Surface>

      <AccountSettings />
      <UserManagement />

      <Surface>
        <SectionHeader title={<span className="inline-flex items-center gap-2"><RiDatabase2Line className="size-5 text-accent-400" />数据维护</span>} />
        <p className="mt-3 text-body-regular text-text-tertiary">所有数据集、权重文件、分类图、日志和划分都保存在对象存储中；SQLite 只保存元数据、指标和索引。</p>
        <pre className="mt-3 rounded-xl bg-background-primary-default p-3 font-mono text-caption-1-medium text-text-secondary">{`source ~/miniconda3/etc/profile.d/conda.sh\nconda activate hsi-platform\npython scripts/ingest_all_datasets.py`}</pre>
      </Surface>

      <Modal size="xl" isOpen={selectedGpu !== null} onOpenChange={(open) => { if (!open) setSelectedGpu(null); }}>
        <ModalHeader
          title={`GPU ${selectedGpu ?? ""} · ${gpuDetail?.name || ""}`}
          description="实时使用情况和进程；每 5 秒自动刷新。"
        />
        <ModalBody>
          {gpuQuery.isLoading || !gpuDetail ? (
            <div className="py-10 text-center text-body-regular text-text-tertiary">读取 GPU 详情…</div>
          ) : (
            <>
              <div className="grid gap-3 sm:grid-cols-4">
                <div className="rounded-xl bg-background-primary-default p-3">
                  <div className="text-caption-2-medium text-text-tertiary">利用率</div>
                  <div className="font-mono text-title-3-semibold text-text-primary">{gpuDetail.utilization}%</div>
                </div>
                <div className="rounded-xl bg-background-primary-default p-3">
                  <div className="text-caption-2-medium text-text-tertiary">显存</div>
                  <div className="font-mono text-title-3-semibold text-text-primary">{Math.round(gpuDetail.memory_used_mb / 1024)} / {Math.round(gpuDetail.memory_total_mb / 1024)} GB</div>
                </div>
                <div className="rounded-xl bg-background-primary-default p-3">
                  <div className="text-caption-2-medium text-text-tertiary">温度</div>
                  <div className="font-mono text-title-3-semibold text-text-primary">{gpuDetail.temperature_c}°C</div>
                </div>
                <div className="rounded-xl bg-background-primary-default p-3">
                  <div className="text-caption-2-medium text-text-tertiary">进程数</div>
                  <div className="font-mono text-title-3-semibold text-text-primary">{gpuDetail.process_count}</div>
                </div>
              </div>
              <div className="mt-4 overflow-x-auto">
                <table className="w-full min-w-[760px] text-left">
                  <thead className="text-caption-1-medium text-text-tertiary">
                    <tr><th className="py-2 pe-4">用户</th><th className="pe-4">PID</th><th className="pe-4">进程</th><th className="pe-4 text-right">显存</th><th className="pe-4">平台实验</th><th>命令</th></tr>
                  </thead>
                  <tbody className="divide-y divide-border-secondary text-body-regular">
                    {gpuDetail.processes.map((process) => (
                      <tr key={process.pid}>
                        <td className="py-2 pe-4 font-mono text-caption-1-medium text-text-primary">{process.user}</td>
                        <td className="pe-4 font-mono text-caption-1-medium text-text-secondary">{process.pid}</td>
                        <td className="max-w-[180px] truncate pe-4 text-caption-1-medium text-text-secondary" title={process.process_name}>{process.process_name.split("/").pop()}</td>
                        <td className="pe-4 text-right font-mono text-caption-1-medium text-text-secondary">{process.used_memory_mb} MB</td>
                        <td className="pe-4 text-caption-1-medium">
                          {process.run_id ? <Link to={`/runs/${process.run_id}`} className="text-accent-400 hover:underline">#{process.run_id} {process.run_name}</Link> : <span className="text-text-tertiary">—</span>}
                        </td>
                        <td className="max-w-[260px] truncate font-mono text-caption-2-regular text-text-tertiary" title={process.command}>{process.command}</td>
                      </tr>
                    ))}
                    {!gpuDetail.processes.length && (
                      <tr><td colSpan={6} className="py-8 text-center text-body-regular text-text-tertiary">当前没有计算进程占用该 GPU。</td></tr>
                    )}
                  </tbody>
                </table>
              </div>
            </>
          )}
        </ModalBody>
        <ModalFooter>
          <Button variant="secondary" onClick={() => gpuQuery.refetch()}>刷新</Button>
          <Button onClick={() => setSelectedGpu(null)}>关闭</Button>
        </ModalFooter>
      </Modal>
    </AppFrame>
  );
}
