"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import { getFiles } from "@/lib/api/files";
import type { FileSummary } from "@/lib/api/files";

const MINUTE_MS = 60_000;

export function useFiles(reloadCount: number) {
  const [files, setFiles] = useState<FileSummary[] | null>(null);
  const [nextToken, setNextToken] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [isLoading, setIsLoading] = useState(true);
  const [now, setNow] = useState(() => Date.now());
  const latestRequest = useRef(0);

  const fetchPage = useCallback((continuationToken?: string) => {
    const requestId = ++latestRequest.current;
    const isCurrent = () => requestId === latestRequest.current;

    return getFiles(continuationToken)
      .then((data) => {
        if (!isCurrent()) return;
        setNow(Date.now());
        setFiles((previous) => (continuationToken ? [...(previous ?? []), ...data.files] : data.files));
        setNextToken(data.nextToken);
      })
      .catch((error: unknown) => {
        if (!isCurrent()) return;
        setError(error instanceof Error ? error.message : "Unable to load files.");
      })
      .finally(() => {
        if (isCurrent()) setIsLoading(false);
      });
  }, []);

  const loadFiles = useCallback(
    (continuationToken?: string) => {
      setIsLoading(true);
      setError(null);
      return fetchPage(continuationToken);
    },
    [fetchPage],
  );

  useEffect(() => {
    void fetchPage();
  }, [fetchPage, reloadCount]);

  useEffect(() => {
    const timer = setInterval(() => setNow(Date.now()), MINUTE_MS);
    return () => clearInterval(timer);
  }, []);

  return { files, nextToken, error, isLoading, now, loadFiles };
}
