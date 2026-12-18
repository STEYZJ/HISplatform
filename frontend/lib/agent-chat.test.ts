import { describe, expect, it } from "vitest";
import type { AgentChatMessage } from "@/types";
import {
  CHAT_INPUT_MAX_LENGTH,
  chatMessageCountLabel,
  chatToolLabel,
  formatChatTime,
  isSendDisabled,
  mergeChatMessages,
  messageUsageDetail,
  messageUsageLabel,
  operationSummaryLabel,
  sameChatId,
  sessionTitle,
  splitChatContent,
} from "./agent-chat";

describe("sessionTitle", () => {
  it("falls back to the default title for empty input", () => {
    expect(sessionTitle("")).toBe("新会话");
    expect(sessionTitle("   \n\t ")).toBe("新会话");
    expect(sessionTitle(null)).toBe("新会话");
    expect(sessionTitle(undefined)).toBe("新会话");
  });

  it("collapses whitespace and truncates with a Chinese ellipsis", () => {
    expect(sessionTitle("  分析\n数据集   质量  ")).toBe("分析 数据集 质量");
    expect(sessionTitle("1234567890", 6)).toBe("12345…");
    expect(sessionTitle("abc", 1)).toBe("…");
    expect(sessionTitle("短标题", 10)).toBe("短标题");
  });
});

describe("formatChatTime", () => {
  const now = new Date(2026, 11, 18, 15, 30);

  it("formats same-day and same-year timestamps", () => {
    const sameDay = new Date(2026, 11, 18, 9, 5);
    expect(formatChatTime(sameDay.toISOString(), now)).toBe("09:05");
    const earlier = new Date(2026, 11, 17, 9, 5);
    expect(formatChatTime(earlier.toISOString(), now)).toBe("12月17日 09:05");
  });

  it("formats previous-year timestamps as a date and handles invalid values", () => {
    const lastYear = new Date(2025, 11, 17, 9, 5);
    expect(formatChatTime(lastYear.toISOString(), now)).toBe("2025-12-17");
    expect(formatChatTime(null, now)).toBe("—");
    expect(formatChatTime("not-a-date", now)).toBe("—");
  });
});

describe("messageUsageLabel", () => {
  it("combines provider, model, total tokens and cost", () => {
    expect(
      messageUsageLabel({
        provider: "openai",
        model: "gpt-4o-mini",
        prompt_tokens: 100,
        completion_tokens: 50,
        total_tokens: 150,
        input_cost: 0.001,
        output_cost: 0.0002,
        total_cost: 0.0012,
        currency: "USD",
      }),
    ).toBe("openai / gpt-4o-mini · 150 tokens · $0.0012");
  });

  it("falls back to summing prompt/completion tokens and costs", () => {
    expect(
      messageUsageLabel({
        provider: "deepseek",
        model: "deepseek-chat",
        prompt_tokens: 1000,
        completion_tokens: 234,
        input_cost: 0.001,
        output_cost: 0.0002,
        currency: "CNY",
      }),
    ).toBe("deepseek / deepseek-chat · 1,234 tokens · ¥0.0012");
  });

  it("handles zero values, partial usage and missing usage", () => {
    expect(messageUsageLabel({ total_tokens: 0, total_cost: 0, currency: "CNY" })).toBe(
      "0 tokens · ¥0.00",
    );
    expect(messageUsageLabel({ provider: "openai" })).toBe("openai");
    expect(messageUsageLabel({})).toBe("");
    expect(messageUsageLabel(null)).toBe("");
    expect(messageUsageLabel(undefined)).toBe("");
  });
});

describe("messageUsageDetail", () => {
  it("shows input/output token and cost breakdown", () => {
    expect(
      messageUsageDetail({
        prompt_tokens: 1000,
        completion_tokens: 234,
        input_cost: 0.001,
        output_cost: 0.0002,
        currency: "USD",
      }),
    ).toBe("输入 1,000 / 输出 234 · 输入费用 $0.0010 / 输出费用 $0.0002");
    expect(messageUsageDetail(null)).toBe("");
  });
});

