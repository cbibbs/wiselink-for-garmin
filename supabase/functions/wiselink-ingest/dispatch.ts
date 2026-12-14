// Starts the Garmin sync workflow from the ingest function (ADR-0009), because
// GitHub's `schedule` trigger is best effort and often skips hours.
// Only the HTTP status is ever logged; the token never leaves this module.

/** Minimum gap between dispatches caused by new weigh-ins. */
export const NEW_DATA_GAP_MS = 2 * 60 * 1000;
/** Hourly fallback: dispatch on a heartbeat if nothing was dispatched for this long. */
export const FALLBACK_GAP_MS = 55 * 60 * 1000;

export interface DispatchConfig {
  token: string;
  repository: string; // owner/name
  workflow: string;
  ref: string;
}

const REPO_RE = /^[A-Za-z0-9-]{1,39}\/[A-Za-z0-9._-]{1,100}$/;
const FILE_RE = /^[A-Za-z0-9._-]{1,100}\.ya?ml$/;
const REF_RE = /^[A-Za-z0-9._\/-]{1,100}$/;

/** Reads the configuration, or returns null when dispatch is not set up. */
export function dispatchConfig(env: (k: string) => string | undefined): DispatchConfig | null {
  const token = env("GITHUB_DISPATCH_TOKEN")?.trim();
  const repository = env("GITHUB_REPOSITORY")?.trim();
  if (!token || !repository) return null;
  const workflow = env("GITHUB_WORKFLOW_FILE")?.trim() || "sync.yml";
  const ref = env("GITHUB_REF_NAME")?.trim() || "main";
  if (!REPO_RE.test(repository) || !FILE_RE.test(workflow) || !REF_RE.test(ref)) return null;
  return { token, repository, workflow, ref };
}

/** Whether this ingest should start a sync. */
export function shouldDispatch(inserted: number, lastDispatchAt: Date | null, now: Date): boolean {
  const since = lastDispatchAt ? now.getTime() - lastDispatchAt.getTime() : Infinity;
  if (inserted > 0) return since >= NEW_DATA_GAP_MS;
  return since >= FALLBACK_GAP_MS;
}

/** POSTs a workflow_dispatch. Returns true on success (HTTP 204). Never throws. */
export async function dispatch(
  cfg: DispatchConfig,
  fetchFn: typeof fetch = fetch,
  timeoutMs = 5000,
): Promise<boolean> {
  const url = `https://api.github.com/repos/${cfg.repository}/actions/workflows/${cfg.workflow}/dispatches`;
  try {
    const res = await fetchFn(url, {
      method: "POST",
      headers: {
        authorization: `Bearer ${cfg.token}`,
        accept: "application/vnd.github+json",
        "x-github-api-version": "2022-11-28",
        "user-agent": "wiselink-ingest",
        "content-type": "application/json",
      },
      body: JSON.stringify({ ref: cfg.ref }),
      signal: AbortSignal.timeout(timeoutMs),
    });
    await res.body?.cancel();
    console.log(`dispatch status=${res.status}`);
    return res.status === 204;
  } catch (e) {
    console.error(`dispatch failed (${e instanceof Error ? e.name : "error"})`);
    return false;
  }
}
