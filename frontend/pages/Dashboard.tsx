import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useNavigate } from "react-router-dom";
import {
  RiAddLine,
  RiContrastLine,
  RiDatabase2Line,
  RiFlaskLine,
  RiRefreshLine,
  RiServerLine,
  RiStackLine,
} from "@remixicon/react";
import { api, toast } from "@/lib/api";
import { AppFrame } from "@/src/layout/AppFrame";
import { StatCards, type Stat } from "@/components/application/dashboard/stat-cards";
import { Button } from "@/components/base/buttons/button";
import { ProgressBar } from "@/components/base/progress/progress";
import { RunsTable } from "@/src/components/RunsTable";
import { SegmentedControl, SegmentedControlItem } from "@/components/base/segmented-control/segmented-control";
import { EmptyState, ErrorState, SectionHeader, StatusChip, Surface } from "@/src/components/ui";
import { DiskWarning } from "@/src/components/DiskWarning";
import { Tag } from "@/src/components/Tag";
import { formatBytes, formatMetric, timeAgo } from "@/lib/format";
import { diskLevel, diskPercentUsed } from "@/lib/storage";
import { useAuth } from "@/src/auth/AuthContext";
import { GpuDetailModal } from "@/src/components/GpuDetailModal";
import { ActivityHeatmap } from "@/src/components/ActivityHeatmap";
import { useState } from "react";

const STORAGE_PATH_LABELS: Record<string, string> = {
  root: "根目录",
  var: "平台数据",
  cache: "缓存",
  work: "工作区",
};

