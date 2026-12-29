"use client";

import { useState } from "react";
import type { SearchResult } from "@/lib/api/files";
import { FileTypeTile } from "@/components/file-type-tile";
import { StatusIcon } from "@/components/status-icon";
import { outlineButtonClassName } from "@/components/ui/button-styles";
import { FilePreview } from "./file-preview";

type SearchResultsProps = {
  query: string;
  results: SearchResult[] | null;
  error: string | null;
  isLoading: boolean;
  onRetry: () => void;
};

function Snippet({ segments }: { segments: NonNullable<SearchResult["snippet"]> }) {
  return (
    <span className="mt-1 block text-sm text-muted">
      {segments.map((segment, index) =>
        segment.match ? (
          <mark key={index} className="rounded-sm bg-link/25 text-ink">{segment.text}</mark>
        ) : (
          <span key={index}>{segment.text}</span>
        ),
      )}
    </span>
  );
}

export function SearchResults({ query, results, error, isLoading, onRetry }: SearchResultsProps) {
  const [previewFile, setPreviewFile] = useState<SearchResult | null>(null);

  const countText =
    results === null ? "" : results.length === 1 ? "1 result" : `${results.length} results`;

  return (
    <section aria-labelledby="search-heading" className="flex flex-col gap-5">
      <h1 id="search-heading" className="text-xl font-medium">
        Results for &ldquo;{query}&rdquo;
      </h1>

      <div aria-live="polite" aria-busy={isLoading}>
        {isLoading && <p className="py-10 text-sm">Searching…</p>}
        {results !== null && results.length === 0 && (
          <p className="border-t border-line px-4 py-16 text-center text-sm text-muted">
            No results for &ldquo;{query}&rdquo;
          </p>
        )}
        {results !== null && results.length > 0 && (
          <>
            <p className="pb-2 text-sm text-muted">{countText}</p>
            <ul className="border-t border-line">
              {results.map((result) => (
                <li key={result.key} className="border-b border-line">
                  <button
                    type="button"
                    onClick={() => setPreviewFile(result)}
                    className="flex w-full items-start gap-3 rounded px-1 py-3 text-left hover:bg-ink/10 focus-visible:outline-2 focus-visible:outline-link"
                  >
                    <FileTypeTile contentType={result.contentType} />
                    <span className="min-w-0 flex-1">
                      <span className="block truncate" title={result.filename}>{result.filename}</span>
                      {result.snippet && <Snippet segments={result.snippet} />}
                    </span>
                    <StatusIcon status={result.status} />
                  </button>
                </li>
              ))}
            </ul>
          </>
        )}
      </div>

      {error && (
        <div role="alert" className="flex flex-wrap items-center gap-3 text-sm">
          <p className="font-semibold text-danger">{error}</p>
          <button type="button" onClick={onRetry} className={outlineButtonClassName}>
            Retry
          </button>
        </div>
      )}
      <FilePreview file={previewFile} onClose={() => setPreviewFile(null)} />
    </section>
  );
}
