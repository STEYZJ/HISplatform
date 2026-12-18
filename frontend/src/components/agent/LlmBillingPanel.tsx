import { useQuery } from "@tanstack/react-query";
import { RiBillLine, RiErrorWarningLine, RiRefreshLine } from "@remixicon/react";
import { api } from "@/lib/api";
import { formatDateTime } from "@/lib/format";
import {
  formatLlmCost,
  formatLlmCostByCurrency,
  formatLlmCostSummary,
  formatLlmTokens,
  llmMonthLabel,
  providerModelLabel,
} from "@/lib/llm";
import { Button } from "@/components/base/buttons/button";
import { Chip } from "@/components/base/badges/chip";
import { Table, TableBody, TableCell, TableColumn, TableHeader, TableRow } from "@/components/base/table/table";
import { EmptyState, SectionHeader, Surface } from "@/src/components/ui";
import { Tag } from "@/src/components/Tag";

function isPermissionError(message: string) {
  return /权限|403|只读|禁止|forbidden/i.test(message);
}

export function LlmBillingPanel({ month }: { month: string }) {
  const billingQuery = useQuery({
    queryKey: ["agent-llm", "billing", month],
    queryFn: () => api.agentLlmBilling(month),
    retry: false,
  });
  const billing = billingQuery.data;
  const totalsCurrency = billing?.users.find((user) => user.currency)?.currency || "CNY";

  return (
    <Surface className="flex flex-col gap-4">
      <SectionHeader
        title={<span className="inline-flex items-center gap-2"><RiBillLine className="size-5 text-accent-400" />管理员走账总览</span>}
        subtitle={`${llmMonthLabel(month)}（${month}）· 各用户独立扣费汇总，仅管理员可见`}
        actions={(
          <Button
            size="small"
            variant="secondary"
            leadingIcon={RiRefreshLine}
            onClick={() => void billingQuery.refetch()}
            disabled={billingQuery.isFetching}
          >
            刷新
          </Button>
        )}
      />

      {billingQuery.isLoading ? (
        <div className="py-10 text-center text-body-regular text-text-tertiary">正在读取管理员走账总览…</div>
      ) : billingQuery.isError || !billing ? (
        <div className="rounded-xl bg-background-primary-default p-3">
          <div className="flex items-start gap-2">
            <RiErrorWarningLine className="mt-0.5 size-4 shrink-0 text-status-rose-text" />
            <div className="min-w-0">
              <div className="text-body-medium text-text-primary">读取管理员走账总览失败</div>
              <p className="mt-1 text-caption-1-medium text-text-tertiary">
                {isPermissionError((billingQuery.error as Error | null)?.message || "")
                  ? `当前账号无权查看全员走账，仅管理员可用。${(billingQuery.error as Error | null)?.message || ""}`
                  : (billingQuery.error as Error | null)?.message || "请稍后重试"}
              </p>
            </div>
          </div>
          <Button size="small" variant="secondary" className="mt-3" leadingIcon={RiRefreshLine} onClick={() => void billingQuery.refetch()}>
            重新加载
          </Button>
        </div>
      ) : !billing.users.length ? (
        <EmptyState
          icon={<RiBillLine className="size-6" />}
          title="暂无用户走账数据"
          description="当前月份还没有用户配置或调用个人 API。"
          className="min-h-[180px]"
        />
      ) : (
        <Table aria-label="管理员走账总览" size="sm" containerClassName="w-full overflow-auto">
          <TableHeader>
            <TableColumn isRowHeader>用户</TableColumn>
            <TableColumn>配置</TableColumn>
            <TableColumn className="text-right">本月请求</TableColumn>
            <TableColumn className="text-right">本月 Tokens</TableColumn>
            <TableColumn className="text-right">本月费用</TableColumn>
            <TableColumn className="text-right">预算使用</TableColumn>
            <TableColumn className="text-right">累计费用</TableColumn>
            <TableColumn>最近使用</TableColumn>
          </TableHeader>
          <TableBody>
            {billing.users.map((user) => {
              const name = user.display_name || user.username;
              const budgetUnlimited = !user.monthly_budget || user.monthly_budget <= 0;
              const usedPercent = user.budget_used_percent;
              return (
                <TableRow key={user.user_id} id={String(user.user_id)}>
                  <TableCell>
                    <div className="flex min-w-[140px] items-center gap-2">
                      <div className="min-w-0">
                        <div className="truncate text-body-medium text-text-primary" title={name}>{name}</div>
                        <div className="truncate text-caption-2-regular text-text-tertiary">@{user.username}</div>
                      </div>
                      <Tag domain="user_role" value={user.role} />
                    </div>
                  </TableCell>
                  <TableCell>
                    {user.configured ? (
                      <div
                        className="max-w-[200px] truncate font-mono text-caption-1-medium text-text-secondary"
                        title={providerModelLabel(user.provider, user.model)}
                      >
                        {providerModelLabel(user.provider, user.model)}
                      </div>
                    ) : (
                      <Chip color="neutral" variant="caption">未配置</Chip>
                    )}
                  </TableCell>
                  <TableCell className="whitespace-nowrap text-right font-mono text-caption-1-medium tabular-nums text-text-secondary">
                    {formatLlmTokens(user.requests)}
                  </TableCell>
                  <TableCell className="whitespace-nowrap text-right font-mono text-caption-1-medium tabular-nums text-text-secondary">
                    <div>{formatLlmTokens(user.total_tokens)}</div>
                    <div className="text-caption-2-regular text-text-tertiary">
                      入 {formatLlmTokens(user.prompt_tokens)} · 出 {formatLlmTokens(user.completion_tokens)}
                    </div>
                  </TableCell>
                  <TableCell className="whitespace-nowrap text-right font-mono text-caption-1-medium tabular-nums text-text-primary">
                    {formatLlmCostSummary(user.cost_by_currency, user.cost, user.currency)}
                  </TableCell>
                  <TableCell className="whitespace-nowrap text-right font-mono text-caption-1-medium tabular-nums">
                    <div className={usedPercent !== null && usedPercent >= 100 ? "text-status-rose-text" : "text-text-secondary"}>
                      {budgetUnlimited ? "不限" : usedPercent !== null ? `${usedPercent.toFixed(1)}%` : "—"}
                    </div>
                    <div className="text-caption-2-regular text-text-tertiary">
                      {budgetUnlimited ? "未设置预算" : `预算 ${formatLlmCost(user.monthly_budget, user.currency)}`}
                    </div>
                  </TableCell>
                  <TableCell className="whitespace-nowrap text-right font-mono text-caption-1-medium tabular-nums text-text-secondary">
                    {formatLlmCost(user.total_cost_all_time, user.currency)}
                  </TableCell>
                  <TableCell className="whitespace-nowrap text-caption-1-medium text-text-secondary">
                    {formatDateTime(user.last_used_at)}
                  </TableCell>
                </TableRow>
              );
            })}
            <TableRow id="__billing_totals__">
              <TableCell className="text-body-medium text-text-primary">合计</TableCell>
              <TableCell className="text-caption-1-medium text-text-tertiary">{billing.users.length} 位用户</TableCell>
              <TableCell className="whitespace-nowrap text-right font-mono text-caption-1-medium tabular-nums text-text-primary">
                {formatLlmTokens(billing.totals.requests)}
              </TableCell>
              <TableCell className="whitespace-nowrap text-right font-mono text-caption-1-medium tabular-nums text-text-primary">
                <div>{formatLlmTokens(billing.totals.total_tokens)}</div>
                <div className="text-caption-2-regular text-text-tertiary">
                  入 {formatLlmTokens(billing.totals.prompt_tokens)} · 出 {formatLlmTokens(billing.totals.completion_tokens)}
                </div>
              </TableCell>
              <TableCell className="whitespace-nowrap text-right font-mono text-caption-1-medium tabular-nums text-text-primary">
                {formatLlmCostByCurrency(billing.totals.cost_by_currency, totalsCurrency)}
              </TableCell>
              <TableCell className="text-right text-text-tertiary">—</TableCell>
              <TableCell className="text-right text-text-tertiary">—</TableCell>
              <TableCell className="text-text-tertiary">—</TableCell>
            </TableRow>
          </TableBody>
        </Table>
      )}
    </Surface>
  );
}
