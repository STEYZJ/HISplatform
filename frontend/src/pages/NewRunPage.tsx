import { useQuery, useQueryClient } from "@tanstack/react-query";
import {
  ArrowRight,
  Boxes,
  Check,
  Database,
  FlaskConical,
  GitBranch,
  Layers3,
  Plus,
  RotateCcw,
  SlidersHorizontal,
  Sparkles,
} from "lucide-react";
import { useEffect, useMemo, useState } from "react";
import { Link, useNavigate, useSearchParams } from "react-router-dom";
import { toast } from "sonner";
import { api } from "../api/client";
import { ParamForm } from "../components/ParamForm";
import { SplitForm } from "../components/SplitForm";
import { Chip, EmptyState, PageHeader, Panel, Spinner } from "../components/ui";
import { formatMetric, shortFingerprint } from "../lib/format";
import type { Dataset, DatasetVersion, ModelInfo, ParamSpec, Split } from "../types";

function modelSupports(model: ModelInfo, datasetSlug: string | undefined) {
  if (!datasetSlug) return true;
  if (!model.supported_datasets?.length || model.supported_datasets.includes("*")) return true;
  return model.supported_datasets.some(
    (item) => item.toLowerCase().replace(/_/g, "-") === datasetSlug.toLowerCase().replace(/_/g, "-"),
  );
}

