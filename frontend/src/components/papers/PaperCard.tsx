import { Link } from "react-router-dom";
import {
  RiDeleteBinLine,
  RiEditLine,
  RiFilePdf2Line,
  RiStarFill,
  RiStarLine,
} from "@remixicon/react";
import { ButtonLink } from "@/components/base/buttons/button";
import { IconButton } from "@/components/base/buttons/icon-button";
import { Chip } from "@/components/base/badges/chip";
import { Surface } from "@/src/components/ui";
import { Tag } from "@/src/components/Tag";
import { formatBytes } from "@/lib/format";
import type { Paper } from "@/types";

export function PaperCard({
  paper,
  canEdit,
  onEdit,
  onDelete,
  onToggleFavorite,
  onKeyword,
  favoriteBusy = false,
}: {
  paper: Paper;
  canEdit: boolean;
  onEdit: (paper: Paper) => void;
  onDelete: (paper: Paper) => void;
  onToggleFavorite: (paper: Paper) => void;
  onKeyword?: (keyword: string) => void;
  favoriteBusy?: boolean;
}) {
  const source = [paper.venue, paper.year].filter(Boolean).join(" · ");
  return (
    <Surface className="flex h-full min-w-0 flex-col gap-3 p-5">
      <div className="flex items-start justify-between gap-2">
        <div className="flex flex-wrap items-center gap-1.5">
          <Tag domain="paper_status" value={paper.status} />
          <Tag domain="paper_partition" value={paper.partition} />
          {paper.favorite && (
            <Chip variant="caption" color="yellow">
              收藏
            </Chip>
          )}
        </div>
        {canEdit && (
          <IconButton
            size="small"
            icon={paper.favorite ? RiStarFill : RiStarLine}
            aria-label={paper.favorite ? "取消收藏" : "收藏论文"}
            aria-pressed={paper.favorite}
            aria-busy={favoriteBusy || undefined}
            disabled={favoriteBusy}
            className={paper.favorite ? "text-status-yellow-primary" : undefined}
            onClick={() => onToggleFavorite(paper)}
          />
        )}
      </div>

      <Link to={`/papers/${paper.id}`} className="group min-w-0">
        <h3 className="line-clamp-2 text-title-3-semibold text-text-primary transition group-hover:text-accent-400">
          {paper.title}
        </h3>
        <p className="mt-1 line-clamp-1 text-body-regular text-text-secondary">
          {paper.authors || "未填写作者"}
        </p>
      </Link>

      {paper.tags.length > 0 && (
        <div className="flex flex-wrap gap-1.5">
          {paper.tags.slice(0, 4).map((tag) => (
            <Chip key={tag} variant="caption" color="neutral">
              {tag}
            </Chip>
          ))}
          {paper.tags.length > 4 && (
            <Chip variant="caption" color="neutral">+{paper.tags.length - 4}</Chip>
          )}
        </div>
      )}

      {(paper.keywords?.length ?? 0) > 0 && (
        <div className="flex flex-wrap gap-1.5">
          {(paper.keywords || []).slice(0, 3).map((term) => (
            <button
              key={term}
              type="button"
              title={`按关键词“${term}”筛选`}
              className="cursor-pointer rounded-md outline-none focus-visible:ring-2 focus-visible:ring-border-focus-ring"
              onClick={() => onKeyword?.(term)}
            >
              <Chip variant="caption" color="cyan">{term}</Chip>
            </button>
          ))}
        </div>
      )}

      {paper.notes && (
        <p className="line-clamp-2 text-caption-1-medium text-text-tertiary">{paper.notes}</p>
      )}

      <div className="mt-auto flex items-end justify-between gap-2 border-t border-separator-border pt-3">
        <span className="min-w-0 truncate text-caption-2-regular text-text-tertiary">
          {source || "未填写出处"} · {formatBytes(paper.size)}
        </span>
        <div className="flex shrink-0 items-center gap-1">
          <ButtonLink
            href={`/papers/${paper.id}`}
            size="small"
            variant="secondary"
            leadingIcon={RiFilePdf2Line}
          >
            阅读
          </ButtonLink>
          {canEdit && (
            <>
              <IconButton
                size="small"
                icon={RiEditLine}
                aria-label={`编辑论文 ${paper.title}`}
                onClick={() => onEdit(paper)}
              />
              <IconButton
                size="small"
                icon={RiDeleteBinLine}
                aria-label={`删除论文 ${paper.title}`}
                onClick={() => onDelete(paper)}
              />
            </>
          )}
        </div>
      </div>
    </Surface>
  );
}
