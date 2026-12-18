import { useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import {
  RiCheckLine,
  RiDeleteBinLine,
  RiErrorWarningLine,
  RiKey2Line,
  RiPlugLine,
  RiRefreshLine,
  RiSaveLine,
} from "@remixicon/react";
import { api, toast } from "@/lib/api";
import { formatDate } from "@/lib/format";
import { formatLlmCost, formatLlmTokens, providerModelLabel } from "@/lib/llm";
import { Button } from "@/components/base/buttons/button";
import { Chip } from "@/components/base/badges/chip";
import { Input } from "@/components/base/input/input";
import { AlertDialog } from "@/components/base/modal/modal";
import { Select, SelectItem } from "@/components/base/select/select";
import { Switch } from "@/components/base/switch/switch";
import { SectionHeader, Surface } from "@/src/components/ui";
import type { LLMConfig, LLMConfigTestResult, LLMConfigUpdate } from "@/types";

function isPermissionError(message: string) {
  return /权限|403|只读|禁止|forbidden/i.test(message);
}

export function LlmConfigPanel() {
  const queryClient = useQueryClient();
  const configQuery = useQuery({
    queryKey: ["agent-llm", "config"],
    queryFn: api.agentLlmConfig,
    retry: false,
    staleTime: 30_000,
  });
  const config = configQuery.data;

  const [provider, setProvider] = useState("");
  const [baseUrl, setBaseUrl] = useState("");
  const [model, setModel] = useState("");
  const [apiKey, setApiKey] = useState("");
  const [currency, setCurrency] = useState("CNY");
  const [inputPrice, setInputPrice] = useState("0");
  const [outputPrice, setOutputPrice] = useState("0");
  const [monthlyBudget, setMonthlyBudget] = useState("0");
  const [enabled, setEnabled] = useState(true);
  const [syncedConfig, setSyncedConfig] = useState<LLMConfig | null>(null);
  const [busy, setBusy] = useState<"save" | "test" | null>(null);
  const [testResult, setTestResult] = useState<LLMConfigTestResult | null>(null);
  const [deleteOpen, setDeleteOpen] = useState(false);

  if (config && syncedConfig !== config) {
    setSyncedConfig(config);
    const providers = config.providers || [];
    const configured = config.configured;
    const matchedPreset = configured ? providers.find((item) => item.id === config.provider) : undefined;
    const preset = matchedPreset || providers[0];
    const nextProvider = matchedPreset?.id || preset?.id || "";
    const nextModel = (configured && config.model) || preset?.default_models?.[0] || "";
    const suggested = preset?.suggested_prices?.[nextModel];
    setProvider(nextProvider);
    setBaseUrl((configured && config.base_url) || preset?.default_base_url || "");
    setModel(nextModel);
    setApiKey("");
    setCurrency((configured && config.currency) || preset?.currency || "CNY");
    setInputPrice(String(configured ? config.input_price_per_million ?? suggested?.input ?? 0 : suggested?.input ?? 0));
    setOutputPrice(String(configured ? config.output_price_per_million ?? suggested?.output ?? 0 : suggested?.output ?? 0));
    setMonthlyBudget(String(config.monthly_budget ?? 0));
    setEnabled(configured ? config.enabled ?? true : true);
    setTestResult(null);
  }

  if (configQuery.isLoading) {
    return (
      <Surface>
        <SectionHeader
          title={<span className="inline-flex items-center gap-2"><RiKey2Line className="size-5 text-accent-400" />个人 API 配置</span>}
          subtitle="正在读取个人 API 配置…"
        />
        <div className="py-10 text-center text-body-regular text-text-tertiary">正在读取个人 API 配置…</div>
      </Surface>
    );
  }

  if (configQuery.isError || !config) {
    const message = (configQuery.error as Error | null)?.message || "请稍后重试";
    const permissionDenied = isPermissionError(message);
    return (
      <Surface className="flex flex-col gap-3">
        <SectionHeader
          title={<span className="inline-flex items-center gap-2"><RiKey2Line className="size-5 text-accent-400" />个人 API 配置</span>}
          subtitle="每个用户使用自己的模型 API，调用费用独立计入个人账本。"
        />
        <div className="flex items-start gap-2 rounded-xl bg-background-primary-default p-3">
          <RiErrorWarningLine className="mt-0.5 size-4 shrink-0 text-status-rose-text" />
          <div className="min-w-0">
            <div className="text-body-medium text-text-primary">
              {permissionDenied ? "当前账号无权配置个人 API" : "读取个人 API 配置失败"}
            </div>
            <p className="mt-1 text-caption-1-medium text-text-tertiary">
              {permissionDenied
                ? `个人 API 配置仅对编辑者可用。${message}`
                : message}
            </p>
          </div>
        </div>
        <div>
          <Button size="small" variant="secondary" leadingIcon={RiRefreshLine} onClick={() => void configQuery.refetch()}>
            重新加载
          </Button>
        </div>
      </Surface>
    );
  }

  const providers = config.providers || [];
  const activePreset = providers.find((item) => item.id === provider) || providers.find((item) => item.id === config.provider);

  const handleProviderChange = (nextProvider: string) => {
    setProvider(nextProvider);
    setTestResult(null);
    setApiKey("");
    const preset = providers.find((item) => item.id === nextProvider);
    if (!preset) return;
    setBaseUrl(preset.default_base_url || "");
    setCurrency(preset.currency || "CNY");
    const nextModel = preset.default_models?.[0] || "";
    setModel(nextModel);
    const price = nextModel ? preset.suggested_prices?.[nextModel] : undefined;
    setInputPrice(String(price?.input ?? 0));
    setOutputPrice(String(price?.output ?? 0));
  };

  const applyDefaultModel = (nextModel: string) => {
    setModel(nextModel);
    setTestResult(null);
    const price = activePreset?.suggested_prices?.[nextModel];
    if (price) {
      setInputPrice(String(price.input ?? 0));
      setOutputPrice(String(price.output ?? 0));
    }
  };

  const invalidateAll = () => Promise.all([
    queryClient.invalidateQueries({ queryKey: ["agent-llm", "config"] }),
    queryClient.invalidateQueries({ queryKey: ["agent-llm", "usage"] }),
    queryClient.invalidateQueries({ queryKey: ["agent-llm", "billing"] }),
  ]);

  const save = async () => {
    const trimmedModel = model.trim();
    if (!provider) {
      toast("请选择服务商");
      return;
    }
    if (!trimmedModel) {
      toast("请填写模型名称");
      return;
    }
    if (!config.has_api_key && !apiKey.trim()) {
      toast("请填写 API Key");
      return;
    }
    if (activePreset?.requires_base_url && !baseUrl.trim()) {
      toast("请填写 API Base URL");
      return;
    }
    const inputPriceValue = inputPrice.trim() === "" ? 0 : Number(inputPrice);
    const outputPriceValue = outputPrice.trim() === "" ? 0 : Number(outputPrice);
    const budgetValue = monthlyBudget.trim() === "" ? 0 : Number(monthlyBudget);
    if (!Number.isFinite(inputPriceValue) || inputPriceValue < 0) {
      toast("输入参考价需为非负数字");
      return;
    }
    if (!Number.isFinite(outputPriceValue) || outputPriceValue < 0) {
      toast("输出参考价需为非负数字");
      return;
    }
    if (!Number.isFinite(budgetValue) || budgetValue < 0) {
      toast("月度预算需为非负数字（0 表示不限）");
      return;
    }
    const payload: LLMConfigUpdate = {
      provider,
      base_url: baseUrl.trim(),
      model: trimmedModel,
      currency: (currency.trim() || activePreset?.currency || "CNY").toUpperCase(),
      input_price_per_million: inputPriceValue,
      output_price_per_million: outputPriceValue,
      monthly_budget: budgetValue,
      enabled,
    };
    const trimmedKey = apiKey.trim();
    if (!trimmedKey && config.has_api_key) {
      const targetChanged =
        provider !== config.provider
        || baseUrl.trim().replace(/\/+$/, "") !== (config.base_url || "").trim().replace(/\/+$/, "");
      if (targetChanged) {
        toast("切换模型服务商或 Base URL 后必须重新填写 API Key");
        return;
      }
    }
    if (trimmedKey) payload.api_key = trimmedKey;

    setBusy("save");
    try {
      const updated = await api.updateAgentLlmConfig(payload);
      queryClient.setQueryData(["agent-llm", "config"], updated);
      setApiKey("");
      setTestResult(null);
      toast("个人 API 配置已保存");
      await invalidateAll();
    } catch (error) {
      toast.error(`保存失败：${(error as Error).message}`);
    } finally {
      setBusy(null);
    }
  };

  const testConnection = async () => {
    if (!config.configured) {
      toast("请先保存个人 API 配置后再测试连接");
      return;
    }
    setBusy("test");
    try {
      const result = await api.testAgentLlmConfig();
      setTestResult(result);
      toast(`连接成功：${providerModelLabel(result.provider, result.model)} · ${result.latency_ms} ms`);
      await Promise.all([
        queryClient.invalidateQueries({ queryKey: ["agent-llm", "usage"] }),
        queryClient.invalidateQueries({ queryKey: ["agent-llm", "billing"] }),
      ]);
    } catch (error) {
      toast.error(`连接测试失败：${(error as Error).message}`);
    } finally {
      setBusy(null);
    }
  };

  const deleteConfig = async () => {
    try {
      await api.deleteAgentLlmConfig();
      toast("个人 API 配置已删除");
      setDeleteOpen(false);
      await invalidateAll();
    } catch (error) {
      toast.error(`删除失败：${(error as Error).message}`);
      throw error;
    }
  };

  return (
    <>
      <Surface className="flex flex-col gap-4">
        <SectionHeader
          title={<span className="inline-flex items-center gap-2"><RiKey2Line className="size-5 text-accent-400" />个人 API 配置</span>}
          subtitle="每个用户使用自己的模型 API，调用费用独立计入个人账本。"
          actions={(
            <div className="flex flex-wrap items-center gap-2">
              <Chip color={config.configured ? "lime" : "yellow"} variant="caption">
                {config.configured ? "已配置" : "未配置"}
              </Chip>
              {config.configured && !config.enabled && (
                <Chip color="neutral" variant="caption">已停用</Chip>
              )}
            </div>
          )}
        />

        {config.configured ? (
          <div className="flex flex-wrap items-center gap-x-4 gap-y-1.5 rounded-xl bg-background-primary-default px-3 py-2.5 text-caption-1-medium text-text-secondary">
            <span>
              当前服务：<span className="text-text-primary">{providerModelLabel(config.provider_label || config.provider, config.model)}</span>
            </span>
            {config.base_url && (
              <span className="min-w-0 max-w-full truncate" title={config.base_url}>
                Base URL：<span className="font-mono text-text-secondary">{config.base_url}</span>
              </span>
            )}
            <span>
              API Key：<span className="font-mono text-text-primary">{config.api_key_masked || "已保存"}</span>
            </span>
            {config.updated_at && <span>更新于 {formatDate(config.updated_at)}</span>}
          </div>
        ) : (
          <div className="rounded-xl bg-status-yellow-background px-3 py-2.5 text-caption-1-medium text-status-yellow-text">
            尚未配置个人 API。保存配置后，文献 AI、数据集诊断、模型诊断和实验分析会使用你的 API 并计入你的个人走账。
          </div>
        )}

        <div className="rounded-xl border border-separator-border bg-background-primary-default/60 px-3 py-2.5 text-caption-1-medium leading-5 text-text-tertiary">
          API Key 仅加密保存在服务器；费用按配置的参考单价估算并独立计入个人账本，不与其他用户合并，实际扣费以服务商账单为准。
        </div>

        <div className="grid gap-3 md:grid-cols-2">
          <Select
            label="服务商"
            selectedKey={provider || null}
            onSelectionChange={(key) => {
              if (key !== null) handleProviderChange(String(key));
            }}
            placeholder="选择服务商"
          >
            {providers.map((preset) => (
              <SelectItem key={preset.id} id={preset.id}>{preset.label}</SelectItem>
            ))}
          </Select>
          <Input
            label="API Base URL"
            inputDir="ltr"
            value={baseUrl}
            onChange={(value) => {
              setBaseUrl(value);
              setTestResult(null);
            }}
            placeholder={activePreset?.default_base_url || "https://api.example.com/v1"}
            hint={activePreset?.requires_base_url ? "该服务商需要填写 Base URL" : "可留空使用服务商默认地址，也可按需修改"}
          />
        </div>

        <div className="flex flex-col gap-2">
          <Input
            label="模型"
            inputDir="ltr"
            value={model}
            onChange={(value) => {
              setModel(value);
              setTestResult(null);
            }}
            placeholder="例如 gpt-4o-mini"
          />
          {activePreset?.default_models?.length ? (
            <div className="flex flex-wrap items-center gap-1.5">
              <span className="text-caption-2-medium text-text-tertiary">默认模型</span>
              {activePreset.default_models.map((item) => (
                <Button
                  key={item}
                  size="xs"
                  variant={model === item ? "primary" : "secondary"}
                  onClick={() => applyDefaultModel(item)}
                >
                  {item}
                </Button>
              ))}
            </div>
          ) : null}
        </div>

        <div className="grid gap-3 md:grid-cols-2">
          <Input
            label="API Key"
            type="password"
            inputDir="ltr"
            value={apiKey}
            onChange={(value) => {
              setApiKey(value);
              setTestResult(null);
            }}
            placeholder={config.has_api_key ? `已保存：${config.api_key_masked}（留空保持不变）` : "请输入 API Key"}
            hint={config.has_api_key ? "留空则保留服务器上已加密保存的 Key。" : "首次配置必须填写；保存后只显示掩码。"}
          />
          <Input
            label="币种"
            inputDir="ltr"
            value={currency}
            onChange={(value) => setCurrency(value.toUpperCase())}
            placeholder="CNY / USD"
            hint="ISO 货币代码，例如 CNY、USD。"
          />
        </div>

        <div className="grid gap-3 md:grid-cols-2">
          <Input
            label="输入参考价（每百万 token）"
            inputMode="decimal"
            value={inputPrice}
            onChange={setInputPrice}
            placeholder="0"
            hint={activePreset?.currency ? `参考币种：${activePreset.currency}` : undefined}
          />
          <Input
            label="输出参考价（每百万 token）"
            inputMode="decimal"
            value={outputPrice}
            onChange={setOutputPrice}
            placeholder="0"
          />
        </div>

        <Input
          label="月度预算"
          inputMode="decimal"
          value={monthlyBudget}
          onChange={setMonthlyBudget}
          placeholder="0"
          hint="0 表示不限；达到预算后，后续 AI 调用会被拒绝。"
        />

        <div className="flex items-center justify-between gap-3 rounded-xl bg-background-primary-default px-3 py-2.5">
          <div className="min-w-0">
            <div className="text-body-medium text-text-primary">启用个人 API</div>
            <div className="mt-0.5 text-caption-2-regular text-text-tertiary">停用后工作流调用会被拒绝，配置和走账记录仍会保留。</div>
          </div>
          <Switch size="sm" isSelected={enabled} onChange={setEnabled} aria-label="启用个人 API" />
        </div>

        {testResult && (
          <div className="rounded-xl border border-separator-border bg-background-primary-default p-3">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <div className="inline-flex items-center gap-1.5 text-body-medium text-text-primary">
                <RiCheckLine className="size-4 text-status-lime-text" />
                连接测试成功
              </div>
              <Chip color="lime" variant="caption">{testResult.latency_ms} ms</Chip>
            </div>
            <p className="mt-2 whitespace-pre-wrap break-words text-body-regular text-text-secondary">
              {testResult.reply || "（模型返回为空）"}
            </p>
            <div className="mt-2 flex flex-wrap gap-x-4 gap-y-1 text-caption-1-medium text-text-tertiary">
              <span>模型：{providerModelLabel(testResult.provider, testResult.model)}</span>
              <span>
                Tokens：{formatLlmTokens(testResult.usage.total_tokens)}
                （输入 {formatLlmTokens(testResult.usage.prompt_tokens)} / 输出 {formatLlmTokens(testResult.usage.completion_tokens)}）
              </span>
              <span>费用：{formatLlmCost(testResult.usage.total_cost, testResult.usage.currency)}</span>
            </div>
          </div>
        )}

        <div className="flex flex-wrap items-center gap-2">
          <Button leadingIcon={RiSaveLine} onClick={save} disabled={busy !== null}>
            {busy === "save" ? "保存中…" : "保存配置"}
          </Button>
          <Button
            variant="secondary"
            leadingIcon={RiPlugLine}
            onClick={testConnection}
            disabled={busy !== null || !config.configured}
          >
            {busy === "test" ? "测试中…" : "测试连接"}
          </Button>
          <Button
            variant="danger"
            leadingIcon={RiDeleteBinLine}
            onClick={() => setDeleteOpen(true)}
            disabled={busy !== null || !config.configured}
          >
            删除配置
          </Button>
          <span className="text-caption-2-regular text-text-tertiary">
            测试连接使用已保存的配置，调用会计入个人走账。
          </span>
        </div>
      </Surface>

      <AlertDialog
        isOpen={deleteOpen}
        onOpenChange={setDeleteOpen}
        title="删除个人 API 配置"
        description="删除后你将无法调用 AI 工作流；已保存的 API Key 会被清除，历史走账记录仍会保留。"
        confirmLabel="删除配置"
        pendingLabel="删除中…"
        onConfirm={deleteConfig}
      />
    </>
  );
}
