import { useState, type FormEvent } from "react";
import {
  RiCheckLine,
  RiErrorWarningLine,
  RiFileCopyLine,
  RiLockPasswordLine,
  RiShieldKeyholeLine,
} from "@remixicon/react";
import { api, toast } from "@/lib/api";
import { Button } from "@/components/base/buttons/button";
import { LinkButton } from "@/components/base/buttons/link-button";
import { Chip } from "@/components/base/badges/chip";
import { Input } from "@/components/base/input/input";
import { SectionHeader, Surface } from "@/src/components/ui";
import {
  formatRecoveryCodes,
  isMfaCodeFormat,
  MFA_CODE_LENGTH,
  normalizeMfaCode,
  normalizeRecoveryCode,
} from "@/src/auth/mfa-policy";
import type { MfaDisablePayload, MfaSetupResult } from "@/types";

export function MfaSettings({
  enabled,
  onChanged,
}: {
  enabled: boolean;
  onChanged: () => Promise<void> | void;
}) {
  const [busy, setBusy] = useState<"setup" | "enable" | "disable" | null>(null);
  const [setup, setSetup] = useState<MfaSetupResult | null>(null);
  const [enableCode, setEnableCode] = useState("");
  const [recoveryCodes, setRecoveryCodes] = useState<string[] | null>(null);
  const [disableOpen, setDisableOpen] = useState(false);
  const [disablePassword, setDisablePassword] = useState("");
  const [disableMode, setDisableMode] = useState<"totp" | "recovery">("totp");
  const [disableCode, setDisableCode] = useState("");
  const [disableRecovery, setDisableRecovery] = useState("");

  const isEnabled = enabled || recoveryCodes !== null;

  const copyText = async (text: string, label: string) => {
    try {
      if (typeof navigator === "undefined" || !navigator.clipboard) {
        throw new Error("当前环境不支持剪贴板");
      }
      await navigator.clipboard.writeText(text);
      toast(`${label}已复制`);
    } catch {
      toast.error(`复制失败，请手动选择${label}`);
    }
  };

  const startSetup = async () => {
    setBusy("setup");
    try {
      const result = await api.authMfaSetup();
      setSetup(result);
      setEnableCode("");
    } catch (error) {
      toast.error(`设置双因素认证失败：${(error as Error).message}`);
    } finally {
      setBusy(null);
    }
  };

  const cancelSetup = () => {
    setSetup(null);
    setEnableCode("");
  };

  const enableMfa = async () => {
    if (!setup) return;
    const code = normalizeMfaCode(enableCode);
    if (!isMfaCodeFormat(code)) {
      toast.error(`请输入 ${MFA_CODE_LENGTH} 位数字验证码`);
      return;
    }
    setBusy("enable");
    try {
      const result = await api.authMfaEnable(code);
      setRecoveryCodes(formatRecoveryCodes(result.recovery_codes ?? []));
      setSetup(null);
      setEnableCode("");
      try {
        await onChanged();
      } catch {
        // 用户状态刷新失败不影响本次恢复码展示。
      }
      toast.success("双因素认证已启用");
    } catch (error) {
      toast.error(`启用失败：${(error as Error).message}`);
    } finally {
      setBusy(null);
    }
  };

  const closeRecoveryCodes = () => {
    setRecoveryCodes(null);
  };

  const openDisable = () => {
    setDisableOpen(true);
    setDisablePassword("");
    setDisableMode("totp");
    setDisableCode("");
    setDisableRecovery("");
  };

  const closeDisable = () => {
    setDisableOpen(false);
    setDisablePassword("");
    setDisableMode("totp");
    setDisableCode("");
    setDisableRecovery("");
  };

  const confirmDisable = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    if (!disablePassword) {
      toast.error("请输入当前密码");
      return;
    }
    const payload: MfaDisablePayload = { password: disablePassword };
    if (disableMode === "recovery") {
      const recovery = normalizeRecoveryCode(disableRecovery);
      if (!recovery) {
        toast.error("请输入恢复码");
        return;
      }
      payload.recovery_code = recovery;
    } else {
      const code = normalizeMfaCode(disableCode);
      if (!isMfaCodeFormat(code)) {
        toast.error(`请输入 ${MFA_CODE_LENGTH} 位数字验证码`);
        return;
      }
      payload.code = code;
    }
    setBusy("disable");
    try {
      await api.authMfaDisable(payload);
      closeDisable();
      try {
        await onChanged();
      } catch {
        // 关闭已成功，状态刷新失败时仍提示结果。
      }
      toast.success("双因素认证已关闭");
    } catch (error) {
      toast.error(`关闭失败：${(error as Error).message}`);
    } finally {
      setBusy(null);
    }
  };

  return (
    <Surface>
      <SectionHeader
        title={
          <span className="inline-flex items-center gap-2">
            <RiShieldKeyholeLine className="size-5 text-accent-400" aria-hidden />
            双因素认证（MFA）
          </span>
        }
        subtitle="使用验证器 App 的动态验证码保护账号登录。"
        actions={
          <Chip variant="bold" color={isEnabled ? "lime" : "neutral"}>
            {isEnabled ? "已启用" : "未启用"}
          </Chip>
        }
      />

      {recoveryCodes !== null ? (
        <div className="mt-4 flex flex-col gap-4">
          <div className="flex items-start gap-2 rounded-xl bg-status-yellow-background px-3 py-2.5 text-status-yellow-text">
            <RiErrorWarningLine className="mt-0.5 size-4 shrink-0" aria-hidden />
            <div className="min-w-0 text-body-regular">
              <div className="text-body-medium">请立即保存恢复码</div>
              <p className="mt-0.5">
                恢复码仅显示这一次，关闭后将不再展示。每个恢复码只能使用一次，可在无法使用验证器时用于登录或关闭双因素认证。
              </p>
            </div>
          </div>
          <div className="grid grid-cols-2 gap-2 sm:grid-cols-4">
            {recoveryCodes.map((code, index) => (
              <code
                key={`${code}-${index}`}
                className="rounded-lg bg-background-primary-default px-2 py-1.5 text-center font-mono text-body-medium text-text-primary select-all"
              >
                {code}
              </code>
            ))}
          </div>
          <div className="flex flex-wrap items-center gap-2">
            <Button
              variant="secondary"
              size="small"
              leadingIcon={RiFileCopyLine}
              onClick={() => void copyText(recoveryCodes.join("\n"), "恢复码")}
            >
              复制全部恢复码
            </Button>
            <Button
              leadingIcon={RiCheckLine}
              onClick={closeRecoveryCodes}
              disabled={busy === "enable"}
            >
              我已保存
            </Button>
          </div>
        </div>
      ) : enabled ? (
        <div className="mt-4 flex flex-col gap-3">
          <p className="text-body-regular text-text-secondary">
            双因素认证已启用。登录时除密码外，还需要输入验证器 App 中的 6 位动态验证码；如无法使用验证器，可使用恢复码登录。
          </p>
          {!disableOpen ? (
            <div>
              <Button
                variant="secondary"
                size="small"
                leadingIcon={RiLockPasswordLine}
                onClick={openDisable}
                disabled={busy !== null}
              >
                关闭双因素认证
              </Button>
            </div>
          ) : (
            <form
              onSubmit={(event) => void confirmDisable(event)}
              className="flex flex-col gap-3 rounded-xl bg-background-primary-default p-3"
            >
              <div className="text-body-medium text-text-primary">关闭双因素认证</div>
              <p className="text-body-regular text-text-secondary">
                请输入当前密码，并输入验证器验证码或恢复码以确认关闭。
              </p>
              <Input
                label="当前密码"
                type="password"
                autoComplete="current-password"
                value={disablePassword}
                onChange={setDisablePassword}
                isRequired
              />
              {disableMode === "recovery" ? (
                <Input
                  label="恢复码"
                  placeholder="例如 ABCD-EFGH"
                  autoComplete="one-time-code"
                  value={disableRecovery}
                  onChange={setDisableRecovery}
                  hint="每个恢复码只能使用一次。"
                  isRequired
                />
              ) : (
                <Input
                  label="验证码"
                  placeholder="输入 6 位数字"
                  inputMode="numeric"
                  autoComplete="one-time-code"
                  maxLength={MFA_CODE_LENGTH}
                  value={disableCode}
                  onChange={(value) => setDisableCode(value.replace(/\D/g, "").slice(0, MFA_CODE_LENGTH))}
                  hint="输入验证器 App 当前显示的 6 位验证码。"
                  isRequired
                />
              )}
              <div className="flex flex-wrap items-center gap-2">
                <Button
                  type="submit"
                  variant="danger"
                  leadingIcon={RiLockPasswordLine}
                  disabled={busy !== null}
                >
                  {busy === "disable" ? "关闭中…" : "确认关闭"}
                </Button>
                <Button variant="secondary" onClick={closeDisable} disabled={busy !== null}>
                  取消
                </Button>
                <LinkButton
                  type="button"
                  size="small"
                  variant="secondary"
                  onClick={() => {
                    setDisableMode((current) => (current === "totp" ? "recovery" : "totp"));
                  }}
                  disabled={busy !== null}
                >
                  {disableMode === "recovery" ? "使用验证器验证码" : "使用恢复码"}
                </LinkButton>
              </div>
            </form>
          )}
        </div>
      ) : setup ? (
        <div className="mt-4 flex flex-col gap-4">
          <div className="flex flex-col gap-3 rounded-xl bg-background-primary-default p-3">
            <div className="text-body-medium text-text-primary">1. 在验证器 App 中添加账号</div>
            <p className="text-body-regular text-text-secondary">
              打开 Google Authenticator、Microsoft Authenticator 或 1Password 等验证器 App，选择“手动输入密钥”，填写以下密钥（类型：基于时间，6 位数字，30 秒）。
            </p>
            <div className="flex flex-col gap-2 sm:flex-row sm:items-center">
              <code className="min-w-0 flex-1 break-all rounded-lg bg-background-tertiary-default px-3 py-2 font-mono text-body-medium text-text-primary select-all">
                {setup.secret}
              </code>
              <Button
                size="small"
                variant="secondary"
                leadingIcon={RiFileCopyLine}
                onClick={() => void copyText(setup.secret, "密钥")}
              >
                复制密钥
              </Button>
            </div>
            <div className="text-caption-1-medium text-text-tertiary">
              账号：{setup.issuer || "HISplatform"} / {setup.account || "当前账号"} · 也可复制 otpauth 链接：
            </div>
            <div className="flex flex-col gap-2 sm:flex-row sm:items-center">
              <code className="min-w-0 flex-1 break-all rounded-lg bg-background-tertiary-default px-3 py-2 font-mono text-caption-1-regular text-text-secondary select-all">
                {setup.otpauth_url}
              </code>
              <Button
                size="small"
                variant="secondary"
                leadingIcon={RiFileCopyLine}
                onClick={() => void copyText(setup.otpauth_url, "otpauth 链接")}
              >
                复制链接
              </Button>
            </div>
          </div>

          <form
            onSubmit={(event) => {
              event.preventDefault();
              void enableMfa();
            }}
            className="flex flex-col gap-3 rounded-xl bg-background-primary-default p-3"
          >
            <div className="text-body-medium text-text-primary">2. 输入验证码并启用</div>
            <Input
              label="验证码"
              placeholder="输入 6 位数字"
              inputMode="numeric"
              autoComplete="one-time-code"
              maxLength={MFA_CODE_LENGTH}
              value={enableCode}
              onChange={(value) => setEnableCode(value.replace(/\D/g, "").slice(0, MFA_CODE_LENGTH))}
              hint="输入验证器 App 当前显示的 6 位数字验证码。"
              isRequired
            />
            <div className="flex flex-wrap items-center gap-2">
              <Button
                type="submit"
                leadingIcon={RiCheckLine}
                disabled={busy !== null || !isMfaCodeFormat(enableCode)}
              >
                {busy === "enable" ? "启用中…" : "启用双因素认证"}
              </Button>
              <Button variant="secondary" onClick={cancelSetup} disabled={busy !== null}>
                取消设置
              </Button>
            </div>
          </form>
        </div>
      ) : (
        <div className="mt-4 flex flex-col gap-3">
          <p className="text-body-regular text-text-secondary">
            尚未启用双因素认证。启用后，登录时除密码外还需输入验证器 App 生成的 6 位动态验证码，并会获得 8 个一次性恢复码。
          </p>
          <div>
            <Button
              leadingIcon={RiShieldKeyholeLine}
              onClick={() => void startSetup()}
              disabled={busy !== null}
            >
              {busy === "setup" ? "正在生成密钥…" : "设置双因素认证"}
            </Button>
          </div>
        </div>
      )}
    </Surface>
  );
}
