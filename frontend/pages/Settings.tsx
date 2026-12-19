import { useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { RiDatabase2Line, RiHardDrive2Line, RiQuestionLine, RiRefreshLine, RiRobot2Line, RiServerLine } from "@remixicon/react";
import { api, toast } from "@/lib/api";
import { useAuth } from "@/src/auth/AuthContext";
import { AppFrame } from "@/src/layout/AppFrame";
import { Button } from "@/components/base/buttons/button";
import { Input } from "@/components/base/input/input";
import { ProgressBar } from "@/components/base/progress/progress";
import { Select, SelectItem } from "@/components/base/select/select";
import { Switch } from "@/components/base/switch/switch";
import { Tooltip, TooltipTrigger } from "@/components/base/tooltip/tooltip";
import { ErrorState, KeyValueTable, SectionHeader, StatusChip, Surface } from "@/src/components/ui";
import { DiskWarning } from "@/src/components/DiskWarning";
import { formatBytes } from "@/lib/format";
import { paramValueToDraft, parseNumericDraft } from "@/lib/params";
import { diskLevel, diskPercentUsed } from "@/lib/storage";
import type { PlatformSettingDef } from "@/types";

const PATH_LABELS: Record<string, string> = {
  root: "根目录",
  var: "平台数据",
  cache: "缓存",
  work: "工作区",
};

const SETTING_GROUP_LABELS: Record<string, string> = {
  autopilot: "智能体自动任务",
  orca: "Orca 运行时",
};

const SETTING_CHOICE_LABELS: Record<string, string> = {
  agent: "智能体管理",
  legacy: "非智能体管理",
  off: "关闭",
  zcode: "ZCode",
  build: "build",
  edit: "edit",
  plan: "plan",
  yolo: "yolo（无人值守）",
  guarded: "guarded",
};

function choiceLabel(choice: string): string {
  return SETTING_CHOICE_LABELS[choice] ?? choice;
}

function settingGroupLabel(group: string): string {
  return SETTING_GROUP_LABELS[group] || group || "其他";
}

function NumericSettingInput({
  item,
  value,
  onChange,
}: {
  item: PlatformSettingDef;
  value: unknown;
  onChange: (value: unknown) => void;
}) {
  const externalText = paramValueToDraft(value);
  const [draft, setDraft] = useState(externalText);
  const [prevValue, setPrevValue] = useState(value);
  const [pendingValue, setPendingValue] = useState<{ value: unknown } | null>(null);
  if (!Object.is(prevValue, value)) {
    setPrevValue(value);
    if (pendingValue && Object.is(pendingValue.value, value)) {
      setPendingValue(null);
    } else {
      setPendingValue(null);
      setDraft(externalText);
    }
  }
  const numericType = item.type === "int" ? "int" : "float";
  const options = { type: numericType };
  const parsed = parseNumericDraft(draft, options);
  const error = parsed.valid || parsed.empty ? null : parsed.error;
  const change = (raw: string) => {
    setDraft(raw);
    const next = parseNumericDraft(raw, options);
    const nextValue = next.valid ? next.value : undefined;
    if (!Object.is(value, nextValue)) {
      setPendingValue({ value: nextValue });
      onChange(nextValue);
    } else {
      setPendingValue(null);
    }
  };
  return (
    <Input
      aria-label={item.label}
      type="number"
      step={item.type === "int" ? 1 : "any"}
      value={draft}
      onChange={change}
      isInvalid={Boolean(error)}
      errorMessage={error ?? undefined}
      className="w-full sm:w-56"
    />
  );
}

function SettingControl({
  item,
  value,
  onChange,
}: {
  item: PlatformSettingDef;
  value: unknown;
  onChange: (value: unknown) => void;
}) {
  if (item.type === "bool") {
    return (
      <Switch
        size="sm"
        isSelected={Boolean(value)}
        onChange={onChange}
        aria-label={item.label}
      />
    );
  }
  if (item.type === "select" && item.choices?.length) {
    const current = String(value ?? item.default ?? "");
    return (
      <Select
        aria-label={item.label}
        size="sm"
        className="w-full sm:w-60"
        selectedKey={item.choices.includes(current) ? current : item.choices[0]}
        onSelectionChange={(key) => onChange(String(key))}
      >
        {item.choices.map((choice) => (
          <SelectItem key={choice} id={choice}>{choiceLabel(choice)}</SelectItem>
        ))}
      </Select>
    );
  }
  if (item.type === "int" || item.type === "float" || item.type === "number") {
    return <NumericSettingInput item={item} value={value} onChange={onChange} />;
  }
  return (
    <Input
      aria-label={item.label}
      value={paramValueToDraft(value)}
      onChange={onChange}
      className="w-full sm:w-60"
    />
  );
}

export default function SettingsPage() {
  const queryClient = useQueryClient();
  const { canEdit, isAdmin } = useAuth();
  const { data, isLoading, isError, error, refetch } = useQuery({ queryKey: ["system"], queryFn: api.system });
  const settingsQuery = useQuery({ queryKey: ["settings"], queryFn: api.settings, enabled: isAdmin });
  const tasksQuery = useQuery({ queryKey: ["agent-tasks"], queryFn: api.agentTasks, enabled: isAdmin });
  const settingsData = settingsQuery.data;
  const [draft, setDraft] = useState<Record<string, unknown>>({});
  const [syncedSettings, setSyncedSettings] = useState(settingsData);
  const [saving, setSaving] = useState(false);
  const [syncingModels, setSyncingModels] = useState(false);
  const [retryingTaskId, setRetryingTaskId] = useState<number | null>(null);
  if (syncedSettings !== settingsData) {
    setSyncedSettings(settingsData);
    if (settingsData) setDraft({ ...settingsData.values });
  }

  const saveSettings = async () => {
    if (saving) return;
    setSaving(true);
    try {
      await api.updateSettings(draft);
      toast("平台设置已保存");
      queryClient.invalidateQueries({ queryKey: ["settings"] });
      queryClient.invalidateQueries({ queryKey: ["agent-tasks"] });
    } catch (err) {
      toast.error(`保存失败：${(err as Error).message}`);
    } finally {
      setSaving(false);
    }
  };

  const syncModels = async () => {
    if (syncingModels) return;
    setSyncingModels(true);
    try {
      await api.syncModels();
      toast("模型库已同步");
      queryClient.invalidateQueries();
    } catch (err) {
      toast.error(`同步失败：${(err as Error).message}`);
    } finally {
      setSyncingModels(false);
    }
  };

  const retryTask = async (taskId: number) => {
    if (retryingTaskId !== null) return;
    setRetryingTaskId(taskId);
    try {
      await api.retryAgentTask(taskId);
      toast("任务已重新排队");
      queryClient.invalidateQueries({ queryKey: ["agent-tasks"] });
    } catch (err) {
      toast.error(`重试失败：${(err as Error).message}`);
    } finally {
      setRetryingTaskId(null);
    }
  };

  if (isError) {
    return (
      <AppFrame title="系统设置" eyebrow="系统">
        <Surface>
          <ErrorState title="读取系统信息失败" error={error} onRetry={() => refetch()} />
        </Surface>
      </AppFrame>
    );
  }
  if (isLoading || !data) {
    return (
      <AppFrame title="系统设置" eyebrow="系统">
        <Surface><div className="py-16 text-center text-text-tertiary">读取系统信息…</div></Surface>
      </AppFrame>
    );
  }
  const disk = data.storage.disk;
  const diskPercent = diskPercentUsed(disk);
  const diskStatus = diskLevel(disk);

  const schema = settingsData?.schema || [];
  const groupOrder: string[] = [];
  schema.forEach((item) => {
    if (!groupOrder.includes(item.group)) groupOrder.push(item.group);
  });
  const groupedSchema = groupOrder.map((group) => ({
    group,
    items: schema.filter((item) => item.group === group),
  }));

  return (
    <AppFrame
      title="系统设置"
      eyebrow="系统"
      actions={canEdit ? (
        <Button variant="secondary" leadingIcon={RiRefreshLine} onClick={() => void syncModels()} disabled={syncingModels}>
          {syncingModels ? "同步中…" : "同步模型库"}
        </Button>
      ) : undefined}
    >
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
              智能体与平台设置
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
          actions={isAdmin ? <Button size="small" onClick={() => void saveSettings()} disabled={saving || !settingsData}>{saving ? "保存中…" : "保存设置"}</Button> : undefined}
        />
        {!isAdmin ? (
          <p className="mt-3 text-body-regular text-text-tertiary">只有管理员可以查看和修改平台设置。</p>
        ) : settingsQuery.isError ? (
          <ErrorState
            title="加载平台设置失败"
            error={settingsQuery.error}
            onRetry={() => settingsQuery.refetch()}
            className="mt-3"
          />
        ) : settingsQuery.isLoading || !settingsData ? (
          <p className="mt-3 text-body-regular text-text-tertiary">读取设置…</p>
        ) : groupedSchema.length ? (
          <div className="mt-4 flex flex-col gap-5">
            {groupedSchema.map(({ group, items }) => (
              <div key={group}>
                <div className="mb-2 text-caption-1-medium uppercase text-text-tertiary">{settingGroupLabel(group)}</div>
                <div className="flex flex-col gap-3">
                  {items.map((item) => {
                    const value = draft[item.key] ?? item.default;
                    return (
                      <div key={item.key} className="flex min-h-[56px] flex-wrap items-center justify-between gap-4 border-t border-separator-border pt-3 first:border-t-0 first:pt-0">
                        <div className="min-w-0 flex-1">
                          <div className="text-body-medium leading-5 text-text-primary">{item.label || item.key}</div>
                          {item.description && (
                            <p className="mt-0.5 text-caption-1-medium leading-5 text-text-tertiary">{item.description}</p>
                          )}
                        </div>
                        <div className="flex shrink-0 items-center gap-2">
                          <SettingControl
                            item={item}
                            value={value}
                            onChange={(next) => setDraft((current) => ({ ...current, [item.key]: next }))}
                          />
                        </div>
                      </div>
                    );
                  })}
                </div>
              </div>
            ))}
          </div>
        ) : (
          <p className="mt-3 text-body-regular text-text-tertiary">后端没有返回可配置项。</p>
        )}
        {isAdmin && (
          <div className="mt-5 border-t border-separator-border pt-4">
            <div className="mb-2 flex flex-wrap items-center justify-between gap-2">
              <div className="text-caption-1-medium text-text-tertiary">最近自动任务</div>
              {tasksQuery.isError && (
                <Button size="small" variant="secondary" onClick={() => tasksQuery.refetch()}>重试加载任务</Button>
              )}
            </div>
            {tasksQuery.isError ? (
              <div className="rounded-xl bg-status-rose-background px-3 py-2 text-caption-1-medium text-status-rose-text">
                加载自动任务失败：{(tasksQuery.error as Error | null)?.message || "请稍后重试"}
              </div>
            ) : tasksQuery.isLoading ? (
              <div className="text-body-regular text-text-tertiary">读取自动任务…</div>
            ) : tasksQuery.data?.items?.length ? (
              <div className="flex flex-col gap-1.5">
                {tasksQuery.data.items.slice(0, 8).map((task) => (
                  <div key={task.id} className="flex items-center gap-2 rounded-lg bg-background-primary-default px-2.5 py-2">
                    <span className="min-w-0 flex-1 truncate text-caption-1-medium text-text-secondary">{task.title}</span>
                    <span className="font-mono text-caption-2-regular text-text-tertiary">{task.status}</span>
                    {task.status === "failed" && (
                      <Button
                        size="small"
                        variant="secondary"
                        onClick={() => void retryTask(task.id)}
                        disabled={retryingTaskId !== null}
                      >
                        {retryingTaskId === task.id ? "重试中…" : "重试"}
                      </Button>
                    )}
                  </div>
                ))}
              </div>
            ) : (
              <div className="text-body-regular text-text-tertiary">暂无自动任务记录。</div>
            )}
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
