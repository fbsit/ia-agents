export const ACCESS_TOKEN_KEY = "platform_access_token";
export const REFRESH_TOKEN_KEY = "platform_refresh_token";
export const SESSION_EMAIL_KEY = "platform_session_email";
/** "1" si el usuario marcó "Recordarme": la sesión vive en localStorage (sobrevive al cierre del navegador). */
export const REMEMBER_KEY = "platform_remember";
/** Email recordado para precargar el formulario de login. */
export const REMEMBERED_EMAIL_KEY = "platform_remembered_email";

type StoredSession = { accessToken: string; refreshToken: string; email: string };

function safeStorage(kind: "local" | "session"): Storage | null {
  try {
    return kind === "local" ? window.localStorage : window.sessionStorage;
  } catch {
    return null;
  }
}

function readFrom(storage: Storage | null): StoredSession | null {
  if (!storage) {
    return null;
  }
  const accessToken = storage.getItem(ACCESS_TOKEN_KEY) ?? "";
  const refreshToken = storage.getItem(REFRESH_TOKEN_KEY) ?? "";
  const email = storage.getItem(SESSION_EMAIL_KEY) ?? "";
  if (!accessToken || !refreshToken) {
    return null;
  }
  return { accessToken, refreshToken, email };
}

function writeTo(storage: Storage | null, input: StoredSession): void {
  if (!storage) {
    return;
  }
  storage.setItem(ACCESS_TOKEN_KEY, input.accessToken);
  storage.setItem(REFRESH_TOKEN_KEY, input.refreshToken);
  storage.setItem(SESSION_EMAIL_KEY, input.email);
}

function removeFrom(storage: Storage | null): void {
  if (!storage) {
    return;
  }
  storage.removeItem(ACCESS_TOKEN_KEY);
  storage.removeItem(REFRESH_TOKEN_KEY);
  storage.removeItem(SESSION_EMAIL_KEY);
}

/**
 * Guarda la sesión.
 * - remember = true: localStorage (persiste al cerrar el navegador; el refresh token dura 30 días y se renueva solo).
 * - remember = false: sessionStorage (se borra al cerrar la pestaña o el navegador).
 * Si no se indica, se mantiene la preferencia actual (por defecto: recordar).
 */
export function saveSession(input: StoredSession & { remember?: boolean }): void {
  const local = safeStorage("local");
  const session = safeStorage("session");
  const remember = input.remember ?? isRememberEnabled();
  const data = { accessToken: input.accessToken, refreshToken: input.refreshToken, email: input.email };

  if (remember) {
    removeFrom(session);
    writeTo(local, data);
    local?.setItem(REMEMBER_KEY, "1");
    local?.setItem(REMEMBERED_EMAIL_KEY, input.email);
  } else {
    removeFrom(local);
    writeTo(session, data);
    local?.setItem(REMEMBER_KEY, "0");
    local?.removeItem(REMEMBERED_EMAIL_KEY);
  }
}

export function readSession(): StoredSession | null {
  return readFrom(safeStorage("session")) ?? readFrom(safeStorage("local"));
}

export function isRememberEnabled(): boolean {
  return safeStorage("local")?.getItem(REMEMBER_KEY) !== "0";
}

export function readRememberedEmail(): string {
  return safeStorage("local")?.getItem(REMEMBERED_EMAIL_KEY) ?? "";
}

export function clearSession(): void {
  removeFrom(safeStorage("local"));
  removeFrom(safeStorage("session"));
  safeStorage("session")?.removeItem("platform_admin"); // la barra lateral lo vuelve a consultar con la proxima sesion
}

/** Actualiza los tokens en el mismo almacenamiento donde vive la sesión actual. */
export function updateSessionTokens(input: { accessToken: string; refreshToken: string }): void {
  const session = safeStorage("session");
  const target = readFrom(session) ? session : safeStorage("local");
  if (!target) {
    return;
  }
  target.setItem(ACCESS_TOKEN_KEY, input.accessToken);
  target.setItem(REFRESH_TOKEN_KEY, input.refreshToken);
}

/** Segundos epoch de emisión del JWT (claim iat), o null si no se puede leer. */
export function readTokenIssuedAt(token: string): number | null {
  return readNumericClaim(token, "iat");
}

/** Segundos epoch de expiración del JWT (claim exp), o null si no se puede leer. */
export function readTokenExpiry(token: string): number | null {
  return readNumericClaim(token, "exp");
}

function readNumericClaim(token: string, claim: "exp" | "iat"): number | null {
  try {
    const part = token.split(".")[1];
    if (!part) {
      return null;
    }
    const normalized = part.replace(/-/g, "+").replace(/_/g, "/");
    const padded = normalized + "=".repeat((4 - (normalized.length % 4)) % 4);
    const payload = JSON.parse(window.atob(padded)) as Record<string, unknown>;
    const value = payload[claim];
    return typeof value === "number" ? value : null;
  } catch {
    return null;
  }
}

export function isAuthSessionError(message: string): boolean {
  const normalized = message.toLowerCase();
  return (
    normalized.includes("request failed (401)") ||
    normalized.includes("token invalido") ||
    normalized.includes("token inválido") ||
    normalized.includes("token expirado") ||
    normalized.includes("sesion invalida") ||
    normalized.includes("sesión inválida") ||
    normalized.includes("sesion expirada") ||
    normalized.includes("sesión expirada")
  );
}