describe("mergeChatMessages", () => {
  const userMessage: AgentChatMessage = {
    id: 1,
    role: "user",
    content: "你好",
    created_at: null,
  };
  const assistantMessage: AgentChatMessage = {
    id: 2,
    role: "assistant",
    content: "你好，有什么可以帮你？",
    operations: [],
    usage: { total_tokens: 12 },
    created_at: null,
  };

  it("appends new messages in order and accepts a single message", () => {
    expect(mergeChatMessages([userMessage], assistantMessage)).toEqual([
      userMessage,
      assistantMessage,
    ]);
    expect(mergeChatMessages([], [userMessage, assistantMessage])).toEqual([
      userMessage,
      assistantMessage,
    ]);
  });

  it("updates an existing message id in place and deduplicates incoming items", () => {
    const updated = { ...assistantMessage, content: "更新后的回复" };
    expect(mergeChatMessages([userMessage, assistantMessage], updated)).toEqual([
      userMessage,
      updated,
    ]);
    expect(mergeChatMessages([userMessage], [userMessage, assistantMessage, assistantMessage])).toEqual([
      userMessage,
      assistantMessage,
    ]);
  });

  it("tolerates nullish incoming and keeps existing messages unchanged", () => {
    expect(mergeChatMessages([userMessage], null)).toEqual([userMessage]);
    expect(mergeChatMessages([userMessage], undefined)).toEqual([userMessage]);
    expect(mergeChatMessages([userMessage], [])).toEqual([userMessage]);
  });
});

describe("isSendDisabled", () => {
  it("blocks empty, whitespace-only, sending and unconfigured states", () => {
    expect(isSendDisabled("")).toBe(true);
    expect(isSendDisabled("   \n\t")).toBe(true);
    expect(isSendDisabled("提问")).toBe(false);
    expect(isSendDisabled("提问", { sending: true })).toBe(true);
    expect(isSendDisabled("提问", { configured: false })).toBe(true);
  });

  it("enforces the 20000 character limit", () => {
    expect(isSendDisabled("x".repeat(CHAT_INPUT_MAX_LENGTH))).toBe(false);
    expect(isSendDisabled("x".repeat(CHAT_INPUT_MAX_LENGTH + 1))).toBe(true);
    expect(isSendDisabled("123456", { maxLength: 5 })).toBe(true);
    expect(isSendDisabled("12345", { maxLength: 5 })).toBe(false);
  });
});

describe("tool labels", () => {
  it("maps known tool identifiers and preserves unknown ones", () => {
    expect(chatToolLabel("read_file")).toBe("读取文件");
    expect(chatToolLabel("run-cli")).toBe("运行 CLI");
    expect(chatToolLabel("bash")).toBe("运行 CLI");
    expect(chatToolLabel("custom_tool")).toBe("custom_tool");
    expect(chatToolLabel("")).toBe("工具调用");
    expect(chatToolLabel(null)).toBe("工具调用");
  });

  it("combines tool label with a collapsed summary", () => {
    expect(operationSummaryLabel({ tool: "read_file", summary: "README.md" })).toBe(
      "读取文件：README.md",
    );
    expect(operationSummaryLabel({ tool: "run_cli", summary: "  pytest   -q  " })).toBe(
      "运行 CLI：pytest -q",
    );
    expect(operationSummaryLabel({ tool: "run_cli", summary: "" })).toBe("运行 CLI");
    expect(
      operationSummaryLabel({
        tool: "",
        action: "read_file",
        summary: "读取 120 字符",
      }),
    ).toBe("读取文件：读取 120 字符");
    expect(operationSummaryLabel(null)).toBe("");
  });
});

describe("sameChatId / chatMessageCountLabel", () => {
  it("compares numeric and string ids safely", () => {
    expect(sameChatId(1, "1")).toBe(true);
    expect(sameChatId("abc", "abc")).toBe(true);
    expect(sameChatId(1, 2)).toBe(false);
    expect(sameChatId(null, null)).toBe(false);
    expect(sameChatId(undefined, 1)).toBe(false);
  });

  it("formats message counts with a zero fallback", () => {
    expect(chatMessageCountLabel(0)).toBe("0 条消息");
    expect(chatMessageCountLabel(null)).toBe("0 条消息");
    expect(chatMessageCountLabel(Number.NaN)).toBe("0 条消息");
    expect(chatMessageCountLabel(3)).toBe("3 条消息");
    expect(chatMessageCountLabel(2.9)).toBe("2 条消息");
  });
});

describe("splitChatContent", () => {
  it("keeps plain text including newlines and handles empty input", () => {
    expect(splitChatContent("")).toEqual([]);
    expect(splitChatContent(null)).toEqual([]);
    expect(splitChatContent("第一行\n第二行")).toEqual([
      { type: "text", content: "第一行\n第二行" },
    ]);
  });

  it("splits fenced code blocks with an optional language", () => {
    expect(splitChatContent("说明\n```ts\nconst x = 1;\n```\n结束")).toEqual([
      { type: "text", content: "说明" },
      { type: "code", content: "const x = 1;", language: "ts" },
      { type: "text", content: "结束" },
    ]);
    expect(splitChatContent("```\nplain\n```")).toEqual([
      { type: "code", content: "plain", language: "" },
    ]);
  });

  it("treats an unclosed fence as a code block", () => {
    expect(splitChatContent("```py\nprint(1)")).toEqual([
      { type: "code", content: "print(1)", language: "py" },
    ]);
  });
});
