import { useCallback, useEffect, useState } from "react";
import {
  RiInformationLine,
  RiNotification3Line,
  RiSaveLine,
} from "@remixicon/react";
import { api, toast } from "@/lib/api";
import { Button } from "@/components/base/buttons/button";
import { Input } from "@/components/base/input/input";
import { SectionHeader, Surface } from "@/src/components/ui";
import { SwitchField } from "@/src/components/SwitchField";
import type { NotificationSettings } from "@/types";

export function NotificationSettingsPanel() {
  const [webhookUrl, setWebhookUrl] = useState("");
  const [email, setEmail] = useState("");
  const [onSuccess, setOnSuccess] = useState(false);
  const [onFailure, setOnFailure] = useState(false);
  const [loading, setLoading] = useState(true);
  const [loaded, setLoaded] = useState(false);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const applySettings = useCallback((data: NotificationSettings) => {
    setWebhookUrl(data.webhook_url || "");
    setEmail(data.email || "");
    setOnSuccess(Boolean(data.on_success));
    setOnFailure(Boolean(data.on_failure));
    setLoaded(true);
  }, []);

  useEffect(() => {
    let active = true;
    api.authNotifications()
      .then((data) => {
        if (!active) return;
        applySettings(data);
        setError(null);
      })
      .catch((err) => {
        if (!active) return;
        const message = err instanceof Error ? err.message : String(err);
        setError(message);
        toast.error(`加载通知设置失败：${message}`);
      })
      .finally(() => {
        if (active) setLoading(false);
      });
    return () => {
      active = false;
    };
  }, [applySettings]);

  const retry = async () => {
    setLoading(true);
    setError(null);
    try {
      const data = await api.authNotifications();
      applySettings(data);
    } catch (err) {
      const message = err instanceof Error ? err.message : String(err);
      setError(message);
      toast.error(`加载通知设置失败：${message}`);
    } finally {
      setLoading(false);
    }
  };

  const save = async () => {
    if (saving) return;
    setSaving(true);
    try {
      const data = await api.authUpdateNotifications({
        webhook_url: webhookUrl.trim(),
        email: email.trim(),
        on_success: onSuccess,
        on_failure: onFailure,
      });
      applySettings(data);
      setError(null);
      toast.success("通知设置已保存");
    } catch (err) {
      toast.error(`保存失败：${err instanceof Error ? err.message : String(err)}`);
    } finally {
      setSaving(false);
    }
  };

  return (
    <Surface>
      <SectionHeader
        title={
          <span className="inline-flex items-center gap-2">
            <RiNotification3Line className="size-5 text-accent-400" aria-hidden />
            实验通知
          </span>
        }
        subtitle="实验成功或失败时通过 Webhook 或邮件通知你。"
      />

      <div className="mt-4 flex items-start gap-2 rounded-xl bg-background-primary-default px-3 py-2.5 text-caption-1-medium text-text-tertiary">
        <RiInformationLine className="mt-0.5 size-4 shrink-0 text-accent-400" aria-hidden />
        <p>
          Webhook 与邮件通道相互独立：留空 Webhook URL 或邮箱地址即可关闭对应通道。邮件通知需要服务器配置 SMTP 后才会发送。
        </p>
      </div>

      {error && !loaded ? (
        <div className="mt-4 flex flex-col items-center gap-3 rounded-xl bg-background-primary-default/40 px-4 py-6 text-center">
          <p className="text-body-regular text-text-secondary">加载通知设置失败：{error}</p>
          <Button size="small" variant="secondary" onClick={() => void retry()}>
            重试
          </Button>
        </div>
      ) : (
        <>
          <div className="mt-4 grid gap-3 md:grid-cols-2">
            <Input
              label="Webhook URL"
              placeholder="https://example.com/hooks/hisplatform"
              inputDir="ltr"
              value={webhookUrl}
              onChange={setWebhookUrl}
              hint="留空则关闭 Webhook 通知。"
            />
            <Input
              label="通知邮箱"
              type="email"
              placeholder="you@example.com"
              inputDir="ltr"
              value={email}
              onChange={setEmail}
              hint="留空则关闭邮件通知；需要服务器配置 SMTP 才会发邮件。"
            />
          </div>
          <div className="mt-3 grid gap-3 md:grid-cols-2">
            <SwitchField
              label="实验成功通知"
              isSelected={onSuccess}
              onChange={setOnSuccess}
              hint="实验完成（completed）时通知。"
            />
            <SwitchField
              label="实验失败通知"
              isSelected={onFailure}
              onChange={setOnFailure}
              hint="实验失败（failed）时通知。"
            />
          </div>
          <div className="mt-4">
            <Button
              leadingIcon={RiSaveLine}
              onClick={() => void save()}
              disabled={saving || loading || !loaded}
            >
              {saving ? "保存中…" : loading ? "加载中…" : "保存通知设置"}
            </Button>
          </div>
        </>
      )}
    </Surface>
  );
}
