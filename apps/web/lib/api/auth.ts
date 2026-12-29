export type CurrentUser = {
  name: string | null;
  email: string | null;
  picture: string | null;
};

function textOrNull(value: unknown): string | null {
  return typeof value === "string" && value.length > 0 ? value : null;
}

export async function getCurrentUser(): Promise<CurrentUser | null> {
  const response = await fetch("/auth/me", { cache: "no-store" });
  if (response.status === 401) return null;
  if (!response.ok) throw new Error(`Unable to check sign-in (HTTP ${response.status}). Please try again.`);

  const data: unknown = await response.json().catch(() => null);
  if (typeof data !== "object" || data === null) throw new Error("Unable to read the signed-in user.");
  const record = data as Record<string, unknown>;
  return { name: textOrNull(record.name), email: textOrNull(record.email), picture: textOrNull(record.picture) };
}

export async function signOut(): Promise<void> {
  const response = await fetch("/auth/logout", { method: "POST", cache: "no-store" });
  if (!response.ok) throw new Error(`Unable to sign out (HTTP ${response.status}). Please try again.`);
}
