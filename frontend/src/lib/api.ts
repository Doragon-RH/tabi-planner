export type HealthResponse = {
  status: "ok";
  service: string;
};

const apiBaseUrl = (
  process.env.NEXT_PUBLIC_API_BASE_URL ?? "http://localhost:8080"
).replace(/\/$/, "");

export async function getHealth(): Promise<HealthResponse> {
  const response = await fetch(apiBaseUrl + "/health", {
    cache: "no-store",
    signal: AbortSignal.timeout(5000),
  });
  if (!response.ok) throw new Error("API request failed");
  const result: unknown = await response.json();
  if (
    typeof result !== "object" ||
    result === null ||
    !("status" in result) ||
    result.status !== "ok" ||
    !("service" in result) ||
    typeof result.service !== "string"
  ) {
    throw new Error("Unexpected API response");
  }
  return { status: "ok", service: result.service };
}
