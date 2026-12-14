// Run: WISELINK_INGEST_DB_URL=postgresql://postgres@localhost:54329/postgres \
//      deno test --allow-env --allow-net supabase/functions/wiselink-ingest/
import { assertEquals, assertRejects, assertThrows } from "@std/assert";
import {
  bearer,
  constantTimeEqual,
  parsePayload,
  readLimited,
  sha256Hex,
  ValidationError,
} from "./validate.ts";

const good = {
  id: "abc-1",
  time: "2026-12-11T13:30:00Z",
  zone_offset_seconds: -18000,
  weight_kg: 81.6,
  body_fat_pct: 22.5,
  body_water_kg: 45,
  bone_kg: 3.2,
  lean_kg: 63,
  bmr_kcal_day: 1800,
  origin: "com.hualai",
};
const NOW = new Date("2026-12-12T00:00:00Z");

Deno.test("valid payload parses and normalizes time", () => {
  const [w] = parsePayload({ weighins: [{ ...good, time: "2026-12-11T08:30:00-05:00" }] }, NOW);
  assertEquals(w.time, "2026-12-11T13:30:00.000Z");
  assertEquals(w.weight_kg, 81.6);
});

Deno.test("optional fields may be missing", () => {
  const [w] = parsePayload({ weighins: [{ id: "x", time: good.time, weight_kg: 80, origin: "o" }] }, NOW);
  assertEquals(w.body_fat_pct, null);
  assertEquals(w.zone_offset_seconds, null);
});

for (
  const [name, patch] of [
    ["future time", { time: "2027-01-01T00:00:00Z" }],
    ["naive time", { time: "2026-12-11T13:30:00" }],
    ["weight out of range", { weight_kg: 0 }],
    ["fat out of range", { body_fat_pct: 120 }],
    ["string number", { weight_kg: "80" }],
    ["empty id", { id: "" }],
    ["control char", { origin: "a\nb" }],
  ] as const
) {
  Deno.test(`rejects ${name}`, () => {
    assertThrows(() => parsePayload({ weighins: [{ ...good, ...patch }] }, NOW), ValidationError);
  });
}

Deno.test("rejects too many and wrong shapes", () => {
  assertThrows(() => parsePayload({ weighins: Array(201).fill(good) }, NOW), ValidationError);
  assertThrows(() => parsePayload([], NOW), ValidationError);
  assertThrows(() => parsePayload({}, NOW), ValidationError);
});

Deno.test("body reader stops at the limit without Content-Length", async () => {
  const big = new ReadableStream({
    start(c) {
      for (let i = 0; i < 100; i++) c.enqueue(new Uint8Array(1024));
      c.close();
    },
  });
  const req = new Request("http://x", { method: "POST", body: big });
  assertEquals(await readLimited(req, 64 * 1024), null);
  assertEquals(await readLimited(new Request("http://x", { method: "POST", body: "{}" }), 64), "{}");
});

Deno.test("bearer parsing and constant-time compare", async () => {
  assertEquals(bearer("Bearer " + "a".repeat(43)), "a".repeat(43));
  assertEquals(bearer("Bearer short"), null);
  assertEquals(bearer("Basic abc"), null);
  assertEquals(constantTimeEqual("abc", "abc"), true);
  assertEquals(constantTimeEqual("abc", "abd"), false);
  assertEquals((await sha256Hex("x")).length, 64);
});

