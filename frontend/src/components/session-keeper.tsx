"use client";

import { useEffect } from "react";
import { clearSession, readSession, readTokenExpiry, readTokenIssuedAt, updateSessionTokens } from "@/lib/session";

/**
 * Mantiene viva la sesión:
 * - Renueva el access token (2 h) con el refresh token (30 días, rotativo) antes de que expire.
 * - Si una llamada a la Platform API responde 401, renueva una vez y reintenta con el token nuevo.
 * - Siempre envía el token vigente aunque la página haya guardado uno anterior en su estado.
 * - Serializa la renovación entre pestañas (Web Locks) para que la rotación no invalide a otra pestaña.
 */

const API_BASE =
  process.env.NEXT_PUBLIC_PLATFORM_API_BASE_URL?.replace(/\/$/, "") ?? "http://localhost:8081";
const REFRESH_MARGIN_SECONDS = 5 * 60;
const LOCK_NAME = "platform-auth-refresh";

type FetchFn = typeof window.fetch;

let originalFetch: FetchFn | null = null;
let inflight: Promise<string | null> | null = null;

function nowSeconds(): number {
  return Math.floor(Date.now() / 1000);
}

/** Margen de renovación: 5 min, o el 20 % de la vida del token si es más corto. */
function marginFor(token: string): number {
  const exp = readTokenExpiry(token);
  const iat = readTokenIssuedAt(token);
  if (exp === null || iat === null || exp <= iat) {
    return REFRESH_MARGIN_SECONDS;
  }
  return Math.min(REFRESH_MARGIN_SECONDS, Math.floor((exp - iat) * 0.2));
}

function needsRefresh(token: string, marginSeconds: number = marginFor(token)): boolean {
  const exp = readTokenExpiry(token);
  return exp !== null && exp - nowSeconds() <= marginSeconds;
}

async function doRefresh(staleAccessToken: string | null): Promise<string | null> {
  const current = readSession();
  if (!current || !originalFetch) {
    return null;
  }
  // Otra pestaña (o llamada) ya renovó: usar el token nuevo sin rotar de nuevo.
  if (staleAccessToken && current.accessToken !== staleAccessToken && !needsRefresh(current.accessToken, 10)) {
    return current.accessToken;
  }
  if (!staleAccessToken && !needsRefresh(current.accessToken)) {
    return current.accessToken;
  }

  const response = await originalFetch(`${API_BASE}/auth/refresh`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ refresh_token: current.refreshToken }),
  });
  if (!response.ok) {
    if (response.status === 401 || response.status === 400 || response.status === 403) {
      // El refresh token venció o fue revocado: la sesión terminó de verdad.
      clearSession();
    }
    return null;
  }
  const tokens = (await response.json()) as { access_token: string; refresh_token: string };
  updateSessionTokens({ accessToken: tokens.access_token, refreshToken: tokens.refresh_token });
  return tokens.access_token;
}

export function refreshSessionNow(staleAccessToken: string | null = null): Promise<string | null> {
  if (inflight) {
    return inflight;
  }
  const run = async () => {
    try {
      const locks = typeof navigator !== "undefined" ? navigator.locks : undefined;
      if (locks?.request) {
        return await locks.request(LOCK_NAME, () => doRefresh(staleAccessToken));
      }
      return await doRefresh(staleAccessToken);
    } catch {
      return null;
    }
  };
  inflight = run().finally(() => {
    inflight = null;
  });
  return inflight;
}

function isPlatformRequest(url: string): boolean {
  if (url.startsWith(API_BASE)) {
    return !url.startsWith(`${API_BASE}/auth/`);
  }
  return url.startsWith("/api/") || url.startsWith(`${window.location.origin}/api/`);
}

function requestUrl(input: RequestInfo | URL): string {
  if (typeof input === "string") {
    return input;
  }
  if (input instanceof URL) {
    return input.toString();
  }
  return input.url;
}

function installFetchInterceptor(): void {
  if (typeof window === "undefined" || originalFetch) {
    return;
  }
  originalFetch = window.fetch.bind(window);
  const base = originalFetch;

  window.fetch = async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = requestUrl(input);
    if (!isPlatformRequest(url) || input instanceof Request) {
      return base(input, init);
    }
    const headers = new Headers(init?.headers);
    const auth = headers.get("Authorization");
    if (!auth?.startsWith("Bearer ")) {
      return base(input, init);
    }

    let session = readSession();
    if (session && needsRefresh(session.accessToken, 10)) {
      await refreshSessionNow(session.accessToken);
      session = readSession();
    }
    if (session) {
      headers.set("Authorization", `Bearer ${session.accessToken}`);
    }
    const sentToken = session?.accessToken ?? auth.slice(7);
    const response = await base(input, { ...init, headers });
    if (response.status !== 401) {
      return response;
    }

    const renewed = await refreshSessionNow(sentToken);
    if (!renewed || renewed === sentToken) {
      return response;
    }
    headers.set("Authorization", `Bearer ${renewed}`);
    return base(input, { ...init, headers });
  };
}

installFetchInterceptor();

export function SessionKeeper() {
  useEffect(() => {
    installFetchInterceptor();
    let timer: number | undefined;

    const schedule = () => {
      window.clearTimeout(timer);
      const session = readSession();
      if (!session) {
        return;
      }
      const exp = readTokenExpiry(session.accessToken);
      if (exp === null) {
        return;
      }
      const waitMs = Math.max(5_000, (exp - marginFor(session.accessToken) - nowSeconds()) * 1000);
      timer = window.setTimeout(() => {
        void refreshSessionNow().finally(schedule);
      }, Math.min(waitMs, 2_147_000_000));
    };

    const onWake = () => {
      if (document.visibilityState !== "visible") {
        return;
      }
      const session = readSession();
      if (session && needsRefresh(session.accessToken)) {
        void refreshSessionNow().finally(schedule);
      } else {
        schedule();
      }
    };

    const onStorage = (event: StorageEvent) => {
      if (event.key === null || event.key.startsWith("platform_")) {
        schedule();
      }
    };

    onWake();
    document.addEventListener("visibilitychange", onWake);
    window.addEventListener("storage", onStorage);
    return () => {
      window.clearTimeout(timer);
      document.removeEventListener("visibilitychange", onWake);
      window.removeEventListener("storage", onStorage);
    };
  }, []);

  return null;
}

/** Cierra la sesión revocando el refresh token en el servidor. */
export async function logoutSession(): Promise<void> {
  const session = readSession();
  clearSession();
  if (!session) {
    return;
  }
  try {
    await (originalFetch ?? window.fetch)(`${API_BASE}/auth/logout`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ refresh_token: session.refreshToken }),
    });
  } catch {
    // La sesión local ya se borró; si el servidor no responde, el token expira solo.
  }
}
