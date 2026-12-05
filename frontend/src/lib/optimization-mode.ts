/** Build-time UI visibility only. The API independently authenticates and authorizes work. */
export type OptimizationMode = "disabled" | "local" | "preview";

export function optimizationMode(local: string | undefined, preview: string | undefined): OptimizationMode {
  if (local !== undefined && local !== "0" && local !== "1") return "disabled";
  if (preview !== undefined && preview !== "0" && preview !== "1") return "disabled";
  if (local === "1" && preview === "1") return "disabled";
  if (local === "1") return "local";
  if (preview === "1") return "preview";
  return "disabled";
}

export const configuredOptimizationMode = optimizationMode(
  process.env.NEXT_PUBLIC_LOCAL_OPTIMIZATION,
  process.env.NEXT_PUBLIC_PREVIEW_OPTIMIZATION,
);
