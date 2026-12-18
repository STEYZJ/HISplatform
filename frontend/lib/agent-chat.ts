import type { AgentChatMessage, AgentChatOperation, AgentChatUsage } from "@/types";
import { formatLlmCost, formatLlmTokens, providerModelLabel } from "./llm";

export const CHAT_INPUT_MAX_LENGTH = 20000;
export const CHAT_TITLE_MAX_LENGTH = 32;
export const CHAT_DEFAULT_TITLE = "新会话";

const TOOL_LABELS: Record<string, string> = {
  read_file: "读取文件",
  readfile: "读取文件",
  file_read: "读取文件",
  open_file: "读取文件",
  cat: "读取文件",
  read: "读取文件",
  write_file: "写入文件",
  edit_file: "编辑文件",
  apply_patch: "修改文件",
  run_cli: "运行 CLI",
  run_command: "运行 CLI",
  cli: "运行 CLI",
  shell: "运行 CLI",
  bash: "运行 CLI",
  terminal: "运行 CLI",
  execute: "运行命令",
  search: "搜索",
  grep: "搜索",
  find: "搜索",
  list_files: "列目录",
  ls: "列目录",
  list_dir: "列目录",
  web_search: "联网搜索",
  search_web: "联网搜索",
  fetch: "抓取网页",
  http: "抓取网页",
};

function pad2(value: number): string {
  return String(value).padStart(2, "0");
}

function finiteNumber(value: unknown): number | null {
  if (value === null || value === undefined || value === "") return null;
  const amount = Number(value);
  return Number.isFinite(amount) ? amount : null;
}

/** Compare session/message ids that may arrive as either numbers or strings. */
export function sameChatId(
  left: string | number | null | undefined,
  right: string | number | null | undefined,
): boolean {
  if (left === null || left === undefined || right === null || right === undefined) return false;
  return String(left) === String(right);
}

/** Trim, collapse whitespace and truncate a session title, falling back to a default. */
export function sessionTitle(title?: string | null, maxLength = CHAT_TITLE_MAX_LENGTH): string {
  const text = String(title ?? "")
    .replace(/\s+/g, " ")
    .trim();
  if (!text) return CHAT_DEFAULT_TITLE;
  const limit = Number.isFinite(maxLength) ? Math.max(1, Math.floor(maxLength)) : CHAT_TITLE_MAX_LENGTH;
  if (text.length <= limit) return text;
  if (limit === 1) return "…";
  return `${text.slice(0, limit - 1).trimEnd()}…`;
}

/** Compact Chinese label for session update timestamps. */
export function formatChatTime(value?: string | null, now: Date = new Date()): string {
  if (!value) return "—";
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return "—";
  const sameYear = date.getFullYear() === now.getFullYear();
  const sameDay =
    sameYear
    && date.getMonth() === now.getMonth()
    && date.getDate() === now.getDate();
  const time = `${pad2(date.getHours())}:${pad2(date.getMinutes())}`;
  if (sameDay) return time;
  if (sameYear) return `${date.getMonth() + 1}月${date.getDate()}日 ${time}`;
  return `${date.getFullYear()}-${pad2(date.getMonth() + 1)}-${pad2(date.getDate())}`;
}

/** One-line summary of provider/model, tokens and cost for an assistant message. */
export function messageUsageLabel(usage?: AgentChatUsage | null): string {
  if (!usage) return "";
  const parts: string[] = [];
  const provider = (usage.provider || "").trim();
  const model = (usage.model || "").trim();
  if (provider || model) parts.push(providerModelLabel(provider, model));

  const promptTokens = finiteNumber(usage.prompt_tokens);
  const completionTokens = finiteNumber(usage.completion_tokens);
  const totalTokens =
    finiteNumber(usage.total_tokens)
    ?? (promptTokens !== null || completionTokens !== null
      ? (promptTokens ?? 0) + (completionTokens ?? 0)
      : null);
  if (totalTokens !== null) parts.push(`${formatLlmTokens(totalTokens)} tokens`);

  const inputCost = finiteNumber(usage.input_cost);
  const outputCost = finiteNumber(usage.output_cost);
  const totalCost =
    finiteNumber(usage.total_cost)
    ?? (inputCost !== null || outputCost !== null ? (inputCost ?? 0) + (outputCost ?? 0) : null);
  if (totalCost !== null) parts.push(formatLlmCost(totalCost, usage.currency));

  return parts.join(" · ");
}

