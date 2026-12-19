import { useMemo } from "react";
import {
  RiFileCopyLine,
  RiKey2Line,
  RiLinksLine,
  RiPlugLine,
  RiRobot2Line,
  RiTerminalBoxLine,
} from "@remixicon/react";
import { toast } from "@/lib/api";
import {
  buildGatewayEnvLines,
  buildMcpHttpConfig,
  buildMcpStdioConfig,
  externalAgentUrls,
} from "@/lib/external-agent";
import { useAuth } from "@/src/auth/AuthContext";
import { Button, ButtonLink } from "@/components/base/buttons/button";
import { Chip } from "@/components/base/badges/chip";
import { SectionHeader, Surface } from "@/src/components/ui";
import type { ExternalAgentConfig } from "@/types";

interface ExternalAgentPanelProps {
  config: ExternalAgentConfig | null | undefined;
  loading: boolean;
  error?: string | null;
  onConfigureApi: () => void;
}

function CodeBlock({
  code,
  label,
  onCopy,
}: {
  code: string;
  label: string;
  onCopy: (text: string, label: string) => void;
}) {
  return (
    <div className="relative overflow-hidden rounded-xl bg-background-primary-default">
      <div className="flex items-center justify-between gap-2 border-b border-border-secondary px-3 py-2">
        <span className="text-caption-1-medium text-text-tertiary">{label}</span>
        <Button
          size="small"
          variant="secondary"
          leadingIcon={RiFileCopyLine}
          onClick={() => onCopy(code, label)}
        >
          复制
        </Button>
      </div>
      <pre className="max-h-72 overflow-auto px-3 py-3 font-mono text-caption-1-medium leading-5 text-text-secondary whitespace-pre">
        {code}
      </pre>
    </div>
  );
}

function EndpointRow({ label, value }: { label: string; value: string }) {
  return (
    <div className="flex flex-wrap items-center gap-x-3 gap-y-1 rounded-xl bg-background-primary-default px-3 py-2">
      <span className="text-caption-1-medium text-text-tertiary">{label}</span>
      <code className="break-all font-mono text-body-medium text-text-primary select-all">
        {value}
      </code>
    </div>
  );
}

