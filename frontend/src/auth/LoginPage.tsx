import { useState } from "react";
import { Button } from "@/components/base/buttons/button";
import { Input } from "@/components/base/input/input";
import { Surface } from "@/src/components/ui";
import { useAuth } from "./AuthContext";

export function LoginPage() {
  const { setupRequired, setup, login } = useAuth();
  const [username, setUsername] = useState("");
  const [displayName, setDisplayName] = useState("");
  const [password, setPassword] = useState("");
  const [confirm, setConfirm] = useState("");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);

  const submit = async () => {
    setError("");
    if (setupRequired && password !== confirm) {
      setError("两次输入的密码不一致");
      return;
    }
    setBusy(true);
    try {
      if (setupRequired) {
        await setup(username.trim(), displayName.trim(), password);
      } else {
        await login(username.trim(), password);
      }
    } catch (err) {
      setError((err as Error).message);
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="flex min-h-dvh items-center justify-center bg-background-full p-4">
      <div className="w-full max-w-[420px]">
        <div className="mb-6 flex items-center gap-3">
          <div className="flex size-11 items-center justify-center rounded-2xl bg-accent-500 text-title-3-semibold text-white">H</div>
          <div>
            <div className="text-title-3-semibold text-text-primary">HIS Platform</div>
            <div className="text-caption-1-medium text-text-tertiary">高光谱分类实验平台</div>
          </div>
        </div>
        <Surface className="p-6">
          <div className="text-title-2-medium text-text-primary">{setupRequired ? "创建管理员" : "登录"}</div>
          <p className="mt-1 text-body-regular text-text-tertiary">
            {setupRequired ? "首次使用平台，请创建第一个管理员账号。" : "使用平台账号登录；没有账号请联系管理员。"}
          </p>
          <div className="mt-5 flex flex-col gap-3">
            <Input label="用户名" value={username} onChange={setUsername} placeholder="例如 lzj" autoFocus />
            {setupRequired && (
              <Input label="显示名称" value={displayName} onChange={setDisplayName} placeholder="例如 李老师" />
            )}
            <Input label="密码" type="password" value={password} onChange={setPassword} placeholder={setupRequired ? "至少 8 位" : "输入密码"} />
            {setupRequired && (
              <Input label="确认密码" type="password" value={confirm} onChange={setConfirm} placeholder="再次输入密码" />
            )}
          </div>
          {error && <div className="mt-3 rounded-lg bg-status-rose-background px-3 py-2 text-caption-1-medium text-status-rose-text">{error}</div>}
          <Button
            className="mt-5 w-full"
            onClick={submit}
            disabled={busy || !username.trim() || !password || (setupRequired && !confirm)}
          >
            {busy ? "请稍候…" : setupRequired ? "创建并进入" : "登录"}
          </Button>
        </Surface>
        <div className="mt-4 text-center text-caption-2-regular text-text-tertiary">HIS Platform · 本地部署</div>
      </div>
    </div>
  );
}
