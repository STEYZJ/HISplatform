import { useRef, useState } from "react";
import { RiSparklingLine } from "@remixicon/react";
import { toast } from "@/lib/api";
import { Button } from "@/components/base/buttons/button";
import type { LLMWorkflowResponse } from "@/types";
import { AiWorkflowDialog, type AiWorkflowKind } from "./AiWorkflowDialog";

const ERROR_LABELS: Record<AiWorkflowKind, string> = {
  paper: "AI 校对/补全",
  dataset: "AI 诊断",
  model: "AI 诊断",
  run: "AI 分析",
};

function workflowErrorHint(message: string) {
  if (/未配置|尚未配置|没有配置|未设置|api\s*key|个人\s*api/i.test(message)) {
    return "请前往「智能体」页面的「个人 API 与走账」配置个人 API。";
  }
  if (/预算|额度|费用/.test(message)) {
    return "请前往「智能体」页面调整月度预算。";
  }
  return "";
}

export function AiWorkflowButton({
  kind,
  label,
  run,
  onApplied,
  variant = "secondary",
  size = "medium",
  disabled = false,
}: {
  kind: AiWorkflowKind;
  label: string;
  run: () => Promise<LLMWorkflowResponse>;
  onApplied?: () => void | Promise<void>;
  variant?: "primary" | "secondary";
  size?: "medium" | "small";
  disabled?: boolean;
}) {
  const [busy, setBusy] = useState(false);
  const [open, setOpen] = useState(false);
  const [response, setResponse] = useState<LLMWorkflowResponse | null>(null);
  const inFlight = useRef(false);

  const trigger = async () => {
    if (inFlight.current || busy || disabled) return;
    inFlight.current = true;
    setBusy(true);
    try {
      const result = await run();
      setResponse(result);
      setOpen(true);
      if (onApplied) {
        try {
          await onApplied();
        } catch {
          // Refresh failures should not hide a successful AI result.
        }
      }
    } catch (error) {
      const message = error instanceof Error ? error.message : String(error || "请求失败");
      const hint = workflowErrorHint(message);
      toast.error(`${ERROR_LABELS[kind]}失败：${message}${hint ? ` ${hint}` : ""}`);
    } finally {
      inFlight.current = false;
      setBusy(false);
    }
  };

  return (
    <>
      <Button
        variant={variant}
        size={size}
        leadingIcon={RiSparklingLine}
        onClick={() => void trigger()}
        disabled={disabled || busy}
        aria-busy={busy || undefined}
      >
        {busy ? "AI 处理中…" : label}
      </Button>
      <AiWorkflowDialog
        open={open}
        kind={kind}
        response={response}
        onClose={() => setOpen(false)}
      />
    </>
  );
}
