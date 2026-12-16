import { createContext, useCallback, useContext, useEffect, useMemo, useState, type ReactNode } from "react";
import { useQueryClient } from "@tanstack/react-query";
import { api } from "@/lib/api";
import type { AuthUser } from "@/types";
import { resolvePasswordHint } from "./password-policy";

interface AuthContextValue {
  user: AuthUser | null;
  setupRequired: boolean;
  passwordHint: string;
  loading: boolean;
  isAdmin: boolean;
  canEdit: boolean;
  login: (username: string, password: string) => Promise<void>;
  setup: (username: string, displayName: string, password: string) => Promise<void>;
  logout: () => Promise<void>;
  refresh: () => Promise<void>;
}

const AuthContext = createContext<AuthContextValue | null>(null);

export function AuthProvider({ children }: { children: ReactNode }) {
  const queryClient = useQueryClient();
  const [user, setUser] = useState<AuthUser | null>(null);
  const [setupRequired, setSetupRequired] = useState(false);
  const [passwordHint, setPasswordHint] = useState(resolvePasswordHint());
  const [loading, setLoading] = useState(true);

  const refresh = useCallback(async () => {
    try {
      const status = await api.authStatus();
      setSetupRequired(status.setup_required);
      setPasswordHint(resolvePasswordHint(status.password_hint));
      setUser(status.user);
    } catch {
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

  const login = useCallback(async (username: string, password: string) => {
    const result = await api.authLogin({ username, password });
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
    loading,
    isAdmin: user?.role === "admin",
    canEdit: user?.role === "admin" || user?.role === "researcher",
    login,
    setup,
    logout,
    refresh,
  }), [user, setupRequired, passwordHint, loading, login, setup, logout, refresh]);

  return <AuthContext.Provider value={value}>{children}</AuthContext.Provider>;
}

// oxlint-disable-next-line react/only-export-components -- Auth context intentionally exports both the provider and useAuth hook from one module
export function useAuth(): AuthContextValue {
  const value = useContext(AuthContext);
  if (!value) throw new Error("useAuth must be used inside AuthProvider");
  return value;
}
