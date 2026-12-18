import { useEffect, useRef } from "react";
import {
  RiErrorWarningLine,
  RiRefreshLine,
  RiRobot2Line,
  RiSparklingLine,
} from "@remixicon/react";
import { Button } from "@/components/base/buttons/button";
import { Chip } from "@/components/base/badges/chip";
import { SpinnerGlyph } from "@/components/base/spinner/spinner";
import { ScrollFade, useScrollFade } from "@/components/foundations/scroll-fade/scroll-fade";
import {
  formatChatTime,
  messageUsageDetail,
  messageUsageLabel,
  operationSummaryLabel,
  splitChatContent,
} from "@/lib/agent-chat";
import { cx } from "@/utils/cx";
import type { AgentChatMessage, AgentChatSession } from "@/types";

const SAMPLE_PROMPTS = [
  "分析当前数据集的类别分布与质量",
  "总结最新论文的方法与可复现要点",
  "诊断最近实验的训练曲线与参数",
  "对比两次实验的指标差异与原因",
];

export interface PlatformChatTranscriptProps {
  activeId: AgentChatSession["id"] | null;
  messages: AgentChatMessage[];
  loading: boolean;
  error: string | null;
  sending: boolean;
  pendingUser: string | null;
  onPickPrompt: (prompt: string) => void;
  onRetry: () => void;
}

export function PlatformChatTranscript({
  activeId,
  messages,
  loading,
  error,
  sending,
  pendingUser,
  onPickPrompt,
  onRetry,
}: PlatformChatTranscriptProps) {
  const scrollRef = useRef<HTMLDivElement>(null);
  const { progress, onScroll, reset } = useScrollFade();

  useEffect(() => {
    reset();
  }, [activeId, reset]);

  useEffect(() => {
    const node = scrollRef.current;
    if (!node) return;
    node.scrollTo({ top: node.scrollHeight, behavior: "auto" });
  }, [activeId, messages, pendingUser, sending, loading]);

  const showWelcome = !loading && !error && messages.length === 0 && !pendingUser && !sending;
  const centered = loading || Boolean(error) || showWelcome;

  return (
    <div className="relative min-h-0 flex-1">
      <div
        ref={scrollRef}
        role="log"
        aria-label="会话消息"
        onScroll={onScroll}
        className="h-full overflow-y-auto px-3 py-4 sm:px-4"
      >
        <div
          className={cx(
            "mx-auto flex w-full max-w-3xl flex-col gap-4",
            centered && "min-h-full justify-center",
          )}
        >
          {loading ? (
            <div
              className="flex flex-col items-center justify-center gap-2 py-10 text-center"
              role="status"
              aria-live="polite"
            >
              <SpinnerGlyph size="lg" />
              <p className="text-body-regular text-text-tertiary">正在加载会话消息…</p>
            </div>
          ) : error ? (
            <div
              className="flex flex-col items-center justify-center gap-3 px-2 py-10 text-center"
              role="alert"
            >
              <RiErrorWarningLine className="size-8 text-status-rose-text" aria-hidden />
              <div className="text-body-medium text-text-primary">加载会话消息失败</div>
              <p className="max-w-md break-words text-body-regular text-text-tertiary">{error}</p>
              <Button
                size="small"
                variant="secondary"
                leadingIcon={RiRefreshLine}
                onClick={onRetry}
              >
                重试
              </Button>
            </div>
          ) : showWelcome ? (
            <WelcomePanel onPickPrompt={onPickPrompt} disabled={sending} />
          ) : (
            <>
              {messages.map((message, index) =>
                message.role === "user" ? (
                  <UserMessageBubble
                    key={`user-${String(message.id)}-${index}`}
                    content={message.content}
                    createdAt={message.created_at}
                  />
                ) : (
                  <AssistantMessageCard
                    key={`assistant-${String(message.id)}-${index}`}
                    message={message}
                  />
                ),
              )}
              {pendingUser ? <UserMessageBubble content={pendingUser} pending /> : null}
              {sending ? <ThinkingIndicator /> : null}
            </>
          )}
        </div>
      </div>
      <ScrollFade progress={progress} surfaceClassName="from-background-secondary-default" />
    </div>
  );
}

function WelcomePanel({
  onPickPrompt,
  disabled,
}: {
  onPickPrompt: (prompt: string) => void;
  disabled: boolean;
}) {
  return (
    <div className="flex flex-col items-center gap-4 px-2 py-6 text-center">
      <div className="flex size-12 items-center justify-center rounded-2xl bg-background-primary-default text-foreground-icon-secondary shadow-xs">
        <RiRobot2Line className="size-6" aria-hidden />
      </div>
      <div className="flex flex-col gap-1">
        <h3 className="text-title-3-semibold text-text-primary">开始与平台智能体对话</h3>
        <p className="mx-auto max-w-lg text-body-regular text-text-tertiary">
          平台智能体使用你的个人 API 并独立走账，可协助分析数据集、论文与实验记录。直接输入问题，或点击示例提示词填入输入框。
        </p>
      </div>
      <div className="flex max-w-2xl flex-wrap justify-center gap-2">
        {SAMPLE_PROMPTS.map((prompt) => (
          <Button
            key={prompt}
            variant="secondary"
            size="small"
            className="h-auto max-w-full whitespace-normal px-3 py-2 text-start"
            onClick={() => onPickPrompt(prompt)}
            disabled={disabled}
          >
            {prompt}
          </Button>
        ))}
      </div>
      <p className="text-caption-2-regular text-text-tertiary">
        点击示例只会填入输入框，不会自动发送或产生费用
      </p>
    </div>
  );
}

