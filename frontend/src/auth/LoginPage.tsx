import { useState, type FormEvent } from "react";
import {
  RiErrorWarningLine,
  RiLoginBoxLine,
  RiShieldKeyholeLine,
} from "@remixicon/react";
import { AuthCard } from "@/components/application/auth/auth-card";
import { Button, ButtonLink } from "@/components/base/buttons/button";
import { LinkButton } from "@/components/base/buttons/link-button";
import { Input } from "@/components/base/input/input";
import { toast } from "@/lib/api";
import { useAuth } from "./AuthContext";
import {
  isMfaCodeFormat,
  isMfaRequiredMessage,
  isMfaVerifyErrorMessage,
  MFA_CODE_LENGTH,
  normalizeMfaCode,
  normalizeRecoveryCode,
} from "./mfa-policy";

function readOidcError(): string | null {
  if (typeof window === "undefined") return null;
  const value = new URLSearchParams(window.location.search).get("oidc_error");
  const trimmed = value?.trim();
  return trimmed ? trimmed : null;
}

function removeOidcErrorQuery() {
  if (typeof window === "undefined") return;
  const params = new URLSearchParams(window.location.search);
  if (!params.has("oidc_error")) return;
  params.delete("oidc_error");
  const query = params.toString();
  const next = `${window.location.pathname}${query ? `?${query}` : ""}${window.location.hash}`;
  window.history.replaceState(window.history.state, "", next);
}

