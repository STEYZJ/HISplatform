const OPERATION_LABELS: Record<string, string> = {
  "workflow:paper": "文献 AI",
  "workflow:dataset": "数据集诊断",
  "workflow:model": "模型诊断",
  "workflow:run": "实验分析",
  "config:test": "连接测试",
};

const MONTH_PATTERN = /^(\d{4})-(\d{2})$/;

function normalizeCurrency(currency?: string | null): string {
  const code = (currency || "").trim().toUpperCase();
  return code || "CNY";
}

function currencyPrefix(currency: string): string {
  if (currency === "CNY" || currency === "RMB") return "¥";
  if (currency === "USD") return "$";
  return `${currency} `;
}

function groupThousands(value: string): string {
  const [integerPart, fractionPart] = value.split(".");
  const grouped = integerPart.replace(/\B(?=(\d{3})+(?!\d))/g, ",");
  return fractionPart === undefined ? grouped : `${grouped}.${fractionPart}`;
}

/** Format an LLM cost with a deterministic symbol/code prefix (no Intl locale dependence). */
export function formatLlmCost(value: unknown, currency?: string | null): string {
  if (value === null || value === undefined || value === "") return "—";
  const amount = Number(value);
  if (!Number.isFinite(amount)) return "—";
  const prefix = currencyPrefix(normalizeCurrency(currency));
  if (amount === 0) return `${prefix}0.00`;
  const sign = amount < 0 ? "-" : "";
  const absolute = Math.abs(amount);
  if (absolute < 0.0001) return `${sign}< ${prefix}0.0001`;
  if (absolute < 0.01) return `${sign}${prefix}${absolute.toFixed(4)}`;
  return `${sign}${prefix}${groupThousands(absolute.toFixed(2))}`;
}

/** Format token counts with thousands separators. */
export function formatLlmTokens(value: unknown): string {
  if (value === null || value === undefined || value === "") return "—";
  const amount = Number(value);
  if (!Number.isFinite(amount)) return "—";
  const rounded = Math.round(amount);
  const sign = rounded < 0 ? "-" : "";
  return `${sign}${groupThousands(String(Math.abs(rounded)))}`;
}

/** Map backend LLM usage operation identifiers to Chinese labels. */
export function operationLabel(operation: string | null | undefined): string {
  const raw = (operation || "").trim();
  if (!raw) return "未知操作";
  return OPERATION_LABELS[raw.toLowerCase()] || raw;
}

/** Join provider and model for compact display. */
export function providerModelLabel(provider?: string | null, model?: string | null): string {
  const providerText = (provider || "").trim();
  const modelText = (model || "").trim();
  if (providerText && modelText) return `${providerText} / ${modelText}`;
  return providerText || modelText || "—";
}

/** Format a cost map keyed by currency, falling back to a scalar cost when the map is empty. */
export function formatLlmCostSummary(
  costs: Record<string, number> | null | undefined,
  fallbackCost?: number | null,
  fallbackCurrency = "CNY",
): string {
  const entries = Object.entries(costs || {})
    .filter(([, value]) => value !== null && value !== undefined && Number.isFinite(Number(value)))
    .sort(([left], [right]) => (left < right ? -1 : left > right ? 1 : 0));
  if (!entries.length) return formatLlmCost(fallbackCost ?? 0, fallbackCurrency);
  return entries.map(([currency, value]) => formatLlmCost(value, currency)).join(" + ");
}

/** Format a cost map keyed by currency, joining multiple currencies deterministically. */
export function formatLlmCostByCurrency(
  costs: Record<string, number> | null | undefined,
  fallbackCurrency = "CNY",
): string {
  return formatLlmCostSummary(costs, 0, fallbackCurrency);
}

/** Current local month as YYYY-MM. */
export function currentLlmMonth(date: Date = new Date()): string {
  return `${date.getFullYear()}-${String(date.getMonth() + 1).padStart(2, "0")}`;
}

/** Shift a YYYY-MM month string by delta months. Invalid input is returned unchanged. */
export function shiftLlmMonth(month: string, delta: number): string {
  const match = MONTH_PATTERN.exec((month || "").trim());
  if (!match) return month;
  const year = Number(match[1]);
  const monthNumber = Number(match[2]);
  if (monthNumber < 1 || monthNumber > 12) return month;
  const date = new Date(Date.UTC(year, monthNumber - 1 + delta, 1));
  return `${date.getUTCFullYear()}-${String(date.getUTCMonth() + 1).padStart(2, "0")}`;
}

/** Human-readable Chinese month label for YYYY-MM. */
export function llmMonthLabel(month: string): string {
  const match = MONTH_PATTERN.exec((month || "").trim());
  if (!match) return month || "—";
  const monthNumber = Number(match[2]);
  if (monthNumber < 1 || monthNumber > 12) return month;
  return `${match[1]} 年 ${monthNumber} 月`;
}
