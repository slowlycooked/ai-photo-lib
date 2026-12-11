import {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useMemo,
  useState,
  type ReactNode,
} from "react";
import { useQueryClient } from "@tanstack/react-query";
import { ApiError, authApi, type AuthSession } from "@/api";

type AuthStatus = "loading" | "authenticated" | "anonymous";

interface AuthContextValue {
  status: AuthStatus;
  session: AuthSession | null;
  login: (username: string, password: string) => Promise<void>;
  logout: () => Promise<void>;
}

/**
 * Optimistic session cache so a full page refresh renders the app immediately
 * instead of blocking on the "正在检查登录状态" screen while /auth/me is in
 * flight. The entry only holds the public session payload (same shape as the
 * /auth/me response; no cookie/secret material) and is only trusted while it
 * is younger than the server session timeout — older entries fall back to the
 * blocking check, and the background /auth/me revalidation reconciles any
 * stale entry (401 → anonymous).
 */
const SESSION_STORAGE_KEY = "ai-photo-web.auth.session.v1";

interface CachedSession {
  session: AuthSession;
  savedAt: number;
}

function readCachedSession(): AuthSession | null {
  try {
    const raw = window.localStorage.getItem(SESSION_STORAGE_KEY);
    if (!raw) return null;
    const cached = JSON.parse(raw) as CachedSession;
    if (!cached?.session || typeof cached.savedAt !== "number") return null;
    const maxAgeMs = Math.max(1, cached.session.sessionTimeoutMinutes) * 60_000;
    if (Date.now() - cached.savedAt > maxAgeMs) return null;
    return cached.session;
  } catch {
    return null;
  }
}

function persistSession(session: AuthSession): void {
  try {
    const cached: CachedSession = { session, savedAt: Date.now() };
    window.localStorage.setItem(SESSION_STORAGE_KEY, JSON.stringify(cached));
  } catch {
    // localStorage unavailable (private mode etc.) — optimistic refresh is
    // simply disabled; the blocking auth check still works.
  }
}

function clearPersistedSession(): void {
  try {
    window.localStorage.removeItem(SESSION_STORAGE_KEY);
  } catch {
    // ignore
  }
}

const AuthContext = createContext<AuthContextValue>({
  status: "loading",
  session: null,
  login: async () => {},
  logout: async () => {},
});

export function AuthProvider({ children }: { children: ReactNode }) {
  const queryClient = useQueryClient();
  const [status, setStatus] = useState<AuthStatus>(() =>
    readCachedSession() ? "authenticated" : "loading",
  );
  const [session, setSession] = useState<AuthSession | null>(() => readCachedSession());

  useEffect(() => {
    let cancelled = false;

    authApi
      .me()
      .then((nextSession) => {
        if (cancelled) return;
        persistSession(nextSession);
        setSession(nextSession);
        setStatus("authenticated");
      })
      .catch(() => {
        if (cancelled) return;
        clearPersistedSession();
        queryClient.clear();
        setSession(null);
        setStatus("anonymous");
      });

    return () => {
      cancelled = true;
    };
  }, [queryClient]);

  useEffect(() => {
    const handleExpired = () => {
      clearPersistedSession();
      queryClient.clear();
      setSession(null);
      setStatus("anonymous");
    };
    window.addEventListener("auth:expired", handleExpired);
    return () => window.removeEventListener("auth:expired", handleExpired);
  }, [queryClient]);

  const login = useCallback(async (username: string, password: string) => {
    const nextSession = await authApi.login(username, password);
    persistSession(nextSession);
    queryClient.clear();
    setSession(nextSession);
    setStatus("authenticated");
  }, [queryClient]);

  const logout = useCallback(async () => {
    try {
      await authApi.logout();
    } catch (error: unknown) {
      if (!(error instanceof ApiError && error.status === 401)) {
        throw error;
      }
    } finally {
      clearPersistedSession();
      queryClient.clear();
      setSession(null);
      setStatus("anonymous");
    }
  }, [queryClient]);

  const value = useMemo(
    () => ({ status, session, login, logout }),
    [status, session, login, logout],
  );

  return <AuthContext.Provider value={value}>{children}</AuthContext.Provider>;
}

export function useAuth() {
  return useContext(AuthContext);
}