const DB = Deno.env.get("WISELINK_INGEST_DB_URL");
Deno.test({
  name: "handler end to end against Postgres",
  ignore: !DB,
  async fn() {
    const postgres = (await import("postgres")).default;
    const admin = postgres(DB!, { max: 1 });
    const token = "t".repeat(43);
    await admin`delete from wiselink.inbox`;
    await admin`insert into wiselink.relay_token (id, token_sha256) values (true, ${await sha256Hex(token)})
                on conflict (id) do update set token_sha256 = excluded.token_sha256, last_seen_at = null`;
    const { handle } = await import("./handler.ts");
    const post = (auth: string, body: unknown) =>
      handle(
        new Request("http://x/", {
          method: "POST",
          headers: { authorization: auth },
          body: JSON.stringify(body),
        }),
      );

    const recent = { ...good, time: new Date(Date.now() - 3600_000).toISOString() };
    let r = await post("Bearer " + token, { weighins: [recent] });
    assertEquals(r.status, 200);
    assertEquals((await r.json()).inserted, 1);
    r = await post("Bearer " + token, { weighins: [recent] }); // idempotent
    assertEquals((await r.json()).inserted, 0);
    r = await post("Bearer " + token, { weighins: [] }); // heartbeat
    assertEquals(r.status, 200);
    await r.body?.cancel();
    r = await post("Bearer " + "u".repeat(43), { weighins: [recent] });
    assertEquals(r.status, 401);
    await r.body?.cancel();
    r = await post("Bearer " + token, { weighins: [{ ...recent, weight_kg: -1 }] });
    assertEquals(r.status, 400);
    await r.body?.cancel();
    const [{ n }] = await admin`select count(*)::int as n from wiselink.inbox`;
    assertEquals(n, 1);
    const [{ seen }] = await admin`select last_seen_at is not null as seen from wiselink.relay_token`;
    assertEquals(seen, true);

    // The ingest role cannot read the inbox back or delete.
    await assertRejects(() =>
      admin.begin(async (tx) => {
        await tx`set local role wiselink_ingest`;
        await tx`select * from wiselink.inbox`;
      })
    );
    await assertRejects(() =>
      admin.begin(async (tx) => {
        await tx`set local role wiselink_ingest`;
        await tx`delete from wiselink.inbox`;
      })
    );
    await admin.end();
  },
  sanitizeResources: false,
  sanitizeOps: false,
});

import { dispatch, dispatchConfig, FALLBACK_GAP_MS, NEW_DATA_GAP_MS, shouldDispatch } from "./dispatch.ts";

Deno.test("dispatch config requires token and a valid repository", () => {
  const env = (m: Record<string, string>) => (k: string) => m[k];
  assertEquals(dispatchConfig(env({})), null);
  assertEquals(dispatchConfig(env({ GITHUB_DISPATCH_TOKEN: "t" })), null);
  assertEquals(dispatchConfig(env({ GITHUB_DISPATCH_TOKEN: "t", GITHUB_REPOSITORY: "a/b/../c" })), null);
  assertEquals(dispatchConfig(env({ GITHUB_DISPATCH_TOKEN: "t", GITHUB_REPOSITORY: "owner/repo" })), {
    token: "t",
    repository: "owner/repo",
    workflow: "sync.yml",
    ref: "main",
  });
});

Deno.test("dispatch timing: new data soon, heartbeat hourly", () => {
  const now = new Date("2026-12-14T12:00:00Z");
  const ago = (ms: number) => new Date(now.getTime() - ms);
  assertEquals(shouldDispatch(1, null, now), true);
  assertEquals(shouldDispatch(1, ago(NEW_DATA_GAP_MS - 1), now), false);
  assertEquals(shouldDispatch(1, ago(NEW_DATA_GAP_MS), now), true);
  assertEquals(shouldDispatch(0, ago(FALLBACK_GAP_MS - 1), now), false);
  assertEquals(shouldDispatch(0, ago(FALLBACK_GAP_MS), now), true);
  assertEquals(shouldDispatch(0, null, now), true);
});

Deno.test("dispatch posts to the workflow and reports 204 only", async () => {
  const cfg = { token: "secret-token", repository: "owner/repo", workflow: "sync.yml", ref: "main" };
  let seen: { url: string; init?: RequestInit } | null = null;
  const ok = ((url: string, init?: RequestInit) => {
    seen = { url, init };
    return Promise.resolve(new Response(null, { status: 204 }));
  }) as unknown as typeof fetch;
  assertEquals(await dispatch(cfg, ok), true);
  assertEquals(seen!.url, "https://api.github.com/repos/owner/repo/actions/workflows/sync.yml/dispatches");
  assertEquals(JSON.parse(String(seen!.init?.body)), { ref: "main" });
  const denied = (() => Promise.resolve(new Response("no", { status: 403 }))) as unknown as typeof fetch;
  assertEquals(await dispatch(cfg, denied), false);
  const boom = (() => Promise.reject(new TypeError("network"))) as unknown as typeof fetch;
  assertEquals(await dispatch(cfg, boom), false);
});
