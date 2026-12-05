import { spawnSync } from "node:child_process";
import { checkHostedBuild } from "./hosted-build-config.mjs";

try {
  const mode = checkHostedBuild(process.env);
  // Set all optional flags explicitly to stop .env files overriding the guard's defaults.
  const env = { ...process.env, TABI_STATIC_EXPORT: "1" };
  for (const key of [
    "NEXT_PUBLIC_LOCAL_OPTIMIZATION", "NEXT_PUBLIC_LOCAL_RECOMMENDATIONS",
    "NEXT_PUBLIC_PREVIEW_OPTIMIZATION", "NEXT_PUBLIC_PRODUCTION_OPTIMIZATION",
    "NEXT_PUBLIC_ACCOUNT_ENROLLMENT",
  ]) env[key] = process.env[key] ?? "0";
  const result = spawnSync(process.platform === "win32" ? "npm.cmd" : "npm", ["run", "build"], {
    env, stdio: "inherit",
  });
  if (result.error || result.status !== 0) throw new Error("Static build failed");
  console.log("Static hosted build completed for " + mode + "; no deployment performed");
} catch (error) {
  console.error(error.message);
  process.exitCode = 1;
}
