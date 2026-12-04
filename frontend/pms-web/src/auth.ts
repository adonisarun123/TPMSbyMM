// Staff sign-in. The access token lives in memory only, never in localStorage, so a script
// injected into the page can't read a stored token. Reloading the page signs in again; with
// Cognito this is a quick redirect while the Cognito session is still valid.

export const AUTH_MODE = import.meta.env.VITE_AUTH_MODE ?? "dev";
const COGNITO_DOMAIN = import.meta.env.VITE_COGNITO_DOMAIN ?? "";
const CLIENT_ID = import.meta.env.VITE_COGNITO_CLIENT_ID ?? "";
const REDIRECT = `${window.location.origin}/auth/callback`;

let accessToken: string | null = null;
const listeners = new Set<() => void>();

export function getToken(): string | null {
  return accessToken;
}

export function setToken(token: string | null) {
  accessToken = token;
  listeners.forEach((fn) => fn());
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
  setToken((await response.json()).access_token);
}

export function signOut() {
  setToken(null);
  if (AUTH_MODE === "cognito") {
    const params = new URLSearchParams({ client_id: CLIENT_ID, logout_uri: window.location.origin });
    window.location.assign(`${COGNITO_DOMAIN}/logout?${params}`);
  }
}
