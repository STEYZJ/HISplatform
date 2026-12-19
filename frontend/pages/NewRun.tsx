import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useMemo, useState } from "react";
import { useNavigate, useSearchParams } from "react-router-dom";
import { RiAddLine, RiArrowRightLine, RiDeleteBinLine } from "@remixicon/react";
import { api, toast } from "@/lib/api";
import { AppFrame } from "@/src/layout/AppFrame";
import { Button } from "@/components/base/buttons/button";
import { Checkbox } from "@/components/base/checkbox/checkbox";
import { Radio, RadioGroup } from "@/components/base/radio/radio";
import { Input } from "@/components/base/input/input";
import { Select, SelectItem } from "@/components/base/select/select";
import { SegmentedControl, SegmentedControlItem } from "@/components/base/segmented-control/segmented-control";
import { ParamField } from "@/src/components/ParamField";
import { SwitchField } from "@/src/components/SwitchField";
import { KeyValue, SectionHeader, Surface } from "@/src/components/ui";
import { SplitConfigurator, emptySplitSelection, splitConfigPayload, type SplitSelection } from "@/src/components/SplitConfigurator";
import {
  SWEEP_MAX_COMBOS,
  SWEEP_MAX_TOTAL_RUNS,
  buildSweepPreview,
  expandSeeds,
  fixedParamsForSweep,
  sweepSelectableSpecs,
  type SweepRowState,
} from "@/lib/benchmark";
import type { ParamSpec } from "@/types";
import { tagLabel } from "@/lib/tags";
import { validateRatioInputs, validateSeedRepeats } from "@/lib/params";

const EXPERIMENT_PARAM_KEYS = new Set([
  "epochs", "epochs_requested", "epochs_ran",
  "batch_size", "batch-size", "eval_batch_size",
  "lr", "learning_rate",
  "weight_decay",
  "scheduler", "patience", "label_smoothing",
  "patch_size", "patch-size", "token_patch_size",
  "pca_components", "pca-components",
  "num_workers", "amp", "augment",
  "test_every", "map_after_train", "deterministic",
]);

function normalizeSlug(value: string) {
  return value.toLowerCase().replace(/_/g, "-");
}

function modelSupportsDataset(supported: string[], slug: string) {
  return supported.includes("*") || supported.some((pattern) => normalizeSlug(pattern) === normalizeSlug(slug));
}

