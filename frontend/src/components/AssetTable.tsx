import { Link } from "react-router-dom";
import { RiDeleteBinLine, RiDownload2Line, RiEditLine, RiEyeLine, RiStackLine } from "@remixicon/react";
import { Table, TableBody, TableCell, TableColumn, TableHeader, TableRow } from "@/components/base/table/table";
import { Button } from "@/components/base/buttons/button";
import { formatDateTime, formatMetric, metricTone } from "@/lib/format";
import { Tag } from "@/src/components/Tag";
import type { ModelAsset } from "@/types";

const PARAM_PRIORITY = [
  "patch_size", "epochs", "epochs_requested", "epochs_ran", "lr", "learning_rate",
  "batch_size", "pca_components", "num_stages", "hidden_dim", "knn_k",
];

function formatParams(params: Record<string, unknown> | undefined): string {
  const source = params || {};
  const keys = PARAM_PRIORITY.filter((key) => source[key] !== undefined && source[key] !== "" && typeof source[key] !== "object");
  const remaining = Object.keys(source).filter((key) => !keys.includes(key) && source[key] !== null && source[key] !== "" && typeof source[key] !== "object");
  const picked = [...keys, ...remaining].slice(0, 3);
  return picked.map((key) => `${key}=${source[key]}`).join(" · ") || "—";
}

export function AssetTable({
  assets,
  onView,
  onRename,
  onDelete,
  compact = false,
  grouped = false,
  canManage = true,
  canDelete = false,
}: {
  assets: ModelAsset[];
  onView?: (asset: ModelAsset) => void;
  onRename: (asset: ModelAsset) => void;
  onDelete?: (asset: ModelAsset) => void;
  compact?: boolean;
  grouped?: boolean;
  canManage?: boolean;
  canDelete?: boolean;
}) {
  return (
    <Table aria-label="模型资产" containerClassName="w-full">
      <TableHeader>
        <TableColumn isRowHeader>模型资产</TableColumn>
        <TableColumn>{grouped ? "数据集" : "模型代码变体 / 数据集"}</TableColumn>
        <TableColumn className="text-right">OA</TableColumn>
        {!compact && <TableColumn className="text-right">AA</TableColumn>}
        {!compact && <TableColumn className="text-right">Kappa</TableColumn>}
        <TableColumn>种子</TableColumn>
        <TableColumn>参数</TableColumn>
        <TableColumn className="text-right">创建</TableColumn>
        <TableColumn>操作</TableColumn>
      </TableHeader>
      <TableBody>
        {assets.map((asset) => (
          <TableRow key={asset.id} id={String(asset.id)}>
            <TableCell>
              <div className="flex items-center gap-2">
                <span className="font-mono text-caption-1-medium text-text-tertiary">#{asset.id}</span>
                <span className="max-w-[240px] truncate text-body-medium text-text-primary">{asset.name}</span>
              </div>
              {!asset.checkpoint && <Tag domain="asset_flag" value="no_weight" className="mt-0.5" />}
            </TableCell>
            <TableCell>
              {grouped ? (
                <div className="text-body-regular text-text-secondary">{asset.dataset?.name} <span className="text-caption-2-regular text-text-tertiary">v{asset.dataset?.version}</span></div>
              ) : (
                <>
                  <div className="text-body-regular text-text-secondary">{asset.model?.name || "—"}</div>
                  <div className="text-caption-2-regular text-text-tertiary">{asset.dataset?.slug} v{asset.dataset?.version}</div>
                </>
              )}
            </TableCell>
            <TableCell className={"text-right font-mono text-body-regular tabular-nums " + metricTone(asset.metrics?.oa)}>{formatMetric(asset.metrics?.oa)}</TableCell>
            {!compact && <TableCell className="text-right font-mono text-body-regular tabular-nums text-text-secondary">{formatMetric(asset.metrics?.aa)}</TableCell>}
            {!compact && <TableCell className="text-right font-mono text-body-regular tabular-nums text-text-secondary">{formatMetric(asset.metrics?.kappa)}</TableCell>}
            <TableCell className="font-mono text-caption-1-medium text-text-tertiary">{asset.run?.seed ?? "—"}</TableCell>
            <TableCell className="max-w-[200px] text-caption-1-medium text-text-tertiary">
              <span className="block truncate" title={formatParams(asset.params)}>{formatParams(asset.params)}</span>
            </TableCell>
            <TableCell className="whitespace-nowrap text-right text-caption-1-medium text-text-tertiary">{formatDateTime(asset.created_at)}</TableCell>
            <TableCell>
              <div className="flex items-center gap-1">
                {onView && <Button size="small" variant="secondary" leadingIcon={RiEyeLine} onClick={() => onView(asset)}>详情</Button>}
                {canManage && <Button size="small" variant="secondary" leadingIcon={RiEditLine} onClick={() => onRename(asset)}>编辑</Button>}
                {canDelete && onDelete && (
                  <Button
                    size="small"
                    variant="danger"
                    aria-label={`删除资产 ${asset.name}`}
                    onClick={() => onDelete(asset)}
                  >
                    <RiDeleteBinLine className="size-4" />
                  </Button>
                )}
                {asset.checkpoint ? (
                  <a href={asset.checkpoint.download_url} aria-label="下载权重" className="inline-flex size-8 shrink-0 items-center justify-center rounded-lg text-foreground-icon-secondary hover:bg-background-primary-hover"><RiDownload2Line className="size-4" /></a>
                ) : <span className="inline-flex size-8 shrink-0" aria-hidden />}
                {asset.run_id ? (
                  <Link to={`/runs/${asset.run_id}`} className="inline-flex size-8 shrink-0 items-center justify-center rounded-lg text-foreground-icon-secondary hover:bg-background-primary-hover" aria-label="查看实验"><RiStackLine className="size-4" /></Link>
                ) : <span className="inline-flex size-8 shrink-0" aria-hidden />}
              </div>
            </TableCell>
          </TableRow>
        ))}
      </TableBody>
    </Table>
  );
}
