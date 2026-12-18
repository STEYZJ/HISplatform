import { useEffect, useState } from "react";
import {
  RiAddLine,
  RiCheckLine,
  RiDeleteBinLine,
  RiErrorWarningLine,
  RiFileCopyLine,
  RiKey2Line,
} from "@remixicon/react";
import { api, toast } from "@/lib/api";
import { Button } from "@/components/base/buttons/button";
import { Chip } from "@/components/base/badges/chip";
import { Input } from "@/components/base/input/input";
import { Select, SelectItem } from "@/components/base/select/select";
import { SectionHeader, Surface } from "@/src/components/ui";
import {
  formatTokenDate,
  formatTokenExpiry,
  tokenStatus,
  type TokenStatus,
} from "@/lib/visualization";
import type { ApiTokenCreatePayload, ApiTokenCreateResult, ApiTokenItem } from "@/types";

const EXPIRY_OPTIONS = [
  { id: "never", label: "永不过期" },
  { id: "30", label: "30 天" },
  { id: "90", label: "90 天" },
  { id: "365", label: "365 天" },
  { id: "custom", label: "自定义天数" },
];

const SCOPE_PRESETS = [
  { id: "read,write", label: "SDK / CLI（读写）" },
  { id: "read,write,agent", label: "外部 Agent 接入（读写 + 模型网关）" },
  { id: "read", label: "只读查询" },
];

const STATUS_META: Record<TokenStatus, { label: string; color: "lime" | "yellow" | "neutral" }> = {
  active: { label: "有效", color: "lime" },
  expired: { label: "已过期", color: "yellow" },
  revoked: { label: "已撤销", color: "neutral" },
};

