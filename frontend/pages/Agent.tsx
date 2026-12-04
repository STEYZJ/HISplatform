import { useState } from "react";
import { useQuery } from "@tanstack/react-query";
import {
  RiExternalLinkLine,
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
import { EmptyState, Surface } from "@/src/components/ui";

const FRAME_HEIGHT = "h-[calc(100dvh-215px)] min-h-[640px]";

export default function AgentPage() {
  const { canEdit } = useAuth();
  const [busy, setBusy] = useState(false);

  const statusQuery = useQuery({
    queryKey: ["orca-status"],
    queryFn: api.orcaStatus,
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
    enabled: Boolean(status?.ready),
    staleTime: 10 * 60_000,
    refetchOnWindowFocus: false,
    retry: 0,
  });
  const web = webQuery.data;

  const setup = async () => {
    setBusy(true);
    try {
      await api.orcaSetup();
      toast("已把当前仓库注册为 Orca 工作区");
      await statusQuery.refetch();
      await webQuery.refetch();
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
    } catch (error) {
      toast(`启动失败：${(error as Error).message}`);
    } finally {
      setBusy(false);
    }
  };

  const refresh = () => {
    // A full reload gives Orca a fresh pairing session; remounting only the
    // iframe reuses the client-side device state and fails authorization.
    window.location.reload();
  };

  const error = (statusQuery.error || webQuery.error) as Error | null;

  return (
    <AppFrame
      title="智能体"
      eyebrow="Orca"
      actions={(
        <>
          <Chip
            color={status?.ready ? "lime" : status?.installed ? "yellow" : "rose"}
            variant="caption"
          >
            {status?.ready ? "Orca 已连接" : status?.installed ? "Orca 未就绪" : "未安装 Orca"}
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
          {web?.url && (
            <ButtonLink
              size="small"
              variant="secondary"
              href={web.url}
              target="_blank"
              rel="noreferrer"
              leadingIcon={RiExternalLinkLine}
            >
              新窗口打开
            </ButtonLink>
          )}
        </>
      )}
    >
      {statusQuery.isLoading ? (
        <Surface>
          <div className="flex flex-col items-center gap-2 py-20 text-center">
            <div className="text-body-large-medium text-text-primary">正在连接 Orca…</div>
            <p className="max-w-md text-body-regular text-text-tertiary">
              平台会读取本机 Orca 运行时状态，并加载 Orca 自带的完整 Web 客户端。
            </p>
          </div>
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
          <div className="flex flex-wrap items-center justify-between gap-2 border-b border-border-secondary px-4 py-2.5">
            <div className="flex min-w-0 items-center gap-2">
              <RiRobot2Line className="size-4 shrink-0 text-status-purple-text" />
              <span className="text-caption-1-medium text-text-primary">Orca Web 客户端</span>
              <span className="truncate text-caption-2-regular text-text-tertiary">
                {status.version ? `v${status.version}` : ""}
                {status.workspace ? ` · ${status.workspace}` : ""}
                {status.agents.length ? ` · ${status.agents.map((item) => item.name).join(" / ")}` : ""}
              </span>
            </div>
            <span className="text-caption-2-regular text-text-tertiary">
              会话、工具、终端、工作区和权限均由 Orca 管理
            </span>
          </div>
          {web?.url ? (
            <iframe
              src={web.url}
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

      {!canEdit && (
        <Surface>
          <p className="text-caption-1-medium text-text-tertiary">
            当前账号是只读角色，不能使用 Orca 智能体。请联系管理员提升权限。
          </p>
        </Surface>
      )}
    </AppFrame>
  );
}
