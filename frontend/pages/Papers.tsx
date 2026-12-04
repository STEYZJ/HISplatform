import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useEffect, useState } from "react";
import { useSearchParams } from "react-router-dom";
import {
  RiBookOpenLine,
  RiFileSearchLine,
  RiFolderOpenLine,
  RiSearchLine,
  RiUploadCloud2Line,
} from "@remixicon/react";
import { api, toast } from "@/lib/api";
import { useAuth } from "@/src/auth/AuthContext";
import { AppFrame } from "@/src/layout/AppFrame";
import { Button } from "@/components/base/buttons/button";
import { Input } from "@/components/base/input/input";
import { Pagination } from "@/components/base/pagination/pagination";
import { Select, SelectItem } from "@/components/base/select/select";
import { SegmentedControl, SegmentedControlItem } from "@/components/base/segmented-control/segmented-control";
import { Switch } from "@/components/base/switch/switch";
import { DeleteConfirmDialog } from "@/src/components/DeleteConfirmDialog";
import { EmptyState, Surface } from "@/src/components/ui";
import { PaperCard } from "@/src/components/papers/PaperCard";
import { PaperDuplicatesDialog } from "@/src/components/papers/PaperDuplicatesDialog";
import { PaperEditDialog } from "@/src/components/papers/PaperEditDialog";
import { PaperUploadDialog } from "@/src/components/papers/PaperUploadDialog";
import { PAPER_PARTITION_OPTIONS, PAPER_SORT_OPTIONS, PAPER_STATUS_OPTIONS } from "@/src/components/papers/meta";
import type { Paper, PaperStatus } from "@/types";

const PAGE_SIZE = 18;

