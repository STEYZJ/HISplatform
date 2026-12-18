import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { useNavigate, useParams } from "react-router-dom";
import { Bar, BarChart, CartesianGrid, Legend, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";
import { RiAddLine, RiArrowLeftLine, RiDeleteBinLine, RiDownload2Line, RiFlaskLine, RiGitBranchLine } from "@remixicon/react";
import { api, toast } from "@/lib/api";
import { useAuth } from "@/src/auth/AuthContext";
import { AppFrame } from "@/src/layout/AppFrame";
import { Button } from "@/components/base/buttons/button";
import { Input } from "@/components/base/input/input";
import { Select, SelectItem } from "@/components/base/select/select";
import { Table, TableBody, TableCell, TableColumn, TableHeader, TableRow } from "@/components/base/table/table";
import { KeyValueTable, SectionHeader, Surface } from "@/src/components/ui";
import { Tag } from "@/src/components/Tag";
import { LiteratureList } from "@/src/components/LiteratureList";
import { DeleteConfirmDialog } from "@/src/components/DeleteConfirmDialog";
import { SpectralCurvePanel } from "@/src/components/SpectralCurvePanel";
import { SplitMapCard } from "@/src/components/SplitMapCard";
import { AiWorkflowButton } from "@/src/components/agent/AiWorkflowButton";
import { formatBytes, formatDate, shortFingerprint } from "@/lib/format";

export default function DatasetDetailPage() {
  const { id } = useParams();
  const datasetId = Number(id);
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const { canEdit, isAdmin } = useAuth();
  const [deleteOpen, setDeleteOpen] = useState(false);
  const [deleting, setDeleting] = useState(false);
  const { data: dataset } = useQuery({ queryKey: ["dataset", datasetId], queryFn: () => api.dataset(datasetId) });
  const { data: files } = useQuery({
    queryKey: ["dataset-files", dataset?.latest_version?.id],
    queryFn: () => api.datasetFiles(dataset!.latest_version!.id),
    enabled: Boolean(dataset?.latest_version?.id),
  });
  if (!dataset?.latest_version) {
    return <AppFrame title="数据集详情" eyebrow="数据集"><Surface><div className="py-16 text-center text-text-tertiary">正在加载数据集…</div></Surface></AppFrame>;
  }
  const version = dataset.latest_version;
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
    } catch (error) {
      toast(`删除失败：${(error as Error).message}`);
    } finally {
      setDeleting(false);
    }
  };

  return (
    <AppFrame
      title={dataset.name}
      eyebrow={dataset.slug}
      actions={
        <>
          <Button variant="secondary" leadingIcon={RiArrowLeftLine} onClick={() => navigate("/datasets")}>返回</Button>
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
          <SectionHeader title="场景预览" subtitle={`${version.shape.join(" × ")} · ${version.classes} 类`} />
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
          <SectionHeader title="元数据" subtitle={`版本 v${version.version}`} />
          <div className="mt-2">
            <KeyValueTable
              ariaLabel="数据集元数据"
              items={[
                { label: "空间尺寸", value: `${version.shape[0]} × ${version.shape[1]}` },
                { label: "波段数", value: version.bands },
                { label: "类别数", value: version.classes },
                { label: "标注像素", value: version.labeled_pixels.toLocaleString() },
                { label: "数据类型", value: version.dtype || "—" },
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
          <SectionHeader title="划分分布" subtitle="各数据划分的训练 / 验证 / 测试数量" />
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
          <SectionHeader title="数据划分" subtitle="训练 / 验证 / 测试" actions={<span className="text-caption-1-medium text-text-tertiary">{version.splits.length} 个</span>} />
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
                        {canEdit && <Button
                          variant="secondary"
                          size="small"
                          onClick={async () => {
                            if (!window.confirm("删除这个数据划分？")) return;
                            await api.deleteSplit(split.id);
                            queryClient.invalidateQueries({ queryKey: ["dataset", datasetId] });
                            toast("划分已删除");
                          }}
                        >
                          删除
                        </Button>}
                      </div>
                    </TableCell>
                  </TableRow>
                ))}
              </TableBody>
            </Table>
          ) : (
            <div className="py-6 text-center text-body-regular text-text-tertiary">还没有数据划分。</div>
          )}
          <SplitForm versionId={version.id} onCreated={() => queryClient.invalidateQueries({ queryKey: ["dataset", datasetId] })} />
        </Surface>

        <Surface>
          <SectionHeader title="对象文件" subtitle="原始文件与派生预览" />
          {(files || []).length ? (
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
    </AppFrame>
  );
}

function SplitForm({ versionId, onCreated }: { versionId: number; onCreated: () => void }) {
  const [method, setMethod] = useState("stratified_fixed_count");
  const [seed, setSeed] = useState("42");
  const [count, setCount] = useState("20");
  const [loading, setLoading] = useState(false);
  const submit = async () => {
    setLoading(true);
    try {
      await api.createSplit(versionId, {
        method,
        seed: Number(seed),
        train_count_per_class: method.includes("fixed") ? Number(count) : undefined,
        use_train_as_val: true,
        val_ratio: 0,
      });
      toast("划分已创建");
      onCreated();
    } catch (error) {
      toast(`创建失败：${(error as Error).message}`);
    } finally {
      setLoading(false);
    }
  };
  return (
    <div className="mt-5 flex flex-wrap items-end gap-3">
      <Select label="划分方法" className="min-w-[180px]" selectedKey={method} onSelectionChange={(key) => setMethod(String(key))}>
        <SelectItem id="stratified_fixed_count">逐类固定数量</SelectItem>
        <SelectItem id="stratified_ratio">逐类比例</SelectItem>
        <SelectItem id="reference">参考协议</SelectItem>
        <SelectItem id="predefined">预定义掩膜</SelectItem>
      </Select>
      <Input label="随机种子" className="w-24" value={seed} onChange={setSeed} />
      {method.includes("fixed") && <Input label="每类训练数" className="w-32" value={count} onChange={setCount} />}
      <Button leadingIcon={RiAddLine} onClick={submit} disabled={loading}>{loading ? "创建中…" : "创建划分"}</Button>
    </div>
  );
}
