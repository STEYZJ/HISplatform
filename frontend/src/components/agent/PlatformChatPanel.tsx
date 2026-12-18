import { useEffect, useMemo, useRef, useState, type KeyboardEvent } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import {
  RiKey2Line,
  RiLockLine,
  RiRobot2Line,
  RiSendPlaneLine,
} from "@remixicon/react";
import { api, toast } from "@/lib/api";
import { useAuth } from "@/src/auth/AuthContext";
import {
  CHAT_INPUT_MAX_LENGTH,
  isSendDisabled,
  mergeChatMessages,
  sameChatId,
  sessionTitle,
} from "@/lib/agent-chat";
import { providerModelLabel } from "@/lib/llm";
import { cx } from "@/utils/cx";
import { Button } from "@/components/base/buttons/button";
import { Chip } from "@/components/base/badges/chip";
import { TextField } from "@/components/base/input/input";
import { AlertDialog } from "@/components/base/modal/modal";
import { TextareaBase } from "@/components/base/textarea/textarea";
import { Surface } from "@/src/components/ui";
import type {
  AgentChatMessage,
  AgentChatMessageList,
  AgentChatSession,
} from "@/types";
import { PlatformChatSessionList } from "./PlatformChatSessionList";
import { PlatformChatTranscript } from "./PlatformChatMessages";

const SESSIONS_QUERY_KEY = ["agent-chat", "sessions"] as const;

function messagesQueryKey(sessionId: AgentChatSession["id"]) {
  return ["agent-chat", "messages", sessionId] as const;
}

interface ChatSessionsResponse {
  items: AgentChatSession[];
  total: number;
}

export interface PlatformChatPanelProps {
  canEdit: boolean;
  /** `undefined` while the personal API config is still loading. */
  llmConfigured?: boolean;
  onConfigureApi: () => void;
}

