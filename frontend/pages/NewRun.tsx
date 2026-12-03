import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useEffect, useMemo, useState } from "react";
import { useNavigate, useSearchParams } from "react-router-dom";
import { RiArrowRightLine, RiFlaskLine } from "@remixicon/react";
import { api, toast } from "@/lib/api";
import { AppFrame } from "@/src/layout/AppFrame";
import { Button } from "@/components/base/buttons/button";
import { Input } from "@/components/base/input/input";
import { Select, SelectItem } from "@/components/base/select/select";
import { SegmentedControl, SegmentedControlItem } from "@/components/base/segmented-control/segmented-control";
import { Switch } from "@/components/base/switch/switch";
import { Chip } from "@/components/base/badges/chip";
import { KeyValue, SectionHeader, Surface } from "@/src/components/ui";
import { SplitConfigurator, emptySplitSelection, splitConfigPayload, type SplitSelection } from "@/src/components/SplitConfigurator";
import type { ParamSpec } from "@/types";

export default function NewRunPage() {
  const [params] = useSearchParams();
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const { data: datasets } = useQuery({ queryKey: ["datasets"], queryFn: api.datasets });
  const { data: models } = useQuery({ queryKey: ["models"], queryFn: api.models });
  const { data: trainingMeta } = useQuery({ queryKey: ["training-schema"], queryFn: api.trainingSchema });
  const { data: system } = useQuery({ queryKey: ["system"], queryFn: api.system });

  const [datasetId, setDatasetId] = useState<number | null>(Number(params.get("dataset_version_id")) || null);
  const initialSplitId = params.get("split_id") || "";
  const [splitSelection, setSplitSelection] = useState<SplitSelection>(() => {
    const base = emptySplitSelection();
    return initialSplitId ? { ...base, mode: "existing", splitId: initialSplitId } : base;
  });
  const [modelId, setModelId] = useState<number | null>(Number(params.get("model_id")) || null);
  const [family, setFamily] = useState("all");
  const [values, setValues] = useState<Record<string, unknown>>({});
  const [seed, setSeed] = useState("42");
  const [repeats, setRepeats] = useState("1");
  const [device, setDevice] = useState("auto");
  const [stage, setStage] = useState("");
  const [tags, setTags] = useState("");
  const [notes, setNotes] = useState("");
  const [loading, setLoading] = useState(false);

  const dataset = datasets?.find((item) => item.id === datasetId) || null;
  const version = dataset?.latest_version || null;
  const { data: detail } = useQuery({ queryKey: ["dataset", datasetId], queryFn: () => api.dataset(datasetId!), enabled: Boolean(datasetId) });
  const availableVersion = detail?.latest_version || version;
  const model = models?.find((item) => item.id === modelId) || null;
  const compatible = useMemo(
    () => (models || []).filter((item) => {
      if (!dataset) return true;
      return item.supported_datasets.includes("*") || item.supported_datasets.some((slug) => slug.toLowerCase().replace(/_/g, "-") === dataset.slug.toLowerCase().replace(/_/g, "-"));
    }),
    [models, dataset],
  );
  const familyOptions = useMemo(() => {
    const counts = new Map<string, number>();
    compatible.forEach((item) => counts.set(item.family, (counts.get(item.family) || 0) + 1));
    const labels: Record<string, string> = { Classical: "经典机器学习" };
    return [
      { key: "all", label: "全部", count: compatible.length },
      ...Array.from(counts.entries())
        .sort((a, b) => b[1] - a[1])
        .map(([key, count]) => ({ key, label: labels[key] || key, count })),
    ];
  }, [compatible]);
  const visibleModels = useMemo(
    () => (family === "all" ? compatible : compatible.filter((item) => item.family === family)),
    [compatible, family],
  );

  useEffect(() => {
    if (!datasetId && datasets?.length) setDatasetId(datasets[0].id);
  }, [datasets, datasetId]);
  useEffect(() => {
    if (!visibleModels.length) return;
    if (!modelId || !visibleModels.some((item) => item.id === modelId)) {
      setModelId(visibleModels[0].id);
    }
  }, [visibleModels, modelId]);
  useEffect(() => {
    if (!model) return;
    const defaults: Record<string, unknown> = { ...(model.defaults || {}) };
    if (model.source_type === "native" && trainingMeta?.native) {
      trainingMeta.native.forEach((item: ParamSpec) => { defaults[item.key] = item.default; });
      if (model.defaults?._pca_components !== undefined) defaults.pca_components = model.defaults._pca_components;
      if (dataset) defaults.patch_size = dataset.default_patch_size || 13;
    }
    setValues(defaults);
  }, [model?.id, trainingMeta, dataset?.id]);

  const schema: ParamSpec[] = model ? (model.source_type === "native" ? [...(model.param_schema || []), ...(trainingMeta?.native || [])] : model.param_schema || []) : [];

  const submit = async () => {
    if (!availableVersion || !model) return;
    setLoading(true);
    try {
      const result = await api.createRuns({
        dataset_version_id: availableVersion.id,
        split_id: splitSelection.mode === "existing" && splitSelection.splitId ? Number(splitSelection.splitId) : null,
        split_config: splitConfigPayload(splitSelection, availableVersion.class_counts),
        model_id: model.id,
        params: values,
        seed: Number(seed),
        device,
        stage,
        tags: tags.split(",").map((item) => item.trim()).filter(Boolean),
        notes,
        repeats: Math.max(1, Number(repeats)),
      });
      toast(result.group ? `已创建 ${repeats} 个实验` : "实验已入队");
      queryClient.invalidateQueries();
      navigate(result.group ? `/groups/${result.group.id}` : `/runs/${result.runs[0].id}`);
    } catch (error) {
      toast(`创建失败：${(error as Error).message}`);
    } finally {
      setLoading(false);
    }
  };

  const splits = availableVersion?.splits || [];
  return (
    <AppFrame
      title="新建实验"
      eyebrow="新建实验"
      actions={<Button variant="secondary" onClick={() => navigate("/runs")}>返回实验列表</Button>}
      rail={
        <div className="flex w-full flex-col gap-4 xl:sticky xl:top-4 xl:w-[340px]">
          <Surface>
            <SectionHeader title="实验摘要" subtitle="提交前确认" />
            <div className="mt-3">
              <KeyValue label="数据集" value={dataset?.name || "—"} />
              <KeyValue label="版本" value={availableVersion ? `v${availableVersion.version}` : "—"} />
              <KeyValue label="数据划分" value={splitSelection.mode === "existing" ? (splits.find((s) => String(s.id) === splitSelection.splitId)?.name || "已有划分") : splitSelection.mode === "auto" ? "自动创建" : splitSelection.mode === "preset" ? "预设划分" : ({ ratio: "百分比", fixed: "每类固定", manual: "手动每类" } as Record<string, string>)[splitSelection.mode]} />
              <KeyValue label="模型" value={model?.name || "—"} />
              <KeyValue label="重复次数" value={`${repeats} 个 · 种子 ${seed}–${Number(seed) + Number(repeats) - 1}`} />
            </div>
            <Button className="mt-4 w-full" leadingIcon={RiArrowRightLine} onClick={submit} disabled={loading || !model || !availableVersion}>
              {loading ? "提交中…" : "提交并加入队列"}
            </Button>
          </Surface>
          <Surface>
            <SectionHeader title="参数预览" />
            <pre className="mt-3 max-h-[260px] overflow-auto whitespace-pre-wrap rounded-xl bg-background-primary-default p-3 font-mono text-caption-2-regular text-text-secondary">
              {JSON.stringify(values, null, 2)}
            </pre>
          </Surface>
        </div>
      }
    >
      <Surface>
        <SectionHeader title="1 · 数据集与划分" subtitle="选择版本和划分" />
        <div className="mt-4 grid gap-3 sm:grid-cols-2">
          <Select label="数据集" selectedKey={String(datasetId || "")} onSelectionChange={(key) => { setDatasetId(Number(key)); setSplitSelection(emptySplitSelection()); setFamily("all"); }}>
            {(datasets || []).map((item) => <SelectItem key={item.id} id={String(item.id)}>{item.name}</SelectItem>)}
          </Select>
          {availableVersion && (
            <div className="sm:col-span-2">
              <SplitConfigurator
                version={availableVersion}
                datasetSlug={dataset?.slug || ""}
                modelId={modelId}
                modelName={model?.name || ""}
                selection={splitSelection}
                onChange={setSplitSelection}
              />
            </div>
          )}
        </div>
        {availableVersion && (
          <div className="mt-3 flex flex-wrap gap-2">
            <Chip variant="caption" color="neutral">{availableVersion.shape.join(" × ")}</Chip>
            <Chip variant="caption" color="neutral">{availableVersion.bands} 个波段</Chip>
            <Chip variant="caption" color="neutral">{availableVersion.classes} 个类别</Chip>
            <Chip variant="caption" color="neutral">{availableVersion.labeled_pixels.toLocaleString()} 标注像素</Chip>
          </div>
        )}
      </Surface>

      <Surface>
        <SectionHeader title="2 · 模型" subtitle={family === "all" ? `${compatible.length} 个可用` : `${visibleModels.length} / ${compatible.length} 个可用`} />
        <div className="mt-4 overflow-x-auto pb-1">
          <SegmentedControl
            aria-label="模型类型筛选"
            selectedKeys={new Set([family])}
            onSelectionChange={(keys) => {
              const next = [...keys][0];
              if (next !== undefined) setFamily(String(next));
            }}
          >
            {familyOptions.map((option) => (
              <SegmentedControlItem key={option.key} id={option.key}>
                {option.label}
                <span className="ml-1 text-caption-2-regular text-text-tertiary">{option.count}</span>
              </SegmentedControlItem>
            ))}
          </SegmentedControl>
        </div>
        <div className="mt-3 grid max-h-[422px] gap-2 overflow-y-auto pr-1 sm:grid-cols-2 lg:grid-cols-3">
          {visibleModels.map((item) => (
            <button
              key={item.id}
              type="button"
              onClick={() => setModelId(item.id)}
              className={`flex flex-col rounded-xl border p-3 text-left transition ${modelId === item.id ? "border-accent-400 bg-accent-500/10" : "border-border-secondary bg-background-primary-default hover:border-border-secondary"}`}
            >
              <span className="truncate text-body-medium text-text-primary">{item.name}</span>
              <span className="mt-0.5 text-caption-2-medium uppercase text-text-tertiary">{item.family}</span>
            </button>
          ))}
        </div>
        {!visibleModels.length && (
          <p className="mt-3 text-body-regular text-text-tertiary">当前类型没有兼容该数据集的模型。</p>
        )}
      </Surface>

      <Surface>
        <SectionHeader title="3 · 参数" subtitle={model?.name || "选择模型"} />
        <div className="mt-4 grid gap-4 md:grid-cols-2 xl:grid-cols-3">
          {schema.map((item) => {
            const value = values[item.key];
            if (item.type === "bool") {
              return (
                <div key={item.key} className="flex items-center justify-between gap-3 rounded-xl bg-background-primary-default p-3">
                  <span className="text-body-regular text-text-secondary">{item.label}</span>
                  <Switch isSelected={Boolean(value)} onChange={(selected) => setValues((prev) => ({ ...prev, [item.key]: selected }))} aria-label={item.label} />
                </div>
              );
            }
            if (item.type === "select" || item.choices?.length) {
              return (
                <Select key={item.key} label={item.label} selectedKey={String(value ?? "")} onSelectionChange={(key) => setValues((prev) => ({ ...prev, [item.key]: String(key) }))}>
                  {(item.choices || []).map((choice) => <SelectItem key={choice} id={choice}>{choice}</SelectItem>)}
                </Select>
              );
            }
            return (
              <Input
                key={item.key}
                label={item.label}
                type={item.type === "int" || item.type === "float" ? "number" : "text"}
                value={value === undefined || value === null ? "" : String(value)}
                onChange={(raw) => setValues((prev) => ({ ...prev, [item.key]: item.type === "int" || item.type === "float" ? Number(raw) : raw }))}
                hint={item.help}
              />
            );
          })}
        </div>
      </Surface>

      <Surface>
        <SectionHeader title="4 · 实验设置" subtitle="种子、设备与标签" />
        <div className="mt-4 grid gap-3 sm:grid-cols-2 xl:grid-cols-4">
          <Input label="基础种子" type="number" value={seed} onChange={setSeed} />
          <Input label="重复次数（多 seed）" type="number" value={repeats} onChange={setRepeats} />
          <Select label="设备" selectedKey={device} onSelectionChange={(key) => setDevice(String(key))}>
            <SelectItem id="auto">自动选择</SelectItem>
            <SelectItem id="cpu">CPU</SelectItem>
            {(system?.gpus || []).map((gpu) => <SelectItem key={gpu.index} id={String(gpu.index)}>GPU {gpu.index} · {gpu.name}</SelectItem>)}
          </Select>
          <Input label="阶段" placeholder="baseline / ablation" value={stage} onChange={setStage} />
        </div>
        <div className="mt-3 grid gap-3 sm:grid-cols-2">
          <Input label="Tags（逗号分隔）" value={tags} onChange={setTags} placeholder="paper, pavia, ablation" />
          <Input label="备注" value={notes} onChange={setNotes} placeholder="这一轮实验的目的…" />
        </div>
      </Surface>
    </AppFrame>
  );
}
