import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { Link } from "react-router-dom";
import { RiDownload2Line, RiEditLine, RiSearchLine, RiSparkling2Line, RiStackLine } from "@remixicon/react";
import { api, toast } from "@/lib/api";
import { AppFrame } from "@/src/layout/AppFrame";
import { Button } from "@/components/base/buttons/button";
import { Input } from "@/components/base/input/input";
import { Modal, ModalBody, ModalFooter, ModalHeader } from "@/components/base/modal/modal";
import { Table, TableBody, TableCell, TableColumn, TableHeader, TableRow } from "@/components/base/table/table";
import { EmptyState, SectionHeader, Surface } from "@/src/components/ui";
import { formatDate, formatMetric, metricTone } from "@/lib/format";
import type { ModelAsset } from "@/types";

const PAGE_SIZE = 50;

export default function ModelAssetsPage() {
  const queryClient = useQueryClient();
  const [query, setQuery] = useState("");
  const [page, setPage] = useState(0);
  const [renameTarget, setRenameTarget] = useState<ModelAsset | null>(null);
  const [name, setName] = useState("");
  const { data, isLoading } = useQuery({
    queryKey: ["model-assets", query, page],
    queryFn: () => api.modelAssets({ q: query || undefined, limit: PAGE_SIZE, offset: page * PAGE_SIZE }),
  });
  const assets = data?.items || [];
  const total = data?.total ?? 0;
  const pageCount = Math.max(1, Math.ceil(total / PAGE_SIZE));

  const rename = async () => {
    if (!renameTarget || !name.trim()) return;
    try {
      await api.renameModelAsset(renameTarget.id, name.trim());
      toast("模型已重命名");
      setRenameTarget(null);
      queryClient.invalidateQueries({ queryKey: ["model-assets"] });
    } catch (error) {
      toast(`重命名失败：${(error as Error).message}`);
    }
  };

  return (
    <AppFrame title="模型资产" eyebrow="模型资产" actions={<Link to="/runs/new"><Button leadingIcon={RiSparkling2Line}>训练新模型</Button></Link>}>
      <Surface className="flex flex-wrap items-end gap-3">
        <Input aria-label="搜索模型资产" placeholder="搜索模型名称或备注" className="min-w-[260px] flex-1" value={query} onChange={(value) => { setQuery(value); setPage(0); }} leadingIcon={RiSearchLine} />
        <span className="ms-auto text-body-regular text-text-tertiary"><span className="font-mono text-text-primary">{total}</span> 个资产</span>
      </Surface>

      <Surface>
        {isLoading ? <div className="py-16 text-center text-text-tertiary">加载模型资产…</div> : assets.length ? (
          <Table aria-label="模型资产" containerClassName="w-full">
            <TableHeader>
              <TableColumn isRowHeader>模型资产</TableColumn>
              <TableColumn>基础模型 / 数据集</TableColumn>
              <TableColumn className="text-right">OA</TableColumn>
              <TableColumn className="text-right">AA</TableColumn>
              <TableColumn className="text-right">Kappa</TableColumn>
              <TableColumn>种子</TableColumn>
              <TableColumn className="text-right">创建</TableColumn>
              <TableColumn>操作</TableColumn>
            </TableHeader>
            <TableBody>
              {assets.map((asset) => (
                <TableRow key={asset.id} id={String(asset.id)}>
                  <TableCell>
                    <div className="flex items-center gap-2">
                      <span className="font-mono text-caption-1-medium text-text-tertiary">#{asset.id}</span>
                      <span className="max-w-[260px] truncate text-body-medium text-text-primary">{asset.name}</span>
                    </div>
                    {!asset.checkpoint && <span className="text-caption-2-regular text-status-yellow-text">无权重</span>}
                  </TableCell>
                  <TableCell>
                    <div className="text-body-regular text-text-secondary">{asset.model?.name || "—"}</div>
                    <div className="text-caption-2-regular text-text-tertiary">{asset.dataset?.slug} v{asset.dataset?.version}</div>
                  </TableCell>
                  <TableCell className={"text-right font-mono text-body-regular tabular-nums " + metricTone(asset.metrics?.oa)}>{formatMetric(asset.metrics?.oa)}</TableCell>
                  <TableCell className="text-right font-mono text-body-regular tabular-nums text-text-secondary">{formatMetric(asset.metrics?.aa)}</TableCell>
                  <TableCell className="text-right font-mono text-body-regular tabular-nums text-text-secondary">{formatMetric(asset.metrics?.kappa)}</TableCell>
                  <TableCell className="font-mono text-caption-1-medium text-text-tertiary">{asset.run?.seed ?? "—"}</TableCell>
                  <TableCell className="text-right text-caption-1-medium text-text-tertiary">{formatDate(asset.created_at)}</TableCell>
                  <TableCell>
                    <div className="flex items-center gap-1">
                      <Button size="small" variant="secondary" leadingIcon={RiEditLine} onClick={() => { setRenameTarget(asset); setName(asset.name); }}>重命名</Button>
                      {asset.checkpoint && <a href={asset.checkpoint.download_url} aria-label="下载权重" className="inline-flex size-8 items-center justify-center rounded-lg text-foreground-icon-secondary hover:bg-background-primary-hover"><RiDownload2Line className="size-4" /></a>}
                      {asset.run_id && <Link to={`/runs/${asset.run_id}`} className="inline-flex size-8 items-center justify-center rounded-lg text-foreground-icon-secondary hover:bg-background-primary-hover" aria-label="查看实验"><RiStackLine className="size-4" /></Link>}
                    </div>
                  </TableCell>
                </TableRow>
              ))}
            </TableBody>
          </Table>
        ) : (
          <EmptyState icon={<RiSparkling2Line className="size-6" />} title="还没有模型资产" description="每次训练完成都会生成一个新模型资产；重命名不会覆盖历史模型。" action={<Link to="/runs/new"><Button>开始训练</Button></Link>} />
        )}
        {assets.length ? (
          <div className="mt-3 flex flex-wrap items-center justify-between gap-3 border-t border-border-secondary pt-3">
            <span className="text-caption-1-medium text-text-tertiary">
              第 {page * PAGE_SIZE + 1}–{Math.min((page + 1) * PAGE_SIZE, total)} 条，共 {total} 条
            </span>
            <div className="flex items-center gap-2">
              <Button size="small" variant="secondary" disabled={page === 0} onClick={() => setPage((value) => Math.max(0, value - 1))}>上一页</Button>
              <span className="font-mono text-caption-1-medium text-text-tertiary">{page + 1} / {pageCount}</span>
              <Button size="small" variant="secondary" disabled={page + 1 >= pageCount} onClick={() => setPage((value) => value + 1)}>下一页</Button>
            </div>
          </div>
        ) : null}
      </Surface>

      <Modal isOpen={Boolean(renameTarget)} onOpenChange={(open) => { if (!open) setRenameTarget(null); }}>
        <ModalHeader title="重命名模型资产" description="只修改显示名称，checkpoint 和指标不变。" />
        <ModalBody><Input label="模型名称" value={name} onChange={setName} /></ModalBody>
        <ModalFooter>
          <Button variant="secondary" onClick={() => setRenameTarget(null)}>取消</Button>
          <Button onClick={rename} disabled={!name.trim()}>保存名称</Button>
        </ModalFooter>
      </Modal>
    </AppFrame>
  );
}
