import { RiRobot2Line } from "@remixicon/react";
import { formatLlmCost, formatLlmTokens, providerModelLabel } from "@/lib/llm";
import { Button } from "@/components/base/buttons/button";
import { Chip } from "@/components/base/badges/chip";
import { Modal, ModalBody, ModalFooter, ModalHeader } from "@/components/base/modal/modal";
import type { LLMWorkflowResponse } from "@/types";

export type AiWorkflowKind = "paper" | "dataset" | "model" | "run";

interface WorkflowSection {
  key: string;
  label: string;
}

const DIALOG_META: Record<AiWorkflowKind, { title: string; description: string }> = {
  paper: {
    title: "文献 AI 校对/补全结果",
    description: "以下为 AI 返回的校对与补全建议，并展示已写回的字段和标签。",
  },
  dataset: {
    title: "数据集 AI 诊断结果",
    description: "以下为 AI 对当前数据集版本给出的诊断与后续步骤建议。",
  },
  model: {
    title: "模型 AI 诊断结果",
    description: "以下为 AI 对模型配置与实验表现给出的诊断和测试建议。",
  },
  run: {
    title: "实验 AI 分析结果",
    description: "以下为 AI 对本次实验结果、指标与资源开销给出的分析。",
  },
};

const WORKFLOW_SECTIONS: Record<AiWorkflowKind, WorkflowSection[]> = {
  paper: [
    { key: "summary", label: "摘要" },
    { key: "suggested_tags", label: "建议标签" },
    { key: "suggested_notes", label: "建议笔记" },
    { key: "warnings", label: "注意事项" },
  ],
  dataset: [
    { key: "summary", label: "摘要" },
    { key: "diagnosis", label: "诊断" },
    { key: "risks", label: "风险" },
    { key: "suggested_steps", label: "建议步骤" },
    { key: "recommended_protocol", label: "推荐协议" },
  ],
  model: [
    { key: "summary", label: "摘要" },
    { key: "readiness", label: "就绪度评估" },
    { key: "issues", label: "发现问题" },
    { key: "adapter_improvements", label: "适配器改进建议" },
    { key: "test_plan", label: "测试计划" },
  ],
  run: [
    { key: "summary", label: "摘要" },
    { key: "strengths", label: "亮点" },
    { key: "concerns", label: "关注点" },
    { key: "next_experiments", label: "后续实验建议" },
    { key: "parameter_suggestions", label: "参数建议" },
  ],
};

const PAPER_FIELD_LABELS: Record<string, string> = {
  title: "标题",
  authors: "作者",
  venue: "期刊 / 会议",
  year: "年份",
  doi: "DOI",
  url: "链接",
  abstract: "摘要",
  notes: "笔记",
  tags: "标签",
  keywords: "关键词",
  status: "阅读状态",
  partition: "分区",
};

const TASK_STATUS_LABELS: Record<string, string> = {
  queued: "排队中",
  running: "处理中",
  succeeded: "已完成",
  completed: "已完成",
  failed: "失败",
  cancelled: "已取消",
};

function hasRenderableValue(value: unknown): boolean {
  if (value === null || value === undefined) return false;
  if (typeof value === "string") return value.trim().length > 0;
  if (Array.isArray(value)) return value.length > 0;
  if (typeof value === "object") return Object.keys(value as Record<string, unknown>).length > 0;
  return true;
}

function formatInlineValue(value: unknown): string {
  if (value === null || value === undefined) return "—";
  if (typeof value === "string") return value;
  if (typeof value === "number" || typeof value === "boolean") return String(value);
  try {
    return JSON.stringify(value, null, 2);
  } catch {
    return String(value);
  }
}

function ResultList({ items }: { items: unknown[] }) {
  return (
    <ul className="flex list-disc flex-col gap-1.5 ps-5 marker:text-text-tertiary">
      {items.map((item, index) => (
        <li key={index} className="whitespace-pre-wrap break-words text-body-regular text-text-secondary">
          {item !== null && typeof item === "object" ? (
            Array.isArray(item) ? (
              formatInlineValue(item)
            ) : (
              <div className="flex flex-col gap-1">
                {Object.entries(item as Record<string, unknown>).map(([key, value]) => (
                  <div key={key} className="whitespace-pre-wrap break-words">
                    <span className="text-text-tertiary">{key}：</span>
                    <span>{formatInlineValue(value)}</span>
                  </div>
                ))}
              </div>
            )
          ) : (
            formatInlineValue(item)
          )}
        </li>
      ))}
    </ul>
  );
}

function ResultValue({ value }: { value: unknown }) {
  if (Array.isArray(value)) return <ResultList items={value} />;
  if (value !== null && typeof value === "object") {
    return (
      <div className="flex flex-col gap-2">
        {Object.entries(value as Record<string, unknown>).map(([key, item]) => (
          <div key={key} className="rounded-lg bg-background-secondary-default px-2.5 py-2">
            <div className="text-caption-2-medium text-text-tertiary">{key}</div>
            <div className="mt-0.5 whitespace-pre-wrap break-words text-body-regular text-text-secondary">
              {formatInlineValue(item)}
            </div>
          </div>
        ))}
      </div>
    );
  }
  return (
    <p className="whitespace-pre-wrap break-words text-body-regular text-text-secondary">
      {formatInlineValue(value)}
    </p>
  );
}