export default function NewRunPage() {
  const [params] = useSearchParams();
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const { data: datasets } = useQuery({ queryKey: ["datasets"], queryFn: api.datasets });
  const { data: models } = useQuery({ queryKey: ["models"], queryFn: api.models });
  const { data: trainingMeta } = useQuery({ queryKey: ["training-schema"], queryFn: api.trainingSchema });
  const { data: system } = useQuery({ queryKey: ["system"], queryFn: api.system });

  const initialDatasetId = Number(params.get("dataset_id")) || 0;
  const initialVersionId = Number(params.get("dataset_version_id")) || 0;
  const initialSplitId = params.get("split_id") || "";
  const [datasetIds, setDatasetIds] = useState<number[]>([]);
  const [modelId, setModelId] = useState<number | null>(Number(params.get("model_id")) || null);
  const [family, setFamily] = useState("all");
  const [splitSelection, setSplitSelection] = useState<SplitSelection>(() => {
    const base = emptySplitSelection();
    return initialSplitId ? { ...base, mode: "existing", splitId: initialSplitId } : base;
  });
  const [values, setValues] = useState<Record<string, unknown>>({});
  const [seed, setSeed] = useState("42");
  const [repeats, setRepeats] = useState("1");
  const [device, setDevice] = useState("auto");
  const [notes, setNotes] = useState("");
  const [loading, setLoading] = useState(false);
  const [sweepEnabled, setSweepEnabled] = useState(false);
  const [sweepRows, setSweepRows] = useState<SweepRowState[]>([]);

  const model = models?.find((item) => item.id === modelId) || null;
  const familyOptions = useMemo(() => {
    const counts = new Map<string, number>();
    (models || []).forEach((item) => counts.set(item.family, (counts.get(item.family) || 0) + 1));
    return [
      { key: "all", label: "全部", count: models?.length || 0 },
      ...Array.from(counts.entries())
        .sort((a, b) => b[1] - a[1])
        .map(([key, count]) => ({ key, label: tagLabel("model_family", key), count })),
    ];
  }, [models]);
  const visibleModels = useMemo(
    () => (family === "all" ? (models || []) : (models || []).filter((item) => item.family === family)),
    [models, family],
  );
  const compatibleDatasets = useMemo(() => {
    if (!model || !datasets) return [];
    return datasets.filter((item) => (
      item.latest_version?.status === "ready" && modelSupportsDataset(model.supported_datasets, item.slug)
    ));
  }, [model, datasets]);
  const selectedDatasets = useMemo(
    () => compatibleDatasets.filter((item) => datasetIds.includes(item.id)),
    [compatibleDatasets, datasetIds],
  );
  const multiple = selectedDatasets.length > 1;
  const primaryDataset = selectedDatasets[0] || null;
  const availableVersion = primaryDataset?.latest_version || null;

  const linkedSplitModes: SplitSelection["mode"][] = ["existing", "manual"];

  // 以下状态同步都在渲染阶段根据异步查询结果/派生值一次性校正，
  // 避免在 effect 中同步 setState 造成额外渲染。
  const visibleModelsKey = visibleModels.map((item) => item.id).join(",");
  const [prevVisibleModelsKey, setPrevVisibleModelsKey] = useState(visibleModelsKey);
  if (prevVisibleModelsKey !== visibleModelsKey) {
    setPrevVisibleModelsKey(visibleModelsKey);
    if (visibleModels.length && (!modelId || !visibleModels.some((item) => item.id === modelId))) {
      setModelId(visibleModels[0].id);
    }
  }

  const compatibleDatasetsKey = compatibleDatasets.map((dataset) => dataset.id).join(",");
  const [prevCompatibleDatasetsKey, setPrevCompatibleDatasetsKey] = useState(compatibleDatasetsKey);
  if (prevCompatibleDatasetsKey !== compatibleDatasetsKey) {
    setPrevCompatibleDatasetsKey(compatibleDatasetsKey);
    if (model) {
      setDatasetIds((prev) => {
        const next = prev.filter((id) => compatibleDatasets.some((dataset) => dataset.id === id));
        return next.length === prev.length ? prev : next;
      });
    }
  }

  const [preferredDatasetApplied, setPreferredDatasetApplied] = useState(false);
  if (!preferredDatasetApplied && datasets && model) {
    setPreferredDatasetApplied(true);
    const preferred = datasets.find((item) => (
      item.id === initialDatasetId || item.latest_version?.id === initialVersionId
    ));
    if (preferred && compatibleDatasets.some((item) => item.id === preferred.id)) {
      setDatasetIds([preferred.id]);
    } else if (compatibleDatasets.length) {
      setDatasetIds([compatibleDatasets[0].id]);
    }
  }

  if ((multiple || !datasetIds.length) && linkedSplitModes.includes(splitSelection.mode)) {
    setSplitSelection(emptySplitSelection());
  }

  const [sweepModelId, setSweepModelId] = useState<number | null>(model?.id ?? null);
  const currentSweepModelId = model?.id ?? null;
  if (sweepModelId !== currentSweepModelId) {
    setSweepModelId(currentSweepModelId);
    if (sweepRows.length) setSweepRows([]);
  }

  const [defaultsSource, setDefaultsSource] = useState<{
    modelId: number | null;
    trainingMeta: typeof trainingMeta;
    datasetId: number | null;
  }>({ modelId: null, trainingMeta: undefined, datasetId: null });
  const currentModelId = model?.id ?? null;
  const currentDatasetId = primaryDataset?.id ?? null;
  if (
    defaultsSource.modelId !== currentModelId
    || defaultsSource.trainingMeta !== trainingMeta
    || defaultsSource.datasetId !== currentDatasetId
  ) {
    setDefaultsSource({ modelId: currentModelId, trainingMeta, datasetId: currentDatasetId });
    if (model) {
      const defaults: Record<string, unknown> = { ...(model.defaults || {}) };
      if (model.source_type === "native" && trainingMeta?.native) {
        trainingMeta.native.forEach((item: ParamSpec) => { defaults[item.key] = item.default; });
        if (model.defaults?._pca_components !== undefined) defaults.pca_components = model.defaults._pca_components;
        if (primaryDataset) defaults.patch_size = primaryDataset.default_patch_size || 13;
      }
      setValues(defaults);
    }
  }

  const schema: ParamSpec[] = model ? (model.source_type === "native" ? [...(model.param_schema || []), ...(trainingMeta?.native || [])] : model.param_schema || []) : [];
  const modelSchema = schema.filter((item) => !EXPERIMENT_PARAM_KEYS.has(item.key));
  const experimentParams = schema.filter((item) => EXPERIMENT_PARAM_KEYS.has(item.key));
  const sweepSpecs = sweepSelectableSpecs(schema);
  const seedRepeatsValidation = validateSeedRepeats(seed, repeats);
  const seedError = seedRepeatsValidation.errors.find((item) => item.startsWith("基础种子"));
  const repeatsError = seedRepeatsValidation.errors.find((item) => item.startsWith("重复次数"));
  const ratioValidation = splitSelection.mode === "ratio"
    ? validateRatioInputs(splitSelection.ratios.train, splitSelection.ratios.val, splitSelection.ratios.test)
    : null;
  const sweepSeeds = expandSeeds(seed, repeats);
  const sweepPreview = buildSweepPreview(sweepRows, sweepSpecs, sweepSeeds.length);
  const usedSweepKeys = new Set(sweepRows.map((row) => row.key));

  const toggleSweep = (enabled: boolean) => {
    setSweepEnabled(enabled);
    if (enabled) {
      setDatasetIds((prev) => (prev.length > 1 ? [prev[0]] : prev));
    }
  };
  const addSweepRow = () => {
    const nextSpec = sweepSpecs.find((item) => !usedSweepKeys.has(item.key));
    if (!nextSpec) return;
    setSweepRows((prev) => [...prev, { key: nextSpec.key, values: "" }]);
  };
  const removeSweepRow = (index: number) => {
    setSweepRows((prev) => prev.filter((_, itemIndex) => itemIndex !== index));
  };
  const updateSweepRow = (index: number, patch: Partial<SweepRowState>) => {
    setSweepRows((prev) => prev.map((row, itemIndex) => itemIndex === index ? { ...row, ...patch } : row));
  };

  const updateDatasetSelection = (next: number[]) => {
    setDatasetIds(next);
    if (linkedSplitModes.includes(splitSelection.mode)) {
      setSplitSelection(emptySplitSelection());
    }
  };
  const toggleDataset = (id: number) => {
    if (sweepEnabled) {
      updateDatasetSelection(datasetIds.length === 1 && datasetIds[0] === id ? [] : [id]);
      return;
    }
    updateDatasetSelection(datasetIds.includes(id) ? datasetIds.filter((item) => item !== id) : [...datasetIds, id]);
  };

  const submit = async () => {
    if (!model || !selectedDatasets.length) return;
    if (selectedDatasets.some((item) => !item.latest_version)) {
      toast("所选数据集缺少可训练版本");
      return;
    }
    if (!seedRepeatsValidation.valid) {
      toast(seedRepeatsValidation.errors.join("；"));
      return;
    }
    if (ratioValidation && !ratioValidation.valid) {
      toast(`划分比例校验失败：${ratioValidation.errors.join("；")}`);
      return;
    }
    if (sweepEnabled) {
      if (selectedDatasets.length !== 1) {
        toast("参数 Sweep 仅支持单个数据集");
        return;
      }
      if (!["existing", "auto"].includes(splitSelection.mode)) {
        toast("参数 Sweep 仅支持自动划分或已有划分");
        return;
      }
      if (splitSelection.mode === "existing" && !splitSelection.splitId) {
        toast("请选择已有划分");
        return;
      }
      if (!sweepRows.length) {
        toast("启用参数 Sweep 时至少需要添加一个参数");
        return;
      }
      if (sweepPreview.errors.length) {
        toast(`Sweep 参数校验失败：${sweepPreview.errors.join("；")}`);
        return;
      }
      if (sweepPreview.combos < 1 || sweepPreview.total < 1) {
        toast("Sweep 参数至少需要一个有效取值");
        return;
      }
      const dataset = selectedDatasets[0];
      setLoading(true);
      try {
        const result = await api.sweepRuns({
          model_id: model.id,
          dataset_version_id: dataset.latest_version!.id,
          split_id: splitSelection.mode === "existing" && splitSelection.splitId
            ? Number(splitSelection.splitId)
            : null,
          params: fixedParamsForSweep(values, Object.keys(sweepPreview.sweep)),
          sweep: sweepPreview.sweep,
          seeds: sweepSeeds,
          device,
          notes,
        });
        queryClient.invalidateQueries();
        toast(`已创建 ${result.total} 条实验`);
        navigate(result.group ? `/groups/${result.group.id}` : "/runs");
      } catch (error) {
        toast(`创建 Sweep 失败：${(error as Error).message}`);
      } finally {
        setLoading(false);
      }
      return;
    }
    if (multiple && (["existing", "manual"] as SplitSelection["mode"][]).includes(splitSelection.mode)) {
      toast("多数据集仅支持自动、百分比或每类固定数量划分");
      return;
    }
    if (selectedDatasets.length === 1 && splitSelection.mode === "existing" && !splitSelection.splitId) {
      toast("请选择已有划分");
      return;
    }
    if (splitSelection.mode === "fixed") {
      const train = Number(splitSelection.fixed.train) || 20;
      const val = Number(splitSelection.fixed.val) || 0;
      const test = splitSelection.fixed.test === "" ? null : Number(splitSelection.fixed.test);
      for (const dataset of selectedDatasets) {
        const version = dataset.latest_version!;
        for (const [classId, total] of Object.entries(version.class_counts)) {
          const testCount = test ?? Math.max(0, total - train - val);
          if (train + val + testCount > total) {
            toast(`${dataset.name} 类别 ${classId}：${train}/${val}/${testCount} 超过该类总数 ${total}`);
            return;
          }
        }
      }
    }

    const repeatCount = seedRepeatsValidation.repeats as number;
    const splitConfig = splitConfigPayload(splitSelection, availableVersion?.class_counts);
    const splitId = selectedDatasets.length === 1 && splitSelection.mode === "existing" && splitSelection.splitId
      ? Number(splitSelection.splitId)
      : null;
    setLoading(true);
    try {
      const created: { dataset: string; runs: number; groupId: number | null; firstRunId: number }[] = [];
      const failures: string[] = [];
      for (const dataset of selectedDatasets) {
        const version = dataset.latest_version!;
        try {
          const result = await api.createRuns({
            dataset_version_id: version.id,
            split_id: splitId,
            split_config: splitConfig,
            model_id: model.id,
            params: values,
            seed: seedRepeatsValidation.seed as number,
            device,
            notes,
            repeats: repeatCount,
          });
          created.push({
            dataset: dataset.name,
            runs: result.runs.length,
            groupId: result.group?.id ?? null,
            firstRunId: result.runs[0]?.id ?? 0,
          });
        } catch (error) {
          failures.push(`${dataset.name}：${(error as Error).message}`);
        }
      }
      const totalRuns = created.reduce((sum, item) => sum + item.runs, 0);
      if (created.length) {
        queryClient.invalidateQueries();
        if (created.length === 1) {
          navigate(created[0].groupId ? `/groups/${created[0].groupId}` : `/runs/${created[0].firstRunId}`);
        } else {
          navigate(`/runs?model_id=${model.id}`);
        }
      }
      if (failures.length) {
        toast(`已创建 ${totalRuns} 个实验；${failures.length} 个数据集失败：${failures.join("；")}`);
      } else if (created.length === 1) {
        toast(repeatCount > 1 ? `已创建 ${repeatCount} 个实验` : "实验已入队");
      } else {
        toast(`已在 ${created.length} 个数据集上创建 ${totalRuns} 个实验`);
      }
    } finally {
      setLoading(false);
    }
  };

  const splits = availableVersion?.splits || [];
  const datasetNames = selectedDatasets.map((item) => item.name).join("、");
  const datasetRailLabel = selectedDatasets.length > 2
    ? `${selectedDatasets.slice(0, 2).map((item) => item.name).join("、")} 等 ${selectedDatasets.length} 个`
    : datasetNames;
  const splitSummary = (() => {
    if (splitSelection.mode === "existing") return splits.find((item) => String(item.id) === splitSelection.splitId)?.name || "已有划分";
    if (splitSelection.mode === "auto") return multiple ? "各数据集自动创建" : "自动创建";
    if (splitSelection.mode === "ratio") return `百分比 ${splitSelection.ratios.train}/${splitSelection.ratios.val}/${splitSelection.ratios.test}%`;
    if (splitSelection.mode === "fixed") return `每类 ${splitSelection.fixed.train}/${splitSelection.fixed.val}/${splitSelection.fixed.test || "剩余"}`;
    return "手动每类";
  })();

  return (
    <AppFrame
      title="新建实验"
      eyebrow="新建实验"
      actions={<Button variant="secondary" onClick={() => navigate("/runs")}>返回实验列表</Button>}
      rail={
        <div className="flex w-full flex-col gap-4 xl:sticky xl:top-4 xl:w-[340px]">
          <Surface>
            <SectionHeader title="实验摘要" subtitle={multiple ? `${selectedDatasets.length} 个数据集` : "提交前确认"} />
            <div className="mt-3">
              <KeyValue label="模型" value={model?.name || "—"} />
              <KeyValue label="数据集" value={selectedDatasets.length ? <span className="break-normal" title={datasetNames}>{datasetRailLabel}</span> : "—"} />
              <KeyValue label="版本" value={multiple ? "各自最新版本" : availableVersion ? `v${availableVersion.version}` : "—"} />
              <KeyValue label="数据划分" value={splitSummary} />
              <KeyValue
                label="重复次数"
                value={sweepEnabled
                  ? `${sweepSeeds.length} 个 · 种子 ${sweepSeeds[0]}–${sweepSeeds[sweepSeeds.length - 1]}`
                  : `${repeats} 个 · 种子 ${seed}–${Number(seed) + Number(repeats) - 1}`}
              />
              {sweepEnabled && (
                <KeyValue
                  label="参数 Sweep"
                  value={sweepRows.length
                    ? `${sweepPreview.combos} 组合 × ${sweepSeeds.length} 种子 = ${sweepPreview.total} 条`
                    : "未配置参数"}
                />
              )}
            </div>
            <Button className="mt-4 w-full" leadingIcon={RiArrowRightLine} onClick={submit} disabled={loading || !model || !selectedDatasets.length}>
              {loading ? "提交中…" : sweepEnabled ? "提交 Sweep 并加入队列" : "提交并加入队列"}
            </Button>
          </Surface>
          <Surface>
            <SectionHeader title="配置预览" />
            <pre className="mt-3 max-h-[260px] overflow-auto whitespace-pre-wrap rounded-xl bg-background-primary-default p-3 font-mono text-caption-2-regular text-text-secondary">
              {JSON.stringify(values, null, 2)}
            </pre>
          </Surface>
        </div>
      }
    >
      <Surface>
        <SectionHeader title="1 · 模型" subtitle={`${visibleModels.length} 个模型`} />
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
        <RadioGroup
          aria-label="选择模型"
          value={modelId ? String(modelId) : ""}
          onChange={(value) => { setModelId(Number(value)); setSweepRows([]); }}
          className="mt-3 grid max-h-[422px] gap-2 overflow-y-auto pr-1 sm:grid-cols-2 lg:grid-cols-3"
        >
          {visibleModels.map((item) => (
            <Radio
              key={item.id}
              value={String(item.id)}
              className={(state) => `flex w-full items-start gap-2 rounded-xl p-3 text-left transition ${state.isSelected ? "bg-accent-500/15 hover:bg-accent-500/20" : "bg-background-primary-default hover:bg-background-secondary-hover"}`}
            >
              <span className="flex min-w-0 flex-col">
                <span className="truncate text-body-medium text-text-primary">{item.name}</span>
                <span className="mt-0.5 text-caption-2-medium uppercase text-text-tertiary">{tagLabel("model_family", item.family)}</span>
              </span>
            </Radio>
          ))}
        </RadioGroup>
        {!visibleModels.length && (
          <p className="mt-3 text-body-regular text-text-tertiary">当前类型没有模型。</p>
        )}
      </Surface>

      <Surface>
        <SectionHeader
          title="2 · 数据集与划分"
          subtitle={model
            ? sweepEnabled
              ? `参数 Sweep 模式 · 单选数据集 · ${selectedDatasets.length} / ${compatibleDatasets.length}`
              : `${selectedDatasets.length} / ${compatibleDatasets.length} 个数据集已选`
            : "先选择模型"}
          actions={compatibleDatasets.length ? (
            <>
              {!sweepEnabled && (
                <Button size="small" variant="secondary" onClick={() => updateDatasetSelection(compatibleDatasets.map((item) => item.id))}>全选</Button>
              )}
              <Button size="small" variant="secondary" onClick={() => updateDatasetSelection([])}>清空</Button>
            </>
          ) : undefined}
        />
        {!model && <p className="mt-4 text-body-regular text-text-tertiary">选择模型后，这里会列出该模型支持的数据集。</p>}
        {model && !compatibleDatasets.length && (
          <p className="mt-4 text-body-regular text-text-tertiary">该模型没有兼容的可用数据集。</p>
        )}
        {compatibleDatasets.length > 0 && (
          <div className="mt-4 grid max-h-[320px] gap-2 overflow-y-auto pr-1 sm:grid-cols-2 lg:grid-cols-3">
            {compatibleDatasets.map((dataset) => {
              const version = dataset.latest_version!;
              const selected = datasetIds.includes(dataset.id);
              return (
                <Checkbox
                  key={dataset.id}
                  aria-label={`选择 ${dataset.name}`}
                  isSelected={selected}
                  onChange={() => toggleDataset(dataset.id)}
                  className={(state) => `flex w-full items-start gap-3 rounded-xl p-3 text-left transition ${state.isSelected ? "bg-accent-500/15 hover:bg-accent-500/20" : "bg-background-primary-default hover:bg-background-secondary-hover"}`}
                >
                  <span className="flex min-w-0 flex-1 flex-col">
                    <span className="block truncate text-body-medium text-text-primary">{dataset.name}</span>
                    <span className="mt-0.5 block text-caption-2-regular text-text-tertiary">
                      {version.shape.join(" × ")} · {version.classes} 类 · {version.labeled_pixels.toLocaleString()} 标注
                    </span>
                  </span>
                </Checkbox>
              );
            })}
          </div>
        )}
        {sweepEnabled && compatibleDatasets.length > 0 && (
          <p className="mt-3 text-caption-1-medium text-text-tertiary">
            参数 Sweep 仅支持单个数据集：选择其他数据集会替换当前选择。
          </p>
        )}
        {availableVersion && (
          <div className="mt-5">
            <SplitConfigurator
              version={availableVersion}
              multiple={multiple}
              selection={splitSelection}
              onChange={setSplitSelection}
            />
            {multiple && (
              <p className="mt-3 text-caption-1-medium text-text-tertiary">
                已选多个数据集：将按相同模型参数分别在每个数据集上创建实验；已有划分和手动每类仅支持单数据集。
              </p>
            )}
            {sweepEnabled && (
              <p className={`mt-3 text-caption-1-medium ${["existing", "auto"].includes(splitSelection.mode) ? "text-text-tertiary" : "text-status-rose-text"}`}>
                参数 Sweep 仅支持自动划分或已有划分；如需使用其他划分方式，请先关闭 Sweep 或在数据集详情中保存划分。
              </p>
            )}
          </div>
        )}
      </Surface>

      <Surface>
        <SectionHeader title="3 · 模型参数" subtitle={model?.name || "选择模型"} />
        {modelSchema.length ? (
          <div className={`mt-4 grid gap-4 ${modelSchema.length === 1 ? "sm:max-w-md" : modelSchema.length === 2 ? "sm:grid-cols-2" : "md:grid-cols-2 xl:grid-cols-3"}`}>
            {modelSchema.map((item) => (
              <ParamField
                key={item.key}
                item={item}
                value={values[item.key]}
                onChange={(value) => setValues((prev) => ({ ...prev, [item.key]: value }))}
              />
            ))}
          </div>
        ) : (
          <p className="mt-3 text-body-regular text-text-tertiary">该模型没有额外的结构参数；训练参数在下方实验设置中。</p>
        )}
      </Surface>

      <Surface>
        <SectionHeader title="4 · 实验设置" subtitle={sweepEnabled ? "训练、种子、Sweep 与备注" : "训练、种子与备注"} />
        <div className="mt-4 grid gap-3 sm:grid-cols-2 xl:grid-cols-3">
          <Input
            label="基础种子"
            type="number"
            min={0}
            step={1}
            value={seed}
            onChange={setSeed}
            isInvalid={Boolean(seedError)}
            errorMessage={seedError}
          />
          <Input
            label="重复次数（多种子）"
            type="number"
            min={1}
            max={32}
            step={1}
            value={repeats}
            onChange={setRepeats}
            isInvalid={Boolean(repeatsError)}
            errorMessage={repeatsError}
            hint="1–32 个连续种子"
          />
          <Select label="设备" selectedKey={device} onSelectionChange={(key) => setDevice(String(key))}>
            <SelectItem id="auto">自动选择</SelectItem>
            <SelectItem id="cpu">CPU</SelectItem>
            {(system?.gpus || []).map((gpu) => <SelectItem key={gpu.index} id={String(gpu.index)}>GPU {gpu.index} · {gpu.name}</SelectItem>)}
          </Select>
        </div>
        {experimentParams.length > 0 && (
          <div className="mt-5">
            <div className="flex items-center justify-between gap-3">
              <h3 className="text-body-large-medium text-text-primary">训练参数</h3>
              <span className="text-caption-1-medium text-text-tertiary">{experimentParams.length} 个</span>
            </div>
            <div className="mt-3 grid gap-4 md:grid-cols-2 xl:grid-cols-3">
              {experimentParams.map((item) => (
                <ParamField
                  key={item.key}
                  item={item}
                  value={values[item.key]}
                  onChange={(value) => setValues((prev) => ({ ...prev, [item.key]: value }))}
                />
              ))}
            </div>
          </div>
        )}
        <div className="mt-5 rounded-2xl bg-background-primary-default p-4">
          <div className="flex flex-wrap items-start justify-between gap-3">
            <div className="min-w-0 flex-1">
              <h3 className="text-body-large-medium text-text-primary">参数 Sweep（可选）</h3>
              <p className="mt-0.5 text-caption-1-medium text-text-tertiary">
                添加多个参数取值批量创建实验：组合数 × 种子数 = 总实验数（上限 {SWEEP_MAX_COMBOS} 组合 / {SWEEP_MAX_TOTAL_RUNS} 条实验）。
              </p>
            </div>
            <SwitchField
              label="启用参数 Sweep"
              isSelected={sweepEnabled}
              onChange={toggleSweep}
              className="w-full sm:w-56"
            />
          </div>
          {sweepEnabled && (
            <div className="mt-4 flex flex-col gap-3">
              {!sweepSpecs.length && (
                <p className="text-body-regular text-text-tertiary">
                  当前模型没有可用于 Sweep 的参数（布尔类型参数不参与 Sweep）。
                </p>
              )}
              {sweepRows.map((row, index) => {
                const spec = sweepSpecs.find((item) => item.key === row.key);
                const options = sweepSpecs.filter((item) => item.key === row.key || !usedSweepKeys.has(item.key));
                return (
                  <div key={`${row.key}-${index}`} className="grid gap-2 md:grid-cols-[minmax(0,1fr)_minmax(0,1.6fr)_auto]">
                    <Select
                      label={`参数 ${index + 1}`}
                      selectedKey={row.key}
                      onSelectionChange={(key) => updateSweepRow(index, { key: String(key) })}
                    >
                      {options.map((item) => (
                        <SelectItem key={item.key} id={item.key}>{item.label}（{item.key}）</SelectItem>
                      ))}
                    </Select>
                    <Input
                      label="取值（逗号分隔）"
                      value={row.values}
                      onChange={(value) => updateSweepRow(index, { values: value })}
                      placeholder={spec
                        ? `当前 ${String(values[spec.key] ?? "未设置")}；如 0.001, 0.0005`
                        : "如 10, 20, 30"}
                      hint={spec?.help}
                    />
                    <Button
                      variant="secondary"
                      className="self-end"
                      aria-label={`删除 Sweep 参数 ${index + 1}`}
                      onClick={() => removeSweepRow(index)}
                    >
                      <RiDeleteBinLine className="size-4" aria-hidden />
                    </Button>
                  </div>
                );
              })}
              <div>
                <Button
                  size="small"
                  variant="secondary"
                  leadingIcon={RiAddLine}
                  onClick={addSweepRow}
                  disabled={!sweepSpecs.length || sweepRows.length >= sweepSpecs.length}
                >
                  添加 Sweep 参数
                </Button>
              </div>
              {!sweepRows.length && sweepSpecs.length > 0 && (
                <p className="text-caption-1-medium text-text-tertiary">
                  至少添加一个参数，并在取值中输入逗号分隔的多个值（支持 int / float / str / select）。
                </p>
              )}
              <div className="flex flex-wrap items-center gap-x-3 gap-y-1 rounded-xl bg-background-secondary-default/60 px-3 py-2 text-caption-1-medium text-text-tertiary">
                <span>
                  组合数 <span className="font-mono text-body-medium text-text-primary">{sweepPreview.combos}</span>
                </span>
                <span>×</span>
                <span>
                  种子 <span className="font-mono text-body-medium text-text-primary">{sweepSeeds.length}</span>
                  （{sweepSeeds.join(", ")}）
                </span>
                <span>=</span>
                <span>
                  总实验数{" "}
                  <span className={`font-mono text-body-medium ${sweepPreview.total > SWEEP_MAX_TOTAL_RUNS ? "text-status-rose-text" : "text-text-primary"}`}>
                    {sweepPreview.total}
                  </span>
                </span>
              </div>
              {sweepPreview.errors.length > 0 && (
                <div className="rounded-xl bg-status-rose-background px-3 py-2 text-caption-1-medium text-status-rose-text">
                  {sweepPreview.errors.join("；")}
                </div>
              )}
            </div>
          )}
        </div>
        <div className="mt-3">
          <Input label="备注" value={notes} onChange={setNotes} placeholder="这一轮实验的目的…" />
        </div>
      </Surface>
    </AppFrame>
  );
}
