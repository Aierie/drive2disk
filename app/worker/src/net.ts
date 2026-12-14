/** Every call this service makes to another service from the alarm path (Google's APIs and token endpoint, Archil's
 *  S3) goes through here, so that none can hold an alarm, and the credential retries behind it, for good. Archil's
 *  control API has its own bound (archil-api.ts). */
export const OUT_TIMEOUT_MS = 60_000;

export function out(input: RequestInfo | URL, init: RequestInit = {}, ms = OUT_TIMEOUT_MS): Promise<Response> {
  return fetch(input, { ...init, signal: init.signal ?? AbortSignal.timeout(ms) });
}