export default function PapersPage() {
  const queryClient = useQueryClient();
  const { canEdit } = useAuth();
  const [searchParams] = useSearchParams();
  const [query, setQuery] = useState(searchParams.get("q") || "");
  const [debounced, setDebounced] = useState("");
  const [status, setStatus] = useState<PaperStatus | "all">("all");
  const [tag, setTag] = useState("");
  const [venue, setVenue] = useState("");
  const [yearFilter, setYearFilter] = useState("");
  const [partition, setPartition] = useState("");
  const [keyword, setKeyword] = useState("");
  const [favoriteOnly, setFavoriteOnly] = useState(false);
  const [sort, setSort] = useState("recent");
  const [uploadOpen, setUploadOpen] = useState(false);
  const [duplicatesOpen, setDuplicatesOpen] = useState(false);
  const [editing, setEditing] = useState<Paper | null>(null);
  const [deleting, setDeleting] = useState<Paper | null>(null);
  const [deleteBusy, setDeleteBusy] = useState(false);
  const [importing, setImporting] = useState(false);

  useEffect(() => {
    setQuery(searchParams.get("q") || "");
  }, [searchParams]);

  useEffect(() => {
    const timer = window.setTimeout(() => setDebounced(query.trim()), 250);
    return () => window.clearTimeout(timer);
  }, [query]);

  const filterKey = [debounced, status, tag, venue, yearFilter, partition, keyword, favoriteOnly, sort].join("\u0001");
  const [pageState, setPageState] = useState({ key: "", page: 0 });
  const page = pageState.key === filterKey ? pageState.page : 0;
  const setPage = (value: number) => setPageState({ key: filterKey, page: value });

  const { data, isLoading } = useQuery({
    queryKey: ["papers", filterKey, page],
    queryFn: () => api.papers({
      q: debounced || undefined,
      status: status === "all" ? undefined : status,
      tag: tag || undefined,
      venue: venue || undefined,
      year: yearFilter || undefined,
      partition: partition || undefined,
      keyword: keyword || undefined,
      favorite: favoriteOnly || undefined,
      sort,
      limit: PAGE_SIZE,
      offset: page * PAGE_SIZE,
    }),
  });

  const papers = data?.items || [];
  const total = data?.total ?? 0;
  const pageCount = Math.max(1, Math.ceil(total / PAGE_SIZE));
  const stats = data?.stats || { total: 0, unread: 0, reading: 0, read: 0, favorite: 0 };
  const tagFacets = data?.tags || [];
  const venueFacets = data?.venues || [];
  const yearFacets = data?.years || [];
  const partitionFacets = data?.partitions || [];
  const keywordFacets = data?.keywords || [];
  const filtered = Boolean(
    debounced || status !== "all" || tag || venue || yearFilter || partition || keyword || favoriteOnly,
  );

  const resetFilters = () => {
    setQuery("");
    setStatus("all");
    setTag("");
    setVenue("");
    setYearFilter("");
    setPartition("");
    setKeyword("");
    setFavoriteOnly(false);
  };

  const refresh = () => queryClient.invalidateQueries({ queryKey: ["papers"] });

  const importLocal = async () => {
    if (!window.confirm("扫描 data/literature 目录并导入尚未入库的 PDF？")) return;
    setImporting(true);
    try {
      const result = await api.importLocalPapers();
      toast(`导入完成：新增 ${result.imported} 篇，跳过 ${result.skipped} 篇`);
      if (result.errors.length) toast(`有 ${result.errors.length} 个文件导入失败`);
      refresh();
    } catch (error) {
      toast(`导入失败：${(error as Error).message}`);
    } finally {
      setImporting(false);
    }
  };

  const toggleFavorite = async (paper: Paper) => {
    try {
      await api.updatePaper(paper.id, { favorite: !paper.favorite });
      refresh();
    } catch (error) {
      toast(`操作失败：${(error as Error).message}`);
    }
  };

  const confirmDelete = async () => {
    if (!deleting) return;
    setDeleteBusy(true);
    try {
      await api.deletePaper(deleting.id);
      toast("论文已删除");
      setDeleting(null);
      if (page > 0 && total - 1 <= page * PAGE_SIZE) setPage(page - 1);
      refresh();
    } catch (error) {
      toast(`删除失败：${(error as Error).message}`);
    } finally {
      setDeleteBusy(false);
    }
  };

  return (
    <AppFrame
      title="论文库"
      eyebrow="论文库"
      actions={(
        <>
          <Button variant="secondary" leadingIcon={RiFileSearchLine} onClick={() => setDuplicatesOpen(true)}>
            检查重复
          </Button>
          {canEdit && (
            <>
              <Button variant="secondary" leadingIcon={RiFolderOpenLine} onClick={importLocal} disabled={importing}>
                {importing ? "导入中…" : "导入本地文献"}
              </Button>
              <Button leadingIcon={RiUploadCloud2Line} onClick={() => setUploadOpen(true)}>上传论文</Button>
            </>
          )}
        </>
      )}
    >
      <Surface className="flex flex-col gap-3">
        <div className="flex flex-wrap items-end gap-3">
          <Input
            aria-label="搜索论文"
            placeholder="搜索标题、作者、期刊、关键词、正文或笔记（支持模糊匹配）"
            className="min-w-[240px] flex-1"
            value={query}
            onChange={setQuery}
            leadingIcon={RiSearchLine}
          />
          <Select
            label="期刊"
            selectedKey={venue || "all"}
            onSelectionChange={(key) => setVenue(String(key) === "all" ? "" : String(key))}
            className="w-full sm:w-[210px]"
          >
            <SelectItem id="all">全部期刊</SelectItem>
            {venueFacets.map((item) => (
              <SelectItem key={item.name} id={item.name}>{item.name} ({item.count})</SelectItem>
            ))}
          </Select>
          <Select
            label="年份"
            selectedKey={yearFilter || "all"}
            onSelectionChange={(key) => setYearFilter(String(key) === "all" ? "" : String(key))}
            className="w-full sm:w-[110px]"
          >
            <SelectItem id="all">全部年份</SelectItem>
            {yearFacets.map((item) => (
              <SelectItem key={item.year} id={String(item.year)}>{item.year} ({item.count})</SelectItem>
            ))}
          </Select>
          <Select
            label="分区"
            selectedKey={partition || "all"}
            onSelectionChange={(key) => setPartition(String(key) === "all" ? "" : String(key))}
            className="w-full sm:w-[140px]"
          >
            <SelectItem id="all">全部分区</SelectItem>
            {partitionFacets.map((item) => (
              <SelectItem key={item.value} id={item.value}>
                {PAPER_PARTITION_OPTIONS.find((option) => option.id === item.value)?.label ?? item.name} ({item.count})
              </SelectItem>
            ))}
          </Select>
          <Select
            label="关键词"
            selectedKey={keyword || "all"}
            onSelectionChange={(key) => setKeyword(String(key) === "all" ? "" : String(key))}
            className="w-full sm:w-[170px]"
          >
            <SelectItem id="all">全部关键词</SelectItem>
            {keywordFacets.map((item) => (
              <SelectItem key={item.name} id={item.name}>{item.name} ({item.count})</SelectItem>
            ))}
          </Select>
        </div>
        <div className="flex flex-wrap items-end justify-between gap-2">
          <div className="flex flex-wrap items-end gap-3">
            <div className="flex flex-col gap-1">
              <span className="ps-1 text-body-medium text-text-primary">阅读状态</span>
              <div className="flex h-[38px] items-center">
                <SegmentedControl
                  aria-label="阅读状态筛选"
                  selectedKeys={new Set([status])}
                  onSelectionChange={(keys) => {
                    const next = [...keys][0];
                    if (next !== undefined) setStatus(String(next) as PaperStatus | "all");
                  }}
                >
                  <SegmentedControlItem id="all">
                    全部 <span className="ms-1 text-caption-2-regular text-text-tertiary">{stats.total}</span>
                  </SegmentedControlItem>
                  {PAPER_STATUS_OPTIONS.map((option) => (
                    <SegmentedControlItem key={option.id} id={option.id}>
                      {option.label} <span className="ms-1 text-caption-2-regular text-text-tertiary">{stats[option.id]}</span>
                    </SegmentedControlItem>
                  ))}
                </SegmentedControl>
              </div>
            </div>
            <Select
              label="标签"
              selectedKey={tag || "all"}
              onSelectionChange={(key) => setTag(String(key) === "all" ? "" : String(key))}
              className="w-full sm:w-[150px]"
            >
              <SelectItem id="all">全部标签</SelectItem>
              {tagFacets.map((item) => (
                <SelectItem key={item.name} id={item.name}>{item.name} ({item.count})</SelectItem>
              ))}
            </Select>
            <Select
              label="排序"
              selectedKey={sort}
              onSelectionChange={(key) => setSort(String(key))}
              className="w-full sm:w-[135px]"
            >
              {PAPER_SORT_OPTIONS.map((option) => (
                <SelectItem key={option.id} id={option.id}>{option.label}</SelectItem>
              ))}
            </Select>
            <div className="flex h-[38px] items-center">
              <Switch size="sm" isSelected={favoriteOnly} onChange={setFavoriteOnly}>
                只看收藏
              </Switch>
            </div>
            {filtered && (
              <Button size="small" variant="secondary" onClick={resetFilters}>重置筛选</Button>
            )}
          </div>
          <span className="text-body-regular text-text-tertiary">
            <span className="font-mono text-text-primary">{total}</span> 篇论文
          </span>
        </div>
      </Surface>

      {isLoading ? (
        <Surface><div className="py-16 text-center text-body-regular text-text-tertiary">加载论文库…</div></Surface>
      ) : papers.length ? (
        <div className="grid gap-4 sm:grid-cols-2 xl:grid-cols-3">
          {papers.map((paper) => (
            <PaperCard
              key={paper.id}
              paper={paper}
              canEdit={canEdit}
              onEdit={setEditing}
              onDelete={setDeleting}
              onToggleFavorite={toggleFavorite}
              onKeyword={(term) => { setKeyword(term); setPage(0); }}
            />
          ))}
        </div>
      ) : (
        <EmptyState
          icon={<RiBookOpenLine className="size-6" />}
          title={filtered ? "没有匹配的论文" : "论文库还是空的"}
          description={filtered ? "试试调整搜索关键词、标签或阅读状态。" : "上传 PDF，或从 data/literature 目录导入已有文献。"}
          action={canEdit && !filtered ? (
            <Button leadingIcon={RiUploadCloud2Line} onClick={() => setUploadOpen(true)}>上传论文</Button>
          ) : undefined}
        />
      )}

      {!isLoading && total > 0 && (
        <div className="flex flex-wrap items-center justify-between gap-3 rounded-2xl bg-background-secondary-default px-4 py-3">
          <span className="text-caption-1-medium text-text-tertiary">
            第 {page * PAGE_SIZE + 1}–{Math.min((page + 1) * PAGE_SIZE, total)} 篇，共 {total} 篇
          </span>
          <Pagination
            page={Math.min(page + 1, pageCount)}
            totalPages={pageCount}
            onChange={(next) => setPage(next - 1)}
            previousLabel="上一页"
            nextLabel="下一页"
            aria-label="论文分页"
          />
        </div>
      )}

      <PaperUploadDialog open={uploadOpen} onClose={() => setUploadOpen(false)} onDone={refresh} />
      <PaperDuplicatesDialog open={duplicatesOpen} onClose={() => setDuplicatesOpen(false)} />
      <PaperEditDialog
        key={editing ? `paper-edit-${editing.id}` : "paper-edit"}
        open={Boolean(editing)}
        paper={editing}
        onClose={() => setEditing(null)}
        onDone={refresh}
      />
      <DeleteConfirmDialog
        open={Boolean(deleting)}
        title="删除论文"
        description={<>确定删除《{deleting?.title}》吗？PDF 文件也会从对象存储中移除。</>}
        busy={deleteBusy}
        onOpenChange={(open) => { if (!open) setDeleting(null); }}
        onConfirm={confirmDelete}
      />
    </AppFrame>
  );
}
