import { useState } from "react";
import { RiLockLine } from "@remixicon/react";
import { currentLlmMonth } from "@/lib/llm";
import { useAuth } from "@/src/auth/AuthContext";
import { Surface } from "@/src/components/ui";
import { LlmConfigPanel } from "./LlmConfigPanel";
import { LlmUsagePanel } from "./LlmUsagePanel";
import { LlmBillingPanel } from "./LlmBillingPanel";

export function AgentApiWorkspace() {
  const { canEdit, isAdmin } = useAuth();
  const [month, setMonth] = useState(() => currentLlmMonth());

  if (!canEdit) {
    return (
      <Surface className="flex flex-col gap-3">
        <div className="flex items-start gap-2">
          <RiLockLine className="mt-0.5 size-5 shrink-0 text-foreground-icon-secondary" />
          <div className="min-w-0">
            <div className="text-body-large-medium text-text-primary">需要编辑权限</div>
            <p className="mt-1 text-body-regular text-text-tertiary">
              个人 API 配置与 AI 走账仅对编辑者（管理员、研究员）开放。当前账号是只读角色，请联系管理员提升权限。
            </p>
          </div>
        </div>
      </Surface>
    );
  }

  return (
    <div className="flex flex-col gap-4">
      <LlmConfigPanel />
      <LlmUsagePanel month={month} onMonthChange={setMonth} />
      {isAdmin && <LlmBillingPanel month={month} />}
    </div>
  );
}
