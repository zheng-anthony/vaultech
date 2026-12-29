"use client";

import { createContext, useContext, useEffect, useState } from "react";
import type { ReactNode } from "react";
import { Wordmark } from "@/components/wordmark";
import { getCurrentUser, signOut as requestSignOut } from "@/lib/api/auth";
import type { CurrentUser } from "@/lib/api/auth";

type GateState =
  | { status: "checking" }
  | { status: "signedOut" }
  | { status: "unavailable" }
  | { status: "ready"; user: CurrentUser };

type Account = { user: CurrentUser; signOut: () => Promise<void> };

const AccountContext = createContext<Account | null>(null);

export function useAccount(): Account {
  const account = useContext(AccountContext);
  if (!account) throw new Error("useAccount must be used inside SignInGate.");
  return account;
}

async function resolveState(): Promise<GateState> {
  try {
    const user = await getCurrentUser();
    return user ? { status: "ready", user } : { status: "signedOut" };
  } catch {
    return { status: "unavailable" };
  }
}

export function SignInGate({ children }: { children: ReactNode }) {
  const [state, setState] = useState<GateState>({ status: "checking" });
  const [signInFailed, setSignInFailed] = useState(false);

  useEffect(() => {
    let cancelled = false;
    void resolveState().then((next) => {
      if (cancelled) return;
      setSignInFailed(new URLSearchParams(window.location.search).get("signin") === "failed");
      setState(next);
    });
    return () => {
      cancelled = true;
    };
  }, []);

  function retry() {
    setState({ status: "checking" });
    void resolveState().then(setState);
  }

  async function signOut() {
    await requestSignOut();
    setSignInFailed(false);
    setState({ status: "signedOut" });
  }

  if (state.status === "ready") {
    return <AccountContext.Provider value={{ user: state.user, signOut }}>{children}</AccountContext.Provider>;
  }

  if (state.status === "checking") {
    return <p role="status" className="py-16 text-center text-base">Checking sign-in…</p>;
  }

  if (state.status === "unavailable") {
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
    <section aria-labelledby="sign-in-heading" className="mx-auto max-w-md py-12 sm:py-16">
      <div className="rounded-2xl bg-panel p-6">
        <div className="mb-6"><Wordmark /></div>
        <h1 id="sign-in-heading" className="text-xl font-semibold">Sign in to continue</h1>
        <p className="mt-2 text-sm text-muted">Your documents are private to your Google account.</p>
        <a
          href="/auth/google/login"
          className="mt-5 block w-full rounded-full bg-link px-5 py-2 text-center font-semibold text-canvas focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-link"
        >
          Sign in with Google
        </a>
        {signInFailed ? (
          <p role="alert" className="mt-4 text-sm font-semibold">Google sign-in did not complete. Please try again.</p>
        ) : null}
      </div>
    </section>
  );
}