/** Detailed input/output breakdown for tooltips next to the compact usage label. */
export function messageUsageDetail(usage?: AgentChatUsage | null): string {
  if (!usage) return "";
  const parts: string[] = [];
  const promptTokens = finiteNumber(usage.prompt_tokens);
  const completionTokens = finiteNumber(usage.completion_tokens);
  if (promptTokens !== null || completionTokens !== null) {
    parts.push(
      `输入 ${formatLlmTokens(promptTokens ?? 0)} / 输出 ${formatLlmTokens(completionTokens ?? 0)}`,
    );
  }
  const inputCost = finiteNumber(usage.input_cost);
  const outputCost = finiteNumber(usage.output_cost);
  if (inputCost !== null || outputCost !== null) {
    parts.push(
      `输入费用 ${formatLlmCost(inputCost ?? 0, usage.currency)} / 输出费用 ${formatLlmCost(outputCost ?? 0, usage.currency)}`,
    );
  }
  return parts.join(" · ");
}

/** Append messages while updating entries with an existing id in place. */
export function mergeChatMessages(
  existing: AgentChatMessage[],
  incoming: AgentChatMessage | AgentChatMessage[] | null | undefined,
): AgentChatMessage[] {
  const result = Array.isArray(existing) ? [...existing] : [];
  const indexById = new Map<string, number>();
  result.forEach((message, index) => {
    if (!message || message.id === null || message.id === undefined) return;
    const key = String(message.id);
    if (key) indexById.set(key, index);
  });

  const list: AgentChatMessage[] = !incoming ? [] : Array.isArray(incoming) ? incoming : [incoming];
  for (const message of list) {
    if (!message) continue;
    const key = message.id === null || message.id === undefined ? "" : String(message.id);
    if (key && indexById.has(key)) {
      const at = indexById.get(key) as number;
      result[at] = { ...result[at], ...message };
    } else {
      if (key) indexById.set(key, result.length);
      result.push(message);
    }
  }
  return result;
}

export interface SendDisabledOptions {
  sending?: boolean;
  configured?: boolean;
  maxLength?: number;
}

/** Whether the composer must block submission (empty, too long, sending or unconfigured). */
export function isSendDisabled(content: string, options: SendDisabledOptions = {}): boolean {
  const { sending = false, configured = true, maxLength = CHAT_INPUT_MAX_LENGTH } = options;
  if (sending || !configured) return true;
  const text = content ?? "";
  if (text.length > maxLength) return true;
  return text.trim().length === 0;
}

/** Human-readable Chinese label for a tool identifier reported by the backend. */
export function chatToolLabel(tool?: string | null): string {
  const raw = String(tool ?? "").trim();
  if (!raw) return "工具调用";
  const key = raw.toLowerCase().replace(/[\s-]+/g, "_");
  return TOOL_LABELS[key] || raw;
}

/** Combine the tool label with its summary, collapsing whitespace. */
export function operationSummaryLabel(operation?: AgentChatOperation | null): string {
  if (!operation) return "";
  const tool = operation.tool || operation.action;
  const label = chatToolLabel(tool);
  const summary = String(operation.summary ?? "")
    .replace(/\s+/g, " ")
    .trim();
  if (!summary || summary === label) return label;
  return `${label}：${summary}`;
}

/** Format a session message count for the history list. */
export function chatMessageCountLabel(count?: number | null): string {
  const value = Number(count ?? 0);
  if (!Number.isFinite(value) || value <= 0) return "0 条消息";
  return `${Math.floor(value)} 条消息`;
}

export type ChatContentPart =
  | { type: "text"; content: string }
  | { type: "code"; content: string; language: string };

/**
 * Split plain assistant text into text and fenced code blocks so code keeps
 * its indentation and scrolls horizontally instead of wrapping.
 */
export function splitChatContent(content?: string | null): ChatContentPart[] {
  const raw = String(content ?? "");
  if (!raw) return [];
  const parts: ChatContentPart[] = [];
  let textLines: string[] = [];
  let codeLines: string[] = [];
  let inCode = false;
  let language = "";

  const flushText = () => {
    if (!textLines.length) return;
    const text = textLines.join("\n");
    textLines = [];
    if (text.trim() === "" && parts.length > 0) return;
    parts.push({ type: "text", content: text });
  };

  for (const line of raw.split("\n")) {
    const fence = /^```\s*([\w.+-]*)\s*$/.exec(line);
    if (fence) {
      if (inCode) {
        parts.push({ type: "code", content: codeLines.join("\n"), language });
        codeLines = [];
        language = "";
        inCode = false;
      } else {
        flushText();
        inCode = true;
        language = fence[1] || "";
        codeLines = [];
      }
      continue;
    }
    if (inCode) codeLines.push(line);
    else textLines.push(line);
  }

  if (inCode) {
    parts.push({ type: "code", content: codeLines.join("\n"), language });
  } else {
    flushText();
  }
  if (parts.length === 0) return [{ type: "text", content: raw }];
  return parts;
}
