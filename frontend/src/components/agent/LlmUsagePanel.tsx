import { useQuery } from "@tanstack/react-query";
import {
  RiArrowLeftLine,
  RiArrowRightLine,
  RiErrorWarningLine,
  RiRefreshLine,
  RiWallet3Line,
} from "@remixicon/react";
import { api } from "@/lib/api";
import { formatDateTime } from "@/lib/format";
import {
  currentLlmMonth,
  formatLlmCost,
  formatLlmCostSummary,
  formatLlmTokens,
  llmMonthLabel,
  operationLabel,
  providerModelLabel,
  shiftLlmMonth,
} from "@/lib/llm";
import { Button } from "@/components/base/buttons/button";
import { Chip } from "@/components/base/badges/chip";
import { ProgressBar } from "@/components/base/progress/progress";
import { Table, TableBody, TableCell, TableColumn, TableHeader, TableRow } from "@/components/base/table/table";
import { EmptyState, SectionHeader, Surface } from "@/src/components/ui";
import type { LLMUsageItem } from "@/types";

function isPermissionError(message: string) {
  return /权限|403|只读|禁止|forbidden/i.test(message);
}

function usageStatusMeta(status: string): {
  label: string;
  color: "lime" | "rose" | "neutral";
} {
  if (status === "ok") return { label: "成功", color: "lime" };
  if (status === "failed") return { label: "失败", color: "rose" };
  return { label: status || "未知", color: "neutral" };
}

function UsageItemStatus({ item }: { item: LLMUsageItem }) {
  const meta = usageStatusMeta(item.status);
  return (
    <div className="min-w-0">
      <Chip color={meta.color} variant="caption">{meta.label}</Chip>
      {item.status !== "ok" && (
        <div
          className="mt-1 max-w-[220px] truncate text-caption-2-regular text-status-rose-text"
          title={item.error || "调用失败"}
        >
          {item.error || "调用失败"}
        </div>
      )}
    </div>
  );
}