export default function NewRunPage() {
  const [searchParams] = useSearchParams();
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const initialVersionId = Number(searchParams.get("dataset_version_id")) || null;
  const initialSplitId = Number(searchParams.get("split_id")) || null;
  const initialModelId = Number(searchParams.get("model_id")) || null;

  const { data: datasets, isLoading: loadingDatasets } = useQuery({ queryKey: ["datasets"], queryFn: api.datasets });
  const { data: models, isLoading: loadingModels } = useQuery({ queryKey: ["models"], queryFn: api.models });
  const { data: trainingMeta } = useQuery({ queryKey: ["training-schema"], queryFn: api.trainingSchema });
  const { data: system } = useQuery({ queryKey: ["system"], queryFn: api.system });

  const [datasetId, setDatasetId] = useState<number | null>(null);
  const [versionId, setVersionId] = useState<number | null>(initialVersionId);
  const [splitId, setSplitId] = useState<number | null>(initialSplitId);
  const [modelId, setModelId] = useState<number | null>(initialModelId);
  const [params, setParams] = useState<Record<string, unknown>>({});
  const [seed, setSeed] = useState(42);
  const [repeats, setRepeats] = useState(1);
  const [device, setDevice] = useState("auto");
  const [stage, setStage] = useState("");
  const [tags, setTags] = useState("");
  const [notes, setNotes] = useState("");
  const [showSplitForm, setShowSplitForm] = useState(false);
  const [submitting, setSubmitting] = useState(false);

  const dataset = useMemo(
    () => datasets?.find((item) => item.id === datasetId) || null,
    [datasets, datasetId],
  );
  const { data: datasetDetail } = useQuery({
    queryKey: ["dataset", datasetId],
    queryFn: () => api.dataset(datasetId!),
    enabled: Boolean(datasetId),
  });
  const versions = datasetDetail?.versions || (dataset?.latest_version ? [dataset.latest_version] : []);
  const version = versions.find((item) => item.id === versionId) || versions[0] || null;
  const split = version?.splits.find((item) => item.id === splitId) || null;
  const model = models?.find((item) => item.id === modelId) || null;
  const compatibleModels = useMemo(
    () => (models || []).filter((item) => modelSupports(item, dataset?.slug)),
    [models, dataset],
  );

  useEffect(() => {
    if (datasetId || !datasets?.length) return;
    if (initialVersionId) {
      const match = datasets.find((item) => item.latest_version?.id === initialVersionId);
      if (match) {
        setDatasetId(match.id);
        setVersionId(initialVersionId);
        return;
      }
    }
    const first = datasets.find((item) => item.latest_version);
    if (first) {
      setDatasetId(first.id);
      setVersionId(first.latest_version!.id);
    }
  }, [datasets, datasetId, initialVersionId]);

  useEffect(() => {
    if (!version || splitId) return;
    const preferred = version.splits.find((item) => item.id === initialSplitId);
    if (preferred) setSplitId(preferred.id);
  }, [version, splitId, initialSplitId]);

  useEffect(() => {
    if (!compatibleModels.length) return;
    if (modelId && compatibleModels.some((item) => item.id === modelId)) return;
    const preferred = initialModelId && compatibleModels.find((item) => item.id === initialModelId);
    setModelId(preferred ? preferred.id : compatibleModels[0].id);
  }, [compatibleModels, modelId, initialModelId]);

  useEffect(() => {
    if (!model) return;
    const defaults: Record<string, unknown> = { ...(model.defaults || {}) };
    if (model.source_type === "native" && trainingMeta?.native) {
      trainingMeta.native.forEach((item: ParamSpec) => {
        defaults[item.key] = item.default;
      });
      if (model.defaults?._pca_components !== undefined) {
        defaults.pca_components = model.defaults._pca_components;
      }
      if (version && dataset) defaults.patch_size = dataset.default_patch_size || 13;
    }
    setParams(defaults);
  }, [model?.id, trainingMeta, version?.id, dataset?.id]);

  const paramSchema = useMemo(() => {
    if (!model) return [];
    if (model.source_type === "native") {
      return [...(model.param_schema || []), ...(trainingMeta?.native || [])];
    }
    return model.param_schema || [];
  }, [model, trainingMeta]);

  const updateParam = (key: string, value: unknown) => setParams((prev) => ({ ...prev, [key]: value }));

  const submit = async () => {
    if (!version || !model) return;
    setSubmitting(true);
    try {
      const result = await api.createRuns({
        dataset_version_id: version.id,
        split_id: split?.id || null,
        model_id: model.id,
        params,
        seed,
        device,
        stage,
        tags: tags.split(",").map((item) => item.trim()).filter(Boolean),
        notes,
        repeats,
        seeds: Array.from({ length: repeats }, (_, index) => seed + index),
      });
      queryClient.invalidateQueries({ queryKey: ["runs"] });
      queryClient.invalidateQueries({ queryKey: ["groups"] });
      toast.success(repeats > 1 ? `已创建 ${repeats} 个实验` : "实验已入队", {
        description: result.group ? `实验组 #${result.group.id}` : `Run #${result.runs[0]?.id}`,
      });
      if (result.group) navigate(`/groups/${result.group.id}`);
      else navigate(`/runs/${result.runs[0]?.id}`);
    } catch (error) {
      toast.error("创建实验失败", { description: (error as Error).message });
    } finally {
      setSubmitting(false);
    }
  };

  if (loadingDatasets || loadingModels) {
    return (
      <div className="flex h-[60vh] items-center justify-center gap-2 text-sm text-slate-500">
        <Spinner /> 加载数据…
      </div>
    );
  }
  if (!datasets?.length) {
    return (
      <EmptyState
        icon={<Database size={22} />}
        title="还没有数据集"
        description="先把数据集入库，再创建实验。"
        action={<Link className="btn btn-primary" to="/datasets">前往数据集</Link>}
      />
    );
  }

  const native = model?.source_type === "native";
  const gpuOptions = [
    { value: "auto", label: "自动选择" },
    { value: "cpu", label: "CPU" },
    ...(system?.gpus || []).map((gpu) => ({ value: String(gpu.index), label: `GPU ${gpu.index} · ${gpu.name}` })),
  ];

  return (
    <div className="fade-in page-stack">
      <PageHeader
        eyebrow="New Experiment"
        title="新建实验"
        subtitle="选择数据集版本、split、模型和参数。提交后由平台调度器执行，逐 epoch 指标与产物会自动入库。"
        actions={
          <Link to="/runs" className="btn btn-ghost">
            返回实验列表
          </Link>
        }
      />

      <div className="grid gap-5 xl:grid-cols-[1.55fr_1fr]">
        <div className="space-y-5">
          <Panel className="p-5">
            <div className="mb-4 flex items-center gap-2">
              <span className="flex h-6 w-6 items-center justify-center rounded-full bg-cyan/15 text-[11px] font-semibold text-cyan-200">1</span>
              <div className="text-sm font-semibold text-slate-100">数据集与 Split</div>
            </div>
            <div className="grid gap-4 md:grid-cols-2">
              <div>
                <label className="label">数据集</label>
                <select
                  className="select"
                  value={datasetId || ""}
                  onChange={(event) => {
                    const next = Number(event.target.value);
                    setDatasetId(next);
                    setSplitId(null);
                    const item = datasets.find((entry) => entry.id === next);
                    setVersionId(item?.latest_version?.id || null);
                  }}
                >
                  {datasets.map((item) => (
                    <option key={item.id} value={item.id}>
                      {item.name} ({item.latest_version?.classes ?? "?"} classes)
                    </option>
                  ))}
                </select>
              </div>
              <div>
                <label className="label">版本</label>
                <select
                  className="select"
                  value={version?.id || ""}
                  onChange={(event) => {
                    setVersionId(Number(event.target.value));
                    setSplitId(null);
                  }}
                >
                  {versions.map((item) => (
                    <option key={item.id} value={item.id}>
                      v{item.version} · {item.shape.join("×")} · {item.classes} classes
                    </option>
                  ))}
                </select>
              </div>
            </div>

            {version && (
              <div className="mt-4 rounded-xl border border-line/60 bg-panel2/40 p-3">
                <div className="flex items-center justify-between">
                  <div className="flex items-center gap-2 text-xs font-medium text-slate-300">
                    <GitBranch size={13} className="text-cyan-300" /> Split
                  </div>
                  <button className="btn btn-ghost btn-sm" onClick={() => setShowSplitForm((value) => !value)}>
                    <Plus size={12} /> {showSplitForm ? "收起" : "新建 Split"}
                  </button>
                </div>
                <div className="mt-2 grid gap-2 sm:grid-cols-2">
                  {version.splits.length ? (
                    version.splits.map((item) => (
                      <button
                        key={item.id}
                        onClick={() => setSplitId(item.id)}
                        className={`rounded-lg border p-2.5 text-left transition ${
                          splitId === item.id ? "border-cyan/50 bg-cyan/10" : "border-line/60 bg-ink/30 hover:border-cyan/25"
                        }`}
                      >
                        <div className="flex items-center justify-between">
                          <span className="text-[11px] text-slate-200">{item.name}</span>
                          {splitId === item.id && <Check size={12} className="text-cyan-300" />}
                        </div>
                        <div className="mono mt-1 text-[9px] text-slate-500">
                          {item.train_count}/{item.val_count}/{item.test_count} · {shortFingerprint(item.fingerprint)}
                        </div>
                      </button>
                    ))
                  ) : (
                    <div className="col-span-2 rounded-lg border border-dashed border-line p-3 text-[11px] text-slate-500">
                      还没有 split。可以新建，或直接提交让平台按默认协议生成。
                    </div>
                  )}
                </div>
                {showSplitForm && (
                  <div className="mt-3 border-t border-line/50 pt-3">
                    <SplitForm
                      version={version}
                      compact
                      onCreated={(created: Split) => {
                        setSplitId(created.id);
                        setShowSplitForm(false);
                        queryClient.invalidateQueries({ queryKey: ["dataset", datasetId] });
                      }}
                    />
                  </div>
                )}
              </div>
            )}
          </Panel>

          <Panel className="p-5">
            <div className="mb-4 flex items-center gap-2">
              <span className="flex h-6 w-6 items-center justify-center rounded-full bg-cyan/15 text-[11px] font-semibold text-cyan-200">2</span>
              <div className="text-sm font-semibold text-slate-100">模型</div>
              <span className="ml-auto text-[10px] text-slate-500">{compatibleModels.length} 个可用</span>
            </div>
            {compatibleModels.length ? (
              <div className="grid gap-2 sm:grid-cols-2 lg:grid-cols-3">
                {compatibleModels.map((item) => (
                  <button
                    key={item.id}
                    onClick={() => setModelId(item.id)}
                    className={`rounded-xl border p-3 text-left transition ${
                      modelId === item.id ? "border-cyan/50 bg-cyan/10" : "border-line/60 bg-panel2/30 hover:border-cyan/25"
                    }`}
                  >
                    <div className="flex items-center justify-between gap-2">
                      <span className="truncate text-[12px] font-medium text-slate-200">{item.name}</span>
                      {modelId === item.id && <Check size={13} className="shrink-0 text-cyan-300" />}
                    </div>
                    <div className="mt-1 flex items-center gap-1">
                      <span className="text-[9px] uppercase tracking-wider text-slate-500">{item.family}</span>
                      <span className={`h-1 w-1 rounded-full ${item.status === "ready" ? "bg-mint" : "bg-amber"}`} />
                    </div>
                  </button>
                ))}
              </div>
            ) : (
              <div className="rounded-lg border border-amber/20 bg-amber/5 p-3 text-[11px] text-amber-200/80">
                没有适配当前数据集的外部模型。原生模型始终可用，或检查适配器的 supported_datasets。
              </div>
            )}
          </Panel>

          <Panel className="p-5">
            <div className="mb-4 flex items-center justify-between gap-2">
              <div className="flex items-center gap-2">
                <span className="flex h-6 w-6 items-center justify-center rounded-full bg-cyan/15 text-[11px] font-semibold text-cyan-200">3</span>
                <div className="text-sm font-semibold text-slate-100">参数</div>
              </div>
              {model && (
                <button className="btn btn-ghost btn-sm" onClick={() => setParams({ ...(model.defaults || {}) })}>
                  <RotateCcw size={12} /> 恢复默认
                </button>
              )}
            </div>
            {model ? (
              <>
                <div className="mb-4 flex items-center gap-2 rounded-lg border border-line/60 bg-panel2/40 px-3 py-2">
                  <Boxes size={14} className="text-cyan-300" />
                  <span className="text-[11px] text-slate-300">{model.name}</span>
                  <Chip tone={native ? "mint" : "violet"}>{native ? "原生" : "外部适配"}</Chip>
                  <span className="ml-auto text-[10px] text-slate-500">{paramSchema.length} 个参数</span>
                </div>
                <ParamForm schema={paramSchema} values={params} onChange={updateParam} />
              </>
            ) : (
              <div className="text-sm text-slate-500">先选择模型。</div>
            )}
          </Panel>

          <Panel className="p-5">
            <div className="mb-4 flex items-center gap-2">
              <span className="flex h-6 w-6 items-center justify-center rounded-full bg-cyan/15 text-[11px] font-semibold text-cyan-200">4</span>
              <div className="text-sm font-semibold text-slate-100">实验设置</div>
            </div>
            <div className="grid gap-4 md:grid-cols-2 xl:grid-cols-4">
              <div>
                <label className="label">基础 seed</label>
                <input className="input mono" type="number" value={seed} onChange={(event) => setSeed(Number(event.target.value))} />
              </div>
              <div>
                <label className="label">重复次数（多 seed）</label>
                <input
                  className="input mono"
                  type="number"
                  min={1}
                  max={16}
                  value={repeats}
                  onChange={(event) => setRepeats(Math.max(1, Number(event.target.value)))}
                />
              </div>
              <div>
                <label className="label">设备</label>
                <select className="select" value={device} onChange={(event) => setDevice(event.target.value)}>
                  {gpuOptions.map((item) => (
                    <option key={item.value} value={item.value}>
                      {item.label}
                    </option>
                  ))}
                </select>
              </div>
              <div>
                <label className="label">Stage</label>
                <input className="input" placeholder="baseline / ablation / final" value={stage} onChange={(event) => setStage(event.target.value)} />
              </div>
            </div>
            <div className="mt-4 grid gap-4 md:grid-cols-2">
              <div>
                <label className="label">Tags（逗号分隔）</label>
                <input className="input" placeholder="paper, pavia, ablation" value={tags} onChange={(event) => setTags(event.target.value)} />
              </div>
              <div>
                <label className="label">备注</label>
                <input className="input" placeholder="这一轮实验的目的…" value={notes} onChange={(event) => setNotes(event.target.value)} />
              </div>
            </div>
          </Panel>
        </div>

        <div className="space-y-4 xl:sticky xl:top-20 xl:self-start">
          <Panel className="p-4">
            <div className="mb-3 flex items-center gap-2 text-sm font-semibold text-slate-100">
              <Sparkles size={15} className="text-amber-300" /> 实验摘要
            </div>
            <div className="space-y-2 text-[11px]">
              <SummaryRow icon={<Database size={12} />} label="数据集" value={dataset ? `${dataset.name} · v${version?.version}` : "—"} />
              <SummaryRow icon={<GitBranch size={12} />} label="Split" value={split ? `${split.train_count}/${split.val_count}/${split.test_count}` : "自动创建"} />
              <SummaryRow icon={<Layers3 size={12} />} label="模型" value={model?.name || "—"} />
              <SummaryRow icon={<SlidersHorizontal size={12} />} label="参数" value={`${paramSchema.length} 项`} />
              <SummaryRow icon={<FlaskConical size={12} />} label="Runs" value={repeats > 1 ? `${repeats} 个（seed ${seed}–${seed + repeats - 1}）` : `1 个（seed ${seed}）`} />
            </div>
            {split && (
              <div className="mt-3 rounded-lg border border-line/60 bg-panel2/40 p-2.5">
                <div className="text-[9px] uppercase tracking-wider text-slate-500">Split fingerprint</div>
                <div className="mono mt-1 break-all text-[9px] text-slate-400">{split.fingerprint}</div>
              </div>
            )}
            <div className="mt-3 rounded-lg border border-line/60 bg-ink/40 p-2.5">
              <div className="text-[9px] uppercase tracking-wider text-slate-500">参数预览</div>
              <pre className="mono mt-1 max-h-[260px] overflow-auto whitespace-pre-wrap text-[9px] leading-4 text-slate-400">
                {JSON.stringify(params, null, 2)}
              </pre>
            </div>
            <button
              className="btn btn-primary mt-4 w-full"
              onClick={submit}
              disabled={!version || !model || submitting}
            >
              {submitting ? <Spinner className="h-3.5 w-3.5" /> : <ArrowRight size={15} />}
              提交并加入队列
            </button>
            <div className="mt-2 text-center text-[10px] text-slate-600">
              调度器按排队顺序执行，默认单任务运行
            </div>
          </Panel>

          {split && split.meta && (
            <Panel className="p-4">
              <div className="mb-2 text-xs font-semibold text-slate-300">Split 详情</div>
              <div className="space-y-1 text-[10px] text-slate-500">
                <div>method: <span className="mono text-slate-300">{String(split.method)}</span></div>
                <div>val source: <span className="mono text-slate-300">{String((split.meta as any).val_source || "—")}</span></div>
                {Boolean((split.meta as any).class_stats) && (
                  <div className="max-h-40 overflow-auto">
                    <table className="w-full text-left">
                      <thead>
                        <tr className="text-slate-600">
                          <th className="py-1">class</th>
                          <th>train</th>
                          <th>val</th>
                          <th>test</th>
                        </tr>
                      </thead>
                      <tbody>
                        {(split.meta.class_stats as any[]).map((row) => (
                          <tr key={row.class_id} className="border-t border-line/30">
                            <td className="py-0.5">{row.class_id}</td>
                            <td className="mono">{row.train_count}</td>
                            <td className="mono">{row.val_count}</td>
                            <td className="mono">{row.test_count}</td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                )}
              </div>
            </Panel>
          )}
        </div>
      </div>
    </div>
  );
}

function SummaryRow({ icon, label, value }: { icon: React.ReactNode; label: string; value: React.ReactNode }) {
  return (
    <div className="flex items-center justify-between gap-2 border-b border-line/30 pb-1.5 last:border-0">
      <span className="flex items-center gap-1.5 text-slate-500">
        {icon}
        {label}
      </span>
      <span className="max-w-[65%] truncate text-right text-slate-300">{value}</span>
    </div>
  );
}
