// Entry point for the Supabase Edge Function. Logic lives in handler.ts.
import { handle } from "./handler.ts";

Deno.serve(handle);