export function ExternalAgentPanel({
  config,
  loading,
  error,
  onConfigureApi,
}: ExternalAgentPanelProps) {
  const { canEdit, user } = useAuth();
  const origin = typeof window !== "undefined" ? window.location.origin : "";
  const urls = useMemo(() => externalAgentUrls(origin), [origin]);
  const mcpHttp = useMemo(() => buildMcpHttpConfig(origin), [origin]);
  const mcpStdio = useMemo(() => buildMcpStdioConfig(origin), [origin]);
  const gatewaySupported = Boolean(config?.gateway?.supported);
  const gatewayEnv = useMemo(
    () => buildGatewayEnvLines(origin, config?.model || ""),
    [origin, config?.model],
  );

  const copy = async (text: string, label: string) => {
    try {
      if (typeof navigator === "undefined" || !navigator.clipboard) {
        throw new Error("当前环境不支持剪贴板");
      }
      await navigator.clipboard.writeText(text);
      toast.success(`${label}已复制`);
    } catch {
      toast.error(`复制失败，请手动选择并复制${label}`);
    }
  };

  if (!canEdit) {
    return (
      <Surface className="flex flex-col gap-3">
        <div className="flex items-start gap-2">
          <RiRobot2Line className="mt-0.5 size-5 shrink-0 text-foreground-icon-secondary" />
          <div className="min-w-0">
            <div className="text-body-large-medium text-text-primary">需要编辑权限</div>
            <p className="mt-1 text-body-regular text-text-tertiary">
              外部 Agent 接入与个人模型网关仅对编辑者（管理员、研究员）开放。只读账号可以查看平台数据，但不能操作实验。
            </p>
          </div>
        </div>
      </Surface>
    );
  }

  if (user?.id == null) {
    return (
      <Surface className="flex flex-col gap-3">
        <div className="flex items-start gap-2">
          <RiRobot2Line className="mt-0.5 size-5 shrink-0 text-foreground-icon-secondary" />
          <div className="min-w-0">
            <div className="text-body-large-medium text-text-primary">需要登录多用户账号</div>
            <p className="mt-1 text-body-regular text-text-tertiary">
              当前是本地免登录模式，外部 Agent 需要使用个人 API Token 归属到具体用户；请先在登录页使用独立账号登录后再配置。
            </p>
          </div>
        </div>
      </Surface>
    );
  }

  return (
    <div className="flex flex-col gap-4">
      <Surface className="flex flex-col gap-3">
        <SectionHeader
          title={
            <span className="inline-flex items-center gap-2">
              <RiPlugLine className="size-5 text-accent-400" aria-hidden />
              外部 Agent 接入
            </span>
          }
          subtitle="在你自己电脑上安装 Orca、Claude Code、Codex、OpenCode 等 Agent，使用你的个人 API 走账，并通过平台工具操作 HISplatform。"
          actions={
            <Chip variant="caption" color={gatewaySupported ? "lime" : "yellow"}>
              {gatewaySupported ? "模型网关可用" : "模型网关未就绪"}
            </Chip>
          }
        />
        <div className="grid gap-2 text-body-regular text-text-secondary sm:grid-cols-3">
          <div className="rounded-xl bg-background-primary-default p-3">
            <div className="flex items-center gap-2 text-body-medium text-text-primary">
              <RiKey2Line className="size-4 text-accent-400" aria-hidden />
              1. 个人 Token
            </div>
            <p className="mt-1 text-caption-1-medium text-text-tertiary">
              在账户设置创建「外部 Agent 接入」Token（read / write / agent），以你的身份和角色受控访问平台。
            </p>
          </div>
          <div className="rounded-xl bg-background-primary-default p-3">
            <div className="flex items-center gap-2 text-body-medium text-text-primary">
              <RiLinksLine className="size-4 text-accent-400" aria-hidden />
              2. 连接 MCP 工具
            </div>
            <p className="mt-1 text-caption-1-medium text-text-tertiary">
              让 Agent 查询数据集/模型/实验、创建实验、发起 Sweep、查看基准、更新论文等。
            </p>
          </div>
          <div className="rounded-xl bg-background-primary-default p-3">
            <div className="flex items-center gap-2 text-body-medium text-text-primary">
              <RiTerminalBoxLine className="size-4 text-accent-400" aria-hidden />
              3. 可选模型网关
            </div>
            <p className="mt-1 text-caption-1-medium text-text-tertiary">
              OpenAI 兼容 Agent 可把模型地址指向平台，平台用你保存的个人 API Key 调用并记入个人账本/预算。
            </p>
          </div>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          <ButtonLink href="/account" size="small" leadingIcon={RiKey2Line}>
            前往账户设置创建 Token
          </ButtonLink>
          <Button
            size="small"
            variant="secondary"
            leadingIcon={RiRobot2Line}
            onClick={onConfigureApi}
          >
            管理个人 API 配置
          </Button>
        </div>
        <p className="text-caption-1-medium text-text-tertiary">
          说明：平台不要求在每个用户电脑上运行服务器端 Agent。Orca 等 Agent 装在你自己的电脑上，通过 HTTPS 访问平台即可；
          内嵌的 Orca 页签是管理员维护的共享运行时，与个人账本相互独立。
        </p>
      </Surface>

      <Surface className="flex flex-col gap-3">
        <SectionHeader
          title="1. 连接平台工具（MCP）"
          subtitle="支持 Streamable HTTP 的 Agent 直接配置 endpoint；仅支持 stdio 的客户端使用仓库内的桥接脚本（仅依赖 Python 标准库）。"
        />
        <EndpointRow label="MCP HTTP 地址" value={urls.mcp} />
        <div className="grid gap-3 lg:grid-cols-2">
          <div className="flex flex-col gap-2">
            <div className="text-body-medium text-text-primary">远程 HTTP 配置示例</div>
            <CodeBlock
              code={mcpHttp}
              label="mcpServers（HTTP 客户端，例如 Claude Code / OpenCode）"
              onCopy={copy}
            />
          </div>
          <div className="flex flex-col gap-2">
            <div className="text-body-medium text-text-primary">本地 stdio 桥接配置</div>
            <CodeBlock
              code={mcpStdio}
              label="mcpServers（仅 stdio 客户端；脚本位于仓库 sdk/hsi_mcp.py）"
              onCopy={copy}
            />
          </div>
        </div>
        <div className="rounded-xl bg-background-primary-default p-3 text-caption-1-medium text-text-tertiary">
          <div className="text-body-medium text-text-primary">全量功能覆盖</div>
          <p className="mt-1">
            提供 121 个语义化工具（输入 schema 由平台 OpenAPI 自动生成，覆盖数据集/划分/可视化、模型/模型资产、
            实验/推理/实验包/对比/基准、论文/知识/文件、系统/设置/用户/审计、个人 API/工作流/聊天/Orca 等全部领域），
            以及 list_platform_api_endpoints、describe_platform_api_operation、platform_api_request 3 个通用工具，
            可发现并调用任意 /api REST 接口（支持查询、JSON 与 Base64 multipart 文件上传）。
          </p>
          <p className="mt-1">
            所有调用都以 Token 所属用户的角色执行：viewer 只读；写操作需要 Token 含 write 权限；调用 MCP 需要
            agent 权限；管理员接口按角色鉴权并返回 403；请求会进入平台审计与限流。SSE 事件流、/api/files 大文件流
            与完整大实验包请使用 SDK/CLI 或 REST（MCP 的 download_run_bundle 仅导出轻量包，响应与上传有大小上限）。
          </p>
        </div>
      </Surface>

      <Surface className="flex flex-col gap-3">
        <SectionHeader
          title="2. 个人模型网关（OpenAI 兼容，可选）"
          subtitle="让 Agent 使用平台里保存的个人 API Key 并自动计入个人账本与月度预算；不配置网关时，Agent 也可以直接使用它自己的模型账号（费用由该账号承担）。"
          actions={
            config?.model ? (
              <Chip variant="caption" color="neutral">
                {config.provider_label || config.provider} · {config.model}
              </Chip>
            ) : undefined
          }
        />
        {loading ? (
          <div className="rounded-xl bg-background-primary-default px-3 py-4 text-body-regular text-text-tertiary">
            正在读取个人 API 与网关状态…
          </div>
        ) : error ? (
          <div className="rounded-xl bg-status-rose-background px-3 py-3 text-caption-1-medium text-status-rose-text">
            读取外部 Agent 配置失败：{error}
          </div>
        ) : gatewaySupported ? (
          <>
            <EndpointRow label="Base URL" value={urls.gatewayBase} />
            <EndpointRow label="模型名称" value={config?.model || "—"} />
            <CodeBlock
              code={gatewayEnv}
              label="OpenAI 兼容环境变量（API Key 填你的 hsi_pat_ 个人 Token，不是上游服务商 Key）"
              onCopy={copy}
            />
            <p className="text-caption-1-medium text-text-tertiary">
              网关会把请求转发到你在「个人 API 与走账」配置的服务商，模型名统一使用个人配置的模型；支持 tools /
              tool_choice 与 SSE 流式输出；每次成功/失败调用都会写入你的个人用量账本，并受月度预算限制。
            </p>
          </>
        ) : (
          <div className="flex flex-col gap-3 rounded-xl bg-status-yellow-background p-3 text-status-yellow-text sm:flex-row sm:items-center sm:justify-between">
            <div className="min-w-0 text-body-regular">
              <div className="text-body-medium">模型网关当前不可用</div>
              <p className="mt-1 text-caption-1-medium">
                {config?.gateway?.reason || "尚未配置个人 LLM API，或当前服务商不是 OpenAI 兼容接口。"}
              </p>
              <p className="mt-1 text-caption-1-medium">
                你仍然可以只接入 MCP 工具：让 Agent 使用自己的模型账号，平台只负责工具调用与权限控制。
              </p>
            </div>
            <Button size="small" variant="secondary" onClick={onConfigureApi}>
              去配置个人 API
            </Button>
          </div>
        )}
        <div className="rounded-xl bg-background-primary-default p-3 text-caption-1-medium text-text-tertiary">
          <div className="text-body-medium text-text-primary">边界与安全</div>
          <ul className="mt-1 list-inside list-disc space-y-1">
            <li>个人 Token 只显示一次；可随时在账户设置撤销，撤销后 Agent、SDK/CLI 与模型网关立即失效。</li>
            <li>网关只支持 OpenAI 兼容服务商（如 DeepSeek/OpenAI/Qwen/Moonshot/Zhipu/自定义 OpenAI 兼容网关）；Anthropic/Google 等协议请在 Agent 中使用自己的账号，或切换个人 API 服务商。</li>
            <li>网关不会把上游 API Key 返回给 Agent，日志与错误信息会脱敏；只记录用量与费用到你的个人账本。</li>
            <li>用户自装 Agent 在你自己设备上运行，请勿把 Token 写进代码仓库或公开配置。</li>
          </ul>
        </div>
      </Surface>
    </div>
  );
}
