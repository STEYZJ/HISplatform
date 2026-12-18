import { createContext, useCallback, useContext, useEffect, useMemo, useState, type ReactNode } from "react";
import { useQueryClient } from "@tanstack/react-query";
import { api } from "@/lib/api";
import type { AuthLoginPayload, AuthUser, OidcStatus } from "@/types";
import { resolvePasswordHint } from "./password-policy";

interface AuthContextValue {
  user: AuthUser | null;
  setupRequired: boolean;
  passwordHint: string;
  oidc: OidcStatus;
  loading: boolean;
  isAdmin: boolean;
  canEdit: boolean;
  login: (username: string, password: string, options?: { mfa_code?: string; recovery_code?: string }) => Promise<void>;
  setup: (username: string, displayName: string, password: string) => Promise<void>;
  logout: () => Promise<void>;
  refresh: () => Promise<void>;
}

const DEFAULT_OIDC: OidcStatus = {
  enabled: false,
  provider_name: "SSO",
  login_url: "/api/auth/oidc/login",
};

function resolveOidcStatus(oidc?: OidcStatus | null): OidcStatus {
  if (!oidc) return DEFAULT_OIDC;
  return {
    enabled: Boolean(oidc.enabled),
    provider_name: oidc.provider_name?.trim() || DEFAULT_OIDC.provider_name,
    login_url: oidc.login_url?.trim() || DEFAULT_OIDC.login_url,
  };
}

const AuthContext = createContext<AuthContextValue | null>(null);

export function AuthProvider({ children }: { children: ReactNode }) {
  const queryClient = useQueryClient();
  const [user, setUser] = useState<AuthUser | null>(null);
  const [setupRequired, setSetupRequired] = useState(false);
  const [passwordHint, setPasswordHint] = useState(resolvePasswordHint());
  const [oidc, setOidc] = useState<OidcStatus>(DEFAULT_OIDC);
  const [loading, setLoading] = useState(true);

  const refresh = useCallback(async () => {
    try {
      const status = await api.authStatus();
      setSetupRequired(status.setup_required);
      setPasswordHint(resolvePasswordHint(status.password_hint));
      setOidc(resolveOidcStatus(status.oidc));
      setUser(status.user);
    } catch {
      setOidc(DEFAULT_OIDC);
      setUser(null);
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    // oxlint-disable-next-line react/set-state-in-effect -- initial auth status fetch synchronizes with the server session
    void refresh();
    const onUnauthorized = () => {
      setUser(null);
      void refresh();
    };
    window.addEventListener("hsi:unauthorized", onUnauthorized);
    return () => window.removeEventListener("hsi:unauthorized", onUnauthorized);
  }, [refresh]);

  const login = useCallback(async (
    username: string,
    password: string,
    options?: { mfa_code?: string; recovery_code?: string },
  ) => {
    const payload: AuthLoginPayload = { username, password };
    if (options?.mfa_code) payload.mfa_code = options.mfa_code;
    if (options?.recovery_code) payload.recovery_code = options.recovery_code;
    const result = await api.authLogin(payload);
    queryClient.clear();
    setUser(result.user);
    setSetupRequired(false);
  }, [queryClient]);

  const setup = useCallback(async (username: string, displayName: string, password: string) => {
    const result = await api.authSetup({ username, display_name: displayName, password });
    queryClient.clear();
    setUser(result.user);
    setSetupRequired(false);
  }, [queryClient]);

  const logout = useCallback(async () => {
    await api.authLogout().catch(() => undefined);
    queryClient.clear();
    setUser(null);
  }, [queryClient]);

  const value = useMemo<AuthContextValue>(() => ({
    user,
    setupRequired,
    passwordHint,
    oidc,
    loading,
    isAdmin: user?.role === "admin",
    canEdit: user?.role === "admin" || user?.role === "researcher",
    login,
    setup,
    logout,
    refresh,
  }), [user, setupRequired, passwordHint, oidc, loading, login, setup, logout, refresh]);

  return <AuthContext.Provider value={value}>{children}</AuthContext.Provider>;
}

// oxlint-disable-next-line react/only-export-components -- Auth context intentionally exports both the provider and useAuth hook from one module
export function useAuth(): AuthContextValue {
  const value = useContext(AuthContext);
  if (!value) throw new Error("useAuth must be used inside AuthProvider");
  return value;
}
