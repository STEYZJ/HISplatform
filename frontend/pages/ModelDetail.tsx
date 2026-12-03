import { useQuery } from "@tanstack/react-query";
import { Link, useNavigate, useParams } from "react-router-dom";
import { Bar, BarChart, CartesianGrid, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";
import { RiArrowLeftLine, RiAddLine } from "@remixicon/react";
import { api } from "@/lib/api";
import { useAuth } from "@/src/auth/AuthContext";
import { AppFrame } from "@/src/layout/AppFrame";
import { Button } from "@/components/base/buttons/button";
import { Chip, type ChipColor } from "@/components/base/badges/chip";
import { KeyValueTable, SectionHeader, StatusChip, Surface } from "@/src/components/ui";
import { formatDate } from "@/lib/format";
import type { ParamSpec } from "@/types";

const CAPABILITY_VALUES: Record<string, Record<string, string>> = {
  input_type: { spectra: "光谱向量", patch: "切片", patch3d: "三维切片" },
  backend: { torch: "PyTorch", sklearn: "scikit-learn", tensorflow: "TensorFlow" },
};

const CAPABILITY_LABELS: Record<string, string> = {
  per_epoch_metrics: "逐 epoch 指标",
  classification_map: "分类图",
  checkpoints: "权重文件",
  inference: "推理",
  sklearn: "sklearn",
  input_type: "输入",
  requires_patch: "需要切片",
  backend: "后端",
};

const PARAM_TYPE_COLORS: Record<string, ChipColor> = {
  int: "blue",
  float: "purple",
  bool: "lime",
  select: "cyan",
  str: "neutral",
};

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
        <Chip variant="caption" color={PARAM_TYPE_COLORS[param.type] || "neutral"}>{param.type}</Chip>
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
  const { canEdit } = useAuth();
  const { data: model } = useQuery({ queryKey: ["model", Number(id)], queryFn: () => api.model(Number(id)) });
  const { data: models } = useQuery({ queryKey: ["models"], queryFn: api.models, enabled: Boolean(model) });
  const { data: recentRuns } = useQuery({
    queryKey: ["model-recent-runs", model?.id],
    queryFn: () => api.runs({ model_id: model!.id, limit: 20, sort_by: "created_at", sort_dir: "desc" }),
    enabled: Boolean(model),
  });
  if (!model) return <AppFrame title="模型详情" eyebrow="模型详情"><Surface><div className="py-16 text-center text-text-tertiary">加载模型…</div></Surface></AppFrame>;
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
  return (
    <AppFrame
      title={model.name}
      eyebrow="模型详情"
      actions={<><Button variant="secondary" leadingIcon={RiArrowLeftLine} onClick={() => navigate("/models")}>返回</Button>{canEdit && <Button leadingIcon={RiAddLine} onClick={() => navigate(`/runs/new?model_id=${model.id}`)}>新建实验</Button>}</>}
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
          <SectionHeader title="模型信息" actions={<StatusChip status={model.status} />} />
          <div className="mt-2">
            <KeyValueTable
              ariaLabel="模型信息"
              items={[
                { label: "来源", value: model.source_type === "native" ? "平台原生" : "外部适配器" },
                { label: "基模型", value: baseModel },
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
              const label = CAPABILITY_LABELS[key] || key;
              if (typeof value === "boolean") {
                return value ? [<Chip key={key} variant="caption" color="lime">{label}</Chip>] : [];
              }
              const text = CAPABILITY_VALUES[key]?.[String(value)] || String(value);
              return [<Chip key={key} variant="caption" color="neutral">{label} {text}</Chip>];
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
        <div className="mt-3 flex flex-col divide-y divide-border-secondary">
          {(model.literature || []).length ? model.literature!.map((item) => (
            <article key={`${item.title}-${item.year || ""}`} className="py-4 first:pt-0 last:pb-0">
              <div className="flex flex-wrap items-start justify-between gap-3">
                <div className="min-w-0">
                  {item.url ? (
                    <a href={item.url} target="_blank" rel="noreferrer" className="text-title-3-semibold text-text-primary hover:text-accent-400">
                      {item.title}
                    </a>
                  ) : (
                    <div className="text-title-3-semibold text-text-primary">{item.title}</div>
                  )}
                  {item.authors && <div className="mt-1 text-body-regular text-text-secondary">{item.authors}</div>}
                  <div className="mt-1 flex flex-wrap items-center gap-x-3 gap-y-1 text-caption-1-medium text-text-tertiary">
                    {item.venue && <span>{item.venue}</span>}
                    {item.year && <span>{item.year}</span>}
                    {item.doi && <span className="font-mono">DOI: {item.doi}</span>}
                  </div>
                  {item.note && <div className="mt-2 text-caption-1-medium text-text-tertiary">{item.note}</div>}
                </div>
                {item.pdf_url && (
                  <a href={item.pdf_url} target="_blank" rel="noreferrer" className="shrink-0 text-caption-1-medium text-accent-400 hover:underline">
                    打开 PDF
                  </a>
                )}
              </div>
            </article>
          )) : <div className="py-6 text-body-regular text-text-tertiary">暂无文献记录。</div>}
        </div>
      </Surface>
    </AppFrame>
  );
}
