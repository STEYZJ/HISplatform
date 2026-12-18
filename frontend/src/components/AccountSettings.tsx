import { useState } from "react";
import {
  RiAtLine,
  RiCalendarLine,
  RiShieldUserLine,
  RiTimeLine,
  RiUserLine,
} from "@remixicon/react";
import { api, toast } from "@/lib/api";
import { useAuth } from "@/src/auth/AuthContext";
import { Avatar } from "@/components/base/avatar/avatar";
import { Button } from "@/components/base/buttons/button";
import { Input } from "@/components/base/input/input";
import { SectionHeader, Surface } from "@/src/components/ui";
import { MfaSettings } from "@/src/components/MfaSettings";
import { ApiTokensPanel } from "@/src/components/ApiTokensPanel";
import { NotificationSettingsPanel } from "@/src/components/NotificationSettingsPanel";
import { Tag } from "@/src/components/Tag";
import { tagLabel } from "@/lib/tags";
import { formatDate } from "@/lib/format";

export function AccountSettings() {
  const { user, refresh, passwordHint } = useAuth();
  const [displayName, setDisplayName] = useState(user?.display_name || "");
  const [currentPassword, setCurrentPassword] = useState("");
  const [newPassword, setNewPassword] = useState("");
  const [busy, setBusy] = useState(false);
  if (!user) return null;

  const name = user.display_name || user.username;
  const rows = [
    { icon: RiAtLine, label: "用户名", value: `@${user.username}` },
    { icon: RiShieldUserLine, label: "角色", value: tagLabel("user_role", user.role) },
    { icon: RiCalendarLine, label: "注册时间", value: formatDate(user.created_at) },
    { icon: RiTimeLine, label: "最近登录", value: formatDate(user.last_login_at) },
  ];

  const save = async () => {
    setBusy(true);
    try {
      const payload: Record<string, string> = {};
      if (displayName.trim() && displayName.trim() !== user.display_name) payload.display_name = displayName.trim();
      if (newPassword) {
        payload.current_password = currentPassword;
        payload.new_password = newPassword;
      }
      if (!Object.keys(payload).length) {
        toast("没有需要保存的修改");
        return;
      }
      await api.updateMe(payload);
      await refresh();
      setCurrentPassword("");
      setNewPassword("");
      toast("账号已更新");
    } catch (error) {
      toast(`更新失败：${(error as Error).message}`);
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="mx-auto flex w-full max-w-2xl flex-col gap-4">
      <Surface className="flex flex-col items-center gap-5">
        <Avatar
          size="lg"
          color="neutral"
          initials={name.slice(0, 1).toUpperCase()}
          alt={name}
          className="size-16 text-title-1-semibold"
        />
        <div className="flex flex-col items-center gap-1.5 text-center">
          <div className="text-title-2-medium text-text-primary">{name}</div>
          <div className="flex flex-wrap items-center justify-center gap-2 text-body-regular text-text-tertiary">
            <span>@{user.username}</span>
            <Tag domain="user_role" value={user.role} />
          </div>
        </div>

        <div className="flex w-full flex-col gap-2">
          {rows.map((row) => (
            <div key={row.label} className="flex min-h-12 items-center gap-3 rounded-xl bg-background-primary-default px-3 py-2.5">
              <row.icon className="size-5 shrink-0 text-foreground-icon-secondary" aria-hidden />
              <span className="text-body-regular text-text-secondary">{row.label}</span>
              <span className="ms-auto truncate text-right text-body-medium text-text-primary" title={row.value}>{row.value}</span>
            </div>
          ))}
        </div>
      </Surface>

      <Surface>
        <SectionHeader
          title={<span className="inline-flex items-center gap-2"><RiUserLine className="size-5 text-accent-400" />修改账号</span>}
          subtitle="更新显示名称或密码"
        />
        <div className="mt-4 grid gap-3 md:grid-cols-3">
          <Input label="显示名称" value={displayName} onChange={setDisplayName} />
          <Input label="当前密码" type="password" value={currentPassword} onChange={setCurrentPassword} placeholder="修改密码时填写" />
          <Input label="新密码" type="password" value={newPassword} onChange={setNewPassword} placeholder="至少 8 位" hint={passwordHint} />
        </div>
        <Button className="mt-4" variant="secondary" onClick={save} disabled={busy || Boolean(newPassword) && (!currentPassword || newPassword.length < 8)}>
          保存账号设置
        </Button>
      </Surface>

      <MfaSettings enabled={Boolean(user.mfa_enabled)} onChanged={refresh} />

      <ApiTokensPanel />

      <NotificationSettingsPanel />
    </div>
  );
}
