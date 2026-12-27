"use client";

import { useEffect, useMemo, useRef, useState } from "react";
import { contentUrl } from "@/lib/api/files";
import type { FileSummary } from "@/lib/api/files";
import { FILE_VIEWS, matchesView } from "@/lib/file-views";
import type { FileView } from "@/lib/file-views";
import { formatFileSize } from "@/lib/format-file-size";
import { formatExactDate, formatRelativeDate } from "@/lib/format-relative-date";
import { AlertIcon, CheckCircleIcon, DownloadIcon, ExternalLinkIcon, InfoIcon, RefreshIcon, SpinnerIcon } from "@/components/icons";
import { FileTypeTile } from "@/components/file-type-tile";
import { outlineButtonClassName } from "@/components/ui/button-styles";
import { FilePreview } from "./file-preview";
import { VIEW_ICONS } from "./view-icons";

type SortKey = "name" | "size" | "date";
type SortDirection = "asc" | "desc";

const STATUS_LABELS: Record<string, string> = {
  uploaded: "Ready",
  processed: "Ready",
  pending: "Processing",
  failed: "Failed",
};

function StatusIcon({ status }: { status: string }) {
  const label = statusLabel(status);
  const icon =
    (status === "uploaded" || status === "processed") ? <CheckCircleIcon className="h-5 w-5 text-ok" />
    : status === "pending" ? <SpinnerIcon className="h-5 w-5 animate-spin text-muted motion-reduce:animate-none" />
    : status === "failed" ? <AlertIcon className="h-5 w-5 text-danger" />
    : <InfoIcon className="h-5 w-5 text-muted" />;
  return (
    <span role="img" aria-label={label} title={label} className="inline-flex">
      {icon}
    </span>
  );
}

const rowActionClassName =
  "inline-flex h-8 w-8 items-center justify-center rounded-full text-muted hover:bg-ink/15 hover:text-ink focus-visible:text-ink focus-visible:outline-2 focus-visible:outline-link group-hover:text-ink";

const PARTIAL_SORT_NOTE = "Sorted among the files loaded so far. Scroll to load older files.";

function statusLabel(status: string): string {
  return STATUS_LABELS[status] ?? "Unavailable";
}

function compareFiles(a: FileSummary, b: FileSummary, key: SortKey): number {
  if (key === "name") return a.filename.localeCompare(b.filename, undefined, { sensitivity: "base", numeric: true });
  if (key === "size") return a.sizeBytes - b.sizeBytes;
  return Date.parse(a.lastModified) - Date.parse(b.lastModified);
}

function SortHeader({
  label,
  sortKey,
  activeKey,
  direction,
  onSort,
  className,
}: {
  label: string;
  sortKey: SortKey;
  activeKey: SortKey;
  direction: SortDirection;
  onSort: (key: SortKey) => void;
  className: string;
}) {
  const active = sortKey === activeKey;
  const ariaSort = active ? (direction === "asc" ? "ascending" : "descending") : "none";
  return (
    <th scope="col" aria-sort={ariaSort} className={className}>
      <button
        type="button"
        onClick={() => onSort(sortKey)}
        className="-mx-1 inline-flex items-center gap-1 rounded px-1 font-semibold hover:bg-ink/10 focus-visible:outline-2 focus-visible:outline-link"
      >
        {label}
        <span aria-hidden="true" className={active ? "" : "opacity-30"}>
          {active ? (direction === "asc" ? "▲" : "▼") : "↕"}
        </span>
      </button>
    </th>
  );
}

type FilesResponseProps = {
  files: FileSummary[] | null;
  view: FileView;
  now: number;
  nextToken: string | null;
  error: string | null;
  isLoading: boolean;
  onRefresh: () => void;
  onLoadMore: (token: string) => void;
};

