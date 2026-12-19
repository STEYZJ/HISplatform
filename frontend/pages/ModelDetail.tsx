import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { Link, useNavigate, useParams } from "react-router-dom";
import { Bar, BarChart, CartesianGrid, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";
import { RiArrowLeftLine, RiAddLine, RiDeleteBinLine, RiStethoscopeLine } from "@remixicon/react";
import { api, toast } from "@/lib/api";
import { useAuth } from "@/src/auth/AuthContext";
import { AppFrame } from "@/src/layout/AppFrame";
import { Button } from "@/components/base/buttons/button";
import { ErrorState, KeyValueTable, SectionHeader, StatusChip, Surface } from "@/src/components/ui";
import { ModelDoctorDialog } from "@/src/components/models/ModelDoctorDialog";
import { formatDate } from "@/lib/format";
import type { ModelDoctorResult, ParamSpec } from "@/types";
import { Tag } from "@/src/components/Tag";
import { LiteratureList } from "@/src/components/LiteratureList";
import { DeleteConfirmDialog } from "@/src/components/DeleteConfirmDialog";
import { AiWorkflowButton } from "@/src/components/agent/AiWorkflowButton";
import { tagLabel } from "@/lib/tags";

function paramDefault(value: unknown) {
  if (value === undefined || value === null) return "—";
  if (typeof value === "boolean") return value ? "true" : "false";
  return String(value);
}

function paramRange(param: ParamSpec) {
  if (param.choices?.length) return param.choices.join(" / ");
  const bounds = [param.min, param.max].filter((value) => value !== undefined && value !== null);
  return bounds.length ? bounds.join(" – ") : "—";
}

function ParamCard({ param }: { param: ParamSpec }) {
  return (
    <article className="flex min-w-0 flex-col rounded-xl bg-background-primary-default p-3">
      <div className="flex items-start justify-between gap-2">
        <div className="min-w-0">
          <div className="truncate text-body-medium text-text-primary" title={param.label}>{param.label}</div>
          <div className="mt-1 flex flex-wrap items-center gap-1">
            <code className="rounded-md bg-background-tertiary-default px-1.5 py-0.5 font-mono text-caption-2-regular text-text-tertiary">{param.key}</code>
            {param.cli && <code className="rounded-md bg-background-tertiary-default px-1.5 py-0.5 font-mono text-caption-2-regular text-text-tertiary">{param.cli}</code>}
          </div>
        </div>
        <Tag domain="param_type" value={param.type} />
      </div>
      <div className="mt-3 flex items-center justify-between gap-2">
        <span className="shrink-0 text-caption-1-medium text-text-tertiary">默认值</span>
        <span className="truncate font-mono text-body-medium text-accent-400" title={paramDefault(param.default)}>{paramDefault(param.default)}</span>
      </div>
      <div className="mt-1 flex items-start justify-between gap-2">
        <span className="shrink-0 text-caption-1-medium text-text-tertiary">范围 / 选项</span>
        <span className="break-words text-right text-caption-1-medium text-text-secondary">{paramRange(param)}</span>
      </div>
      {param.help && <p className="mt-2 text-caption-2-regular text-text-tertiary">{param.help}</p>}
    </article>
  );
}

export default function ModelDetailPage() {
  const { id } = useParams();
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const { canEdit, isAdmin } = useAuth();
  const [deleteOpen, setDeleteOpen] = useState(false);
  const [deleting, setDeleting] = useState(false);
  const [doctorOpen, setDoctorOpen] = useState(false);
  const [doctorBusy, setDoctorBusy] = useState(false);
  const [doctorResult, setDoctorResult] = useState<ModelDoctorResult | null>(null);
  const { data: model, isLoading, isError, error, refetch } = useQuery({
    queryKey: ["model", Number(id)],
    queryFn: () => api.model(Number(id)),
  });
  const { data: models } = useQuery({ queryKey: ["models"], queryFn: api.models, enabled: Boolean(model) });
  const { data: recentRuns } = useQuery({
    queryKey: ["model-recent-runs", model?.id],
    queryFn: () => api.runs({ model_id: model!.id, limit: 20, sort_by: "created_at", sort_dir: "desc" }),
    enabled: Boolean(model),
  });
  if (isError) {
    return <AppFrame title="模型详情" eyebrow="模型详情"><Surface><ErrorState title="加载模型失败" error={error} onRetry={() => refetch()} /></Surface></AppFrame>;
  }
  if (isLoading || !model) return <AppFrame title="模型详情" eyebrow="模型详情"><Surface><div className="py-16 text-center text-text-tertiary">加载模型…</div></Surface></AppFrame>;
  const runDoctor = async () => {
    if (doctorBusy) return;
    setDoctorBusy(true);
    try {
      const result = await api.doctorModel(model.id);
      setDoctorResult(result);
      setDoctorOpen(true);
      toast(result.ok ? "模型诊断通过" : `模型诊断未通过：${result.status}`);
      queryClient.invalidateQueries({ queryKey: ["model", model.id] });
      queryClient.invalidateQueries({ queryKey: ["models"] });
    } catch (err) {
      toast.error(`模型诊断失败：${(err as Error).message}`);
    } finally {
      setDoctorBusy(false);
    }
  };
  const baseModel = model.base_model || model.name;
  const siblings = (models || []).filter((item) => (item.base_model || item.name) === baseModel);
  const recentPerformance = (recentRuns?.items || [])
    .filter((run) => run.status === "completed" && run.metrics?.oa != null)
    .slice(0, 20)
    .reverse()
    .map((run) => ({
      label: `#${run.id}`,
      dataset: run.dataset?.slug || "—",
      seed: run.seed,
      OA: Number(run.metrics.oa),
    }));
  const removeModel = async () => {
    setDeleting(true);
    try {
      await api.deleteModel(model.id);
      toast("模型已从模型库移除，历史实验记录保留");
      setDeleteOpen(false);
      queryClient.removeQueries({ queryKey: ["model", model.id] });
      queryClient.removeQueries({ queryKey: ["model-recent-runs", model.id] });
      queryClient.invalidateQueries({ queryKey: ["models"] });
      queryClient.invalidateQueries({ queryKey: ["model-asset-groups"] });
      queryClient.invalidateQueries({ queryKey: ["model-assets"] });
      queryClient.invalidateQueries({ queryKey: ["dashboard"] });
      navigate("/models");
    } catch (error) {
      toast(`删除失败：${(error as Error).message}`);
    } finally {
      setDeleting(false);
    }
  };
  return (
    <AppFrame
      title={model.name}
      eyebrow="模型详情"
      actions={(
        <>
          <Button variant="secondary" leadingIcon={RiArrowLeftLine} onClick={() => navigate("/models")}>返回</Button>
          {canEdit && (
            <Button
              variant="secondary"
              leadingIcon={RiStethoscopeLine}
              onClick={() => void runDoctor()}
              disabled={doctorBusy}
              aria-busy={doctorBusy || undefined}
            >
              {doctorBusy ? "诊断中…" : "模型诊断"}
            </Button>
          )}
          {canEdit && (
            <AiWorkflowButton
              kind="model"
              label="AI 诊断"
              run={() => api.agentModelWorkflow(model.id)}
              onApplied={() => {
                queryClient.invalidateQueries({ queryKey: ["model", model.id] });
                queryClient.invalidateQueries({ queryKey: ["models"] });
              }}
            />
          )}
          {isAdmin && <Button variant="danger" leadingIcon={RiDeleteBinLine} onClick={() => setDeleteOpen(true)}>删除模型</Button>}
          {canEdit && <Button leadingIcon={RiAddLine} onClick={() => navigate(`/runs/new?model_id=${model.id}`)}>新建实验</Button>}
        </>
      )}
    >
      <div className="grid gap-4 xl:grid-cols-[minmax(0,1fr)_360px]">
        <Surface>
          <SectionHeader title="可调参数" subtitle={`${model.param_schema.length} 个`} />
          {model.param_schema.length ? (
            <div className="mt-4 grid gap-3 sm:grid-cols-2 xl:grid-cols-3">
              {model.param_schema.map((param) => <ParamCard key={param.key} param={param} />)}
            </div>
          ) : (
            <p className="mt-3 text-body-regular text-text-tertiary">该模型没有可调参数。</p>
          )}
        </Surface>
        <Surface>
          <SectionHeader title="模型信息" actions={<StatusChip domain="model_status" status={model.status} />} />
          <div className="mt-2">
            <KeyValueTable
              ariaLabel="模型信息"
              items={[
                { label: "论文代码", value: tagLabel("model_code", model.code_availability) },
                { label: "基模型", value: baseModel },
                { label: "模型家族", value: tagLabel("model_family", model.family) },
                ...(siblings.length > 1 && model.variant_label ? [{ label: "代码变体", value: model.variant_label }] : []),
                { label: "支持数据集", value: model.supported_datasets.includes("*") ? "全部" : model.supported_datasets.join(", "), wrap: true },
                { label: "实验次数", value: model.run_count ?? 0 },
                { label: "Python", value: model.python_path || "hsi-platform", wrap: true },
                { label: "入口", value: model.entry || "native" },
                { label: "更新时间", value: formatDate(model.updated_at) },
              ]}
            />
          </div>
          <div className="mt-3 flex flex-wrap gap-1.5">
            {Object.entries(model.capabilities || {}).flatMap(([key, value]) => {
              if (typeof value === "boolean") {
                return value ? [<Tag key={key} domain="capability" value={key} />] : [];
              }
              const text = key === "input_type"
                ? tagLabel("input_type", String(value))
                : key === "backend"
                  ? tagLabel("backend", String(value))
                  : String(value);
              return [<Tag key={key} domain="capability" value={key} label={`${tagLabel("capability", key)} ${text}`} />];
            })}
          </div>
        </Surface>
      </div>
      {recentPerformance.length > 0 && (
        <Surface>
          <SectionHeader
            title="近期实验表现"
            subtitle={`最近 ${recentPerformance.length} 条已完成实验的 OA`}
            actions={<Button size="small" variant="secondary" onClick={() => navigate(`/runs?model_id=${model.id}`)}>查看全部实验</Button>}
          />
          <div className="mt-4">
            <ResponsiveContainer width="100%" height={280}>
              <BarChart data={recentPerformance} margin={{ top: 8, right: 12, left: 0, bottom: 0 }}>
                <CartesianGrid stroke="var(--color-border-secondary)" strokeDasharray="3 3" vertical={false} />
                <XAxis dataKey="label" tickLine={false} axisLine={false} tick={{ fill: "var(--color-text-tertiary)", fontSize: 11 }} minTickGap={4} />
                <YAxis domain={[0, "auto"]} tickLine={false} axisLine={false} width={42} tick={{ fill: "var(--color-text-tertiary)", fontSize: 11 }} />
                <Tooltip
                  contentStyle={{ background: "var(--color-background-primary-default)", border: "1px solid var(--color-border-secondary)", borderRadius: 12, color: "var(--color-text-primary)" }}
                  labelFormatter={(label, payload) => payload?.[0]?.payload ? `${label} · ${payload[0].payload.dataset} · seed ${payload[0].payload.seed}` : label}
                  formatter={(value: any) => [Number(value).toFixed(2), "OA"]}
                />
                <Bar dataKey="OA" fill="var(--color-chart-1)" radius={[3, 3, 0, 0]} />
              </BarChart>
            </ResponsiveContainer>
          </div>
        </Surface>
      )}
      {siblings.length > 1 && (
        <Surface>
          <SectionHeader title="代码变体" subtitle={`${baseModel} 的不同代码实现，来自不同模型文件夹`} />
          <div className="mt-3 flex flex-wrap gap-2">
            {siblings.map((item) => (
              <Link
                key={item.id}
                to={`/models/${item.id}`}
                className={`rounded-lg px-3 py-2 text-caption-1-medium transition ${
                  item.id === model.id
                    ? "bg-accent-500/15 text-text-primary"
                    : "bg-background-primary-default text-text-secondary hover:bg-background-secondary-hover hover:text-accent-400"
                }`}
              >
                {item.name}{item.variant_label ? ` · ${item.variant_label}` : ""}
              </Link>
            ))}
          </div>
        </Surface>
      )}

      <Surface>
        <SectionHeader
          title="实验记录"
          actions={<Button size="small" variant="secondary" onClick={() => navigate(`/runs?model_id=${model.id}`)}>查看全部实验</Button>}
        />
        {model.last_run ? (
          <Button variant="secondary" className="mt-3" onClick={() => navigate(`/runs/${model.last_run!.id}`)}>{model.last_run.name}</Button>
        ) : <div className="mt-3 text-body-regular text-text-tertiary">还没有实验。</div>}
      </Surface>

      <Surface>
        <SectionHeader title="文献" subtitle="模型对应的论文与出处" />
        <LiteratureList items={model.literature} />
      </Surface>

      <DeleteConfirmDialog
        open={deleteOpen}
        title="删除模型"
        description={(
          <p>
            将模型「{model.name}」从模型库移除。历史实验记录和模型资产会保留，但不能再用于创建新实验。
          </p>
        )}
        confirmLabel="删除模型"
        busy={deleting}
        onOpenChange={setDeleteOpen}
        onConfirm={removeModel}
      />

      <ModelDoctorDialog
        open={doctorOpen}
        onOpenChange={setDoctorOpen}
        targetName={model.name}
        targetSlug={model.slug}
        result={doctorResult}
      />
    </AppFrame>
  );
}
