// Hosted builds must never silently fall back to a local API or auth endpoint.
export function checkHostedBuild(env) {
  const mode = env.TABI_HOSTED_BUILD;
  if (mode !== "preview" && mode !== "production") throw new Error("Select preview or production");
  function origin(key) {
    const value = env[key];
    let url;
    try { url = new URL(value); } catch { throw new Error("Invalid hosted HTTPS endpoint"); }
    if (url.protocol !== "https:" || url.origin !== value || !url.hostname.includes(".") ||
        /(^|\.)localhost$|\.local$/.test(url.hostname) || /^\d+\.\d+\.\d+\.\d+$/.test(url.hostname)) {
      throw new Error("Invalid hosted HTTPS endpoint");
    }
    return value;
  }
  const api = origin("NEXT_PUBLIC_API_BASE_URL");
  const auth = origin("NEXT_PUBLIC_SUPABASE_URL");
  if (api === auth) throw new Error("Separate API and auth endpoints required");
  if (!/^sb_publishable_[A-Za-z0-9_-]{1,512}$/.test(env.NEXT_PUBLIC_SUPABASE_PUBLISHABLE_KEY ?? "")) {
    throw new Error("A publishable auth key is required");
  }
  const flag = (key) => {
    const value = env[key] ?? "0";
    if (value !== "0" && value !== "1") throw new Error("Invalid hosted feature flag");
    return value;
  };
  if (flag("NEXT_PUBLIC_LOCAL_OPTIMIZATION") !== "0" || flag("NEXT_PUBLIC_LOCAL_RECOMMENDATIONS") !== "0") {
    throw new Error("Local features must be disabled in hosted builds");
  }
  if (flag(mode === "preview" ? "NEXT_PUBLIC_PRODUCTION_OPTIMIZATION" : "NEXT_PUBLIC_PREVIEW_OPTIMIZATION") !== "0") {
    throw new Error("Optimization flags must match the build environment");
  }
  flag(mode === "preview" ? "NEXT_PUBLIC_PREVIEW_OPTIMIZATION" : "NEXT_PUBLIC_PRODUCTION_OPTIMIZATION");
  if (flag("NEXT_PUBLIC_ACCOUNT_ENROLLMENT") === "1" && env.TABI_AUTH_EMAIL_REVIEWED !== "1") {
    throw new Error("Account enrollment requires email review");
  }
  return mode;
}
