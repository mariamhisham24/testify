"use client";

/**
 * Auth state. The cached user renders instantly; /api/auth/me then
 * refreshes credits/plan from the server (the cache is never trusted
 * for anything that spends money — the backend re-derives it all).
 */

import {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useMemo,
  useState,
  useSyncExternalStore,
  type ReactNode,
} from "react";
import { useRouter } from "next/navigation";
import {
  authApi,
  clearSession,
  getCachedUser,
  getToken,
  saveSession,
  saveUser,
  type AuthResponse,
  type User,
} from "./api";

interface AuthContextValue {
  user: User | null;
  /** True until the first /me check settles (or no token exists). */
  loading: boolean;
  signIn: (auth: AuthResponse) => void;
  signOut: () => void;
  refreshUser: () => Promise<void>;
}

const AuthContext = createContext<AuthContextValue | null>(null);

let cachedRaw: string | null | undefined;
let cachedParsed: User | null = null;

function getCachedSnapshot(): User | null {
  const raw = window.localStorage.getItem("testify_user");
  if (raw !== cachedRaw) {
    cachedRaw = raw;
    cachedParsed = getCachedUser();
  }
  return cachedParsed;
}

function subscribeNoop(): () => void {
  return () => undefined;
}

export function AuthProvider({ children }: { children: ReactNode }) {
  const cachedUser = useSyncExternalStore(
    subscribeNoop,
    getCachedSnapshot,
    () => null,
  );
  const [freshUser, setFreshUser] = useState<User | null | undefined>(undefined);
  const [loading, setLoading] = useState(true);
  // Hydration guard: the server cannot see localStorage, so it
  // renders logged-out chrome (Header nav "/", "/#how", Sign in).
  // Exposing the cached user on the first client render made React
  // hydrate against different markup ("/dashboard", Dashboard) and
  // throw a hydration mismatch. Hold user=null until mounted so
  // first client render == server render everywhere (Header,
  // landing CTA); the cached user appears right after mount —
  // same paint the SSR HTML already showed, no new flash.
  const mounted = useSyncExternalStore(
    subscribeNoop,
    () => true,
    () => false,
  );
  const user = !mounted
    ? null
    : freshUser === undefined
      ? cachedUser
      : freshUser;

  const refreshUser = useCallback(async () => {
    if (!getToken()) {
      setFreshUser(null);
      setLoading(false);
      return;
    }
    try {
      const me = await authApi.me();
      setFreshUser(me);
      saveUser(me);
    } catch {
      // api() already cleared the session on 401.
      setFreshUser(null);
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    let cancelled = false;
    void (async () => {
      if (!cancelled) await refreshUser();
    })();
    return () => {
      cancelled = true;
    };
  }, [refreshUser]);

  const value = useMemo<AuthContextValue>(
    () => ({
      user,
      loading,
      signIn: (auth) => {
        saveSession(auth);
        setFreshUser(auth.user);
        setLoading(false);
      },
      signOut: () => {
        clearSession();
        setFreshUser(null);
      },
      refreshUser,
    }),
    [user, loading, refreshUser],
  );

  return <AuthContext.Provider value={value}>{children}</AuthContext.Provider>;
}

export function useAuth(): AuthContextValue {
  const ctx = useContext(AuthContext);
  if (!ctx) throw new Error("useAuth must be used inside AuthProvider");
  return ctx;
}

/** Wrap app pages: redirects to /login when there is no session. */
export function RequireAuth({ children }: { children: ReactNode }) {
  const { user, loading } = useAuth();
  const router = useRouter();

  useEffect(() => {
    if (!loading && !user) router.replace("/login");
  }, [loading, user, router]);

  if (loading || !user) {
    return (
      <div className="mx-auto w-full max-w-6xl px-4 py-16 sm:px-6" aria-busy="true">
        <div className="h-8 w-48 animate-pulse rounded-md bg-raised" />
        <div className="mt-6 h-40 animate-pulse rounded-xl bg-surface" />
      </div>
    );
  }
  return <>{children}</>;
}