function ResultSection({ label, value }: { label: string; value: unknown }) {
  if (!hasRenderableValue(value)) return null;
  return (
    <section className="rounded-xl bg-background-primary-default p-3">
      <h3 className="text-caption-1-medium text-text-tertiary">{label}</h3>
      <div className="mt-2">
        <ResultValue value={value} />
      </div>
    </section>
  );
}

export function AiWorkflowDialog({
  open,
  kind,
  response,
  onClose,
}: {
  open: boolean;
  kind: AiWorkflowKind;
  response: LLMWorkflowResponse | null;
  onClose: () => void;
}) {
  const meta = DIALOG_META[kind];
  const sections = WORKFLOW_SECTIONS[kind];

  return (
    <Modal
      isOpen={open && Boolean(response)}
      onOpenChange={(value) => {
        if (!value) onClose();
      }}
      size="lg"
    >
      {response && (
        <>
          <ModalHeader title={meta.title} description={meta.description} />
          <ModalBody className="flex flex-col gap-3">
            <div className="flex flex-wrap items-center gap-2">
              {response.task && (
                <Chip color="purple" variant="caption">任务 #{response.task.id}</Chip>
              )}
              {response.task?.status && (
                <Chip color="neutral" variant="caption">
                  {TASK_STATUS_LABELS[response.task.status] || response.task.status}
                </Chip>
              )}
            </div>

            {response.usage && (
              <section className="rounded-xl bg-background-primary-default p-3">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <span className="inline-flex min-w-0 items-center gap-1.5 text-body-medium text-text-primary">
                    <RiRobot2Line className="size-4 shrink-0 text-accent-400" />
                    <span className="truncate" title={providerModelLabel(response.usage.provider, response.usage.model)}>
                      {providerModelLabel(response.usage.provider, response.usage.model)}
                    </span>
                  </span>
                  <span className="font-mono text-body-medium tabular-nums text-text-primary">
                    {formatLlmCost(response.usage.total_cost, response.usage.currency)}
                  </span>
                </div>
                <div className="mt-2 flex flex-wrap gap-x-4 gap-y-1 text-caption-1-medium text-text-tertiary">
                  <span>总 tokens：{formatLlmTokens(response.usage.total_tokens)}</span>
                  <span>输入：{formatLlmTokens(response.usage.prompt_tokens)}</span>
                  <span>输出：{formatLlmTokens(response.usage.completion_tokens)}</span>
                </div>
                <p className="mt-2 text-caption-2-regular text-text-tertiary">
                  本次调用已计入你的个人走账，费用按配置单价估算，实际扣费以服务商账单为准。
                </p>
              </section>
            )}

            {(() => {
              const appliedFields = response.applied?.fields || [];
              const appliedTags = response.applied?.tags || [];
              if (kind !== "paper" && !appliedFields.length && !appliedTags.length) return null;
              return (
                <section className="rounded-xl bg-background-primary-default p-3">
                  <h3 className="text-caption-1-medium text-text-tertiary">自动写回</h3>
                  <div className="mt-2 flex flex-col gap-2.5">
                    <div>
                      <div className="text-caption-2-medium text-text-tertiary">已写回字段</div>
                      {appliedFields.length ? (
                        <div className="mt-1 flex flex-wrap gap-1.5">
                          {appliedFields.map((field) => (
                            <Chip key={field} color="blue" variant="caption" title={field}>
                              {PAPER_FIELD_LABELS[field] || field}
                            </Chip>
                          ))}
                        </div>
                      ) : (
                        <div className="mt-1 text-caption-1-medium text-text-tertiary">未修改字段</div>
                      )}
                    </div>
                    <div>
                      <div className="text-caption-2-medium text-text-tertiary">已写回标签</div>
                      {appliedTags.length ? (
                        <div className="mt-1 flex flex-wrap gap-1.5">
                          {appliedTags.map((tag) => (
                            <Chip key={tag} color="cyan" variant="caption">{tag}</Chip>
                          ))}
                        </div>
                      ) : (
                        <div className="mt-1 text-caption-1-medium text-text-tertiary">未修改标签</div>
                      )}
                    </div>
                  </div>
                </section>
              );
            })()}

            {sections.map((section) => (
              <ResultSection key={section.key} label={section.label} value={response.result?.[section.key]} />
            ))}

            {(() => {
              const knownKeys = new Set(sections.map((section) => section.key));
              const extraEntries = Object.entries(response.result || {}).filter(
                ([key, value]) => !knownKeys.has(key) && !["applied", "usage", "task"].includes(key) && hasRenderableValue(value),
              );
              if (!extraEntries.length) return null;
              return (
                <section className="rounded-xl bg-background-primary-default p-3">
                  <h3 className="text-caption-1-medium text-text-tertiary">补充信息</h3>
                  <div className="mt-2 flex flex-col gap-2.5">
                    {extraEntries.map(([key, value]) => (
                      <div key={key}>
                        <div className="text-caption-2-medium text-text-tertiary">{key}</div>
                        <div className="mt-1">
                          <ResultValue value={value} />
                        </div>
                      </div>
                    ))}
                  </div>
                </section>
              );
            })()}
          </ModalBody>
          <ModalFooter>
            <Button variant="secondary" onClick={onClose}>关闭</Button>
          </ModalFooter>
        </>
      )}
    </Modal>
  );
}
