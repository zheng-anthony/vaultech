"use client";

import { useEffect, useState } from "react";
import type { FormEvent, ReactNode } from "react";
import { Wordmark } from "@/components/wordmark";
import { hasAccess, login } from "@/lib/api/auth";

type GateState = "checking" | "locked" | "open" | "unavailable";

async function resolveAccess(): Promise<GateState> {
  try {
    return (await hasAccess()) ? "open" : "locked";
  } catch {
    return "unavailable";
  }
}

// Shows its children only once the browser has access. Otherwise it shows a password form.
export function PasswordGate({ children }: { children: ReactNode }) {
  const [state, setState] = useState<GateState>("checking");
  const [password, setPassword] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [submitting, setSubmitting] = useState(false);

  useEffect(() => {
    let cancelled = false;
    void resolveAccess().then((next) => {
      if (!cancelled) setState(next);
    });
    return () => {
      cancelled = true;
    };
  }, []);

  function retry() {
    setState("checking");
    void resolveAccess().then(setState);
  }

  async function handleSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (submitting) return;
    setSubmitting(true);
    setError(null);
    try {
      await login(password);
      setPassword("");
      setState("open");
    } catch (error) {
      setError(error instanceof Error ? error.message : "Unable to sign in.");
    } finally {
      setSubmitting(false);
    }
  }

  if (state === "open") return <>{children}</>;

  if (state === "checking") {
    return <p role="status" className="py-16 text-center text-base">Checking access…</p>;
  }

  if (state === "unavailable") {
    return (
      <section className="mx-auto max-w-md py-16 text-center">
        <p role="alert" className="text-lg">Unable to reach the server.</p>
        <button
          type="button"
          onClick={retry}
          className="mt-6 rounded-full bg-link px-5 py-2 font-semibold text-canvas"
        >
          Try again
        </button>
      </section>
    );
  }

  return (
    <section aria-labelledby="password-heading" className="mx-auto max-w-md py-12 sm:py-16">
      <div className="rounded-2xl bg-panel p-6">
        <div className="mb-6"><Wordmark /></div>
        <h1 id="password-heading" className="text-xl font-semibold">Enter the password</h1>
        <form onSubmit={handleSubmit} className="mt-5">
          <label htmlFor="password" className="text-sm font-semibold">Password</label>
          <input
            id="password"
            type="password"
            autoComplete="current-password"
            required
            autoFocus
            value={password}
            disabled={submitting}
            onChange={(event) => setPassword(event.target.value)}
            className="mt-2 w-full rounded-md border border-line bg-canvas px-3 py-2 text-base outline-none focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-link"
          />
          <button
            type="submit"
            disabled={submitting || password.length === 0}
            className="mt-4 w-full rounded-full bg-link px-5 py-2 font-semibold text-canvas transition-opacity disabled:cursor-not-allowed disabled:opacity-55"
          >
            {submitting ? "Checking…" : "Unlock"}
          </button>
          {error ? <p role="alert" className="mt-4 text-sm font-semibold">{error}</p> : null}
        </form>
      </div>
    </section>
  );
}
