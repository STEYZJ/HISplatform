import { useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { RiDatabase2Line, RiHardDrive2Line, RiQuestionLine, RiRefreshLine, RiRobot2Line, RiServerLine } from "@remixicon/react";
import { api, toast } from "@/lib/api";
import { useAuth } from "@/src/auth/AuthContext";
import { AppFrame } from "@/src/layout/AppFrame";
import { Button } from "@/components/base/buttons/button";
import { ProgressBar } from "@/components/base/progress/progress";
import { Switch } from "@/components/base/switch/switch";
import { Tooltip, TooltipTrigger } from "@/components/base/tooltip/tooltip";
import { KeyValueTable, SectionHeader, StatusChip, Surface } from "@/src/components/ui";
import { DiskWarning } from "@/src/components/DiskWarning";
import { formatBytes } from "@/lib/format";
import { diskLevel, diskPercentUsed } from "@/lib/storage";

const PATH_LABELS: Record<string, string> = {
  root: "根目录",
  var: "平台数据",
  cache: "缓存",
  work: "工作区",
};

export default function SettingsPage() {
  const queryClient = useQueryClient();
  const { canEdit, isAdmin } = useAuth();
  const { data } = useQuery({ queryKey: ["system"], queryFn: api.system });
  const settingsQuery = useQuery({ queryKey: ["settings"], queryFn: api.settings, enabled: isAdmin });
  const tasksQuery = useQuery({ queryKey: ["agent-tasks"], queryFn: api.agentTasks, enabled: isAdmin });
  const settingsData = settingsQuery.data;
  const [draft, setDraft] = useState<Record<string, unknown>>({});
  const [syncedSettings, setSyncedSettings] = useState(settingsData);
  const [saving, setSaving] = useState(false);
  if (syncedSettings !== settingsData) {
    setSyncedSettings(settingsData);
    if (settingsData) setDraft({ ...settingsData.values });
  }
  const saveSettings = async () => {
    setSaving(true);
    try {
      await api.updateSettings(draft);
      toast("自动任务设置已保存");
      queryClient.invalidateQueries({ queryKey: ["settings"] });
      queryClient.invalidateQueries({ queryKey: ["agent-tasks"] });
    } catch (error) {
      toast(`保存失败：${(error as Error).message}`);
    } finally {
      setSaving(false);
    }
  };
  if (!data) return <AppFrame title="系统设置" eyebrow="系统"><Surface><div className="py-16 text-center text-text-tertiary">读取系统信息…</div></Surface></AppFrame>;
  const disk = data.storage.disk;
  const diskPercent = diskPercentUsed(disk);
  const diskStatus = diskLevel(disk);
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
          <SectionHeader
            title={<span className="inline-flex items-center gap-2"><RiHardDrive2Line className="size-5 text-accent-400" />对象存储</span>}
            actions={(
              <div className="flex flex-wrap items-center gap-2">
                <StatusChip domain="disk_status" status={diskStatus} />
                <StatusChip domain="system_status" status={data.storage.backend.ready ? "ready" : "failed"} />
              </div>
            )}
          />
          <DiskWarning storage={data.storage} className="mt-3" />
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
                { label: "磁盘使用率", value: `${diskPercent.toFixed(1)}%` },
              ]}
            />
          </div>
          <div className="mt-4">
            <div className="mb-1.5 flex justify-between gap-3 text-caption-1-medium text-text-tertiary">
              <span>平台盘使用</span>
              <span className="font-mono">{formatBytes(disk.used)} / {formatBytes(disk.total)} · {diskPercent.toFixed(1)}%</span>
            </div>
            <ProgressBar aria-label="磁盘使用" value={disk.used} minValue={0} maxValue={disk.total} showValueLabel={false} />
          </div>
          <div className="mt-4 rounded-xl bg-background-primary-default p-3 text-caption-1-medium text-text-tertiary">
            {Object.entries(data.storage.paths).map(([key, value]) => <div key={key} className="flex justify-between gap-3"><span>{PATH_LABELS[key] || key}</span><span className="truncate font-mono text-text-secondary">{value}</span></div>)}
          </div>
        </Surface>
      </div>

      <Surface>
        <SectionHeader
          title={(
            <span className="inline-flex items-center gap-2">
              <RiRobot2Line className="size-5 text-accent-400" />
              智能体自动任务
              <TooltipTrigger delay={0}>
                <button
                  type="button"
                  aria-label="费用说明"
                  className="inline-flex size-5 cursor-help items-center justify-center rounded-full text-text-tertiary outline-none hover:text-text-secondary focus-visible:ring-2 focus-visible:ring-border-focus-ring"
                >
                  <RiQuestionLine className="size-4" />
                </button>
                <Tooltip className="max-w-[320px] whitespace-normal leading-relaxed">
                  智能体管理会调用你自己的 AI 服务（ZCode/Claude/Codex 等），可能产生费用；费用由你所使用的 AI 服务商收取，平台不收任何费用。非智能体管理使用平台内置规则，不调用 AI。
                </Tooltip>
              </TooltipTrigger>
            </span>
          )}
          actions={isAdmin ? <Button size="small" onClick={saveSettings} disabled={saving}>{saving ? "保存中…" : "保存设置"}</Button> : undefined}
        />
        {!isAdmin ? (
          <p className="mt-3 text-body-regular text-text-tertiary">只有管理员可以修改自动任务设置。</p>
        ) : !settingsQuery.data ? (
          <p className="mt-3 text-body-regular text-text-tertiary">读取设置…</p>
        ) : (
          <div className="mt-3 flex flex-col gap-3">
            {settingsQuery.data.schema.filter((item) => [
              "autopilot.literature_upload",
              "autopilot.model_import",
              "autopilot.dataset_bridge",
              "autopilot.dataset_script",
            ].includes(item.key)).map((item) => (
              <div key={item.key} className="flex min-h-[56px] items-center justify-between gap-4 border-t border-separator-border first:border-t-0">
                <div className="min-w-0 flex-1 text-body-medium leading-5 text-text-primary">
                  {item.label}
                </div>
                <div className="flex shrink-0 items-center gap-2 self-center">
                  <span className="text-caption-1-medium leading-5 text-text-tertiary">
                    {String(draft[item.key] ?? item.default) === "agent" ? "智能体管理" : "非智能体管理"}
                  </span>
                  <Switch
                    size="sm"
                    isSelected={String(draft[item.key] ?? item.default) === "agent"}
                    onChange={(value) => setDraft((current) => ({ ...current, [item.key]: value ? "agent" : "legacy" }))}
                    aria-label={item.label}
                  />
                </div>
              </div>
            ))}
            {settingsQuery.data.schema.filter((item) => item.group === "orca").map((item) => (
              <div key={item.key} className="flex min-h-[56px] items-center justify-between gap-4 border-t border-separator-border">
                <div className="min-w-0 flex-1 text-body-medium leading-5 text-text-primary">
                  {item.label}
                </div>
                <div className="flex shrink-0 items-center self-center">
                  <Switch
                    size="sm"
                    isSelected={Boolean(draft[item.key] ?? item.default)}
                    onChange={(value) => setDraft((current) => ({ ...current, [item.key]: value }))}
                    aria-label={item.label}
                  />
                </div>
              </div>
            ))}
            {tasksQuery.data?.items?.length ? (
              <div className="mt-2 border-t border-separator-border pt-3">
                <div className="mb-2 text-caption-1-medium text-text-tertiary">最近自动任务</div>
                <div className="flex flex-col gap-1.5">
                  {tasksQuery.data.items.slice(0, 8).map((task) => (
                    <div key={task.id} className="flex items-center gap-2 rounded-lg bg-background-primary-default px-2.5 py-2">
                      <span className="min-w-0 flex-1 truncate text-caption-1-medium text-text-secondary">{task.title}</span>
                      <span className="font-mono text-caption-2-regular text-text-tertiary">{task.status}</span>
                      {task.status === "failed" && (
                        <Button size="small" variant="secondary" onClick={async () => { await api.retryAgentTask(task.id); toast("任务已重新排队"); queryClient.invalidateQueries({ queryKey: ["agent-tasks"] }); }}>重试</Button>
                      )}
                    </div>
                  ))}
                </div>
              </div>
            ) : null}
          </div>
        )}
      </Surface>

      <Surface>
        <SectionHeader title={<span className="inline-flex items-center gap-2"><RiDatabase2Line className="size-5 text-accent-400" />数据维护</span>} />
        <p className="mt-3 text-body-regular text-text-tertiary">所有数据集、权重文件、分类图、日志和划分都保存在对象存储中；SQLite 只保存元数据、指标和索引。</p>
        <pre className="mt-3 rounded-xl bg-background-primary-default p-3 font-mono text-caption-1-medium text-text-secondary">{`source ~/miniconda3/etc/profile.d/conda.sh\nconda activate hsi-platform\npython scripts/ingest_all_datasets.py`}</pre>
      </Surface>

    </AppFrame>
  );
}