export function LlmUsagePanel({
  month,
  onMonthChange,
}: {
  month: string;
  onMonthChange: (month: string) => void;
}) {
  const usageQuery = useQuery({
    queryKey: ["agent-llm", "usage", month],
    queryFn: () => api.agentLlmUsage({ month, limit: 20, offset: 0 }),
    retry: false,
  });
  const usage = usageQuery.data;
  const currentMonth = currentLlmMonth();
  const budgetUsedPercent = usage
    ? usage.budget.used_percent ?? (
      usage.budget.monthly_budget > 0
        ? (usage.budget.spent / usage.budget.monthly_budget) * 100
        : null
    )
    : null;

  return (
    <Surface className="flex flex-col gap-4">
      <SectionHeader
        title={<span className="inline-flex items-center gap-2"><RiWallet3Line className="size-5 text-accent-400" />我的走账</span>}
        subtitle={`${llmMonthLabel(month)}（${month}）· 个人独立账本`}
        actions={(
          <div className="flex flex-wrap items-center gap-2">
            <Button
              size="small"
              variant="secondary"
              leadingIcon={RiArrowLeftLine}
              onClick={() => onMonthChange(shiftLlmMonth(month, -1))}
            >
              上一月
            </Button>
            <Button
              size="small"
              variant="secondary"
              onClick={() => onMonthChange(currentMonth)}
              disabled={month === currentMonth}
            >
              本月
            </Button>
            <Button
              size="small"
              variant="secondary"
              trailingIcon={RiArrowRightLine}
              onClick={() => onMonthChange(shiftLlmMonth(month, 1))}
              disabled={month >= currentMonth}
            >
              下一月
            </Button>
            <Button
              size="small"
              variant="secondary"
              iconOnly
              leadingIcon={RiRefreshLine}
              aria-label="刷新个人走账"
              onClick={() => void usageQuery.refetch()}
              disabled={usageQuery.isFetching}
            />
          </div>
        )}
      />

      {usageQuery.isLoading ? (
        <div className="py-10 text-center text-body-regular text-text-tertiary">正在读取个人走账…</div>
      ) : usageQuery.isError || !usage ? (
        <div className="rounded-xl bg-background-primary-default p-3">
          <div className="flex items-start gap-2">
            <RiErrorWarningLine className="mt-0.5 size-4 shrink-0 text-status-rose-text" />
            <div className="min-w-0">
              <div className="text-body-medium text-text-primary">读取个人走账失败</div>
              <p className="mt-1 text-caption-1-medium text-text-tertiary">
                {isPermissionError((usageQuery.error as Error | null)?.message || "")
                  ? `当前账号无权查看个人走账，仅编辑者可用。${(usageQuery.error as Error | null)?.message || ""}`
                  : (usageQuery.error as Error | null)?.message || "请稍后重试"}
              </p>
            </div>
          </div>
          <Button size="small" variant="secondary" className="mt-3" leadingIcon={RiRefreshLine} onClick={() => void usageQuery.refetch()}>
            重新加载
          </Button>
        </div>
      ) : (
        <>
          <div className="grid gap-3 sm:grid-cols-3">
            <div className="rounded-xl bg-background-primary-default p-3">
              <div className="text-caption-2-medium text-text-tertiary">本月请求数</div>
              <div className="mt-1 font-mono text-title-3-semibold tabular-nums text-text-primary">
                {formatLlmTokens(usage.summary.month_requests)}
              </div>
              <div className="mt-1 text-caption-2-regular text-text-tertiary">
                累计 {formatLlmTokens(usage.summary.all_requests)} 次
              </div>
            </div>
            <div className="rounded-xl bg-background-primary-default p-3">
              <div className="text-caption-2-medium text-text-tertiary">本月 Tokens</div>
              <div className="mt-1 font-mono text-title-3-semibold tabular-nums text-text-primary">
                {formatLlmTokens(usage.summary.month_total_tokens)}
              </div>
              <div className="mt-1 text-caption-2-regular text-text-tertiary">
                输入 {formatLlmTokens(usage.summary.month_prompt_tokens)} · 输出 {formatLlmTokens(usage.summary.month_completion_tokens)}
              </div>
            </div>
            <div className="rounded-xl bg-background-primary-default p-3">
              <div className="text-caption-2-medium text-text-tertiary">本月估算费用</div>
              <div
                className="mt-1 break-words font-mono text-title-3-semibold tabular-nums text-text-primary"
                title={formatLlmCostSummary(usage.summary.month_cost_by_currency, usage.summary.month_cost, usage.currency)}
              >
                {formatLlmCostSummary(usage.summary.month_cost_by_currency, usage.summary.month_cost, usage.currency)}
              </div>
              <div className="mt-1 break-words text-caption-2-regular text-text-tertiary">
                累计 {formatLlmCostSummary(usage.summary.all_cost_by_currency, 0, usage.currency)}
              </div>
            </div>
          </div>

          <div className="rounded-xl bg-background-primary-default p-3">
            {usage.budget.monthly_budget > 0 ? (
              <>
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <span className="inline-flex flex-wrap items-center gap-2 text-caption-1-medium text-text-primary">
                    月度预算
                    {usage.budget.exceeded && <Chip color="rose" variant="caption">预算已用尽</Chip>}
                  </span>
                  <span className="font-mono text-caption-1-medium tabular-nums text-text-secondary">
                    {formatLlmCost(usage.budget.spent, usage.budget.currency)} / {formatLlmCost(usage.budget.monthly_budget, usage.budget.currency)}
                    {budgetUsedPercent !== null ? ` · ${budgetUsedPercent.toFixed(1)}%` : ""}
                  </span>
                </div>
                <ProgressBar
                  aria-label="月度预算使用进度"
                  value={Math.min(100, Math.max(0, budgetUsedPercent ?? 0))}
                  minValue={0}
                  maxValue={100}
                  showValueLabel={false}
                  className="mt-2"
                />
                <div className="mt-1.5 flex flex-wrap items-center justify-between gap-2 text-caption-2-regular text-text-tertiary">
                  <span>
                    {usage.budget.remaining !== null
                      ? `剩余 ${formatLlmCost(usage.budget.remaining, usage.budget.currency)}`
                      : "未计算剩余额度"}
                  </span>
                  {usage.budget.exceeded && (
                    <span className="text-status-rose-text">预算已用尽，后续 AI 调用会被拒绝；请调整预算或等待下月。</span>
                  )}
                </div>
              </>
            ) : (
              <div className="flex flex-wrap items-center justify-between gap-2 text-caption-1-medium text-text-tertiary">
                <span>月度预算不限</span>
                <span>已估算费用 {formatLlmCost(usage.budget.spent, usage.budget.currency)}</span>
              </div>
            )}
          </div>

          <div className="flex flex-col gap-2">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <h3 className="text-body-medium text-text-primary">最近明细</h3>
              <span className="text-caption-2-regular text-text-tertiary">
                共 {formatLlmTokens(usage.total)} 条{usage.total > usage.items.length ? `，显示最近 ${usage.items.length} 条` : ""}
              </span>
            </div>
            {usage.items.length ? (
              <Table aria-label="个人 AI 调用明细" size="sm" containerClassName="w-full overflow-auto">
                <TableHeader>
                  <TableColumn isRowHeader>时间</TableColumn>
                  <TableColumn>操作</TableColumn>
                  <TableColumn>模型</TableColumn>
                  <TableColumn className="text-right">Tokens</TableColumn>
                  <TableColumn className="text-right">费用</TableColumn>
                  <TableColumn>状态</TableColumn>
                </TableHeader>
                <TableBody>
                  {usage.items.map((item) => (
                    <TableRow key={item.id} id={String(item.id)}>
                      <TableCell className="whitespace-nowrap text-caption-1-medium text-text-secondary">
                        {formatDateTime(item.created_at)}
                      </TableCell>
                      <TableCell>
                        <div className="whitespace-nowrap text-body-medium text-text-primary">{operationLabel(item.operation)}</div>
                        {item.task_id !== null && (
                          <div className="text-caption-2-regular text-text-tertiary">任务 #{item.task_id}</div>
                        )}
                      </TableCell>
                      <TableCell>
                        <div
                          className="max-w-[220px] truncate font-mono text-caption-1-medium text-text-secondary"
                          title={providerModelLabel(item.provider, item.model)}
                        >
                          {providerModelLabel(item.provider, item.model)}
                        </div>
                      </TableCell>
                      <TableCell className="whitespace-nowrap text-right font-mono text-caption-1-medium tabular-nums text-text-secondary">
                        <div>{formatLlmTokens(item.total_tokens)}</div>
                        <div className="text-caption-2-regular text-text-tertiary">
                          入 {formatLlmTokens(item.prompt_tokens)} · 出 {formatLlmTokens(item.completion_tokens)}
                        </div>
                      </TableCell>
                      <TableCell className="whitespace-nowrap text-right font-mono text-caption-1-medium tabular-nums text-text-primary">
                        {formatLlmCost(item.total_cost, item.currency)}
                      </TableCell>
                      <TableCell>
                        <UsageItemStatus item={item} />
                      </TableCell>
                    </TableRow>
                  ))}
                </TableBody>
              </Table>
            ) : (
              <EmptyState
                icon={<RiWallet3Line className="size-6" />}
                title="本月还没有 AI 调用记录"
                description="配置个人 API 后，在论文、数据集、模型或实验详情页使用 AI 工作流，调用明细会显示在这里。"
                className="min-h-[180px]"
              />
            )}
          </div>
        </>
      )}
    </Surface>
  );
}
