"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import { searchFiles } from "@/lib/api/files";
import type { SearchResult } from "@/lib/api/files";

export function useFileSearch() {
  const [query, setQuery] = useState<string | null>(null);
  const [results, setResults] = useState<SearchResult[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [isLoading, setIsLoading] = useState(false);
  const controller = useRef<AbortController | null>(null);

  const search = useCallback((nextQuery: string) => {
    controller.current?.abort();
    const current = new AbortController();
    controller.current = current;

    setQuery(nextQuery);
    setResults(null);
    setError(null);
    setIsLoading(true);

    searchFiles(nextQuery, current.signal)
      .then((found) => {
        if (current.signal.aborted) return;
        setResults(found);
      })
      .catch((reason: unknown) => {
        if (current.signal.aborted) return;
        setError(reason instanceof Error ? reason.message : "Unable to search.");
      })
      .finally(() => {
        if (!current.signal.aborted) setIsLoading(false);
      });
  }, []);

  const clear = useCallback(() => {
    controller.current?.abort();
    controller.current = null;
    setQuery(null);
    setResults(null);
    setError(null);
    setIsLoading(false);
  }, []);

  useEffect(() => () => controller.current?.abort(), []);

  return { query, results, error, isLoading, search, clear };
}
