// WiseLink relay ingest (ADR-0008). Accepts weigh-ins from the Android relay
// app and stores them in wiselink.inbox. Logs only counts and status codes.
import postgres from "postgres";
import { dispatch, dispatchConfig, shouldDispatch } from "./dispatch.ts";
import {
  bearer,
  constantTimeEqual,
  MAX_BODY_BYTES,
  parsePayload,
  readLimited,
  sha256Hex,
  ValidationError,
} from "./validate.ts";

const dbUrl = Deno.env.get("WISELINK_INGEST_DB_URL") ?? Deno.env.get("SUPABASE_DB_URL");
if (!dbUrl) throw new Error("database URL not configured");
const sql = postgres(dbUrl, { max: 1, idle_timeout: 20, prepare: false });
const dispatchCfg = dispatchConfig((k) => Deno.env.get(k));

function reply(status: number, body: Record<string, unknown>): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "content-type": "application/json", "cache-control": "no-store" },
  });
}

export async function handle(req: Request): Promise<Response> {
  if (req.method !== "POST") return reply(405, { error: "method_not_allowed" });
  const token = bearer(req.headers.get("authorization"));
  if (!token) return reply(401, { error: "unauthorized" });

  const len = Number(req.headers.get("content-length") ?? "0");
  if (len > MAX_BODY_BYTES) return reply(413, { error: "too_large" });
  const text = await readLimited(req, MAX_BODY_BYTES);
  if (text === null) return reply(413, { error: "too_large" });

  let items;
  try {
    items = parsePayload(JSON.parse(text));
  } catch (e) {
    if (e instanceof ValidationError || e instanceof SyntaxError) {
      return reply(400, {
        error: "invalid_payload",
        detail: e instanceof ValidationError ? e.message : "json",
      });
    }
    throw e;
  }

  const presented = await sha256Hex(token);
  try {
    const inserted = await sql.begin(async (tx) => {
      // Least privilege for everything below (wiselink_ingest: insert inbox, touch token row).
      await tx`set local role wiselink_ingest`;
      // Check the token without a lock first, so unauthenticated callers never
      // contend for the row. Then lock it FOR UPDATE and check again: a concurrent
      // `wiselink relay-token` rotation either waits for this transaction or makes
      // the second check fail (Devin audit 1).
      const peek = await tx`select token_sha256 from wiselink.relay_token where id`;
      if (peek.length !== 1 || !constantTimeEqual(peek[0].token_sha256, presented)) return null;
      const rows = await tx`select token_sha256 from wiselink.relay_token where id for update`;
      if (rows.length !== 1 || !constantTimeEqual(rows[0].token_sha256, presented)) return null;
      let count = 0;
      for (const w of items) {
        const r = await tx`
          insert into wiselink.inbox (source_id, measured_at, zone_offset_seconds, weight_kg,
            body_fat_pct, body_water_kg, bone_kg, lean_kg, bmr_kcal_day, origin)
          values (${w.id}, ${w.time}, ${w.zone_offset_seconds}, ${w.weight_kg}, ${w.body_fat_pct},
            ${w.body_water_kg}, ${w.bone_kg}, ${w.lean_kg}, ${w.bmr_kcal_day}, ${w.origin})
          on conflict (source_id) do nothing`;
        count += r.count;
      }
      await tx`
        update wiselink.relay_token set last_seen_at = now(), last_count = ${items.length}
        where id and token_sha256 = ${presented}`;
      return count;
    });
    if (inserted === null) return reply(401, { error: "unauthorized" });
    console.log(`ingest ok received=${items.length} inserted=${inserted}`);
    const synced = dispatchCfg ? await maybeStartSync(inserted) : false;
    return reply(200, { received: items.length, inserted, sync_started: synced });
  } catch (e) {
    console.error(`ingest failed (${e instanceof Error ? e.name : "error"})`);
    if (Deno.env.get("WISELINK_DEBUG")) console.error(e);
    return reply(500, { error: "server_error" });
  }
}

// Runs after the ingest has committed and never affects its result, so a
// missing migration 003 or a GitHub outage cannot reject weigh-ins (ADR-0009).
async function maybeStartSync(inserted: number): Promise<boolean> {
  try {
    const rows = await sql.begin(async (tx) => {
      await tx`set local role wiselink_ingest`;
      return await tx`select last_dispatch_at from wiselink.relay_token where id`;
    });
    if (rows.length !== 1 || !shouldDispatch(inserted, rows[0].last_dispatch_at, new Date())) return false;
    if (!(await dispatch(dispatchCfg!))) return false;
    await sql.begin(async (tx) => {
      await tx`set local role wiselink_ingest`;
      await tx`update wiselink.relay_token set last_dispatch_at = now() where id`;
    });
    return true;
  } catch (e) {
    console.error(`dispatch skipped (${e instanceof Error ? e.name : "error"})`);
    return false;
  }
}
