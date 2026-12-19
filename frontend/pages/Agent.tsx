import { useCallback, useEffect, useRef, useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { useSearchParams } from "react-router-dom";
import {
  RiExternalLinkLine,
  RiKey2Line,
  RiPlayCircleLine,
  RiRefreshLine,
  RiRobot2Line,
  RiSettings3Line,
} from "@remixicon/react";
import { api, toast } from "@/lib/api";
import { AppFrame } from "@/src/layout/AppFrame";
import { useAuth } from "@/src/auth/AuthContext";
import { Button, ButtonLink } from "@/components/base/buttons/button";
import { Chip } from "@/components/base/badges/chip";
import { SegmentedControl, SegmentedControlItem } from "@/components/base/segmented-control/segmented-control";
import { EmptyState, ErrorState, Surface } from "@/src/components/ui";
import { AgentApiWorkspace } from "@/src/components/agent/AgentApiWorkspace";
import { ExternalAgentPanel } from "@/src/components/agent/ExternalAgentPanel";
import { PlatformChatPanel } from "@/src/components/agent/PlatformChatPanel";

const FRAME_HEIGHT = "h-[calc(100dvh-215px)] min-h-[640px]";
const AGENT_SECTIONS = ["agent", "external", "orca", "api"] as const;
type AgentSection = (typeof AGENT_SECTIONS)[number];

function parseAgentSection(value: string | null): AgentSection {
  const tab = (value || "").toLowerCase();
  return (AGENT_SECTIONS as readonly string[]).includes(tab) ? (tab as AgentSection) : "agent";
}

export default function AgentPage() {
  const { canEdit, isAdmin, user } = useAuth();
  const [searchParams, setSearchParams] = useSearchParams();
  const section = parseAgentSection(searchParams.get("tab"));
  const setSection = (next: AgentSection) => {
    const nextParams = new URLSearchParams(searchParams);
    nextParams.set("tab", next);
    setSearchParams(nextParams, { replace: true });
  };
  const [busy, setBusy] = useState(false);
  const [overrideUrl, setOverrideUrl] = useState<string | null>(null);
  const [recovering, setRecovering] = useState(false);
  const [recoveryFailed, setRecoveryFailed] = useState(false);
  const iframeRef = useRef<HTMLIFrameElement>(null);
  const recoveryAttempts = useRef(0);
  const recoveringRef = useRef(false);
  const lastRecoveryAt = useRef(0);

  const llmConfigQuery = useQuery({
    queryKey: ["agent-llm", "config"],
    queryFn: api.agentLlmConfig,
    enabled: canEdit && Boolean(user?.id),
    retry: false,
    staleTime: 30_000,
  });
  const llmConfig = llmConfigQuery.data;

  const externalConfigQuery = useQuery({
    queryKey: ["agent-external", "config"],
    queryFn: api.agentExternalConfig,
    enabled: canEdit && Boolean(user?.id),
    retry: false,
    staleTime: 30_000,
  });

  const statusQuery = useQuery({
    queryKey: ["orca-status"],
    queryFn: api.orcaStatus,
    enabled: isAdmin,
    retry: false,
    staleTime: 30_000,
    refetchOnWindowFocus: false,
    // Only poll while the platform-owned runtime is starting; never refresh
    // the embedded Orca page or the platform periodically after that.
    refetchInterval: (query) => {
      const phase = query.state.data?.lifecycle?.phase;
      return phase === "starting" || phase === "checking" ? 2000 : false;
    },
  });
  const status = statusQuery.data;

  const webQuery = useQuery({
    queryKey: ["orca-web", status?.ready, status?.worktree_id],
    queryFn: () => api.orcaWeb(),
    enabled: isAdmin && Boolean(status?.ready),
    // The pairing token is single-use, and on a non-secure origin Orca cannot
    // upgrade it to a persistent device key. Never keep it in the query cache:
    // every mount of this page must mint a fresh token.
    staleTime: 0,
    gcTime: 0,
    refetchOnMount: "always",
    refetchOnWindowFocus: false,
    retry: 0,
  });
  const web = webQuery.data;
  const activeUrl = overrideUrl || web?.url;

  const setup = async () => {
    setBusy(true);
    try {
      await api.orcaSetup();
      toast("已把当前仓库注册为 Orca 工作区");
      await statusQuery.refetch();
      await webQuery.refetch();
      setOverrideUrl(null);
    } catch (error) {
      toast(`接入失败：${(error as Error).message}`);
    } finally {
      setBusy(false);
    }
  };

  const startOrca = async () => {
    setBusy(true);
    try {
      const result = await api.orcaStart();
      if (!result.ok) toast("Orca 启动命令已执行，但运行时尚未就绪");
      await statusQuery.refetch();
      setOverrideUrl(null);
    } catch (error) {
      toast(`启动失败：${(error as Error).message}`);
    } finally {
      setBusy(false);
    }
  };

  const recover = useCallback(async (force = false) => {
    if (recoveringRef.current) return;
    const now = Date.now();
    if (!force && now - lastRecoveryAt.current < 5000) return;
    if (!force && recoveryAttempts.current >= 3) {
      setRecoveryFailed(true);
      return;
    }
    recoveringRef.current = true;
    lastRecoveryAt.current = now;
    recoveryAttempts.current += 1;
    setRecovering(true);
    try {
      const next = await api.orcaWeb();
      // Only drop Orca's saved environment, not the whole origin storage:
      // the iframe shares localStorage with the platform UI. Keeping the
      // device key lets a secure context reconnect without pairing again.
      try {
        iframeRef.current?.contentWindow?.localStorage.removeItem(
          "orca.web.runtimeEnvironment.v1",
        );
      } catch {
        // Storage can be unavailable; a fresh pairing link still works.
      }
      // The URL already contains a one-time token in its fragment. Do not
      // append cache-busting parameters: they become part of the pairing code
      // and make Orca reject every retry as malformed.
      setOverrideUrl(next.url);
      setRecoveryFailed(false);
    } catch (error) {
      toast(`Orca 重连失败：${(error as Error).message}`);
      setRecoveryFailed(true);
    } finally {
      recoveringRef.current = false;
      setRecovering(false);
    }
  }, []);

  useEffect(() => {
    if (!activeUrl || recoveryFailed) return;
    const timer = window.setInterval(() => {
      try {
        const text = iframeRef.current?.contentDocument?.body?.innerText || "";
        if (
          text.includes("Orca refused this browser")
          || text.includes("pairing link may have expired")
          || text.includes("Orca 拒绝了此浏览器")
          || text.includes("配对链接可能已过期")
          || text.includes("已重置连接")
          || text.includes("连接已重置")
          || text.includes("ERR_CONNECTION_RESET")
        ) {
          void recover();
        }
      } catch {
        // Cross-origin or not ready yet.
      }
    }, 2500);
    return () => window.clearInterval(timer);
  }, [activeUrl, recoveryFailed, recover]);

  const openExternal = async () => {
    try {
      // Always mint a new pairing token: the iframe's token is single-use and
      // opening the same URL in another tab would invalidate the iframe.
      const next = await api.orcaWeb();
      window.open(next.url, "_blank", "noopener,noreferrer");
    } catch (error) {
      toast(`打开 Orca 失败：${(error as Error).message}`);
    }
  };

  const refresh = () => {
    recoveryAttempts.current = 0;
    setRecoveryFailed(false);
    void recover(true);
  };

  const error = (statusQuery.error || webQuery.error) as Error | null;

  return (
    <AppFrame
      title="智能体"
      eyebrow={
        section === "agent"
          ? "平台智能体"
          : section === "external"
            ? "外部 Agent"
            : section === "api"
              ? "个人 API 与走账"
              : "Orca"
      }
      actions={section === "orca" && isAdmin && !statusQuery.isError ? (
        <>
          <Chip
            color={status?.ready ? "lime" : status?.installed ? "yellow" : "rose"}
            variant="caption"
          >
            {statusQuery.isLoading ? "检测 Orca…" : status?.ready ? "Orca 已连接" : status?.installed ? "Orca 未就绪" : "未安装 Orca"}
          </Chip>
          {status?.installed && (
            <Button
              size="small"
              variant="secondary"
              leadingIcon={RiRefreshLine}
              onClick={refresh}
              disabled={busy || webQuery.isFetching}
            >
              刷新
            </Button>
          )}
          {activeUrl && (
            <Button
              size="small"
              variant="secondary"
              leadingIcon={RiExternalLinkLine}
              onClick={openExternal}
            >
              新窗口打开
            </Button>
          )}
        </>
      ) : undefined}
    >
      <Surface className="flex flex-wrap items-center justify-between gap-3 p-3">
        <SegmentedControl
          aria-label="智能体功能区"
          selectedKeys={new Set([section])}
          onSelectionChange={(keys) => {
            const next = [...keys][0];
            if (typeof next !== "string" || !(AGENT_SECTIONS as readonly string[]).includes(next)) return;
            if (next === "orca" && !isAdmin) return;
            setSection(next as AgentSection);
          }}
        >
          <SegmentedControlItem id="agent">平台智能体</SegmentedControlItem>
          <SegmentedControlItem id="external">外部 Agent</SegmentedControlItem>
          {isAdmin && <SegmentedControlItem id="orca">Orca 智能体</SegmentedControlItem>}
          <SegmentedControlItem id="api">个人 API 与走账</SegmentedControlItem>
        </SegmentedControl>
        {canEdit && llmConfig && (
          <Chip color={llmConfig.configured ? "lime" : "yellow"} variant="caption">
            {llmConfig.configured ? "个人 API 已配置" : "个人 API 未配置"}
          </Chip>
        )}
      </Surface>

      {section === "agent" && (
        <PlatformChatPanel
          canEdit={canEdit}
          llmConfigured={llmConfig?.configured}
          onConfigureApi={() => setSection("api")}
        />
      )}

      {section === "external" && (
        <ExternalAgentPanel
          config={externalConfigQuery.data}
          loading={externalConfigQuery.isLoading}
          error={externalConfigQuery.isError ? (externalConfigQuery.error as Error).message : null}
          onConfigureApi={() => setSection("api")}
        />
      )}

      {section === "orca" && isAdmin && llmConfigQuery.isSuccess && llmConfig && !llmConfig.configured && (
        <Surface className="flex flex-wrap items-center justify-between gap-3 bg-status-yellow-background p-3">
          <div className="flex min-w-0 items-start gap-2">
            <RiKey2Line className="mt-0.5 size-4 shrink-0 text-status-yellow-text" />
            <p className="text-caption-1-medium text-status-yellow-text">
              尚未配置个人 API。配置后才能使用文献 AI、数据集诊断、模型诊断和实验分析，费用将独立计入你的个人账本。
              内嵌 Orca 是服务器共享运行时，其账号与模型计费独立于平台；如需用你自己的 Agent 与个人账本，请使用「外部 Agent」页签。
            </p>
          </div>
          <Button size="small" variant="secondary" onClick={() => setSection("api")}>
            去配置
          </Button>
        </Surface>
      )}

      {isAdmin && (
      <div className={section === "orca" ? "" : "hidden"} aria-hidden={section !== "orca"}>
      {statusQuery.isLoading ? (
        <Surface>
          <div className="flex flex-col items-center gap-2 py-20 text-center">
            <div className="text-body-large-medium text-text-primary">正在连接 Orca…</div>
            <p className="max-w-md text-body-regular text-text-tertiary">
              平台会读取本机 Orca 运行时状态，并加载 Orca 自带的完整 Web 客户端。
            </p>
          </div>
        </Surface>
      ) : statusQuery.isError ? (
        <Surface>
          <ErrorState
            title="读取 Orca 状态失败"
            error={statusQuery.error}
            onRetry={() => void statusQuery.refetch()}
          />
        </Surface>
      ) : !status?.installed ? (
        <EmptyState
          icon={<RiRobot2Line className="size-6" />}
          title="未检测到 Orca"
          description="智能体由 Orca 提供。先安装 Orca 桌面端（或把 orca 加入 PATH），然后回到本页重试。"
          action={(
            <div className="flex flex-wrap justify-center gap-2">
              <ButtonLink href="https://orca.dev/download" target="_blank" rel="noreferrer" leadingIcon={RiExternalLinkLine}>
                下载 Orca
              </ButtonLink>
              <Button variant="secondary" onClick={() => statusQuery.refetch()} leadingIcon={RiRefreshLine}>
                重新检测
              </Button>
            </div>
          )}
        />
      ) : !status.ready || (!web && webQuery.isError) ? (
        <Surface className="flex flex-col items-center gap-3 py-16 text-center">
          <RiRobot2Line className="size-10 text-status-yellow-text" />
          <div className="text-title-3-semibold text-text-primary">
            {status.detail || "Orca 尚未就绪"}
          </div>
          <p className="max-w-xl text-body-regular text-text-tertiary">
            {webQuery.error?.message || error?.message || "请先启动 Orca 并注册当前仓库"}
          </p>
          <div className="flex flex-wrap justify-center gap-2">
            {!status.ready && (
              <Button variant="secondary" leadingIcon={RiSettings3Line} onClick={setup} disabled={busy}>
                {busy ? "接入中…" : "接入当前仓库"}
              </Button>
            )}
            <Button variant="secondary" leadingIcon={RiPlayCircleLine} onClick={startOrca} disabled={busy}>
              {busy ? "启动中…" : "启动 Orca"}
            </Button>
            <Button variant="secondary" leadingIcon={RiRefreshLine} onClick={refresh} disabled={busy}>
              重试
            </Button>
            <ButtonLink href="https://orca.dev/download" target="_blank" rel="noreferrer" leadingIcon={RiExternalLinkLine}>
              下载 Orca
            </ButtonLink>
          </div>
        </Surface>
      ) : (
        <Surface className="overflow-hidden p-0">
          <div className="flex flex-wrap items-center justify-between gap-2 border-b border-separator-border px-4 py-2.5">
            <div className="flex min-w-0 items-center gap-2">
              <RiRobot2Line className="size-4 shrink-0 text-status-purple-text" />
              <span className="text-caption-1-medium text-text-primary">Orca Web 客户端</span>
              <span className="truncate text-caption-2-regular text-text-tertiary">
                {status.version ? `v${status.version}` : ""}
              </span>
            </div>
            <span className="text-caption-2-regular text-text-tertiary">
              会话、工具、终端、工作区和权限均由 Orca 管理
            </span>
          </div>
          {recoveryFailed && (
            <div className="flex items-center justify-between gap-2 border-b border-separator-border bg-status-rose-background px-4 py-2 text-caption-1-medium text-status-rose-text">
              <span>Orca 配对已失效，浏览器拒绝当前配对链接。</span>
              <Button size="small" variant="secondary" onClick={refresh} disabled={recovering}>重新连接</Button>
            </div>
          )}
          {activeUrl ? (
            <iframe
              key={activeUrl}
              ref={iframeRef}
              src={activeUrl}
              title="Orca Web"
              className={`${FRAME_HEIGHT} w-full border-0 bg-background-primary-default`}
              allow="clipboard-read; clipboard-write; fullscreen"
            />
          ) : (
            <div className={`${FRAME_HEIGHT} flex flex-col items-center justify-center gap-2 text-center`}>
              <div className="text-body-large-medium text-text-primary">正在加载 Orca Web…</div>
              <p className="text-body-regular text-text-tertiary">
                {webQuery.isError ? (webQuery.error as Error).message : "首次加载需要几秒"}
              </p>
            </div>
          )}
        </Surface>
      )}
      </div>
      )}
      {section === "api" && <AgentApiWorkspace />}

      {section === "orca" && !isAdmin && (
        <Surface>
          <EmptyState
            icon={<RiRobot2Line className="size-6" />}
            title="Orca 智能体仅对管理员开放"
            description="内嵌 Orca 可以运行终端并操作服务器工作区，因此只有管理员可以使用。请联系管理员调整角色，或使用「外部 Agent」页签接入你自己的 Agent。"
            action={<Button variant="secondary" onClick={() => setSection("agent")}>返回平台智能体</Button>}
          />
        </Surface>
      )}
    </AppFrame>
  );
}
