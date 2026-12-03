import { useState } from "react";
import { RiUserLine } from "@remixicon/react";
import { api, toast } from "@/lib/api";
import { useAuth } from "@/src/auth/AuthContext";
import { Button } from "@/components/base/buttons/button";
import { Input } from "@/components/base/input/input";
import { SectionHeader, Surface } from "@/src/components/ui";

const ROLE_LABELS = { admin: "管理员", researcher: "研究员", viewer: "只读" } as const;

export function AccountSettings() {
  const { user, refresh } = useAuth();
  const [displayName, setDisplayName] = useState(user?.display_name || "");
  const [currentPassword, setCurrentPassword] = useState("");
  const [newPassword, setNewPassword] = useState("");
  const [busy, setBusy] = useState(false);
  if (!user) return null;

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
    <Surface>
      <SectionHeader
        title={<span className="inline-flex items-center gap-2"><RiUserLine className="size-5 text-accent-400" />我的账号</span>}
        subtitle={`@${user.username} · ${ROLE_LABELS[user.role]}`}
      />
      <div className="mt-4 grid gap-3 md:grid-cols-3">
        <Input label="显示名称" value={displayName} onChange={setDisplayName} />
        <Input label="当前密码" type="password" value={currentPassword} onChange={setCurrentPassword} placeholder="修改密码时填写" />
        <Input label="新密码" type="password" value={newPassword} onChange={setNewPassword} placeholder="至少 8 位" />
      </div>
      <Button className="mt-4" variant="secondary" onClick={save} disabled={busy || Boolean(newPassword) && (!currentPassword || newPassword.length < 8)}>
        保存账号设置
      </Button>
    </Surface>
  );
}
