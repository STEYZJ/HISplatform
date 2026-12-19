import { useState } from "react";
import { useNavigate, useParams } from "react-router-dom";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import {
  RiDeleteBinLine,
  RiDownload2Line,
  RiEditLine,
  RiExternalLinkLine,
  RiFilePdf2Line,
  RiStarFill,
  RiStarLine,
} from "@remixicon/react";
import { api, toast } from "@/lib/api";
import { useAuth } from "@/src/auth/AuthContext";
import { AppFrame } from "@/src/layout/AppFrame";
import { Button, ButtonLink } from "@/components/base/buttons/button";
import { Chip } from "@/components/base/badges/chip";
import { SegmentedControl, SegmentedControlItem } from "@/components/base/segmented-control/segmented-control";
import { Switch } from "@/components/base/switch/switch";
import { Textarea } from "@/components/base/textarea/textarea";
import { DeleteConfirmDialog } from "@/src/components/DeleteConfirmDialog";
import { AiWorkflowButton } from "@/src/components/agent/AiWorkflowButton";
import { EmptyState, ErrorState, KeyValueTable, SectionHeader, Surface } from "@/src/components/ui";
import { Tag } from "@/src/components/Tag";
import { PaperEditDialog } from "@/src/components/papers/PaperEditDialog";
import { PAPER_STATUS_OPTIONS } from "@/src/components/papers/meta";
import { formatBytes, formatDateTime } from "@/lib/format";
import type { PaperStatus } from "@/types";

