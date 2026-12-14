import { out } from "./net";
// OAuth for real providers, done in the Worker/DO so refresh tokens and client secrets never reach the VM
// or the chat. Flow: an admin call (/oauth/<p>/link, needs D_ADMIN_KEY) mints a one-time state and returns
// the provider's consent URL; the user opens it; the provider redirects to /oauth/<p>/callback, where the
// DO exchanges the code (client secret is a Worker secret) and stores the refresh token in its SQLite.
// Before each sync the DO swaps the refresh token for a fresh access token (about 1 h) for that exec only.

export type Provider = "google" | "ms";

export interface OAuthEnv {
  PUBLIC_BASE: string;
  GOOGLE_CLIENT_ID?: string;
  GOOGLE_CLIENT_SECRET?: string;
  MS_CLIENT_ID?: string;
  MS_CLIENT_SECRET?: string;
  /** "consumers" (personal accounts only, default) or "common". */
  MS_TENANT?: string;
}

// Read-only scopes. drive.readonly is a restricted scope: fine for test users of an app in "Testing".
const CFG = {
  google: {
    auth: "https://accounts.google.com/o/oauth2/v2/auth",
    token: "https://oauth2.googleapis.com/token",
    scope: "https://www.googleapis.com/auth/drive.readonly",
    // No include_granted_scopes: it merged earlier grants into later tokens (a "drive.file" token came back with drive + drive.readonly).
    extra: { access_type: "offline", prompt: "consent" } as Record<string, string>,
  },
  ms: {
    auth: (t: string) => `https://login.microsoftonline.com/${t}/oauth2/v2.0/authorize`,
    token: (t: string) => `https://login.microsoftonline.com/${t}/oauth2/v2.0/token`,
    scope: "offline_access Files.Read User.Read",
    extra: { response_mode: "query" } as Record<string, string>,
  },
};

export function redirectUri(env: OAuthEnv, p: Provider) {
  return `${env.PUBLIC_BASE}/oauth/${p}/callback`;
}

function creds(env: OAuthEnv, p: Provider): { id: string; secret: string } {
  const id = p === "google" ? env.GOOGLE_CLIENT_ID : env.MS_CLIENT_ID;
  const secret = p === "google" ? env.GOOGLE_CLIENT_SECRET : env.MS_CLIENT_SECRET;
  if (!id || !secret) throw new Error(`blocked: Worker secrets ${p === "google" ? "GOOGLE_CLIENT_ID/GOOGLE_CLIENT_SECRET" : "MS_CLIENT_ID/MS_CLIENT_SECRET"} are not set`);
  return { id, secret };
}

/** Full read-write Drive scope, used only by the test driver slot "google-rw" (never by the sync). */
export const GOOGLE_RW_SCOPE = "https://www.googleapis.com/auth/drive";

/** challenge: PKCE S256 of the verifier kept with the state (D2D-09), so a code seen by anyone else cannot be used. */
export function consentUrl(env: OAuthEnv, p: Provider, state: string, scopeOverride?: string, challenge?: string): string {
  const { id } = creds(env, p);
  const t = env.MS_TENANT || "consumers";
  const u = new URL(p === "google" ? CFG.google.auth : CFG.ms.auth(t));
  const q: Record<string, string> = { client_id: id, redirect_uri: redirectUri(env, p), response_type: "code", scope: scopeOverride ?? CFG[p].scope, state, ...CFG[p].extra };
  if (challenge) { q.code_challenge = challenge; q.code_challenge_method = "S256"; }
  for (const [k, v] of Object.entries(q)) u.searchParams.set(k, v);
  return u.toString();
}

export interface TokenSet { access_token: string; refresh_token?: string; expires_in?: number; scope?: string; token_type?: string }

async function tokenCall(env: OAuthEnv, p: Provider, body: Record<string, string>): Promise<TokenSet> {
  const { id, secret } = creds(env, p);
  const url = p === "google" ? CFG.google.token : CFG.ms.token(env.MS_TENANT || "consumers");
  const res = await out(url, { method: "POST", headers: { "content-type": "application/x-www-form-urlencoded" },
    body: new URLSearchParams({ client_id: id, client_secret: secret, ...body }).toString() });
  const j = (await res.json().catch(() => ({}))) as any;
  // Never echo a token: on error only the provider's error code/description.
  if (!res.ok || !j.access_token) throw new Error(`${p} token endpoint: HTTP ${res.status} ${j.error ?? ""} ${String(j.error_description ?? "").slice(0, 200)}`);
  return j as TokenSet;
}

export function exchangeCode(env: OAuthEnv, p: Provider, code: string, verifier?: string | null) {
  return tokenCall(env, p, { grant_type: "authorization_code", code, redirect_uri: redirectUri(env, p), ...(verifier ? { code_verifier: verifier } : {}) });
}
export function refresh(env: OAuthEnv, p: Provider, refreshToken: string) {
  // Google: omitting scope on refresh returns a token with the scopes originally granted to that refresh token.
  return tokenCall(env, p, { grant_type: "refresh_token", refresh_token: refreshToken, ...(p === "ms" ? { scope: CFG.ms.scope } : {}) });
}
