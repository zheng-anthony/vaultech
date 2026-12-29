"use client";

import { useState } from "react";
import { useAccount } from "./sign-in-gate";

function initialOf(name: string | null, email: string | null): string {
  return (name ?? email ?? "?").trim().charAt(0).toUpperCase();
}

export function AccountChip() {
  const { user, signOut } = useAccount();
  const [signingOut, setSigningOut] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const label = user.name ?? user.email ?? "Signed in";

  async function handleSignOut() {
    if (signingOut) return;
    setSigningOut(true);
    setError(null);
    try {
      await signOut();
    } catch (error) {
      setError(error instanceof Error ? error.message : "Unable to sign out.");
      setSigningOut(false);
    }
  }

  return (
    <div className="border-t border-line px-3 pt-4">
      <div className="flex items-center gap-3">
        {user.picture ? (
          // eslint-disable-next-line @next/next/no-img-element
          <img
            src={user.picture}
            alt=""
            referrerPolicy="no-referrer"
            className="h-9 w-9 shrink-0 rounded-full"
          />
        ) : (
          <span
            aria-hidden="true"
            className="flex h-9 w-9 shrink-0 items-center justify-center rounded-full bg-selected text-sm font-semibold text-selected-ink"
          >
            {initialOf(user.name, user.email)}
          </span>
        )}
        <div className="min-w-0 flex-1">
          <p className="truncate text-sm font-semibold">{label}</p>
          {user.name && user.email ? <p className="truncate text-xs text-muted">{user.email}</p> : null}
        </div>
      </div>
      <button
        type="button"
        onClick={handleSignOut}
        disabled={signingOut}
        className="mt-3 h-10 w-full rounded-full text-sm hover:bg-ink/10 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-link disabled:cursor-not-allowed disabled:opacity-55"
      >
        {signingOut ? "Signing out…" : "Sign out"}
      </button>
      {error ? <p role="alert" className="mt-2 text-xs font-semibold">{error}</p> : null}
    </div>
  );
}