export default function PaperDetailPage() {
  const params = useParams();
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const { canEdit } = useAuth();
  const paperId = Number(params.id);
  const [notes, setNotes] = useState("");
  const [notesDirty, setNotesDirty] = useState(false);
  const [savingNotes, setSavingNotes] = useState(false);
  const [editOpen, setEditOpen] = useState(false);
  const [deleteOpen, setDeleteOpen] = useState(false);
  const [deleteBusy, setDeleteBusy] = useState(false);
  const [patching, setPatching] = useState(false);

  const { data: paper, isLoading, isError, error, refetch } = useQuery({
    queryKey: ["paper", paperId],
    queryFn: () => api.paper(paperId),
    enabled: Number.isFinite(paperId),
  });

  const [syncedPaper, setSyncedPaper] = useState<{ id?: number; notes: string } | undefined>(undefined);
  if (paper) {
    const paperNotes = paper.notes || "";
    if (syncedPaper?.id !== paper.id) {
      setSyncedPaper({ id: paper.id, notes: paperNotes });
      setNotes(paperNotes);
      setNotesDirty(false);
    } else if (!notesDirty && syncedPaper.notes !== paperNotes) {
      // AI 校对或后台更新写回笔记后，在用户未编辑时同步到编辑框。
      setSyncedPaper({ id: paper.id, notes: paperNotes });
      setNotes(paperNotes);
    }
  }

  const refresh = () => {
    queryClient.invalidateQueries({ queryKey: ["paper", paperId] });
    queryClient.invalidateQueries({ queryKey: ["papers"] });
  };

  const patch = async (payload: Record<string, unknown>, message?: string) => {
    if (patching) return;
    setPatching(true);
    try {
      await api.updatePaper(paperId, payload);
      if (message) toast(message);
      refresh();
    } catch (err) {
      toast.error(`操作失败：${(err as Error).message}`);
    } finally {
      setPatching(false);
    }
  };

  const saveNotes = async () => {
    setSavingNotes(true);
    try {
      await api.updatePaper(paperId, { notes });
      toast("笔记已保存");
      setNotesDirty(false);
      refresh();
    } catch (error) {
      toast(`保存失败：${(error as Error).message}`);
    } finally {
      setSavingNotes(false);
    }
  };

  const confirmDelete = async () => {
    setDeleteBusy(true);
    try {
      await api.deletePaper(paperId);
      toast("论文已删除");
      queryClient.invalidateQueries({ queryKey: ["papers"] });
      navigate("/papers");
    } catch (error) {
      toast(`删除失败：${(error as Error).message}`);
    } finally {
      setDeleteBusy(false);
    }
  };

  if (isError) {
    return (
      <AppFrame title="论文详情" eyebrow="论文库">
        <Surface>
          <ErrorState
            title="加载论文失败"
            error={error}
            onRetry={() => refetch()}
            action={(
              <div className="flex flex-wrap justify-center gap-2">
                <Button variant="secondary" onClick={() => refetch()}>重试</Button>
                <Button variant="secondary" onClick={() => navigate("/papers")}>返回论文库</Button>
              </div>
            )}
          />
        </Surface>
      </AppFrame>
    );
  }

  if (isLoading) {
    return (
      <AppFrame title="论文详情" eyebrow="论文库">
        <Surface><div className="py-16 text-center text-body-regular text-text-tertiary">加载论文…</div></Surface>
      </AppFrame>
    );
  }

  if (!paper) {
    return (
      <AppFrame title="论文详情" eyebrow="论文库">
        <EmptyState
          icon={<RiFilePdf2Line className="size-6" />}
          title="没有找到这篇论文"
          description="它可能已被删除。"
          action={<Button variant="secondary" onClick={() => navigate("/papers")}>返回论文库</Button>}
        />
      </AppFrame>
    );
  }

  const heading = paper.title.length > 48 ? `${paper.title.slice(0, 48)}…` : paper.title;
  const source = [paper.venue, paper.year].filter(Boolean).join(" · ");

  return (
    <AppFrame
      title={heading}
      eyebrow="论文库"
      actions={(
        <>
          <Button
            variant="secondary"
            iconOnly
            leadingIcon={paper.favorite ? RiStarFill : RiStarLine}
            aria-label={paper.favorite ? "取消收藏" : "收藏论文"}
            aria-pressed={paper.favorite}
            className={paper.favorite ? "text-status-yellow-primary" : undefined}
            disabled={!canEdit || patching}
            onClick={() => void patch({ favorite: !paper.favorite })}
          />
          {paper.file_url && (
            <ButtonLink
              variant="secondary"
              href={paper.file_url}
              target="_blank"
              rel="noreferrer"
              leadingIcon={RiExternalLinkLine}
            >
              打开 PDF
            </ButtonLink>
          )}
          {paper.download_url && (
            <ButtonLink
              variant="secondary"
              href={paper.download_url}
              leadingIcon={RiDownload2Line}
            >
              下载
            </ButtonLink>
          )}
          {canEdit && (
            <AiWorkflowButton
              kind="paper"
              label="AI 校对/补全"
              run={() => api.agentPaperWorkflow(paper.id, true)}
              onApplied={refresh}
            />
          )}
          {canEdit && (
            <Button variant="secondary" leadingIcon={RiEditLine} onClick={() => setEditOpen(true)}>编辑</Button>
          )}
          {canEdit && (
            <Button
              variant="danger"
              iconOnly
              leadingIcon={RiDeleteBinLine}
              aria-label="删除论文"
              onClick={() => setDeleteOpen(true)}
            />
          )}
        </>
      )}
    >
      <div className="grid gap-4 xl:grid-cols-[minmax(0,1fr)_360px]">
        <Surface className="overflow-hidden p-0">
          {paper.file_url ? (
            <iframe
              src={`${paper.file_url}#view=FitH`}
              title={`${paper.title} PDF`}
              className="h-[calc(100dvh-200px)] min-h-[560px] w-full border-0 bg-white"
            />
          ) : (
            <EmptyState
              icon={<RiFilePdf2Line className="size-6" />}
              title="没有 PDF 文件"
              description="这条论文记录没有关联 PDF。"
              className="min-h-[560px]"
            />
          )}
        </Surface>

        <div className="flex min-w-0 flex-col gap-4">
          <Surface className="flex flex-col gap-3">
            <SectionHeader title="阅读状态" subtitle={source || "未填写出处"} />
            <SegmentedControl
              aria-label="阅读状态"
              selectedKeys={new Set([paper.status])}
              isDisabled={!canEdit || patching}
              onSelectionChange={(keys) => {
                const next = [...keys][0];
                if (next && canEdit && !patching) {
                  void patch({ status: String(next) as PaperStatus }, "阅读状态已更新");
                }
              }}
            >
              {PAPER_STATUS_OPTIONS.map((option) => (
                <SegmentedControlItem key={option.id} id={option.id}>
                  {option.label}
                </SegmentedControlItem>
              ))}
            </SegmentedControl>
            {!canEdit && (
              <p className="text-caption-1-medium text-text-tertiary">当前账号是只读角色，不能修改阅读状态。</p>
            )}
            <div className="flex items-center justify-between gap-3 border-t border-separator-border pt-3">
              <span className="text-body-regular text-text-secondary">收藏这篇论文</span>
              <Switch
                size="sm"
                isSelected={paper.favorite}
                onChange={(value) => void patch({ favorite: value })}
                aria-label="收藏这篇论文"
                isDisabled={!canEdit || patching}
              />
            </div>
            <div className="flex flex-wrap gap-1.5">
              <Tag domain="paper_status" value={paper.status} />
              {paper.tags.map((tag) => (
                <Chip key={tag} variant="caption" color="neutral">{tag}</Chip>
              ))}
              {!paper.tags.length && <span className="text-caption-1-medium text-text-tertiary">还没有标签</span>}
            </div>
            {(paper.keywords?.length ?? 0) > 0 && (
              <div className="flex flex-wrap items-center gap-1.5">
                <span className="text-caption-2-medium text-text-tertiary">关键词</span>
                {(paper.keywords || []).map((term) => (
                  <Chip key={term} variant="caption" color="cyan">{term}</Chip>
                ))}
              </div>
            )}
          </Surface>

          <Surface className="flex flex-col gap-3">
            <SectionHeader
              title="文献信息"
              actions={canEdit ? (
                <Button size="small" variant="secondary" leadingIcon={RiEditLine} onClick={() => setEditOpen(true)}>编辑</Button>
              ) : undefined}
            />
            <h3 className="text-title-3-semibold text-text-primary">{paper.title}</h3>
            <p className="text-body-regular text-text-secondary">{paper.authors || "未填写作者"}</p>
            <KeyValueTable
              ariaLabel="论文信息"
              items={[
                { label: "期刊 / 会议", value: paper.venue || "—", wrap: true },
                { label: "年份", value: paper.year || "—" },
                { label: "分区", value: <Tag domain="paper_partition" value={paper.partition} /> },
                {
                  label: "DOI",
                  value: paper.doi ? (
                    <a href={`https://doi.org/${paper.doi}`} target="_blank" rel="noreferrer" className="text-accent-400 hover:underline">
                      {paper.doi}
                    </a>
                  ) : "—",
                  wrap: true,
                },
                {
                  label: "原文链接",
                  value: paper.url ? (
                    <a href={paper.url} target="_blank" rel="noreferrer" className="text-accent-400 hover:underline">
                      打开链接
                    </a>
                  ) : "—",
                },
                { label: "文件", value: paper.filename ? `${paper.filename} · ${formatBytes(paper.size)}` : "—", wrap: true },
                { label: "上传者", value: paper.owner ? `@${paper.owner.username}` : "本地用户" },
                { label: "添加时间", value: formatDateTime(paper.created_at) },
              ]}
            />
            {paper.abstract && (
              <div className="border-t border-separator-border pt-3">
                <div className="text-caption-2-medium uppercase text-text-tertiary">摘要</div>
                <p className="mt-1 whitespace-pre-line text-body-regular text-text-secondary">{paper.abstract}</p>
              </div>
            )}
          </Surface>

          <Surface className="flex flex-col gap-3">
            <SectionHeader title="阅读笔记" subtitle="记录方法要点、实验复现线索和疑问。" />
            <Textarea
              aria-label="阅读笔记"
              rows={8}
              value={notes}
              onChange={(value) => {
                setNotes(value);
                setNotesDirty(value !== (paper.notes || ""));
              }}
              isDisabled={!canEdit}
            />
            {canEdit && (
              <div className="flex justify-end">
                <Button size="small" onClick={saveNotes} disabled={!notesDirty || savingNotes}>
                  {savingNotes ? "保存中…" : "保存笔记"}
                </Button>
              </div>
            )}
          </Surface>
        </div>
      </div>

      <PaperEditDialog
        key={`${paper.id}-${editOpen ? "open" : "closed"}`}
        open={editOpen}
        paper={paper}
        onClose={() => setEditOpen(false)}
        onDone={refresh}
      />
      <DeleteConfirmDialog
        open={deleteOpen}
        title="删除论文"
        description={<>确定删除《{paper.title}》吗？PDF 文件也会从对象存储中移除。</>}
        busy={deleteBusy}
        onOpenChange={setDeleteOpen}
        onConfirm={confirmDelete}
      />
    </AppFrame>
  );
}
