import { describe, expect, it } from "vitest";
import {
  currentLlmMonth,
  formatLlmCost,
  formatLlmCostByCurrency,
  formatLlmCostSummary,
  formatLlmTokens,
  llmMonthLabel,
  operationLabel,
  providerModelLabel,
  shiftLlmMonth,
} from "./llm";

describe("formatLlmCost", () => {
  it("formats zero with the currency symbol or code", () => {
    expect(formatLlmCost(0, "CNY")).toBe("¥0.00");
    expect(formatLlmCost(0, "USD")).toBe("$0.00");
    expect(formatLlmCost(0, "EUR")).toBe("EUR 0.00");
    expect(formatLlmCost(0)).toBe("¥0.00");
  });

  it("formats small costs with more precision", () => {
    expect(formatLlmCost(0.0012, "USD")).toBe("$0.0012");
    expect(formatLlmCost(0.005, "CNY")).toBe("¥0.0050");
    expect(formatLlmCost(0.0001, "CNY")).toBe("¥0.0001");
    expect(formatLlmCost(0.00001, "CNY")).toBe("< ¥0.0001");
    expect(formatLlmCost(0.00001, "USD")).toBe("< $0.0001");
  });

  it("formats large costs with thousands separators", () => {
    expect(formatLlmCost(12.3, "CNY")).toBe("¥12.30");
    expect(formatLlmCost(1234.5, "CNY")).toBe("¥1,234.50");
    expect(formatLlmCost(1234567.891, "USD")).toBe("$1,234,567.89");
    expect(formatLlmCost(-1234.5, "USD")).toBe("-$1,234.50");
  });

  it("handles lowercase currency codes and invalid values", () => {
    expect(formatLlmCost(1.5, "cny")).toBe("¥1.50");
    expect(formatLlmCost(1.5, "jpy")).toBe("JPY 1.50");
    expect(formatLlmCost(null, "CNY")).toBe("—");
    expect(formatLlmCost(undefined, "CNY")).toBe("—");
    expect(formatLlmCost("not-a-number", "CNY")).toBe("—");
    expect(formatLlmCost(Number.POSITIVE_INFINITY, "CNY")).toBe("—");
  });
});

describe("formatLlmTokens", () => {
  it("formats token counts with thousands separators", () => {
    expect(formatLlmTokens(0)).toBe("0");
    expect(formatLlmTokens(999)).toBe("999");
    expect(formatLlmTokens(1000)).toBe("1,000");
    expect(formatLlmTokens(1234567)).toBe("1,234,567");
    expect(formatLlmTokens(1234.6)).toBe("1,235");
  });

  it("returns a placeholder for missing or invalid values", () => {
    expect(formatLlmTokens(null)).toBe("—");
    expect(formatLlmTokens(undefined)).toBe("—");
    expect(formatLlmTokens(Number.NaN)).toBe("—");
  });
});

describe("operationLabel", () => {
  it("maps known workflow operations to Chinese labels", () => {
    expect(operationLabel("workflow:paper")).toBe("文献 AI");
    expect(operationLabel("workflow:dataset")).toBe("数据集诊断");
    expect(operationLabel("workflow:model")).toBe("模型诊断");
    expect(operationLabel("workflow:run")).toBe("实验分析");
    expect(operationLabel("config:test")).toBe("连接测试");
  });

  it("falls back for unknown or empty operations", () => {
    expect(operationLabel("workflow:custom")).toBe("workflow:custom");
    expect(operationLabel("")).toBe("未知操作");
    expect(operationLabel(null)).toBe("未知操作");
    expect(operationLabel(undefined)).toBe("未知操作");
  });
});

describe("providerModelLabel", () => {
  it("joins provider and model", () => {
    expect(providerModelLabel("openai", "gpt-4o-mini")).toBe("openai / gpt-4o-mini");
    expect(providerModelLabel("openai", "")).toBe("openai");
    expect(providerModelLabel("", "gpt-4o-mini")).toBe("gpt-4o-mini");
    expect(providerModelLabel(null, undefined)).toBe("—");
  });
});

describe("formatLlmCostByCurrency", () => {
  it("falls back to zero in the fallback currency for empty maps", () => {
    expect(formatLlmCostByCurrency({}, "CNY")).toBe("¥0.00");
    expect(formatLlmCostByCurrency(null, "USD")).toBe("$0.00");
    expect(formatLlmCostByCurrency({ CNY: 0 }, "USD")).toBe("¥0.00");
  });

  it("formats single and multiple currencies deterministically", () => {
    expect(formatLlmCostByCurrency({ USD: 1.2 }, "CNY")).toBe("$1.20");
    expect(formatLlmCostByCurrency({ USD: 0.5, CNY: 1.2 }, "CNY")).toBe("¥1.20 + $0.50");
    expect(formatLlmCostByCurrency({ EUR: 2, USD: 1, CNY: 3 }, "CNY")).toBe("¥3.00 + EUR 2.00 + $1.00");
  });

  it("uses the scalar fallback when a cost map is empty", () => {
    expect(formatLlmCostSummary({}, 2.5, "USD")).toBe("$2.50");
    expect(formatLlmCostSummary({ CNY: 1.5 }, 9, "USD")).toBe("¥1.50");
  });
});

describe("month helpers", () => {
  it("formats the current local month", () => {
    expect(currentLlmMonth(new Date(2026, 11, 18))).toBe("2026-12");
    expect(currentLlmMonth(new Date(2026, 0, 1))).toBe("2026-01");
  });

  it("shifts months across year boundaries", () => {
    expect(shiftLlmMonth("2026-01", -1)).toBe("2025-12");
    expect(shiftLlmMonth("2026-12", 1)).toBe("2027-01");
    expect(shiftLlmMonth("2026-03", -5)).toBe("2025-10");
    expect(shiftLlmMonth("bad-month", 1)).toBe("bad-month");
    expect(shiftLlmMonth("2026-13", 1)).toBe("2026-13");
  });

  it("builds human-readable month labels", () => {
    expect(llmMonthLabel("2026-12")).toBe("2026 年 12 月");
    expect(llmMonthLabel("2026-01")).toBe("2026 年 1 月");
    expect(llmMonthLabel("invalid")).toBe("invalid");
  });
});
