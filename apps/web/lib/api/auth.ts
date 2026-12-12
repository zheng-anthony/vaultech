// True when the browser may use the app: it holds a valid session, or the API has no password.
export async function hasAccess(): Promise<boolean> {
  const response = await fetch("/auth/session", { cache: "no-store" });
  if (response.ok) return true;
  if (response.status === 401) return false;
  throw new Error(`Unable to check access (HTTP ${response.status}). Please try again.`);
}

export async function login(password: string): Promise<void> {
  const response = await fetch("/auth/login", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ password }),
    cache: "no-store",
  });
  if (response.ok) return;

  const data: unknown = await response.json().catch(() => null);
  throw new Error(
    typeof data === "object" && data !== null && "message" in data && typeof data.message === "string"
      ? data.message
      : `Unable to sign in (HTTP ${response.status}).`,
  );
}
