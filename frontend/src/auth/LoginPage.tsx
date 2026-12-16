import { useState } from "react";
import { AuthCard } from "@/components/application/auth/auth-card";
import { toast } from "@/lib/api";
import { useAuth } from "./AuthContext";

export function LoginPage() {
  const { setupRequired, setup, login, passwordHint } = useAuth();
  const [busy, setBusy] = useState(false);

  const submit = async (data: FormData) => {
    const username = String(data.get("email") || "").trim();
    const displayName = String(data.get("name") || "").trim();
    const password = String(data.get("password") || "");
    const confirm = String(data.get("confirmPassword") || "");
    if (setupRequired && password.length < 8) {
      toast("密码至少需要 8 位");
      return;
    }
    if (setupRequired && password !== confirm) {
      toast("两次输入的密码不一致");
      return;
    }
    setBusy(true);
    try {
      if (setupRequired) {
        await setup(username, displayName, password);
      } else {
        await login(username, password);
      }
    } catch (error) {
      toast((error as Error).message);
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="flex min-h-dvh items-center justify-center bg-background-full p-4">
      <AuthCard
        mode={setupRequired ? "signup" : "signin"}
        providers={[]}
        confirmPassword={setupRequired}
        title={setupRequired ? "创建管理员" : "登录"}
        description={setupRequired ? "首次使用平台，请创建第一个管理员账号。" : "使用平台账号登录；没有账号请联系管理员。"}
        logo={<div className="flex size-10 items-center justify-center rounded-xl bg-accent-500 text-body-large-medium text-white">H</div>}
        nameLabel="显示名称"
        namePlaceholder=""
        identifierLabel="用户名"
        identifierPlaceholder=""
        identifierType="text"
        passwordLabel="密码"
        passwordPlaceholder={setupRequired ? "至少 8 位" : "输入密码"}
        passwordHint={setupRequired ? passwordHint : undefined}
        confirmPasswordLabel="确认密码"
        confirmPasswordPlaceholder="再次输入密码"
        submitLabel={setupRequired ? "创建并进入" : "登录"}
        showExtras={false}
        showSwitch={false}
        submitting={busy}
        footnote="HIS Platform · 本地部署"
        onSubmit={submit}
      />
    </div>
  );
}
