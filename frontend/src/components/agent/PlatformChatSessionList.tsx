import {
  RiAddLine,
  RiDeleteBinLine,
  RiErrorWarningLine,
  RiHistoryLine,
  RiRefreshLine,
} from "@remixicon/react";
import { Button } from "@/components/base/buttons/button";
import { SpinnerGlyph } from "@/components/base/spinner/spinner";
import { ScrollFade, useScrollFade } from "@/components/foundations/scroll-fade/scroll-fade";
import {
  chatMessageCountLabel,
  formatChatTime,
  sameChatId,
  sessionTitle,
} from "@/lib/agent-chat";
import { cx } from "@/utils/cx";
import { Surface } from "@/src/components/ui";
import type { AgentChatMessage, AgentChatSession } from "@/types";

export interface PlatformChatSessionListProps {
  sessions: AgentChatSession[];
  activeId: AgentChatMessage["id"] | null;
  loading: boolean;
  error: string | null;
  disabled: boolean;
  onSelect: (id: AgentChatSession["id"]) => void;
  onDelete: (session: AgentChatSession) => void;
  onNew: () => void;
  onRetry: () => void;
}

export function PlatformChatSessionList({
  sessions,
  activeId,
  loading,
  error,
  disabled,
  onSelect,
  onDelete,
  onNew,
  onRetry,
}: PlatformChatSessionListProps) {
  const { progress, onScroll } = useScrollFade();

  return (
    <Surface className="flex min-h-0 flex-col gap-3 p-3 lg:h-full lg:w-[260px] lg:shrink-0">
      <div className="flex items-center justify-between gap-2 px-1">
        <div className="flex items-center gap-1.5 text-body-medium text-text-primary">
          <RiHistoryLine className="size-4 shrink-0 text-foreground-icon-secondary" aria-hidden />
          会话
        </div>
        <span className="text-caption-2-regular text-text-tertiary">{sessions.length} 个</span>
      </div>

      <Button
        variant="secondary"
        leadingIcon={RiAddLine}
        onClick={onNew}
        disabled={disabled}
        className="w-full"
      >
        新建会话
      </Button>

      <div className="relative min-h-0 max-h-[200px] lg:max-h-none lg:flex-1">
        <div
          onScroll={onScroll}
          className="h-full max-h-[200px] overflow-y-auto pe-1 lg:max-h-none"
        >
          {loading ? (
            <div
              className="flex items-center gap-2 px-2 py-3 text-caption-1-medium text-text-tertiary"
              role="status"
            >
              <SpinnerGlyph size="xs" />
              <span>正在加载会话…</span>
            </div>
          ) : error ? (
            <div className="flex flex-col gap-2 rounded-xl bg-background-primary-default p-3">
              <div className="flex items-start gap-2 text-caption-1-medium text-text-secondary">
                <RiErrorWarningLine
                  className="mt-0.5 size-4 shrink-0 text-status-rose-text"
                  aria-hidden
                />
                <span className="min-w-0 break-words">{error}</span>
              </div>
              <div>
                <Button
                  size="xs"
                  variant="secondary"
                  leadingIcon={RiRefreshLine}
                  onClick={onRetry}
                >
                  重试
                </Button>
              </div>
            </div>
          ) : sessions.length === 0 ? (
            <p className="px-2 py-3 text-caption-1-medium text-text-tertiary">
              还没有历史会话。直接提问或点击「新建会话」开始。
            </p>
          ) : (
            <div className="flex flex-col gap-1">
              {sessions.map((session) => (
                <SessionRow
                  key={String(session.id)}
                  session={session}
                  active={sameChatId(session.id, activeId)}
                  disabled={disabled}
                  onSelect={onSelect}
                  onDelete={onDelete}
                />
              ))}
            </div>
          )}
        </div>
        <ScrollFade progress={progress} surfaceClassName="from-background-secondary-default" />
      </div>
    </Surface>
  );
}

function SessionRow({
  session,
  active,
  disabled,
  onSelect,
  onDelete,
}: {
  session: AgentChatSession;
  active: boolean;
  disabled: boolean;
  onSelect: (id: AgentChatSession["id"]) => void;
  onDelete: (session: AgentChatSession) => void;
}) {
  const title = sessionTitle(session.title);
  const timeLabel = formatChatTime(session.updated_at ?? session.created_at);
  const countLabel = chatMessageCountLabel(session.message_count);

  return (
    <div
      className={cx(
        "group/row flex items-start gap-0.5 rounded-xl border transition-colors",
        active
          ? "border-border-button-default bg-background-primary-default shadow-xs"
          : "border-transparent hover:bg-background-secondary-hover",
      )}
    >
      <button
        type="button"
        onClick={() => onSelect(session.id)}
        disabled={disabled}
        aria-current={active ? "true" : undefined}
        className={cx(
          "flex min-w-0 flex-1 cursor-pointer flex-col gap-0.5 rounded-xl px-2.5 py-2 text-start outline-none focus-visible:ring-2 focus-visible:ring-border-focus-ring disabled:cursor-not-allowed disabled:opacity-50",
          active ? "text-text-primary" : "text-text-secondary",
        )}
      >
        <span className="w-full truncate text-body-2-medium">{title}</span>
        <span className="flex flex-wrap items-center gap-x-2 gap-y-0.5 text-caption-2-regular text-text-tertiary">
          <span>{timeLabel}</span>
          <span>{countLabel}</span>
        </span>
      </button>
      <Button
        variant="ghost"
        size="xs"
        iconOnly
        leadingIcon={RiDeleteBinLine}
        aria-label={`删除会话 ${title}`}
        title="删除会话"
        onClick={() => onDelete(session)}
        disabled={disabled}
        className="mt-1 me-1 shrink-0 text-foreground-icon-tertiary hover:text-status-rose-text"
      />
    </div>
  );
}