export function LoginPage() {
  const { setupRequired, setup, login, passwordHint, oidc } = useAuth();
  const [busy, setBusy] = useState(false);
  const [oidcError, setOidcError] = useState<string | null>(() => readOidcError());
  const [mfaRequired, setMfaRequired] = useState(false);
  const [mfaCredentials, setMfaCredentials] = useState<{ username: string; password: string } | null>(null);
  const [mfaMode, setMfaMode] = useState<"totp" | "recovery">("totp");
  const [mfaCode, setMfaCode] = useState("");
  const [recoveryCode, setRecoveryCode] = useState("");
  const [mfaError, setMfaError] = useState<string | null>(null);

  const dismissOidcError = () => {
    setOidcError(null);
    removeOidcErrorQuery();
  };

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
      const message = (error as Error).message || "登录失败";
      if (!setupRequired && isMfaRequiredMessage(message)) {
        setMfaCredentials({ username, password });
        setMfaMode("totp");
        setMfaCode("");
        setRecoveryCode("");
        setMfaError(isMfaVerifyErrorMessage(message) ? message : null);
        setMfaRequired(true);
      } else {
        toast(message);
      }
    } finally {
      setBusy(false);
    }
  };

  const submitMfa = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    if (!mfaCredentials) return;
    const usingRecovery = mfaMode === "recovery";
    const code = normalizeMfaCode(mfaCode);
    const recovery = normalizeRecoveryCode(recoveryCode);
    if (usingRecovery) {
      if (!recovery) {
        setMfaError("请输入恢复码");
        return;
      }
    } else if (!isMfaCodeFormat(code)) {
      setMfaError(`请输入 ${MFA_CODE_LENGTH} 位数字验证码`);
      return;
    }
    setBusy(true);
    setMfaError(null);
    try {
      await login(
        mfaCredentials.username,
        mfaCredentials.password,
        usingRecovery ? { recovery_code: recovery } : { mfa_code: code },
      );
    } catch (error) {
      setMfaError((error as Error).message || "验证失败，请重试");
    } finally {
      setBusy(false);
    }
  };

  const toggleMfaMode = () => {
    setMfaMode((current) => (current === "totp" ? "recovery" : "totp"));
    setMfaError(null);
  };

  const backToLogin = () => {
    setMfaRequired(false);
    setMfaCredentials(null);
    setMfaMode("totp");
    setMfaCode("");
    setRecoveryCode("");
    setMfaError(null);
  };

  if (mfaRequired && mfaCredentials) {
    return (
      <div className="flex min-h-dvh items-center justify-center bg-background-full p-4">
        <div className="flex w-full flex-col items-center gap-4">
          <div className="flex w-full max-w-[400px] flex-col rounded-3xl border border-border-button-default bg-background-primary-default p-6 shadow-xs sm:p-8 dark:bg-background-secondary-default">
            <div className="mb-5 flex">
              <div className="flex size-10 items-center justify-center rounded-xl bg-accent-500 text-text-white">
                <RiShieldKeyholeLine className="size-5" aria-hidden />
              </div>
            </div>
            <div className="flex flex-col gap-1.5">
              <h1 className="text-title-2-medium text-text-primary">双因素验证</h1>
              <p className="text-body-regular text-text-secondary">
                {mfaMode === "recovery"
                  ? `请输入 @${mfaCredentials.username} 的恢复码以完成登录。`
                  : `请输入 @${mfaCredentials.username} 的验证器 6 位验证码以完成登录。`}
              </p>
            </div>

            {mfaError ? (
              <div
                role="alert"
                className="mt-4 flex items-start gap-2 rounded-xl border border-border-error-default bg-background-tertiary-error px-3 py-2 text-body-regular text-text-error-primary"
              >
                <RiErrorWarningLine className="mt-0.5 size-4 shrink-0" aria-hidden />
                <span className="min-w-0 break-words">{mfaError}</span>
              </div>
            ) : null}

            <form onSubmit={submitMfa} className="mt-6 flex flex-col gap-4">
              {mfaMode === "recovery" ? (
                <Input
                  name="recovery_code"
                  label="恢复码"
                  placeholder="例如 ABCD-EFGH"
                  autoComplete="one-time-code"
                  value={recoveryCode}
                  onChange={setRecoveryCode}
                  hint="恢复码仅在开启双因素认证时显示一次，每个恢复码只能使用一次。"
                  isRequired
                />
              ) : (
                <Input
                  name="mfa_code"
                  label="验证码"
                  placeholder="6 位数字"
                  inputMode="numeric"
                  autoComplete="one-time-code"
                  maxLength={MFA_CODE_LENGTH}
                  value={mfaCode}
                  onChange={(value) => setMfaCode(value.replace(/\D/g, "").slice(0, MFA_CODE_LENGTH))}
                  hint="打开验证器 App，输入当前显示的 6 位验证码。"
                  isRequired
                />
              )}
              <Button type="submit" className="w-full" disabled={busy}>
                {busy ? "验证中…" : "验证并登录"}
              </Button>
            </form>

            <div className="mt-4 flex items-center justify-between gap-2">
              <LinkButton
                type="button"
                size="small"
                variant="secondary"
                onClick={toggleMfaMode}
                disabled={busy}
              >
                {mfaMode === "recovery" ? "使用验证器验证码" : "使用恢复码"}
              </LinkButton>
              <LinkButton
                type="button"
                size="small"
                variant="secondary"
                onClick={backToLogin}
                disabled={busy}
              >
                返回
              </LinkButton>
            </div>
          </div>
          <p className="max-w-[520px] text-center text-caption-1-regular text-text-tertiary">
            HIS Platform · 本地部署
          </p>
        </div>
      </div>
    );
  }

  const description = (
    <span className="flex flex-col gap-3">
      <span className="block">
        {setupRequired ? "首次使用平台，请创建第一个管理员账号。" : "使用平台账号登录；没有账号请联系管理员。"}
      </span>
      {oidcError ? (
        <span
          role="alert"
          className="flex items-start gap-2 rounded-xl border border-border-error-default bg-background-tertiary-error px-3 py-2 text-start text-body-regular text-text-error-primary"
        >
          <RiErrorWarningLine className="mt-0.5 size-4 shrink-0" aria-hidden />
          <span className="min-w-0 flex-1">
            <span className="block break-words">{oidcError}</span>
            <span className="mt-1 flex justify-end">
              <LinkButton type="button" size="xs" variant="secondary" onClick={dismissOidcError}>
                关闭
              </LinkButton>
            </span>
          </span>
        </span>
      ) : null}
      {!setupRequired && oidc.enabled ? (
        <ButtonLink
          href={oidc.login_url}
          variant="secondary"
          className="w-full"
          leadingIcon={RiLoginBoxLine}
        >
          使用 {oidc.provider_name} 登录
        </ButtonLink>
      ) : null}
    </span>
  );

  return (
    <div className="flex min-h-dvh items-center justify-center bg-background-full p-4">
      <AuthCard
        mode={setupRequired ? "signup" : "signin"}
        providers={[]}
        confirmPassword={setupRequired}
        title={setupRequired ? "创建管理员" : "登录"}
        description={description}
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
