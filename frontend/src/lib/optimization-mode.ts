/** Build-time UI visibility only. The API independently authenticates and authorizes work. */
export type OptimizationMode = "disabled" | "local" | "preview" | "production";

export function optimizationMode(local: string | undefined, preview: string | undefined, production?: string): OptimizationMode {
  const flags = [local, preview, production];
  if (flags.some(flag => flag !== undefined && flag !== "0" && flag !== "1")) return "disabled";
  if (flags.filter(flag => flag === "1").length !== 1) return "disabled";
  if (local === "1") return "local";
  if (preview === "1") return "preview";
  return "production";
}

export const configuredOptimizationMode = optimizationMode(
  process.env.NEXT_PUBLIC_LOCAL_OPTIMIZATION,
  process.env.NEXT_PUBLIC_PREVIEW_OPTIMIZATION,
  process.env.NEXT_PUBLIC_PRODUCTION_OPTIMIZATION,
);
