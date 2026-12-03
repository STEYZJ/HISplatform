import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { Link } from "react-router-dom";
import { RiDatabase2Line, RiHardDrive2Line, RiRefreshLine, RiServerLine, RiSettings4Line } from "@remixicon/react";
import { api, toast } from "@/lib/api";
import { useAuth } from "@/src/auth/AuthContext";
import { AppFrame } from "@/src/layout/AppFrame";
import { Button } from "@/components/base/buttons/button";
import { ProgressBar } from "@/components/base/progress/progress";
import { Table, TableBody, TableCell, TableColumn, TableHeader, TableRow } from "@/components/base/table/table";
import { GpuDetailModal } from "@/src/components/GpuDetailModal";
import { KeyValueTable, SectionHeader, StatusChip, Surface } from "@/src/components/ui";
import { Tag } from "@/src/components/Tag";
import { formatBytes } from "@/lib/format";

const PATH_LABELS: Record<string, string> = {
  root: "根目录",
  var: "平台数据",
  cache: "缓存",
  work: "工作区",
};

export default function SettingsPage() {
  const queryClient = useQueryClient();
  const { canEdit } = useAuth();
  const [selectedGpu, setSelectedGpu] = useState<number | null>(null);
  const { data } = useQuery({ queryKey: ["system"], queryFn: api.system });
  const { data: tmux } = useQuery({ queryKey: ["tmux"], queryFn: api.tmuxSessions, refetchInterval: 5000 });
  if (!data) return <AppFrame title="系统设置" eyebrow="系统"><Surface><div className="py-16 text-center text-text-tertiary">读取系统信息…</div></Surface></AppFrame>;
  return (
    <AppFrame title="系统设置" eyebrow="系统" actions={canEdit ? <Button variant="secondary" leadingIcon={RiRefreshLine} onClick={async () => { await api.syncModels(); toast("模型库已同步"); queryClient.invalidateQueries(); }}>同步模型库</Button> : undefined}>
      <div className="grid gap-4 xl:grid-cols-2">
        <Surface>
          <SectionHeader title={<span className="inline-flex items-center gap-2"><RiServerLine className="size-5 text-accent-400" />平台</span>} />
          <div className="mt-2">
            <KeyValueTable
              ariaLabel="平台信息"
              items={[
                { label: "应用", value: `${data.app} v${data.version}` },
                { label: "API", value: `http://${data.settings.api_host}:${data.settings.api_port}` },
                { label: "并发任务", value: String(data.settings.max_concurrent_runs) },
                { label: "默认设备", value: String(data.settings.default_device) },
                { label: "模型运行时", value: String(data.settings.model_runtime) },
                { label: "容器镜像", value: String(data.settings.docker_image), wrap: true },
                { label: "源数据目录", value: String(data.settings.dataset_source_root), wrap: true },
                { label: "对比模型目录", value: String(data.settings.external_repos_root), wrap: true },
              ]}
            />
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
          <SectionHeader title={<span className="inline-flex items-center gap-2"><RiHardDrive2Line className="size-5 text-accent-400" />对象存储</span>} actions={<StatusChip domain="system_status" status={data.storage.backend.ready ? "ready" : "failed"} />} />
          <div className="mt-2">
            <KeyValueTable
              ariaLabel="对象存储信息"
              items={[
                { label: "后端", value: data.storage.backend.backend },
                { label: "访问端点", value: data.storage.backend.detail, wrap: true },
                { label: "对象数", value: data.storage.object_count.toLocaleString() },
                { label: "对象体积", value: formatBytes(data.storage.object_bytes) },
                { label: "SQLite", value: formatBytes(data.storage.database_bytes) },
                { label: "磁盘剩余", value: formatBytes(data.storage.disk.free) },
              ]}
            />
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
              className="rounded-xl bg-background-primary-default p-3 text-left transition hover:bg-background-secondary-hover"
            >
              <div className="flex items-center justify-between text-body-regular text-text-primary"><span>GPU {gpu.index} · {gpu.name}</span><span className="font-mono text-caption-1-medium text-text-tertiary">{gpu.utilization}%</span></div>
              <ProgressBar aria-label={`GPU ${gpu.index}`} value={gpu.memory_used_mb} minValue={0} maxValue={gpu.memory_total_mb} showValueLabel={false} className="mt-2" />
              <div className="mt-1 flex justify-between font-mono text-caption-2-regular text-text-tertiary"><span>{Math.round(gpu.memory_used_mb / 1024)} / {Math.round(gpu.memory_total_mb / 1024)} GB</span></div>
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
        {(tmux?.sessions || []).length ? (
          <Table aria-label="tmux 会话" size="sm" containerClassName="mt-4 w-full">
            <TableHeader>
              <TableColumn isRowHeader>会话</TableColumn>
              <TableColumn>状态</TableColumn>
              <TableColumn className="text-right">窗口</TableColumn>
              <TableColumn>平台实验</TableColumn>
            </TableHeader>
            <TableBody>
              {(tmux?.sessions || []).map((item: any) => (
                <TableRow key={item.name} id={item.name}>
                  <TableCell className="font-mono text-body-medium text-text-primary">{item.name}</TableCell>
                  <TableCell><Tag domain="tmux_status" value={item.attached ? "attached" : "detached"} /></TableCell>
                  <TableCell className="text-right font-mono text-caption-1-medium text-text-secondary">{item.windows}</TableCell>
                  <TableCell className="text-caption-1-medium">
                    {item.run_id ? (
                      <Link to={`/runs/${item.run_id}`} className="text-accent-400 hover:underline">
                        run #{item.run_id} · {item.run_status}
                      </Link>
                    ) : <span className="text-text-tertiary">非平台会话</span>}
                  </TableCell>
                </TableRow>
              ))}
            </TableBody>
          </Table>
        ) : (
          <div className="py-6 text-center text-body-regular text-text-tertiary">
            {tmux?.available ? "当前没有 tmux 会话。" : "tmux 不可用。"}
          </div>
        )}
      </Surface>


      <Surface>
        <SectionHeader title={<span className="inline-flex items-center gap-2"><RiDatabase2Line className="size-5 text-accent-400" />数据维护</span>} />
        <p className="mt-3 text-body-regular text-text-tertiary">所有数据集、权重文件、分类图、日志和划分都保存在对象存储中；SQLite 只保存元数据、指标和索引。</p>
        <pre className="mt-3 rounded-xl bg-background-primary-default p-3 font-mono text-caption-1-medium text-text-secondary">{`source ~/miniconda3/etc/profile.d/conda.sh\nconda activate hsi-platform\npython scripts/ingest_all_datasets.py`}</pre>
      </Surface>

      <GpuDetailModal gpuIndex={selectedGpu} onClose={() => setSelectedGpu(null)} />
    </AppFrame>
  );
}
