import type { CheckRun, Contract, Endpoint, Page } from "./api";

export const sampleContract: Contract = {
  type: "object",
  properties: { current_user_url: { type: "string" } },
  required: ["current_user_url"],
};

export const sampleMonitor = {
  name: "GitHub REST API",
  url: "https://api.github.com/",
  expectedStatus: "200",
  contract: JSON.stringify(sampleContract, null, 2),
};

export function messageFrom(error: unknown) {
  return error instanceof Error ? error.message : "Something went wrong. Please try again.";
}

export async function allPages<T>(load: (cursor: string | null) => Promise<Page<T>>) {
  const items: T[] = [];
  let cursor: string | null = null;
  do {
    const page = await load(cursor);
    items.push(...page.items);
    cursor = page.next_cursor;
  } while (cursor);
  return items;
}

export async function inBatches<T, R>(values: T[], load: (value: T) => Promise<R>) {
  const results: R[] = [];
  for (let index = 0; index < values.length; index += 6) {
    results.push(...await Promise.all(values.slice(index, index + 6).map(load)));
  }
  return results;
}

const dateTime = new Intl.DateTimeFormat(undefined, { dateStyle: "medium", timeStyle: "short" });

export function formatDateTime(value: string) {
  const date = new Date(value);
  return Number.isNaN(date.getTime()) ? value : dateTime.format(date);
}

export type Tone = "neutral" | "success" | "warning" | "danger";

export function checkStatus(run: CheckRun): { label: string; tone: Tone } {
  switch (run.outcome) {
    case "passed": return { label: "Healthy", tone: "success" };
    case "contract_failed": return { label: "Contract drift", tone: "warning" };
    case "probe_error": return { label: "Probe failed", tone: "danger" };
  }
}

export function monitorStatus(endpoint: Endpoint, run?: CheckRun) {
  if (!endpoint.enabled) return { label: "Paused", tone: "neutral" } as const;
  return run ? checkStatus(run) : { label: "Not checked", tone: "neutral" } as const;
}

export function probeErrorLabel(code: string) {
  const labels: Record<string, string> = {
    timeout: "Probe timed out",
    dns_failed: "DNS lookup failed",
    blocked_destination: "Destination blocked",
    network_error: "Network or TLS error",
    response_too_large: "Response exceeded the size limit",
    unsupported_content_encoding: "Unsupported response encoding",
  };
  return labels[code] ?? code.replaceAll("_", " ");
}