export function ApiTokensPanel() {
  const [tokens, setTokens] = useState<ApiTokenItem[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [name, setName] = useState("");
  const [scopePreset, setScopePreset] = useState("read,write");
  const [expiry, setExpiry] = useState("never");
  const [customDays, setCustomDays] = useState("30");
  const [creating, setCreating] = useState(false);
  const [created, setCreated] = useState<ApiTokenCreateResult | null>(null);
  const [revokingId, setRevokingId] = useState<number | null>(null);

  const reload = async () => {
    setLoading(true);
    setError(null);
    try {
      const result = await api.authTokens();
      setTokens(result.items ?? []);
    } catch (err) {
      const message = err instanceof Error ? err.message : String(err);
      setError(message);
      toast.error(`加载 API Token 失败：${message}`);
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    let active = true;
    api.authTokens()
      .then((result) => {
        if (!active) return;
        setTokens(result.items ?? []);
        setError(null);
      })
      .catch((err) => {
        if (!active) return;
        const message = err instanceof Error ? err.message : String(err);
        setError(message);
        toast.error(`加载 API Token 失败：${message}`);
      })
      .finally(() => {
        if (active) setLoading(false);
      });
    return () => {
      active = false;
    };
  }, []);

  const copyText = async (text: string, label: string) => {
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

  const createToken = async () => {
    if (creating) return;
    let expiresDays: number | null = null;
    if (expiry === "custom") {
      const raw = customDays.trim();
      const days = Number(raw);
      if (!/^\d+$/.test(raw) || !Number.isInteger(days) || days < 1 || days > 3650) {
        toast.error("有效期天数需为 1 到 3650 之间的整数");
        return;
      }
      expiresDays = days;
    } else if (expiry !== "never") {
      expiresDays = Number(expiry);
    }

    const payload: ApiTokenCreatePayload = {
      expires_days: expiresDays,
      scopes: scopePreset.split(","),
    };
    const trimmedName = name.trim();
    if (trimmedName) payload.name = trimmedName;

    setCreating(true);
    try {
      const result = await api.authCreateToken(payload);
      setCreated(result);
      setName("");
      setScopePreset("read,write");
      setExpiry("never");
      setCustomDays("30");
      toast.success("API Token 已创建");
      await reload();
    } catch (err) {
      toast.error(`创建失败：${err instanceof Error ? err.message : String(err)}`);
    } finally {
      setCreating(false);
    }
  };

  const revokeToken = async (token: ApiTokenItem) => {
    if (revokingId !== null) return;
    const label = token.name || token.token_prefix || `#${token.id}`;
    if (
      typeof window !== "undefined" &&
      !window.confirm(`撤销 API Token「${label}」？撤销后使用该 Token 的 SDK/CLI 将立即失效，且无法恢复。`)
    ) {
      return;
    }
    setRevokingId(token.id);
    try {
      await api.authRevokeToken(token.id);
      toast.success("API Token 已撤销");
      await reload();
    } catch (err) {
      toast.error(`撤销失败：${err instanceof Error ? err.message : String(err)}`);
    } finally {
      setRevokingId(null);
    }
  };

  const activeCount = tokens.filter((token) => tokenStatus(token) === "active").length;

  return (
    <Surface>
      <SectionHeader
        title={
          <span className="inline-flex items-center gap-2">
            <RiKey2Line className="size-5 text-accent-400" aria-hidden />
            API Token
          </span>
        }
        subtitle="API Token 可用于 SDK / CLI 自动化、外部 Agent MCP 工具与个人模型网关。请妥善保管，不要分享或提交到代码仓库。"
        actions={
          <Chip variant="caption" color="neutral">
            有效 {activeCount} / 共 {tokens.length}
          </Chip>
        }
      />

      {created && (
        <div className="mt-4 flex flex-col gap-3">
          <div className="flex items-start gap-2 rounded-xl bg-status-yellow-background px-3 py-2.5 text-status-yellow-text">
            <RiErrorWarningLine className="mt-0.5 size-4 shrink-0" aria-hidden />
            <div className="min-w-0 text-body-regular">
              <div className="text-body-medium">请立即保存 API Token</div>
              <p className="mt-0.5">
                完整 Token 只显示一次，请立即保存；关闭后将无法再次查看，如遗失请撤销后重新创建。
              </p>
            </div>
          </div>
          <div className="flex flex-col gap-2 sm:flex-row sm:items-center">
            <code className="min-w-0 flex-1 break-all rounded-lg bg-background-tertiary-default px-3 py-2 font-mono text-body-medium text-text-primary select-all">
              {created.token}
            </code>
            <Button
              size="small"
              variant="secondary"
              leadingIcon={RiFileCopyLine}
              onClick={() => void copyText(created.token, "Token")}
            >
              复制 Token
            </Button>
          </div>
          <div className="flex flex-wrap items-center gap-2">
            <Button size="small" leadingIcon={RiCheckLine} onClick={() => setCreated(null)}>
              我已保存
            </Button>
            <span className="text-caption-1-medium text-text-tertiary">
              {created.item.name || "API Token"} · {created.item.token_prefix}…
            </span>
          </div>
        </div>
      )}

      <form
        onSubmit={(event) => {
          event.preventDefault();
          void createToken();
        }}
        className="mt-4 flex flex-col gap-3 rounded-xl bg-background-primary-default p-3"
      >
        <div className="text-body-medium text-text-primary">新建 API Token</div>
        <div className="grid gap-3 sm:grid-cols-2">
          <Input
            label="名称（可选）"
            placeholder="例如：CLI 自动化 / 自装 Agent"
            value={name}
            onChange={setName}
            hint="便于在列表中区分用途。"
          />
          <Select
            label="权限范围"
            selectedKey={scopePreset}
            onSelectionChange={(key) => setScopePreset(String(key))}
          >
            {SCOPE_PRESETS.map((option) => (
              <SelectItem key={option.id} id={option.id}>
                {option.label}
              </SelectItem>
            ))}
          </Select>
          <Select
            label="有效期"
            selectedKey={expiry}
            onSelectionChange={(key) => setExpiry(String(key))}
          >
            {EXPIRY_OPTIONS.map((option) => (
              <SelectItem key={option.id} id={option.id}>
                {option.label}
              </SelectItem>
            ))}
          </Select>
        </div>
        <p className="text-caption-1-medium text-text-tertiary">
          外部 Agent（MCP 工具 + 个人模型网关）需要选择「外部 Agent 接入」，权限为
          read（读取平台）、write（创建/修改实验等）、agent（调用 /api/mcp 与模型网关）。
          只读 Token 即使选了 read 也不能写平台数据。
        </p>
        {expiry === "custom" && (
          <Input
            label="自定义天数"
            inputMode="numeric"
            placeholder="1-3650"
            className="sm:w-56"
            value={customDays}
            onChange={(value) => setCustomDays(value.replace(/\D/g, "").slice(0, 4))}
            hint="允许 1 到 3650 天。"
          />
        )}
        <div>
          <Button type="submit" leadingIcon={RiAddLine} disabled={creating}>
            {creating ? "创建中…" : "创建 Token"}
          </Button>
        </div>
      </form>

      <div className="mt-4 flex flex-col gap-2">
        <div className="text-body-medium text-text-primary">已有 Token</div>
        {loading && tokens.length === 0 ? (
          <div className="rounded-xl bg-background-primary-default/40 px-4 py-6 text-center text-body-regular text-text-tertiary">
            正在加载 API Token…
          </div>
        ) : error && tokens.length === 0 ? (
          <div className="flex flex-col items-center gap-3 rounded-xl bg-background-primary-default/40 px-4 py-6 text-center">
            <p className="text-body-regular text-text-secondary">加载 API Token 失败：{error}</p>
            <Button size="small" variant="secondary" onClick={() => void reload()}>
              重试
            </Button>
          </div>
        ) : tokens.length === 0 ? (
          <div className="rounded-xl bg-background-primary-default/40 px-4 py-6 text-center">
            <div className="text-body-medium text-text-primary">暂无 API Token</div>
            <p className="mt-1 text-body-regular text-text-tertiary">
              API Token 可用于 SDK / CLI 自动化访问平台，不建议分享给他人；在上方填写名称和有效期即可创建。
            </p>
          </div>
        ) : (
          tokens.map((token) => {
            const status = tokenStatus(token);
            const meta = STATUS_META[status];
            const displayName = token.name || "未命名 Token";
            return (
              <div
                key={token.id}
                className="flex flex-col gap-3 rounded-xl bg-background-primary-default p-3 sm:flex-row sm:items-center sm:justify-between"
              >
                <div className="min-w-0 flex-1">
                  <div className="flex flex-wrap items-center gap-2">
                    <span className="truncate text-body-medium text-text-primary" title={displayName}>
                      {displayName}
                    </span>
                    <Chip variant="bold" color={meta.color}>
                      {meta.label}
                    </Chip>
                  </div>
                  <div className="mt-1.5 flex flex-wrap items-center gap-x-3 gap-y-1 text-caption-1-medium text-text-tertiary">
                    <code
                      className="rounded bg-background-tertiary-default px-1.5 py-0.5 font-mono text-caption-1-medium text-text-secondary select-all"
                      title={token.token_prefix}
                    >
                      {token.token_prefix}…
                    </code>
                    <span>创建：{formatTokenDate(token.created_at)}</span>
                    <span>
                      最近使用：{token.last_used_at ? formatTokenDate(token.last_used_at) : "从未使用"}
                    </span>
                    <span>过期：{formatTokenExpiry(token.expires_at)}</span>
                  </div>
                  <div className="mt-1 text-caption-2-regular text-text-tertiary">
                    权限：{token.scopes || "—"}
                    {token.revoked_at ? ` · 撤销于 ${formatTokenDate(token.revoked_at)}` : ""}
                  </div>
                </div>
                <div className="flex shrink-0 items-center gap-2">
                  {status !== "revoked" && (
                    <Button
                      variant="secondary"
                      size="small"
                      leadingIcon={RiDeleteBinLine}
                      onClick={() => void revokeToken(token)}
                      disabled={revokingId !== null}
                    >
                      {revokingId === token.id ? "撤销中…" : "撤销"}
                    </Button>
                  )}
                </div>
              </div>
            );
          })
        )}
      </div>
    </Surface>
  );
}
