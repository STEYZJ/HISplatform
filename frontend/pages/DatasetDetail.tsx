import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { useNavigate, useParams } from "react-router-dom";
import { Bar, BarChart, CartesianGrid, Legend, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";
import { RiAddLine, RiArrowLeftLine, RiDeleteBinLine, RiDownload2Line, RiEditLine, RiFlaskLine, RiGitBranchLine } from "@remixicon/react";
import { api, toast } from "@/lib/api";
import { useAuth } from "@/src/auth/AuthContext";
import { AppFrame } from "@/src/layout/AppFrame";
import { Button } from "@/components/base/buttons/button";
import { Input } from "@/components/base/input/input";
import { Select, SelectItem } from "@/components/base/select/select";
import { Table, TableBody, TableCell, TableColumn, TableHeader, TableRow } from "@/components/base/table/table";
import { EmptyState, ErrorState, KeyValueTable, SectionHeader, Surface } from "@/src/components/ui";
import { Tag } from "@/src/components/Tag";
import { LiteratureList } from "@/src/components/LiteratureList";
import { DeleteConfirmDialog } from "@/src/components/DeleteConfirmDialog";
import { SpectralCurvePanel } from "@/src/components/SpectralCurvePanel";
import { SplitMapCard } from "@/src/components/SplitMapCard";
import { AiWorkflowButton } from "@/src/components/agent/AiWorkflowButton";
import { DatasetEditDialog } from "@/src/components/datasets/DatasetEditDialog";
import { formatBytes, formatDate, shortFingerprint } from "@/lib/format";
import { parseNumericDraft, validateFixedCountInputs, validateRatioInputs } from "@/lib/params";
import type { Dataset } from "@/types";

export default function DatasetDetailPage() {
  const { id } = useParams();
  const datasetId = Number(id);
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const { canEdit, isAdmin } = useAuth();
  const [selectedVersionId, setSelectedVersionId] = useState<number | null>(null);
  const [editOpen, setEditOpen] = useState(false);
  const [deleteOpen, setDeleteOpen] = useState(false);
  const [deleting, setDeleting] = useState(false);
  const [deletingSplitId, setDeletingSplitId] = useState<number | null>(null);
  const { data: dataset, isLoading, isError, error, refetch } = useQuery({
    queryKey: ["dataset", datasetId],
    queryFn: () => api.dataset(datasetId),
  });
  const versions = dataset
    ? (dataset.versions?.length ? dataset.versions : dataset.latest_version ? [dataset.latest_version] : [])
    : [];
  const version = versions.find((item) => item.id === selectedVersionId) ?? versions[0] ?? null;
  const { data: files, isLoading: filesLoading, isError: filesError, error: filesErrorDetail, refetch: refetchFiles } = useQuery({
    queryKey: ["dataset-files", version?.id],
    queryFn: () => api.datasetFiles(version!.id),
    enabled: Boolean(version?.id),
  });

  if (isError) {
    return (
      <AppFrame title="数据集详情" eyebrow="数据集">
        <Surface>
          <ErrorState title="加载数据集失败" error={error} onRetry={() => refetch()} />
        </Surface>
      </AppFrame>
    );
  }
  if (isLoading || !dataset) {
    return <AppFrame title="数据集详情" eyebrow="数据集"><Surface><div className="py-16 text-center text-text-tertiary">正在加载数据集…</div></Surface></AppFrame>;
  }
  if (!version) {
    return (
      <AppFrame title={dataset.name} eyebrow={dataset.slug} actions={<Button variant="secondary" leadingIcon={RiArrowLeftLine} onClick={() => navigate("/datasets")}>返回</Button>}>
        <Surface>
          <EmptyState
            title="数据集没有可用版本"
            description="该数据集还没有导入版本文件。"
            action={<Button variant="secondary" onClick={() => navigate("/datasets")}>返回数据集列表</Button>}
          />
        </Surface>
      </AppFrame>
    );
  }

  const classData = Object.entries(version.class_counts || {}).map(([key, count]) => ({
    name: version.class_names[Number(key) - 1] || `Class ${key}`,
    count,
  }));
  const splitData = version.splits.map((split) => ({
    name: split.name,
    train: split.train_count,
    val: split.val_count,
    test: split.test_count,
  }));

  const removeDataset = async () => {
    if (deleting) return;
    setDeleting(true);
    try {
      const result = await api.deleteDataset(datasetId) as { mode?: string; run_count?: number };
      toast(result.mode === "hidden"
        ? `数据集已从列表移除；${result.run_count ?? 0} 条历史实验记录保留`
        : "数据集已删除");
      setDeleteOpen(false);
      queryClient.removeQueries({ queryKey: ["dataset", datasetId] });
      queryClient.removeQueries({ queryKey: ["dataset-files"] });
      queryClient.invalidateQueries({ queryKey: ["datasets"] });
      queryClient.invalidateQueries({ queryKey: ["dashboard"] });
      navigate("/datasets");
    } catch (err) {
      toast.error(`删除失败：${(err as Error).message}`);
    } finally {
      setDeleting(false);
    }
  };

  const deleteSplit = async (splitId: number) => {
    if (deletingSplitId !== null) return;
    if (!window.confirm("删除这个数据划分？")) return;
    setDeletingSplitId(splitId);
    try {
      await api.deleteSplit(splitId);
      toast("划分已删除");
      queryClient.invalidateQueries({ queryKey: ["dataset", datasetId] });
    } catch (err) {
      toast.error(`删除划分失败：${(err as Error).message}`);
    } finally {
      setDeletingSplitId(null);
    }
  };

  const handleDatasetSaved = (updated: Dataset) => {
    queryClient.setQueryData(["dataset", datasetId], updated);
    queryClient.invalidateQueries({ queryKey: ["datasets"] });
    queryClient.invalidateQueries({ queryKey: ["dashboard"] });
  };

  return (
    <AppFrame
      title={dataset.name}
      eyebrow={dataset.slug}
      actions={
        <>
          <Button variant="secondary" leadingIcon={RiArrowLeftLine} onClick={() => navigate("/datasets")}>返回</Button>
          {canEdit && (
            <Button variant="secondary" leadingIcon={RiEditLine} onClick={() => setEditOpen(true)}>编辑数据集</Button>
          )}
          {canEdit && (
            <AiWorkflowButton
              kind="dataset"
              label="AI 诊断"
              run={() => api.agentDatasetWorkflow(dataset.id)}
              onApplied={() => queryClient.invalidateQueries({ queryKey: ["dataset", dataset.id] })}
            />
          )}
          {isAdmin && <Button variant="danger" leadingIcon={RiDeleteBinLine} onClick={() => setDeleteOpen(true)}>删除数据集</Button>}
          {canEdit && <Button leadingIcon={RiFlaskLine} onClick={() => navigate(`/runs/new?dataset_version_id=${version.id}`)}>用该版本训练</Button>}
        </>
      }
    >
      <div className="grid gap-4 xl:grid-cols-[minmax(0,1fr)_360px]">
        <Surface>
          <SectionHeader title="场景预览" subtitle={`v${version.version} · ${version.shape.join(" × ")} · ${version.classes} 类`} />
          <div className="mt-4 grid gap-3 sm:grid-cols-2">
            <figure className="overflow-hidden rounded-xl bg-background-primary-default">
              {version.preview_rgb_url ? <img src={version.preview_rgb_url} alt="假彩色预览" className="aspect-[4/3] w-full object-cover" /> : null}
              <figcaption className="px-3 py-2 text-caption-1-medium text-text-tertiary">假彩色预览</figcaption>
            </figure>
            <figure className="overflow-hidden rounded-xl bg-background-primary-default">
              {version.preview_gt_url ? <img src={version.preview_gt_url} alt="真值图" className="aspect-[4/3] w-full object-cover" /> : null}
              <figcaption className="px-3 py-2 text-caption-1-medium text-text-tertiary">真值图</figcaption>
            </figure>
          </div>
        </Surface>

        <Surface>
          <SectionHeader
            title="元数据"
            subtitle={`版本 v${version.version}${versions.length > 1 ? ` · 共 ${versions.length} 个版本` : ""}`}
            actions={versions.length > 1 ? (
              <Select
                aria-label="切换数据版本"
                size="sm"
                selectedKey={String(version.id)}
                onSelectionChange={(key) => setSelectedVersionId(Number(key))}
                className="w-40"
              >
                {versions.map((item) => (
                  <SelectItem key={item.id} id={String(item.id)}>
                    v{item.version} · {item.classes} 类
                  </SelectItem>
                ))}
              </Select>
            ) : undefined}
          />
          <div className="mt-2">
            <KeyValueTable
              ariaLabel="数据集元数据"
              items={[
                { label: "版本", value: `v${version.version}` },
                { label: "空间尺寸", value: `${version.shape[0]} × ${version.shape[1]}` },
                { label: "波段数", value: version.bands },
                { label: "类别数", value: version.classes },
                { label: "标注像素", value: version.labeled_pixels.toLocaleString() },
                { label: "数据类型", value: version.dtype || "—" },
                { label: "默认切片", value: dataset.default_patch_size },
                { label: "类别名称", value: (version.class_names || []).join("、") || "—", wrap: true },
                { label: "描述", value: dataset.description || "—", wrap: true },
                { label: "备注", value: dataset.notes || "—", wrap: true },
                { label: "源目录", value: dataset.source, wrap: true },
                { label: "发布时间", value: formatDate(dataset.created_at) },
                { label: "入库时间", value: formatDate(version.created_at) },
                { label: "文件数", value: `${version.file_count} 个对象` },
              ]}
            />
          </div>
        </Surface>
      </div>

      <div className="grid gap-4 xl:grid-cols-[minmax(0,1.25fr)_minmax(0,0.95fr)]">
        <SpectralCurvePanel key={version.id} version={version} />
        <SplitMapCard key={`split-map-${version.id}`} version={version} />
      </div>

      <Surface>
        <SectionHeader title="来源论文" subtitle="数据集对应的论文与数据说明" />
        <LiteratureList items={dataset.literature} emptyText="暂无来源论文。" />
      </Surface>

      <Surface>
        <SectionHeader title="类别分布" subtitle="仅统计 GT 标注像素" />
        <div className="mt-4">
          <ResponsiveContainer width="100%" height={Math.max(240, classData.length * 24)}>
            <BarChart data={classData} layout="vertical" margin={{ left: 20, right: 24 }}>
              <CartesianGrid stroke="var(--color-border-secondary)" strokeDasharray="3 3" horizontal={false} />
              <XAxis type="number" tickLine={false} axisLine={false} tick={{ fill: "var(--color-text-tertiary)", fontSize: 11 }} />
              <YAxis type="category" dataKey="name" width={150} tickLine={false} axisLine={false} tick={{ fill: "var(--color-text-tertiary)", fontSize: 10 }} />
              <Tooltip contentStyle={{ background: "var(--color-background-primary-default)", border: "1px solid var(--color-border-secondary)", borderRadius: 12 }} />
              <Bar dataKey="count" fill="var(--color-chart-1)" radius={[0, 4, 4, 0]} barSize={10} />
            </BarChart>
          </ResponsiveContainer>
        </div>
      </Surface>

      {splitData.length > 0 && (
        <Surface>
          <SectionHeader title="划分分布" subtitle={`版本 v${version.version} 各数据划分的训练 / 验证 / 测试数量`} />
          <div className="mt-4">
            <ResponsiveContainer width="100%" height={Math.max(220, splitData.length * 52)}>
              <BarChart data={splitData} layout="vertical" margin={{ top: 4, right: 20, left: 20, bottom: 0 }}>
                <CartesianGrid stroke="var(--color-border-secondary)" strokeDasharray="3 3" horizontal={false} />
                <XAxis type="number" tickLine={false} axisLine={false} tick={{ fill: "var(--color-text-tertiary)", fontSize: 11 }} />
                <YAxis type="category" dataKey="name" width={180} tickLine={false} axisLine={false} tick={{ fill: "var(--color-text-tertiary)", fontSize: 11 }} />
                <Tooltip contentStyle={{ background: "var(--color-background-primary-default)", border: "1px solid var(--color-border-secondary)", borderRadius: 12 }} />
                <Legend wrapperStyle={{ fontSize: 12, color: "var(--color-text-tertiary)" }} />
                <Bar dataKey="train" name="训练" stackId="split" fill="var(--color-chart-1)" barSize={18} />
                <Bar dataKey="val" name="验证" stackId="split" fill="var(--color-chart-2)" barSize={18} />
                <Bar dataKey="test" name="测试" stackId="split" fill="var(--color-chart-3)" radius={[0, 4, 4, 0]} barSize={18} />
              </BarChart>
            </ResponsiveContainer>
          </div>
        </Surface>
      )}

      <div className="grid gap-4 xl:grid-cols-[minmax(0,1.1fr)_minmax(0,0.9fr)]">
        <Surface>
          <SectionHeader title="数据划分" subtitle={`版本 v${version.version} 的训练 / 验证 / 测试`} actions={<span className="text-caption-1-medium text-text-tertiary">{version.splits.length} 个</span>} />
          {version.splits.length ? (
            <Table aria-label="数据划分" size="sm" className="mt-3">
              <TableHeader>
                <TableColumn isRowHeader>名称</TableColumn>
                <TableColumn className="text-right">训练</TableColumn>
                <TableColumn className="text-right">验证</TableColumn>
                <TableColumn className="text-right">测试</TableColumn>
                <TableColumn>指纹</TableColumn>
                <TableColumn>操作</TableColumn>
              </TableHeader>
              <TableBody>
                {version.splits.map((split) => (
                  <TableRow key={split.id} id={String(split.id)}>
                    <TableCell>
                      <div className="flex items-center gap-2">
                        <RiGitBranchLine className="size-4 shrink-0 text-accent-400" />
                        <span className="truncate text-body-medium text-text-primary" title={split.name}>{split.name}</span>
                      </div>
                    </TableCell>
                    <TableCell className="text-right font-mono text-caption-1-medium text-text-secondary">{split.train_count}</TableCell>
                    <TableCell className="text-right font-mono text-caption-1-medium text-text-secondary">{split.val_count}</TableCell>
                    <TableCell className="text-right font-mono text-caption-1-medium text-text-secondary">{split.test_count}</TableCell>
                    <TableCell className="font-mono text-caption-1-medium text-text-tertiary">{shortFingerprint(split.fingerprint)}</TableCell>
                    <TableCell>
                      <div className="flex items-center gap-1">
                        {canEdit && <Button variant="secondary" size="small" onClick={() => navigate(`/runs/new?dataset_version_id=${version.id}&split_id=${split.id}`)}>使用</Button>}
                        {canEdit && (
                          <Button
                            variant="secondary"
                            size="small"
                            disabled={deletingSplitId !== null}
                            onClick={() => void deleteSplit(split.id)}
                          >
                            {deletingSplitId === split.id ? "删除中…" : "删除"}
                          </Button>
                        )}
                      </div>
                    </TableCell>
                  </TableRow>
                ))}
              </TableBody>
            </Table>
          ) : (
            <div className="py-6 text-center text-body-regular text-text-tertiary">还没有数据划分。</div>
          )}
          {canEdit && (
            <SplitForm
              key={version.id}
              versionId={version.id}
              datasetSlug={dataset.slug}
              isAdmin={isAdmin}
              onCreated={() => queryClient.invalidateQueries({ queryKey: ["dataset", datasetId] })}
            />
          )}
        </Surface>

        <Surface>
          <SectionHeader title="对象文件" subtitle={`版本 v${version.version} 的原始文件与派生预览`} />
          {filesError ? (
            <ErrorState
              title="加载对象文件失败"
              error={filesErrorDetail}
              onRetry={() => refetchFiles()}
              className="mt-3 min-h-[200px]"
            />
          ) : filesLoading ? (
            <div className="py-10 text-center text-body-regular text-text-tertiary">加载对象文件…</div>
          ) : (files || []).length ? (
            <Table aria-label="对象文件" size="sm" containerClassName="mt-3 max-h-[420px] w-full overflow-auto">
              <TableHeader>
                <TableColumn isRowHeader>角色</TableColumn>
                <TableColumn>文件</TableColumn>
                <TableColumn className="text-right">大小</TableColumn>
                <TableColumn className="text-right">下载</TableColumn>
              </TableHeader>
              <TableBody>
                {(files || []).map((file: any) => (
                  <TableRow key={file.id} id={String(file.id)}>
                    <TableCell><Tag domain="file_role" value={file.role} /></TableCell>
                    <TableCell>
                      <div className="max-w-[240px] truncate text-caption-1-medium text-text-primary" title={file.relative_path}>{file.relative_path}</div>
                    </TableCell>
                    <TableCell className="text-right font-mono text-caption-1-medium text-text-tertiary">{formatBytes(file.size)}</TableCell>
                    <TableCell className="text-right">
                      <a href={file.download_url} className="inline-flex size-8 items-center justify-center rounded-lg text-foreground-icon-secondary hover:bg-background-primary-hover" aria-label="下载"><RiDownload2Line className="size-4" /></a>
                    </TableCell>
                  </TableRow>
                ))}
              </TableBody>
            </Table>
          ) : (
            <div className="py-6 text-center text-body-regular text-text-tertiary">还没有对象文件。</div>
          )}
        </Surface>
      </div>

      <DeleteConfirmDialog
        open={deleteOpen}
        title="删除数据集"
        description={(
          <p>
            将删除数据集「{dataset.name}」及其版本文件。若已有实验记录，数据集会从列表移除，历史实验记录保留。
          </p>
        )}
        confirmLabel="删除数据集"
        busy={deleting}
        onOpenChange={setDeleteOpen}
        onConfirm={removeDataset}
      />
      {canEdit && (
        <DatasetEditDialog
          key={`${dataset.id}-${editOpen ? "open" : "closed"}`}
          open={editOpen}
          dataset={dataset}
          onClose={() => setEditOpen(false)}
          onSaved={handleDatasetSaved}
        />
      )}
    </AppFrame>
  );
}

function percentFromRatio(value: number | null | undefined, fallback: number): string {
  const ratio = value === null || value === undefined ? fallback : value;
  return String(Number((ratio * 100).toFixed(2)));
}

function SplitForm({
  versionId,
  datasetSlug,
  isAdmin,
  onCreated,
}: {
  versionId: number;
  datasetSlug: string;
  isAdmin: boolean;
  onCreated: () => void;
}) {
  const queryClient = useQueryClient();
  const [method, setMethod] = useState("stratified_fixed_count");
  const [seed, setSeed] = useState("42");
  const [trainCount, setTrainCount] = useState("20");
  const [valCount, setValCount] = useState("");
  const [testCount, setTestCount] = useState("");
  const [trainRatio, setTrainRatio] = useState("10");
  const [valRatio, setValRatio] = useState("10");
  const [testRatio, setTestRatio] = useState("80");
  const [presetId, setPresetId] = useState("");
  const [presetName, setPresetName] = useState("");
  const [loading, setLoading] = useState(false);
  const [savingPreset, setSavingPreset] = useState(false);
  const [deletingPreset, setDeletingPreset] = useState(false);
  const presetsQuery = useQuery({
    queryKey: ["split-presets", datasetSlug],
    queryFn: () => api.splitPresets({ dataset_slug: datasetSlug }),
  });
  const presets = presetsQuery.data?.items || [];
  const selectedPreset = presets.find((item) => String(item.id) === presetId) ?? null;
  const seedValidation = parseNumericDraft(seed, { type: "int", min: 0 });
  const seedError = !seedValidation.valid && !seedValidation.empty ? seedValidation.error : null;
  const ratioValidation = method === "stratified_ratio"
    ? validateRatioInputs(trainRatio, valRatio, testRatio)
    : null;
  const fixedValidation = method === "stratified_fixed_count"
    ? validateFixedCountInputs(trainCount, valCount, testCount)
    : null;

  const buildSplitPayload = (): { payload: Record<string, unknown> | null; error: string | null } => {
    if (!seedValidation.valid) {
      return { payload: null, error: seedValidation.empty ? "请填写随机种子" : `随机种子${seedValidation.error}` };
    }
    if (method === "stratified_ratio") {
      const ratio = validateRatioInputs(trainRatio, valRatio, testRatio);
      if (!ratio.valid) return { payload: null, error: `比例校验失败：${ratio.errors.join("；")}` };
      return {
        payload: {
          method,
          seed: seedValidation.value,
          train_ratio: (ratio.train as number) / 100,
          val_ratio: (ratio.val as number) / 100,
          test_ratio: (ratio.test as number) / 100,
        },
        error: null,
      };
    }
    if (method === "stratified_fixed_count") {
      const fixed = validateFixedCountInputs(trainCount, valCount, testCount);
      if (!fixed.valid) return { payload: null, error: `划分参数校验失败：${fixed.errors.join("；")}` };
      const payload: Record<string, unknown> = {
        method,
        seed: seedValidation.value,
        train_count_per_class: fixed.train,
        use_train_as_val: valCount.trim() === "" && testCount.trim() === "",
      };
      if (valCount.trim() !== "") payload.val_count_per_class = fixed.val;
      if (testCount.trim() !== "") payload.test_count_per_class = fixed.test;
      return { payload, error: null };
    }
    return { payload: { method, seed: seedValidation.value, use_train_as_val: true }, error: null };
  };

  const applyPreset = (id: string) => {
    setPresetId(id);
    const preset = presets.find((item) => String(item.id) === id);
    if (!preset) return;
    setSeed(String(preset.seed ?? 42));
    if (preset.method === "ratio" || preset.method === "stratified_ratio") {
      setMethod("stratified_ratio");
      setTrainRatio(percentFromRatio(preset.train_ratio, 0.1));
      setValRatio(percentFromRatio(preset.val_ratio, 0.1));
      setTestRatio(percentFromRatio(preset.test_ratio, 0.8));
    } else if (preset.method === "fixed_count" || preset.method === "stratified_fixed_count") {
      setMethod("stratified_fixed_count");
      setTrainCount(String(preset.train_count_per_class ?? 20));
      setValCount(preset.val_count_per_class === null || preset.val_count_per_class === undefined ? "" : String(preset.val_count_per_class));
      setTestCount(preset.test_count_per_class === null || preset.test_count_per_class === undefined ? "" : String(preset.test_count_per_class));
    } else if (["reference", "reference_protocol", "paper_protocol"].includes(preset.method)) {
      setMethod("reference");
    } else if (["predefined", "official"].includes(preset.method)) {
      setMethod("predefined");
    } else {
      toast("该预设的划分方式暂不支持在此表单中使用");
    }
  };

  const submit = async () => {
    if (loading) return;
    const { payload, error: validationError } = buildSplitPayload();
    if (!payload) {
      toast(validationError || "划分参数无效");
      return;
    }
    setLoading(true);
    try {
      await api.createSplit(versionId, payload);
      toast("划分已创建");
      onCreated();
    } catch (error) {
      toast.error(`创建失败：${(error as Error).message}`);
    } finally {
      setLoading(false);
    }
  };

  const savePreset = async () => {
    if (savingPreset) return;
    if (!presetName.trim()) {
      toast("请填写预设名称");
      return;
    }
    const { payload, error: validationError } = buildSplitPayload();
    if (!payload) {
      toast(validationError || "预设参数无效");
      return;
    }
    const methodMap: Record<string, string> = {
      stratified_ratio: "ratio",
      stratified_fixed_count: "fixed_count",
    };
    const presetPayload: Record<string, unknown> = {
      name: presetName.trim(),
      scope: "custom",
      dataset_slug: datasetSlug,
      method: methodMap[method] || method,
      seed: payload.seed,
    };
    for (const key of [
      "train_ratio", "val_ratio", "test_ratio",
      "train_count_per_class", "val_count_per_class", "test_count_per_class",
    ]) {
      if (payload[key] !== undefined) presetPayload[key] = payload[key];
    }
    setSavingPreset(true);
    try {
      await api.createSplitPreset(presetPayload);
      toast("预设已保存");
      setPresetName("");
      queryClient.invalidateQueries({ queryKey: ["split-presets"] });
    } catch (error) {
      toast.error(`保存预设失败：${(error as Error).message}`);
    } finally {
      setSavingPreset(false);
    }
  };

  const deletePreset = async () => {
    if (!selectedPreset || selectedPreset.builtin || deletingPreset) return;
    if (!window.confirm(`删除预设「${selectedPreset.name}」？`)) return;
    setDeletingPreset(true);
    try {
      await api.deleteSplitPreset(selectedPreset.id);
      toast("预设已删除");
      setPresetId("");
      queryClient.invalidateQueries({ queryKey: ["split-presets"] });
    } catch (error) {
      toast.error(`删除预设失败：${(error as Error).message}`);
    } finally {
      setDeletingPreset(false);
    }
  };

  return (
    <div className="mt-5 flex flex-col gap-4 border-t border-separator-border pt-4">
      <div className="flex flex-wrap items-end gap-3">
        <Select
          label="划分预设"
          className="min-w-[260px]"
          selectedKey={presetId || null}
          placeholder={presetsQuery.isLoading ? "加载预设…" : "选择预设自动填充"}
          isDisabled={presetsQuery.isLoading}
          onSelectionChange={(key) => { if (key !== null) applyPreset(String(key)); }}
        >
          {presets.map((preset) => (
            <SelectItem key={preset.id} id={String(preset.id)}>
              {preset.name}{preset.builtin ? "" : " · 自定义"}
            </SelectItem>
          ))}
        </Select>
        {selectedPreset && !selectedPreset.builtin && isAdmin && (
          <Button
            size="small"
            variant="danger"
            leadingIcon={RiDeleteBinLine}
            onClick={() => void deletePreset()}
            disabled={deletingPreset}
          >
            {deletingPreset ? "删除中…" : "删除预设"}
          </Button>
        )}
        {presetsQuery.isError && (
          <span className="text-caption-1-medium text-status-rose-text">加载划分预设失败</span>
        )}
      </div>
      <div className="flex flex-wrap items-end gap-3">
        <Select
          label="划分方法"
          className="min-w-[180px]"
          selectedKey={method}
          onSelectionChange={(key) => { setMethod(String(key)); setPresetId(""); }}
        >
          <SelectItem id="stratified_fixed_count">逐类固定数量</SelectItem>
          <SelectItem id="stratified_ratio">逐类比例</SelectItem>
          <SelectItem id="reference">参考协议</SelectItem>
          <SelectItem id="predefined">预定义掩膜</SelectItem>
        </Select>
        <Input
          label="随机种子"
          className="w-24"
          type="number"
          min={0}
          step={1}
          value={seed}
          onChange={setSeed}
          isInvalid={Boolean(seedError)}
          errorMessage={seedError}
        />
        {method === "stratified_fixed_count" && (
          <>
            <Input label="每类训练数" className="w-32" type="number" min={1} step={1} value={trainCount} onChange={setTrainCount} />
            <Input label="每类验证数" className="w-32" type="number" min={0} step={1} value={valCount} onChange={setValCount} placeholder="0" />
            <Input label="每类测试数" className="w-32" type="number" min={0} step={1} value={testCount} onChange={setTestCount} placeholder="剩余" />
          </>
        )}
        <Button leadingIcon={RiAddLine} onClick={() => void submit()} disabled={loading}>
          {loading ? "创建中…" : "创建划分"}
        </Button>
      </div>
      {method === "stratified_ratio" && (
        <div className="flex flex-col gap-2">
          <div className="grid max-w-xl gap-3 sm:grid-cols-3">
            <Input label="训练集 %" type="number" min={0} max={100} step={0.01} value={trainRatio} onChange={setTrainRatio} />
            <Input label="验证集 %" type="number" min={0} max={100} step={0.01} value={valRatio} onChange={setValRatio} />
            <Input label="测试集 %" type="number" min={0} max={100} step={0.01} value={testRatio} onChange={setTestRatio} />
          </div>
          {ratioValidation && ratioValidation.errors.length > 0 && (
            <p className="text-caption-1-medium text-status-rose-text">{ratioValidation.errors.join("；")}</p>
          )}
        </div>
      )}
      {method === "stratified_fixed_count" && fixedValidation && fixedValidation.errors.length > 0 && (
        <p className="text-caption-1-medium text-status-rose-text">{fixedValidation.errors.join("；")}</p>
      )}
      <div className="flex flex-wrap items-end gap-3">
        <Input
          label="预设名称"
          className="min-w-[220px]"
          value={presetName}
          onChange={setPresetName}
          placeholder="将当前划分参数保存为预设"
        />
        <Button variant="secondary" onClick={() => void savePreset()} disabled={savingPreset || !presetName.trim()}>
          {savingPreset ? "保存中…" : "保存为预设"}
        </Button>
      </div>
    </div>
  );
}
