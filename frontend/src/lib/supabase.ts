import { createClient, type SupabaseClient } from "@supabase/supabase-js";

const url = process.env.NEXT_PUBLIC_SUPABASE_URL ?? "";
const key = process.env.NEXT_PUBLIC_SUPABASE_PUBLISHABLE_KEY ?? "";

export function authConfigured(): boolean {
  if (!url || !key.startsWith("sb_publishable_")) return false;
  try {
    const parsed = new URL(url);
    return (parsed.protocol === "https:" ||
      (parsed.protocol === "http:" && ["localhost", "127.0.0.1"].includes(parsed.hostname))) &&
      !parsed.username && !parsed.password && !parsed.search && !parsed.hash && parsed.pathname === "/";
  } catch { return false; }
}

let client: SupabaseClient | undefined;
export function browserAuth(): SupabaseClient {
  if (typeof window === "undefined" || !authConfigured()) throw new Error("Auth is not configured");
  client ??= createClient(url, key, {
    auth: {
      // No persistent session storage in the initial development client.
      persistSession: false,
      autoRefreshToken: true,
      detectSessionInUrl: false,
    },
  });
  return client;
}

// Registration and recovery never place their temporary session in the trip client.
export const accountEnrollmentEnabled = process.env.NEXT_PUBLIC_ACCOUNT_ENROLLMENT === "1";

export function enrollmentAuth(): SupabaseClient {
  if (typeof window === "undefined" || !authConfigured() || !accountEnrollmentEnabled) {
    throw new Error("Account enrollment is disabled");
  }
  return createClient(url, key, {
    auth: { storageKey: "tabi-enrollment", persistSession: false, autoRefreshToken: false, detectSessionInUrl: false },
  });
}