export function PlatformChatPanel({ canEdit, llmConfigured, onConfigureApi }: PlatformChatPanelProps) {
  const queryClient = useQueryClient();
  const { user } = useAuth();
  const hasAccount = user?.id != null;
  // `undefined` means "not chosen yet" so the first session is selected once
  // the list arrives without a setState-in-effect round trip; `null` is an
  // explicit blank chat until the first message creates a session.
  const [selectedId, setSelectedId] = useState<AgentChatSession["id"] | null | undefined>(undefined);
  const [content, setContent] = useState("");
  const [sending, setSending] = useState(false);
  const [pendingUser, setPendingUser] = useState<string | null>(null);
  const [deleteTarget, setDeleteTarget] = useState<AgentChatSession | null>(null);
  const [deleting, setDeleting] = useState(false);
  const textareaRef = useRef<HTMLTextAreaElement>(null);

  const sessionsQuery = useQuery({
    queryKey: SESSIONS_QUERY_KEY,
    queryFn: () => api.agentChatSessions({ limit: 50, offset: 0 }),
    enabled: canEdit && hasAccount,
    retry: false,
    staleTime: 10_000,
  });

  const sessions = useMemo<AgentChatSession[]>(
    () => (Array.isArray(sessionsQuery.data?.items) ? sessionsQuery.data.items : []),
    [sessionsQuery.data],
  );

  const activeId: AgentChatSession["id"] | null =
    selectedId === undefined ? (sessions[0]?.id ?? null) : selectedId;

  const activeSession = useMemo(
    () =>
      activeId === null
        ? null
        : sessions.find((session) => sameChatId(session.id, activeId)) ?? null,
    [activeId, sessions],
  );

  const messagesQuery = useQuery({
    queryKey: ["agent-chat", "messages", activeId],
    queryFn: () => api.agentChatMessages(activeId as AgentChatSession["id"]),
    enabled: canEdit && hasAccount && activeId !== null,
    retry: false,
    staleTime: 10_000,
  });

  const messages = useMemo<AgentChatMessage[]>(
    () => (Array.isArray(messagesQuery.data?.items) ? messagesQuery.data.items : []),
    [messagesQuery.data],
  );

  const messagesError = messagesQuery.isError
    ? (messagesQuery.error as Error | null)?.message || "加载会话消息失败"
    : null;

  useEffect(() => {
    if (!messagesError) return;
    toast.error(`加载会话消息失败：${messagesError}`);
  }, [messagesError]);

  const upsertSessionCache = (session: AgentChatSession) => {
    queryClient.setQueryData<ChatSessionsResponse>(SESSIONS_QUERY_KEY, (prev) => {
      const items = prev?.items ?? [];
      const exists = items.some((item) => sameChatId(item.id, session.id));
      const nextItems = exists
        ? items.map((item) => (sameChatId(item.id, session.id) ? { ...item, ...session } : item))
        : [session, ...items];
      return {
        items: nextItems,
        total: prev ? (exists ? prev.total : prev.total + 1) : nextItems.length,
      };
    });
  };

  if (!canEdit) {
    return (
      <Surface className="flex flex-col gap-3">
        <div className="flex items-start gap-2">
          <RiLockLine
            className="mt-0.5 size-5 shrink-0 text-foreground-icon-secondary"
            aria-hidden
          />
          <div className="min-w-0">
            <div className="text-body-medium text-text-primary">需要编辑权限</div>
            <p className="mt-1 text-body-regular text-text-tertiary">
              平台智能体仅对编辑者（管理员、研究员）开放。当前账号是只读角色，请联系管理员提升权限。
            </p>
          </div>
        </div>
      </Surface>
    );
  }

  if (!hasAccount) {
    return (
      <Surface className="flex flex-col gap-3">
        <div className="flex items-start gap-2">
          <RiLockLine
            className="mt-0.5 size-5 shrink-0 text-foreground-icon-secondary"
            aria-hidden
          />
          <div className="min-w-0">
            <div className="text-body-medium text-text-primary">需要登录多用户账号</div>
            <p className="mt-1 text-body-regular text-text-tertiary">
              当前是本地免登录演示模式（HISPLATFORM_AUTH_DISABLED 或本地用户无账号 ID），
              平台智能体与个人 API 走账需要登录独立用户账号后使用。
            </p>
          </div>
        </div>
      </Surface>
    );
  }

  const waitingForSessions = sessionsQuery.isLoading && selectedId === undefined;
  const messagesLoading = messagesQuery.isLoading || waitingForSessions;
  const configured = llmConfigured !== false;
  const sendDisabled = isSendDisabled(content, { sending, configured }) || messagesLoading;

  const send = async () => {
    if (sending || messagesLoading) return;
    if (content.length > CHAT_INPUT_MAX_LENGTH) {
      toast(`消息长度不能超过 ${CHAT_INPUT_MAX_LENGTH} 个字符`);
      return;
    }
    const text = content.trim();
    if (!text) return;
    if (llmConfigured === false) {
      toast("请先在「个人 API 与走账」配置个人 API");
      return;
    }

    setSending(true);
    setPendingUser(text);
    let sessionId = activeId;
    let createdSession: AgentChatSession | null = null;
    try {
      if (sessionId === null) {
        const created = await api.agentChatCreateSession(sessionTitle(text, 40));
        createdSession = created;
        sessionId = created.id;
        upsertSessionCache(created);
        queryClient.setQueryData<AgentChatMessageList>(messagesQueryKey(created.id), {
          session: created,
          items: [],
        });
        setSelectedId(created.id);
      }
      if (sessionId === null) return;
      const activeSessionId: AgentChatSession["id"] = sessionId;

      const response = await api.agentChatSend(activeSessionId, text);
      const reply =
        response.reply && !response.reply.usage && response.usage
          ? { ...response.reply, usage: response.usage }
          : response.reply;
      const incoming: AgentChatMessage[] = [];
      if (response.user_message) incoming.push(response.user_message);
      if (reply) incoming.push(reply);

      const key = messagesQueryKey(activeSessionId);
      queryClient.setQueryData<AgentChatMessageList>(key, (prev) => {
        const fallbackSession =
          createdSession
          ?? prev?.session
          ?? { id: activeSessionId, title: sessionTitle(text, 40) };
        return {
          session: response.session ?? prev?.session ?? fallbackSession,
          items: mergeChatMessages(prev?.items ?? [], incoming),
        };
      });
      void queryClient.invalidateQueries({ queryKey: key });

      if (response.session) {
        upsertSessionCache(response.session);
      } else if (createdSession) {
        upsertSessionCache({ ...createdSession, message_count: incoming.length });
      }
      setContent("");
      setPendingUser(null);
      void sessionsQuery.refetch();
    } catch (error) {
      const message = (error as Error).message || "发送失败，请稍后重试";
      toast.error(`发送失败：${message}`);
      setPendingUser(null);
      if (createdSession) void sessionsQuery.refetch();
      window.setTimeout(() => textareaRef.current?.focus(), 0);
    } finally {
      setSending(false);
    }
  };

  const handleComposerKeyDown = (event: KeyboardEvent<HTMLTextAreaElement>) => {
    if (event.key !== "Enter" || event.shiftKey) return;
    if (event.nativeEvent.isComposing || event.keyCode === 229) return;
    event.preventDefault();
    void send();
  };

  const applyPrompt = (prompt: string) => {
    if (sending) return;
    const next = prompt.slice(0, CHAT_INPUT_MAX_LENGTH);
    setContent(next);
    window.setTimeout(() => {
      const node = textareaRef.current;
      if (!node) return;
      node.focus();
      node.setSelectionRange(next.length, next.length);
    }, 0);
  };

  const startNewChat = () => {
    if (sending || deleting) return;
    setSelectedId(null);
    setContent("");
    window.setTimeout(() => textareaRef.current?.focus(), 0);
  };

  const selectSession = (sessionId: AgentChatSession["id"]) => {
    if (sending || deleting || sameChatId(sessionId, activeId)) return;
    setSelectedId(sessionId);
    setContent("");
  };

  const requestDelete = (session: AgentChatSession) => {
    if (sending || deleting) return;
    setDeleteTarget(session);
  };

  const confirmDelete = async () => {
    if (!deleteTarget || deleting) return;
    const target = deleteTarget;
    setDeleting(true);
    try {
      await api.agentChatDeleteSession(target.id);
      queryClient.setQueryData<ChatSessionsResponse>(SESSIONS_QUERY_KEY, (prev) =>
        prev
          ? {
              items: prev.items.filter((item) => !sameChatId(item.id, target.id)),
              total: Math.max(0, prev.total - 1),
            }
          : prev,
      );
      queryClient.removeQueries({ queryKey: messagesQueryKey(target.id), exact: true });
      toast("会话已删除");
      setDeleteTarget(null);
      if (sameChatId(activeId, target.id)) {
        const remaining = sessions.filter((item) => !sameChatId(item.id, target.id));
        setSelectedId(remaining.length > 0 ? remaining[0].id : null);
        setContent("");
      }
      void sessionsQuery.refetch();
    } catch (error) {
      toast.error(`删除会话失败：${(error as Error).message}`);
      throw error;
    } finally {
      setDeleting(false);
    }
  };

  const modelLabel = activeSession
    ? providerModelLabel(activeSession.provider, activeSession.model)
    : "";

  return (
    <>
      <div className="flex flex-col gap-3 lg:h-[calc(100dvh-260px)] lg:min-h-[600px] lg:flex-row">
        <PlatformChatSessionList
          sessions={sessions}
          activeId={activeId}
          loading={sessionsQuery.isLoading}
          error={
            sessionsQuery.isError
              ? (sessionsQuery.error as Error | null)?.message || "加载会话失败"
              : null
          }
          disabled={sending || deleting}
          onSelect={selectSession}
          onDelete={requestDelete}
          onNew={startNewChat}
          onRetry={() => void sessionsQuery.refetch()}
        />

        <Surface className="flex h-[70dvh] min-h-[520px] min-w-0 flex-1 flex-col overflow-hidden p-0 lg:h-full lg:min-h-0">
          <div className="flex shrink-0 flex-wrap items-center justify-between gap-2 border-b border-separator-border px-4 py-3">
            <div className="flex min-w-0 flex-wrap items-center gap-2">
              <RiRobot2Line
                className="size-4 shrink-0 text-status-purple-text"
                aria-hidden
              />
              <h2 className="min-w-0 truncate text-body-medium text-text-primary">
                {activeSession ? sessionTitle(activeSession.title) : "平台智能体"}
              </h2>
              {modelLabel && modelLabel !== "—" ? (
                <Chip
                  color="neutral"
                  variant="caption"
                  className="max-w-full overflow-hidden"
                  title={modelLabel}
                >
                  <span className="block min-w-0 truncate">{modelLabel}</span>
                </Chip>
              ) : null}
            </div>
            <span className="text-caption-2-regular text-text-tertiary">
              使用个人 API · 费用独立计入个人账本
            </span>
          </div>

          {llmConfigured === false ? (
            <div className="flex shrink-0 flex-wrap items-center justify-between gap-2 border-b border-separator-border bg-status-yellow-background px-4 py-2.5">
              <div className="flex min-w-0 items-start gap-2">
                <RiKey2Line
                  className="mt-0.5 size-4 shrink-0 text-status-yellow-text"
                  aria-hidden
                />
                <p className="text-caption-1-medium text-status-yellow-text">
                  平台智能体使用你的个人 API，费用独立计入个人账本；可在「个人 API 与走账」配置/测试连接。
                </p>
              </div>
              <Button size="small" variant="secondary" onClick={onConfigureApi}>
                去配置个人 API
              </Button>
            </div>
          ) : null}

          <PlatformChatTranscript
            activeId={activeId}
            messages={messages}
            loading={messagesLoading}
            error={messagesError}
            sending={sending}
            pendingUser={pendingUser}
            onPickPrompt={applyPrompt}
            onRetry={() => void messagesQuery.refetch()}
          />

          <div className="shrink-0 border-t border-separator-border p-3">
            <div className="flex flex-col gap-2">
              <div className="flex items-end gap-2">
                <TextField
                  value={content}
                  onChange={(value) => setContent(value.slice(0, CHAT_INPUT_MAX_LENGTH))}
                  isDisabled={sending}
                  aria-label="消息输入"
                  className="min-w-0 flex-1"
                >
                  <TextareaBase
                    ref={textareaRef}
                    rows={1}
                    autoResize
                    maxRows={8}
                    maxLength={CHAT_INPUT_MAX_LENGTH}
                    placeholder={
                      configured
                        ? "输入消息，Enter 发送，Shift+Enter 换行"
                        : "请先配置个人 API 后再发送消息"
                    }
                    onKeyDown={handleComposerKeyDown}
                  />
                </TextField>
                <Button
                  className="shrink-0"
                  leadingIcon={RiSendPlaneLine}
                  onClick={() => void send()}
                  disabled={sendDisabled}
                  title={
                    configured ? undefined : "请先在「个人 API 与走账」配置个人 API"
                  }
                >
                  {sending ? "发送中…" : "发送"}
                </Button>
              </div>
              <div className="flex flex-wrap items-center justify-between gap-2 px-1 text-caption-2-regular text-text-tertiary">
                <span>
                  Enter 发送，Shift+Enter 换行 · 平台智能体使用你的个人 API，费用独立计入个人账本
                </span>
                <span
                  className={cx(
                    "tabular-nums",
                    content.length > CHAT_INPUT_MAX_LENGTH && "text-text-error-primary",
                  )}
                >
                  {content.length}/{CHAT_INPUT_MAX_LENGTH}
                </span>
              </div>
            </div>
          </div>
        </Surface>
      </div>

      <AlertDialog
        isOpen={deleteTarget !== null}
        onOpenChange={(open) => {
          if (!open && !deleting) setDeleteTarget(null);
        }}
        title="删除会话"
        description={
          deleteTarget
            ? `确定删除会话「${sessionTitle(deleteTarget.title)}」吗？删除后消息记录不可恢复。`
            : ""
        }
        confirmLabel="删除会话"
        pendingLabel="删除中…"
        onConfirm={confirmDelete}
      />
    </>
  );
}