export function FilesResponse({ files, view, now, nextToken, error, isLoading, onRefresh, onLoadMore }: FilesResponseProps) {
  const [previewFile, setPreviewFile] = useState<FileSummary | null>(null);
  const [sortKey, setSortKey] = useState<SortKey>("date");
  const [sortDirection, setSortDirection] = useState<SortDirection>("desc");
  const sentinelRef = useRef<HTMLDivElement>(null);

  const canLoadMore = nextToken !== null && !isLoading && error === null;

  useEffect(() => {
    const sentinel = sentinelRef.current;
    if (!sentinel || !canLoadMore) return;

    const observer = new IntersectionObserver(
      ([entry]) => {
        if (entry.isIntersecting) onLoadMore(nextToken);
      },
      { rootMargin: "200px" },
    );
    observer.observe(sentinel);
    return () => observer.disconnect();
  }, [canLoadMore, nextToken, onLoadMore]);

  const visibleFiles = useMemo(() => {
    const direction = sortDirection === "asc" ? 1 : -1;
    return (files ?? [])
      .filter((file) => matchesView(file, view, now))
      .sort((a, b) => direction * compareFiles(a, b, sortKey));
  }, [files, view, now, sortKey, sortDirection]);

  function handleSort(key: SortKey) {
    if (key === sortKey) {
      setSortDirection((current) => (current === "asc" ? "desc" : "asc"));
      return;
    }
    setSortKey(key);
    setSortDirection(key === "name" ? "asc" : "desc");
  }

  const currentView = FILE_VIEWS.find((item) => item.value === view) ?? FILE_VIEWS[0];
  const ViewIcon = VIEW_ICONS[view];
  const partialSortNote = nextToken !== null && sortKey !== "date";

  return (
    <section aria-labelledby="files-heading" className="flex flex-col gap-5">
      <div className="flex items-center justify-between gap-3">
        <div className="flex items-center gap-3">
          <ViewIcon className="h-6 w-6 text-muted" />
          <h1 id="files-heading" className="text-xl font-medium">{currentView.label}</h1>
          {partialSortNote && (
            <button
              type="button"
              aria-label={PARTIAL_SORT_NOTE}
              title={PARTIAL_SORT_NOTE}
              className="rounded-full text-muted hover:text-ink focus-visible:outline-2 focus-visible:outline-link"
            >
              <InfoIcon className="h-5 w-5" />
            </button>
          )}
        </div>
        <button
          type="button"
          onClick={onRefresh}
          disabled={isLoading}
          aria-label="Refresh"
          title="Refresh"
          className="inline-flex h-9 w-9 items-center justify-center rounded-full text-muted hover:bg-ink/10 hover:text-ink focus-visible:outline-2 focus-visible:outline-link disabled:cursor-wait"
        >
          <RefreshIcon className={`h-5 w-5 ${isLoading ? "animate-spin motion-reduce:animate-none" : ""}`} />
        </button>
      </div>

      <div aria-live="polite" aria-busy={isLoading}>
        {files !== null && visibleFiles.length === 0 && (
          <div className="flex flex-col items-center gap-4 border-t border-line px-4 py-16 text-center">
            <span className="flex h-14 w-14 items-center justify-center rounded-full bg-raised text-muted">
              <ViewIcon className="h-7 w-7" />
            </span>
            <p className="max-w-xs text-sm text-muted">{currentView.empty}</p>
          </div>
        )}
        {visibleFiles.length > 0 && (
          <table className="w-full table-fixed border-collapse text-sm">
            <thead>
              <tr className="border-b border-line text-left text-muted">
                <SortHeader label="Name" sortKey="name" activeKey={sortKey} direction={sortDirection} onSort={handleSort} className="h-10 pr-3 font-normal" />
                <th scope="col" className="h-10 w-10"><span className="sr-only">Status</span></th>
                <SortHeader label="Size" sortKey="size" activeKey={sortKey} direction={sortDirection} onSort={handleSort} className="hidden h-10 w-36 pr-3 font-normal sm:table-cell" />
                <SortHeader label="Uploaded" sortKey="date" activeKey={sortKey} direction={sortDirection} onSort={handleSort} className="h-10 w-24 pr-3 font-normal sm:w-44" />
                <th scope="col" className="hidden h-10 w-[4.75rem] sm:table-cell"><span className="sr-only">Actions</span></th>
              </tr>
            </thead>
            <tbody>
              {visibleFiles.map((file) => {
                const ready = file.status === "uploaded" || file.status === "processed";
                return (
                  <tr
                    key={file.key}
                    onClick={ready ? () => setPreviewFile(file) : undefined}
                    className={`group h-14 border-b border-line ${ready ? "cursor-pointer hover:bg-ink/10" : ""}`}
                  >
                    <td className="min-w-0 pr-3">
                      <div className="flex min-w-0 items-center gap-3">
                        <FileTypeTile contentType={file.contentType} />
                        {ready ? (
                          <button
                            type="button"
                            title={file.filename}
                            onClick={(event) => {
                              event.stopPropagation();
                              setPreviewFile(file);
                            }}
                            className="min-w-0 truncate rounded text-left hover:underline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-link"
                          >
                            {file.filename}
                          </button>
                        ) : (
                          <span title={file.filename} className="min-w-0 truncate text-muted">{file.filename}</span>
                        )}
                      </div>
                    </td>
                    <td><StatusIcon status={file.status} /></td>
                    <td className="hidden pr-3 tabular-nums text-muted sm:table-cell">{formatFileSize(file.sizeBytes)}</td>
                    <td className="pr-3 tabular-nums text-muted">
                      <time dateTime={file.lastModified} title={formatExactDate(file.lastModified)}>
                        {formatRelativeDate(file.lastModified, now)}
                      </time>
                    </td>
                    <td className="hidden text-right sm:table-cell">
                      {ready && (
                        <div className="flex justify-end gap-0.5">
                          <a
                            href={contentUrl(file.key, "attachment")}
                            aria-label={`Download ${file.filename}`}
                            title="Download"
                            onClick={(event) => event.stopPropagation()}
                            className={rowActionClassName}
                          >
                            <DownloadIcon className="h-5 w-5" />
                          </a>
                          <a
                            href={contentUrl(file.key, "inline")}
                            target="_blank"
                            rel="noopener"
                            aria-label={`Open ${file.filename} in a new tab`}
                            title="Open in new tab"
                            onClick={(event) => event.stopPropagation()}
                            className={rowActionClassName}
                          >
                            <ExternalLinkIcon className="h-5 w-5" />
                          </a>
                        </div>
                      )}
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        )}
        {isLoading && files === null && <p className="py-10 text-sm">Loading files…</p>}
        {isLoading && files !== null && <p className="py-3 text-sm text-muted">Loading…</p>}
      </div>
      {nextToken !== null && <div ref={sentinelRef} aria-hidden="true" className="h-px" />}
      {error && (
        <div role="alert" className="flex flex-wrap items-center gap-3 text-sm">
          <p className="font-semibold text-danger">{error}</p>
          <button type="button" onClick={() => (nextToken ? onLoadMore(nextToken) : onRefresh())} className={outlineButtonClassName}>
            Retry
          </button>
        </div>
      )}
      <FilePreview file={previewFile} onClose={() => setPreviewFile(null)} />
    </section>
  );
}