function UserMessageBubble({
  content,
  pending = false,
  createdAt,
}: {
  content: string;
  pending?: boolean;
  createdAt?: string | null;
}) {
  const time = createdAt ? formatChatTime(createdAt) : "";
  return (
    <div className="flex min-w-0 flex-col items-end gap-1">
      <div
        className={cx(
          "ms-auto max-w-[88%] rounded-2xl bg-background-primary-default px-3.5 py-2.5 text-start text-body-regular whitespace-pre-wrap break-words [overflow-wrap:anywhere] text-text-primary shadow-xs sm:max-w-[75%]",
          pending && "opacity-70",
        )}
      >
        {content}
      </div>
      {pending ? (
        <span className="pe-1 text-caption-2-regular text-text-tertiary">发送中…</span>
      ) : time && time !== "—" ? (
        <span className="pe-1 text-caption-2-regular text-text-tertiary">{time}</span>
      ) : null}
    </div>
  );
}

function AssistantMessageCard({ message }: { message: AgentChatMessage }) {
  const operations = Array.isArray(message.operations) ? message.operations : [];
  const usageLabel = messageUsageLabel(message.usage);
  const usageDetail = messageUsageDetail(message.usage);
  const time = message.created_at ? formatChatTime(message.created_at) : "";
  return (
    <div className="flex min-w-0 flex-col gap-1.5">
      <div className="flex flex-wrap items-center gap-1.5 px-1">
        <RiRobot2Line className="size-3.5 shrink-0 text-status-purple-text" aria-hidden />
        <span className="text-caption-1-medium text-text-secondary">平台智能体</span>
        {time && time !== "—" ? (
          <span className="text-caption-2-regular text-text-tertiary">{time}</span>
        ) : null}
      </div>
      <div className="min-w-0 max-w-full rounded-2xl bg-background-primary-default px-3.5 py-3 shadow-xs">
        <MessageContent content={message.content} />
        {operations.length > 0 ? (
          <div className="mt-2.5 flex flex-wrap gap-1.5">
            {operations.map((operation, index) => {
              const label = operationSummaryLabel(operation);
              if (!label) return null;
              return (
                <Chip
                  key={`${operation.tool || operation.action || "tool"}-${index}`}
                  color="neutral"
                  variant="caption"
                  className="max-w-full overflow-hidden"
                  title={label}
                >
                  <span className="block min-w-0 truncate">{label}</span>
                </Chip>
              );
            })}
          </div>
        ) : null}
        {usageLabel ? (
          <div
            className="mt-2.5 flex flex-wrap items-center gap-x-2 gap-y-1 border-t border-separator-border pt-2 text-caption-2-regular text-text-tertiary"
            title={usageDetail || undefined}
          >
            <RiSparklingLine className="size-3.5 shrink-0" aria-hidden />
            <span className="min-w-0 break-words">{usageLabel}</span>
          </div>
        ) : null}
      </div>
    </div>
  );
}

function MessageContent({ content }: { content: string }) {
  const parts = splitChatContent(content);
  if (parts.length === 0) {
    return (
      <div className="whitespace-pre-wrap break-words [overflow-wrap:anywhere] text-body-regular text-text-primary">
        （模型返回为空）
      </div>
    );
  }
  return (
    <div className="flex min-w-0 max-w-full flex-col gap-2 text-body-regular text-text-primary">
      {parts.map((part, index) =>
        part.type === "code" ? (
          <div
            key={index}
            className="min-w-0 max-w-full overflow-hidden rounded-xl border border-separator-border bg-background-tertiary-default"
          >
            {part.language ? (
              <div className="border-b border-separator-border px-3 py-1 text-caption-2-regular text-text-tertiary">
                {part.language}
              </div>
            ) : null}
            <pre className="max-w-full overflow-x-auto p-3 font-mono text-caption-1-regular text-text-primary">
              <code>{part.content}</code>
            </pre>
          </div>
        ) : (
          <div
            key={index}
            className="min-w-0 max-w-full whitespace-pre-wrap break-words [overflow-wrap:anywhere]"
          >
            {part.content}
          </div>
        ),
      )}
    </div>
  );
}

function ThinkingIndicator() {
  return (
    <div
      className="flex items-center gap-2 px-1 py-0.5 text-body-regular text-text-tertiary"
      role="status"
      aria-live="polite"
    >
      <SpinnerGlyph size="sm" />
      <span>思考中…</span>
    </div>
  );
}