export default function DashboardPage() {
  const navigate = useNavigate();
  const { canEdit } = useAuth();
  const queryClient = useQueryClient();
  const [ingesting, setIngesting] = useState(false);
  const [selectedGpu, setSelectedGpu] = useState<number | null>(null);
  const [queueView, setQueueView] = useState<"runs" | "tmux">("runs");
  const { data, isLoading, isError, error, refetch } = useQuery({ queryKey: ["dashboard"], queryFn: api.dashboard, refetchInterval: 10000 });

  const ingest = async () => {
    if (!window.confirm("扫描源数据目录并入库全部数据集？已有数据集会跳过。")) return;
    setIngesting(true);
    try {
      const result = await api.ingestDatasets();
      const added = result.results.filter((item) => item.status === "ok").length;
      toast(`数据集扫描完成：新增 ${added} 个`);
      queryClient.invalidateQueries();
    } catch (error) {
      toast(`扫描失败：${(error as Error).message}`);
    } finally {
      setIngesting(false);
    }
  };

  if (isError) {
    return (
      <AppFrame title="仪表盘" eyebrow="概览">
        <Surface>
          <ErrorState title="加载仪表盘失败" error={error} onRetry={() => refetch()} />
        </Surface>
      </AppFrame>
    );
  }
  if (isLoading || !data) {
    return (
      <AppFrame title="仪表盘" eyebrow="概览">
        <Surface><div className="py-16 text-center text-body-regular text-text-tertiary">正在读取平台状态…</div></Surface>
      </AppFrame>
    );
  }

  const stats: Stat[] = [
    { icon: RiDatabase2Line, label: "数据集", value: String(data.counts.datasets), delta: "", deltaColor: "neutral", href: "/datasets", onClick: () => navigate("/datasets") },
    { icon: RiStackLine, label: "模型", value: String(data.counts.models), delta: "", deltaColor: "neutral", href: "/models", onClick: () => navigate("/models") },
    { icon: RiFlaskLine, label: "实验", value: String(data.counts.runs), delta: "", deltaColor: "neutral", href: "/runs", onClick: () => navigate("/runs") },
    { icon: RiContrastLine, label: "运行中 / 排队", value: `${data.counts.running} / ${data.counts.queued}`, delta: "实时", deltaColor: "neutral", href: "/runs?status=running", onClick: () => navigate("/runs?status=running") },
  ];
  const tmuxSessions = data.tmux?.sessions || [];
  const disk = data.storage.disk;
  const diskPercent = diskPercentUsed(disk);
  const diskStatus = diskLevel(disk);

  return (
    <AppFrame
      title="仪表盘"
      eyebrow="概览"
      actions={canEdit ? (
        <>
          <Button variant="secondary" leadingIcon={RiRefreshLine} onClick={ingest} disabled={ingesting}>
            {ingesting ? "扫描中…" : "扫描数据集"}
          </Button>
          <Button leadingIcon={RiAddLine} onClick={() => navigate("/runs/new")}>新建实验</Button>
        </>
      ) : undefined}
    >
      <StatCards stats={stats} variant="plain" />

      <Surface>
        <ActivityHeatmap activity={data.activity} users={data.activity_users} />
      </Surface>

      <div className="grid gap-4 xl:grid-cols-[minmax(0,1fr)_360px]">
        <Surface className="min-w-0">
          <SectionHeader
            title="最近实验"
            subtitle="最新训练、推理与运行状态"
            actions={<Button variant="secondary" size="small" onClick={() => navigate("/runs")}>查看全部</Button>}
          />
          <div className="mt-4">
            {data.recent_runs.length ? (
              <RunsTable runs={data.recent_runs} compact />
            ) : (
              <EmptyState
                icon={<RiFlaskLine className="size-6" />}
                title="还没有实验"
                description="创建第一个实验后，最新的结果会出现在这里。"
                action={canEdit ? <Button leadingIcon={RiAddLine} onClick={() => navigate("/runs/new")}>新建实验</Button> : undefined}
              />
            )}
          </div>
        </Surface>

        <div className="flex min-w-0 flex-col gap-4">
          <Surface>
            <SectionHeader title="GPU" subtitle={`${data.gpus.length} 张设备`} />
            <div className="mt-4 flex flex-col gap-4">
              {data.gpus.length ? data.gpus.map((gpu) => (
                <button
                  key={gpu.index}
                  type="button"
                  onClick={() => setSelectedGpu(gpu.index)}
                  aria-label={`查看 GPU ${gpu.index} 详情`}
                  className="flex flex-col gap-1.5 rounded-xl p-1 text-left outline-none transition hover:bg-background-secondary-hover focus-visible:ring-2 focus-visible:ring-border-focus-ring"
                >
                  <div className="flex items-center justify-between gap-2 text-body-regular text-text-secondary">
                    <span className="truncate">GPU {gpu.index} · {gpu.name}</span>
                    <span className="shrink-0 font-mono text-caption-1-medium text-text-tertiary">{gpu.utilization}%</span>
                  </div>
                  <ProgressBar
                    aria-label={`GPU ${gpu.index} 显存`}
                    value={gpu.memory_used_mb}
                    minValue={0}
                    maxValue={gpu.memory_total_mb}
                    showValueLabel={false}
                  />
                  <div className="flex justify-between font-mono text-caption-2-regular text-text-tertiary">
                    <span>{Math.round(gpu.memory_used_mb / 1024)} / {Math.round(gpu.memory_total_mb / 1024)} GB</span>
                    <span>点击查看进程与所属用户</span>
                  </div>
                </button>
              )) : <div className="text-body-regular text-text-tertiary">未检测到 GPU</div>}
            </div>
          </Surface>

          <Surface className="flex flex-1 flex-col">
            <SectionHeader
              title="存储"
              subtitle={data.storage.backend.backend}
              actions={(
                <div className="flex flex-wrap items-center gap-2">
                  <StatusChip domain="disk_status" status={diskStatus} />
                  <StatusChip domain="system_status" status={data.storage.backend.ready ? "ready" : "failed"} />
                </div>
              )}
            />
            <DiskWarning storage={data.storage} className="mt-4" />
            <div className="mt-4 grid grid-cols-3 gap-3">
              <div className="rounded-xl bg-background-primary-default p-3">
                <div className="text-caption-2-medium text-text-tertiary">对象</div>
                <div className="mt-1 whitespace-nowrap font-mono text-body-large-medium text-text-primary">{data.storage.object_count}</div>
              </div>
              <div className="rounded-xl bg-background-primary-default p-3">
                <div className="text-caption-2-medium text-text-tertiary">体积</div>
                <div className="mt-1 whitespace-nowrap font-mono text-body-large-medium text-text-primary">{formatBytes(data.storage.object_bytes)}</div>
              </div>
              <div className="rounded-xl bg-background-primary-default p-3">
                <div className="text-caption-2-medium text-text-tertiary">数据库</div>
                <div className="mt-1 whitespace-nowrap font-mono text-body-large-medium text-text-primary">{formatBytes(data.storage.database_bytes)}</div>
              </div>
            </div>
            <div className="mt-4 rounded-xl bg-background-primary-default p-3 text-caption-1-medium text-text-tertiary">
              {Object.entries(data.storage.paths).map(([key, value]) => (
                <div key={key} className="flex justify-between gap-3 py-0.5">
                  <span>{STORAGE_PATH_LABELS[key] || key}</span>
                  <span className="truncate font-mono text-text-secondary">{value}</span>
                </div>
              ))}
            </div>
            <div className="mt-4 xl:mt-auto xl:pt-4">
              <div className="mb-1.5 flex justify-between text-caption-1-medium text-text-tertiary">
                <span>平台盘剩余</span>
                <span className="font-mono">{formatBytes(disk.free)} · 已用 {diskPercent.toFixed(1)}%</span>
              </div>
              <ProgressBar
                aria-label="平台磁盘使用"
                value={disk.used}
                minValue={0}
                maxValue={disk.total}
                showValueLabel={false}
              />
            </div>
          </Surface>
        </div>
      </div>

      <div className="grid gap-4 xl:grid-cols-2">
        <Surface>
          <SectionHeader title="最佳结果" subtitle="按最终 / 最佳 OA 排序" />
          <div className="mt-3 flex flex-col gap-1">
            {data.best_runs.length ? data.best_runs.map((run, index) => (
              <button
                key={run.id}
                className="flex w-full items-center gap-3 rounded-xl px-2 py-3 text-left outline-none transition hover:bg-background-secondary-hover focus-visible:ring-2 focus-visible:ring-border-focus-ring"
                onClick={() => navigate(`/runs/${run.id}`)}
              >
                <span className="w-5 text-center font-mono text-caption-1-medium text-text-tertiary">{index + 1}</span>
                <span className="min-w-0 flex-1">
                  <span className="block truncate text-body-medium text-text-primary">{run.name}</span>
                  <span className="block text-caption-2-regular text-text-tertiary">{run.model?.name} · {run.dataset?.slug} · 种子 {run.seed}</span>
                </span>
                <span className="font-mono text-title-3-semibold text-status-lime-text">{formatMetric(run.metrics?.oa)}</span>
                <span className="text-caption-2-regular text-text-tertiary">{timeAgo(run.created_at)}</span>
              </button>
            )) : <EmptyState icon={<RiStackLine className="size-6" />} title="还没有完成的实验" description="完成实验后这里会展示最高 OA。" />}
          </div>
        </Surface>

        <Surface>
          <SectionHeader title="当前队列" subtitle="点击切换调度队列与 tmux 会话" />
          <div className="mt-3 flex flex-wrap items-center justify-between gap-2">
            <SegmentedControl
              aria-label="队列视图"
              selectedKeys={new Set([queueView])}
              onSelectionChange={(keys) => {
                const next = [...keys][0];
                if (next) setQueueView(String(next) as "runs" | "tmux");
              }}
            >
              <SegmentedControlItem id="runs">调度队列</SegmentedControlItem>
              <SegmentedControlItem id="tmux">tmux 会话</SegmentedControlItem>
            </SegmentedControl>
            <Button variant="secondary" size="small" leadingIcon={RiRefreshLine} onClick={() => queryClient.invalidateQueries({ queryKey: ["dashboard"] })}>刷新</Button>
          </div>
          <div className="mt-3 flex flex-col gap-1">
            {queueView === "runs" ? (
              data.running_runs.length ? data.running_runs.map((run) => {
                const session = tmuxSessions.find((item) => item.run_id === run.id);
                return (
                  <button key={`run-${run.id}`} className="flex w-full items-center gap-3 rounded-xl px-2 py-2.5 text-left outline-none transition hover:bg-background-secondary-hover focus-visible:ring-2 focus-visible:ring-border-focus-ring" onClick={() => navigate(`/runs/${run.id}`)}>
                    <RiServerLine className="size-4 shrink-0 text-accent-400" />
                    <span className="min-w-0 flex-1">
                      <span className="block truncate text-body-medium text-text-primary">{run.name}</span>
                      <span className="block truncate text-caption-2-regular text-text-tertiary">
                        {run.model?.name || "—"} · {run.dataset?.slug || "—"} · 种子 {run.seed}
                        {session ? ` · ${session.name}` : ` · ${run.device}`}
                      </span>
                    </span>
                    <span className="shrink-0 text-caption-1-medium text-text-tertiary">
                      {run.owner?.username ? `@${run.owner.username}` : "—"}
                    </span>
                    <StatusChip domain="run_status" status={run.status} />
                  </button>
                );
              }) : <EmptyState icon={<RiServerLine className="size-6" />} title="调度队列空闲" description="新建实验后会自动进入调度队列。" />
            ) : (
              tmuxSessions.length ? tmuxSessions.map((session) => {
                const run = session.run_id ? data.running_runs.find((item) => item.id === session.run_id) : undefined;
                const owner = session.owner || run?.owner;
                const row = (
                  <>
                    <RiServerLine className="size-4 shrink-0 text-foreground-icon-secondary" />
                    <span className="min-w-0 flex-1">
                      <span className="block truncate text-body-medium text-text-primary">{session.run_name || session.name}</span>
                      <span className="block truncate text-caption-2-regular text-text-tertiary">
                        {session.windows} 个窗口 · {session.name}{session.run_status ? ` · ${session.run_status}` : ""}
                      </span>
                    </span>
                    <span className="shrink-0 text-caption-1-medium text-text-tertiary">
                      {owner?.username ? `@${owner.username}` : "非平台"}
                    </span>
                    <Tag domain="tmux_status" value={session.attached ? "attached" : "detached"} />
                  </>
                );
                return session.run_id ? (
                  <button key={`session-${session.name}`} className="flex w-full items-center gap-3 rounded-xl px-2 py-2.5 text-left outline-none transition hover:bg-background-secondary-hover focus-visible:ring-2 focus-visible:ring-border-focus-ring" onClick={() => navigate(`/runs/${session.run_id}`)}>
                    {row}
                  </button>
                ) : (
                  <div key={`session-${session.name}`} className="flex w-full items-center gap-3 rounded-xl px-2 py-2.5">{row}</div>
                );
              }) : <EmptyState icon={<RiServerLine className="size-6" />} title="没有 tmux 会话" description="平台训练会话和其他 tmux 会话会显示在这里。" />
            )}
          </div>
        </Surface>
      </div>
      <GpuDetailModal gpuIndex={selectedGpu} onClose={() => setSelectedGpu(null)} />
    </AppFrame>
  );
}
