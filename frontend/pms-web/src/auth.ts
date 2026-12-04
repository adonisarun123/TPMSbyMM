// Staff sign-in. Tokens live in memory only, never in localStorage, so a script injected into
// the page can't read a stored token. Reloading the page signs in again; with Cognito this is a
// quick redirect while the Cognito session is still valid.

export const AUTH_MODE = import.meta.env.VITE_AUTH_MODE ?? "dev";
const COGNITO_DOMAIN = import.meta.env.VITE_COGNITO_DOMAIN ?? "";
const CLIENT_ID = import.meta.env.VITE_COGNITO_CLIENT_ID ?? "";
const REDIRECT = `${window.location.origin}/auth/callback`;

let accessToken: string | null = null;
// Cognito access tokens last 15 minutes. The refresh token (12 hours, one shift) renews them
// a minute before they expire. Both live in memory only.
let refreshToken: string | null = null;
let refreshTimer: number | undefined;
const listeners = new Set<() => void>();

export function getToken(): string | null {
  return accessToken;
}

export function setToken(token: string | null) {
  accessToken = token;
  if (token === null) {
    // Signed out (or the api refused the token): stop renewing.
    refreshToken = null;
    window.clearTimeout(refreshTimer);
  }
  listeners.forEach((fn) => fn());
}

function scheduleRefresh(expiresInSeconds: number) {
  window.clearTimeout(refreshTimer);
  refreshTimer = window.setTimeout(refreshNow, Math.max(30, expiresInSeconds - 60) * 1000);
}

async function refreshNow() {
  if (!refreshToken) return;
  try {
    const response = await fetch(`${COGNITO_DOMAIN}/oauth2/token`, {
      method: "POST",
      headers: { "Content-Type": "application/x-www-form-urlencoded" },
      body: new URLSearchParams({ grant_type: "refresh_token", client_id: CLIENT_ID, refresh_token: refreshToken }),
    });
    if (!response.ok) throw new Error("refresh refused");
    const data = await response.json();
    if (data.refresh_token) refreshToken = data.refresh_token; // when Cognito rotates it
    setToken(data.access_token); // the agent console forwards the new token to its socket
    scheduleRefresh(data.expires_in);
  } catch {
    // The refresh token has expired (end of shift) or was revoked (account disabled): sign in again.
    setToken(null);
  }
}

export function onTokenChange(fn: () => void): () => void {
  listeners.add(fn);
  return () => listeners.delete(fn);
}

function base64url(bytes: ArrayBuffer): string {
  return btoa(String.fromCharCode(...new Uint8Array(bytes))).replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/, "");
}

// Development only: remembered so break-glass can ask for a fresh sign-in.
let devStaffId: string | null = null;
export function rememberDevStaff(id: string) {
  devStaffId = id;
}

/** Sign in again, for actions that need a recent sign-in (break-glass). */
export async function signInAgain(): Promise<void> {
  if (AUTH_MODE === "dev" && devStaffId) {
    const { api } = await import("./api");
    setToken((await api.devLogin(devStaffId)).access_token);
    return;
  }
  await startCognitoLogin(true);
}

export async function startCognitoLogin(forcePrompt = false) {
  const verifier = base64url(crypto.getRandomValues(new Uint8Array(32)).buffer);
  const challenge = base64url(await crypto.subtle.digest("SHA-256", new TextEncoder().encode(verifier)));
  const state = base64url(crypto.getRandomValues(new Uint8Array(16)).buffer);
  sessionStorage.setItem("pkce_verifier", verifier);
  sessionStorage.setItem("pkce_state", state);
  const params = new URLSearchParams({
    response_type: "code",
    client_id: CLIENT_ID,
    redirect_uri: REDIRECT,
    scope: "openid email",
    code_challenge: challenge,
    code_challenge_method: "S256",
    state,
  });
  if (forcePrompt) params.set("prompt", "login");
  window.location.assign(`${COGNITO_DOMAIN}/oauth2/authorize?${params}`);
}

export async function finishCognitoLogin(search: string): Promise<void> {
  const params = new URLSearchParams(search);
  const verifier = sessionStorage.getItem("pkce_verifier");
  if (!params.get("code") || !verifier || params.get("state") !== sessionStorage.getItem("pkce_state")) {
    throw new Error("Sign-in could not be completed. Please try again.");
  }
  sessionStorage.removeItem("pkce_verifier");
  sessionStorage.removeItem("pkce_state");
  const response = await fetch(`${COGNITO_DOMAIN}/oauth2/token`, {
    method: "POST",
    headers: { "Content-Type": "application/x-www-form-urlencoded" },
    body: new URLSearchParams({
      grant_type: "authorization_code",
      client_id: CLIENT_ID,
      code: params.get("code")!,
      redirect_uri: REDIRECT,
      code_verifier: verifier,
    }),
  });
  if (!response.ok) throw new Error("Sign-in could not be completed. Please try again.");
  const data = await response.json();
  refreshToken = data.refresh_token ?? null;
  setToken(data.access_token);
  scheduleRefresh(data.expires_in);
}

export function signOut() {
  setToken(null);
  if (AUTH_MODE === "cognito") {
    const params = new URLSearchParams({ client_id: CLIENT_ID, logout_uri: window.location.origin });
    window.location.assign(`${COGNITO_DOMAIN}/logout?${params}`);
  }
}
