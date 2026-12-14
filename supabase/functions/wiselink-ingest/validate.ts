// Payload validation for the WiseLink relay (SPEC 4.1b). Pure functions so they
// can be unit tested without a database.

export const MAX_BODY_BYTES = 64 * 1024;
export const MAX_ITEMS = 200;

export interface WeighIn {
  id: string;
  time: string; // ISO instant
  zone_offset_seconds: number | null;
  weight_kg: number;
  body_fat_pct: number | null;
  body_water_kg: number | null;
  bone_kg: number | null;
  lean_kg: number | null;
  bmr_kcal_day: number | null;
  origin: string;
}

export class ValidationError extends Error {}

function num(v: unknown, name: string, lo: number, hi: number, required: boolean): number | null {
  if (v === undefined || v === null) {
    if (required) throw new ValidationError(`${name} is required`);
    return null;
  }
  if (typeof v !== "number" || !Number.isFinite(v) || v < lo || v > hi) {
    throw new ValidationError(`${name} out of range`);
  }
  return v;
}

function hasControlChar(v: string): boolean {
  for (let i = 0; i < v.length; i++) if (v.charCodeAt(i) < 0x20 || v.charCodeAt(i) === 0x7f) return true;
  return false;
}

function str(v: unknown, name: string, max: number): string {
  if (typeof v !== "string" || v.length < 1 || v.length > max || hasControlChar(v)) {
    throw new ValidationError(`${name} invalid`);
  }
  return v;
}

export function parsePayload(raw: unknown, now: Date = new Date()): WeighIn[] {
  if (typeof raw !== "object" || raw === null || Array.isArray(raw)) {
    throw new ValidationError("body must be an object");
  }
  const items = (raw as Record<string, unknown>).weighins;
  if (!Array.isArray(items)) throw new ValidationError("weighins must be an array");
  if (items.length > MAX_ITEMS) throw new ValidationError("too many weighins");
  const latest = now.getTime() + 10 * 60 * 1000; // allow small clock skew
  const earliest = Date.UTC(2015, 0, 1);
  return items.map((it, i) => {
    if (typeof it !== "object" || it === null) throw new ValidationError(`weighins[${i}] invalid`);
    const o = it as Record<string, unknown>;
    const time = str(o.time, "time", 40);
    const t = Date.parse(time);
    if (!Number.isFinite(t) || t < earliest || t > latest || !/(Z|[+-]\d\d:\d\d)$/.test(time)) {
      throw new ValidationError("time invalid");
    }
    const off = num(o.zone_offset_seconds, "zone_offset_seconds", -64800, 64800, false);
    return {
      id: str(o.id, "id", 128),
      time: new Date(t).toISOString(),
      zone_offset_seconds: off === null ? null : Math.trunc(off),
      weight_kg: num(o.weight_kg, "weight_kg", 1, 699, true)!,
      body_fat_pct: num(o.body_fat_pct, "body_fat_pct", 0, 100, false),
      body_water_kg: num(o.body_water_kg, "body_water_kg", 0, 699, false),
      bone_kg: num(o.bone_kg, "bone_kg", 0, 99, false),
      lean_kg: num(o.lean_kg, "lean_kg", 0, 699, false),
      bmr_kcal_day: num(o.bmr_kcal_day, "bmr_kcal_day", 0, 19999, false),
      origin: str(o.origin, "origin", 200),
    };
  });
}

export async function sha256Hex(text: string): Promise<string> {
  const digest = await crypto.subtle.digest("SHA-256", new TextEncoder().encode(text));
  return Array.from(new Uint8Array(digest), (b) => b.toString(16).padStart(2, "0")).join("");
}

export function constantTimeEqual(a: string, b: string): boolean {
  if (a.length !== b.length) return false;
  let diff = 0;
  for (let i = 0; i < a.length; i++) diff |= a.charCodeAt(i) ^ b.charCodeAt(i);
  return diff === 0;
}

export function bearer(header: string | null): string | null {
  if (!header) return null;
  const m = /^Bearer ([A-Za-z0-9_-]{32,128})$/.exec(header.trim());
  return m ? m[1] : null;
}

// Reads at most `limit` bytes, so a body without Content-Length cannot make the
// function buffer more than that (Devin audit 1). Returns null when over.
export async function readLimited(req: Request, limit: number): Promise<string | null> {
  if (!req.body) return "";
  const reader = req.body.getReader();
  const chunks: Uint8Array[] = [];
  let size = 0;
  for (;;) {
    const { done, value } = await reader.read();
    if (done) break;
    size += value.byteLength;
    if (size > limit) {
      await reader.cancel();
      return null;
    }
    chunks.push(value);
  }
  const all = new Uint8Array(size);
  let at = 0;
  for (const c of chunks) {
    all.set(c, at);
    at += c.byteLength;
  }
  return new TextDecoder().decode(all);
}
