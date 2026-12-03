import { useQuery, useQueryClient } from "@tanstack/react-query";
import {
  ArrowLeft,
  Boxes,
  Database,
  Download,
  FlaskConical,
  GitBranch,
  HardDrive,
  Plus,
  Trash2,
} from "lucide-react";
import { useMemo, useState } from "react";
import { Link, useNavigate, useParams } from "react-router-dom";
import { Bar, BarChart, CartesianGrid, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";
import { toast } from "sonner";
import { api } from "../api/client";
import { SplitForm } from "../components/SplitForm";
import { ImageLightbox } from "../components/ImageLightbox";
import { Chip, EmptyState, InfoRow, PageHeader, Panel, Spinner, StatusBadge } from "../components/ui";
import { formatBytes, formatDate, shortFingerprint } from "../lib/format";

export default function DatasetDetailPage() {
  const { id } = useParams();
  const datasetId = Number(id);
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const [versionId, setVersionId] = useState<number | null>(null);
  const { data: dataset, isLoading } = useQuery({
    queryKey: ["dataset", datasetId],
    queryFn: () => api.dataset(datasetId),
    enabled: Number.isFinite(datasetId),
  });
  const versions = dataset?.versions || [];
  const version = versions.find((item) => item.id === versionId) || dataset?.latest_version || null;
  const { data: files } = useQuery({
    queryKey: ["dataset-files", version?.id],
    queryFn: () => api.datasetFiles(version!.id),
    enabled: Boolean(version?.id),
  });

  const classData = useMemo(() => {
    if (!version) return [];
    return Object.entries(version.class_counts || {}).map(([key, count]) => {
      const index = Number(key) - 1;
      return {
        name: version.class_names?.[index] || `Class ${key}`,
        count,
        label: `${key}`,
      };
    });
  }, [version]);

  if (isLoading || !dataset) {
    return (
      <div className="flex h-60 items-center justify-center gap-2 text-sm text-slate-500">
        <Spinner /> 加载数据集…
      </div>
    );
  }
  if (!version) {
    return (
      <div className="space-y-4">
        <button className="btn btn-sm" onClick={() => navigate("/datasets")}>
          <ArrowLeft size={14} /> 返回
        </button>
        <EmptyState title="数据集没有可用版本" description="请重新上传或入库。" />
      </div>
    );
  }

  const deleteSplit = async (splitId: number) => {
    if (!window.confirm("删除这个 split？引用它的实验会保留，但 split 关联会清空。")) return;
    try {
      await api.deleteSplit(splitId);
      toast.success("Split 已删除");
      queryClient.invalidateQueries({ queryKey: ["dataset", datasetId] });
    } catch (error) {
      toast.error("删除失败", { description: (error as Error).message });
    }
  };

  return (
    <div className="fade-in page-stack">
      <div className="flex items-center justify-between">
        <button className="btn btn-ghost btn-sm" onClick={() => navigate("/datasets")}>
          <ArrowLeft size={14} /> 数据集列表
        </button>
        <div className="flex gap-2">
          <Link className="btn btn-primary btn-sm" to={`/runs/new?dataset_version_id=${version.id}`}>
            <FlaskConical size={14} /> 用该版本新建实验
          </Link>
        </div>
      </div>

      <PageHeader
        eyebrow={dataset.slug}
        title={dataset.name}
        subtitle={dataset.description || "已入库的高光谱数据集。"}
        actions={
          versions.length > 1 ? (
            <select
              className="select w-48"
              value={version.id}
              onChange={(event) => setVersionId(Number(event.target.value))}
            >
              {versions.map((item) => (
                <option key={item.id} value={item.id}>
                  v{item.version} · {item.classes} classes
                </option>
              ))}
            </select>
          ) : (
            <Chip tone="cyan">v{version.version}</Chip>
          )
        }
      />

      <div className="grid gap-5 xl:grid-cols-[1.55fr_1fr]">
        <Panel className="p-4">
          <div className="mb-3 flex items-center justify-between">
            <div className="text-sm font-semibold text-slate-100">场景预览</div>
            <div className="flex items-center gap-2">
              <StatusBadge status={version.status} />
              <Chip tone="slate">{version.shape.join(" × ")}</Chip>
            </div>
          </div>
          <div className="grid gap-3 sm:grid-cols-2">
            <ImageLightbox
              src={version.preview_rgb_url}
              alt={`${dataset.name} 假彩色预览`}
              className="aspect-[4/3]"
              caption="假彩色预览 · 点击查看完整图"
              fit="cover"
            />
            <ImageLightbox
              src={version.preview_gt_url}
              alt={`${dataset.name} 真值`}
              className="aspect-[4/3]"
              caption="Ground Truth · 点击查看完整图"
              fit="cover"
            />
          </div>
          {Array.isArray((version.meta as any)?.warnings) && (version.meta as any).warnings.length > 0 && (
            <div className="mt-3 rounded-lg border border-amber/20 bg-amber/5 p-3 text-[11px] text-amber-200/80">
              {(version.meta as any).warnings.map((warning: string, index: number) => (
                <div key={index}>· {warning}</div>
              ))}
            </div>
          )}
        </Panel>

        <Panel className="p-4">
          <div className="mb-2 text-sm font-semibold text-slate-100">元数据</div>
          <InfoRow label="版本" value={`v${version.version}`} />
          <InfoRow label="空间尺寸" value={`${version.shape[0]} × ${version.shape[1]}`} />
          <InfoRow label="波段数" value={version.bands} />
          <InfoRow label="类别数" value={version.classes} />
          <InfoRow label="标注像素" value={version.labeled_pixels.toLocaleString()} />
          <InfoRow label="数据类型" value={version.dtype || "—"} />
          <InfoRow label="原始目录" value={dataset.source} />
          <InfoRow label="入库时间" value={formatDate(version.created_at)} />
          <InfoRow
            label="文件"
            value={
              <span className="inline-flex items-center gap-1 text-cyan-200">
                <HardDrive size={11} /> {version.file_count} 个对象
              </span>
            }
          />
          <div className="mt-3 flex flex-wrap gap-1">
            {version.class_names?.slice(0, 8).map((name, index) => (
              <Chip key={index} tone="slate">
                {index + 1} {name}
              </Chip>
            ))}
            {version.class_names?.length > 8 && <Chip tone="slate">+{version.class_names.length - 8}</Chip>}
          </div>
        </Panel>
      </div>

      <Panel className="p-4">
        <div className="mb-3 flex items-center justify-between">
          <div className="text-sm font-semibold text-slate-100">类别分布</div>
          <span className="text-[10px] text-slate-500">仅统计标注像素</span>
        </div>
        {classData.length ? (
          <ResponsiveContainer width="100%" height={Math.max(220, Math.min(420, classData.length * 24))}>
            <BarChart data={classData} layout="vertical" margin={{ left: 30, right: 30 }}>
              <CartesianGrid strokeDasharray="3 3" horizontal={false} />
              <XAxis type="number" tickLine={false} axisLine={false} />
              <YAxis
                type="category"
                dataKey="name"
                width={160}
                tickLine={false}
                axisLine={false}
                tick={{ fontSize: 10 }}
              />
              <Tooltip
                formatter={(value: number) => [value.toLocaleString(), "像素"]}
                contentStyle={{ background: "#0c1322", border: "1px solid #1b2a44", borderRadius: 10 }}
              />
              <Bar dataKey="count" fill="#22d3ee" radius={[0, 4, 4, 0]} barSize={10} />
            </BarChart>
          </ResponsiveContainer>
        ) : (
          <div className="text-sm text-slate-500">没有类别统计。</div>
        )}
      </Panel>

      <div className="grid gap-5 xl:grid-cols-[1.15fr_1fr]">
        <Panel className="overflow-hidden">
          <div className="flex items-center justify-between border-b border-line/60 px-4 py-3">
            <div className="flex items-center gap-2 text-sm font-semibold text-slate-100">
              <GitBranch size={15} className="text-cyan-300" /> Splits
            </div>
            <span className="text-[10px] text-slate-500">{version.splits.length} 个</span>
          </div>
          {version.splits.length ? (
            <div className="divide-y divide-line/40">
              {version.splits.map((split) => (
                <div key={split.id} className="px-4 py-3">
                  <div className="flex items-start justify-between gap-2">
                    <div>
                      <div className="text-[13px] font-medium text-slate-200">{split.name}</div>
                      <div className="mt-1 flex flex-wrap items-center gap-2 text-[10px] text-slate-500">
                        <span className="mono">seed {split.seed}</span>
                        <span>train {split.train_count}</span>
                        <span>val {split.val_count}</span>
                        <span>test {split.test_count}</span>
                        <span className="mono" title={split.fingerprint}>
                          fp {shortFingerprint(split.fingerprint)}
                        </span>
                      </div>
                    </div>
                    <div className="flex items-center gap-1">
                      <Link className="btn btn-ghost btn-sm" to={`/runs/new?dataset_version_id=${version.id}&split_id=${split.id}`}>
                        <FlaskConical size={12} /> 使用
                      </Link>
                      <button className="btn btn-ghost btn-sm text-rose-300" onClick={() => deleteSplit(split.id)}>
                        <Trash2 size={12} />
                      </button>
                    </div>
                  </div>
                </div>
              ))}
            </div>
          ) : (
            <div className="px-4 py-10 text-center text-sm text-slate-500">还没有 split，在下方创建第一个。</div>
          )}
          <div className="border-t border-line/60 p-4">
            <div className="mb-3 flex items-center gap-2 text-xs font-semibold uppercase tracking-wider text-slate-400">
              <Plus size={13} /> 新建 Split
            </div>
            <SplitForm
              version={version}
              compact
              onCreated={() => queryClient.invalidateQueries({ queryKey: ["dataset", datasetId] })}
            />
          </div>
        </Panel>

        <Panel className="overflow-hidden">
          <div className="flex items-center justify-between border-b border-line/60 px-4 py-3">
            <div className="flex items-center gap-2 text-sm font-semibold text-slate-100">
              <Database size={15} className="text-emerald-300" /> 对象文件
            </div>
            <span className="text-[10px] text-slate-500">{files?.length ?? 0} 个</span>
          </div>
          <div className="max-h-[460px] overflow-auto">
            {files?.map((file) => (
              <div key={file.id} className="flex items-center gap-3 border-b border-line/40 px-4 py-2 last:border-0">
                <Chip tone={file.role.includes("cube") ? "mint" : file.role.includes("gt") ? "cyan" : "slate"}>
                  {file.role}
                </Chip>
                <div className="min-w-0 flex-1">
                  <div className="truncate text-[11px] text-slate-300" title={file.relative_path}>
                    {file.relative_path}
                  </div>
                  <div className="mono text-[9px] text-slate-600">{formatBytes(file.size)}</div>
                </div>
                <a href={file.download_url} className="btn btn-ghost btn-sm" title="下载">
                  <Download size={12} />
                </a>
              </div>
            ))}
          </div>
        </Panel>
      </div>
    </div>
  );
}
