"use client";

import { useMemo, useRef, useState } from "react";
import type { DragEvent, FormEvent } from "react";
import { Drawer } from "@/components/ui/drawer";
import { CloseIcon, MenuIcon, SearchIcon, UploadIcon } from "@/components/icons";
import { Wordmark } from "@/components/wordmark";
import { useDocumentUpload } from "@/hooks/use-document-upload";
import { useFileSearch } from "@/hooks/use-file-search";
import { useFiles } from "@/hooks/use-files";
import { countCharacters } from "@/lib/text-length";
import { countViews } from "@/lib/file-views";
import type { FileView } from "@/lib/file-views";
import { outlineButtonClassName } from "@/components/ui/button-styles";
import { FilesResponse } from "./files-response";
import { SearchResults } from "./search-results";
import { Sidebar } from "./sidebar";

const MIN_SEARCH_LENGTH = 2;
const MAX_SEARCH_LENGTH = 100;

function hasFiles(event: DragEvent): boolean {
  return event.dataTransfer.types.includes("Files");
}

export function FilesWorkspace() {
  const [reloadCount, setReloadCount] = useState(0);
  const [view, setView] = useState<FileView>("all");
  const [drawerOpen, setDrawerOpen] = useState(false);
  const [dragging, setDragging] = useState(false);
  const dragDepth = useRef(0);
  const upload = useDocumentUpload(() => setReloadCount((count) => count + 1));
  const { files, nextToken, error, isLoading, now, loadFiles } = useFiles(reloadCount);

  const search = useFileSearch();
  const [searchInput, setSearchInput] = useState("");
  const trimmedSearch = searchInput.trim();
  const searchIsLongEnough = countCharacters(trimmedSearch) >= MIN_SEARCH_LENGTH;

  function handleSearchSubmit(event: FormEvent) {
    event.preventDefault();
    if (searchIsLongEnough) search.search(trimmedSearch);
  }

  function handleSearchClear() {
    setSearchInput("");
    search.clear();
  }

  const counts = useMemo(() => countViews(files ?? [], nextToken !== null, now), [files, nextToken, now]);

  function handleDragEnter(event: DragEvent) {
    if (!hasFiles(event)) return;
    dragDepth.current += 1;
    setDragging(true);
  }

  function handleDragLeave(event: DragEvent) {
    if (!hasFiles(event)) return;
    dragDepth.current = Math.max(0, dragDepth.current - 1);
    if (dragDepth.current === 0) setDragging(false);
  }

  function handleDrop(event: DragEvent) {
    if (!hasFiles(event)) return;
    event.preventDefault();
    dragDepth.current = 0;
    setDragging(false);
    const file = event.dataTransfer.files[0];
    if (file) void upload.upload(file);
  }

  function renderSidebar(onChoose?: () => void) {
    return (
      <Sidebar
        view={view}
        counts={counts}
        onViewChange={(next) => {
          setView(next);
          onChoose?.();
        }}
        upload={{
          fileName: upload.fileName,
          status: upload.status,
          error: upload.error,
          busy: upload.busy,
          onFileSelected: (file) => {
            void upload.upload(file);
            onChoose?.();
          },
        }}
      />
    );
  }

  return (
    <div
      onDragEnter={handleDragEnter}
      onDragLeave={handleDragLeave}
      onDragOver={(event) => {
        if (hasFiles(event)) event.preventDefault();
      }}
      onDrop={handleDrop}
      className="flex min-h-screen"
    >
      <aside className="hidden w-64 shrink-0 p-3 md:block">{renderSidebar()}</aside>
      <div className="flex min-w-0 flex-1 flex-col">
        <header className="flex h-14 items-center gap-2 px-3 md:hidden">
          <button
            type="button"
            aria-label="Open menu"
            onClick={() => setDrawerOpen(true)}
            className="inline-flex h-10 w-10 items-center justify-center rounded-full hover:bg-ink/10 focus-visible:outline-2 focus-visible:outline-link"
          >
            <MenuIcon />
          </button>
          <Wordmark />
        </header>
        <main className="flex flex-1 flex-col gap-5 bg-panel p-4 sm:p-6 md:my-3 md:mr-3 md:rounded-2xl">
          <form role="search" onSubmit={handleSearchSubmit} className="flex items-center gap-2">
            <label htmlFor="file-search" className="sr-only">Search documents</label>
            <div className="relative min-w-0 flex-1">
              <SearchIcon className="pointer-events-none absolute left-3 top-1/2 h-5 w-5 -translate-y-1/2 text-muted" />
              <input
                id="file-search"
                type="search"
                value={searchInput}
                onChange={(event) => setSearchInput(event.target.value)}
                maxLength={MAX_SEARCH_LENGTH}
                placeholder="Search names and text"
                autoComplete="off"
                className="h-10 w-full rounded-full border border-line bg-canvas pl-10 pr-10 text-sm focus-visible:outline-2 focus-visible:outline-link"
              />
              {(searchInput !== "" || search.query !== null) && (
                <button
                  type="button"
                  onClick={handleSearchClear}
                  aria-label="Clear search"
                  title="Clear search"
                  className="absolute right-1.5 top-1/2 inline-flex h-7 w-7 -translate-y-1/2 items-center justify-center rounded-full text-muted hover:bg-ink/10 hover:text-ink focus-visible:outline-2 focus-visible:outline-link"
                >
                  <CloseIcon className="h-4 w-4" />
                </button>
              )}
            </div>
            <button
              type="submit"
              disabled={!searchIsLongEnough}
              className={`${outlineButtonClassName} disabled:cursor-not-allowed disabled:opacity-50`}
            >
              Search
            </button>
          </form>
          {search.query !== null ? (
            <SearchResults
              query={search.query}
              results={search.results}
              error={search.error}
              isLoading={search.isLoading}
              onRetry={() => search.search(search.query ?? "")}
            />
          ) : (
            <FilesResponse
              files={files}
              view={view}
              now={now}
              nextToken={nextToken}
              error={error}
              isLoading={isLoading}
              onRefresh={() => void loadFiles()}
              onLoadMore={(token) => void loadFiles(token)}
            />
          )}
        </main>
      </div>
      <Drawer open={drawerOpen} onClose={() => setDrawerOpen(false)} label="Menu">
        {renderSidebar(() => setDrawerOpen(false))}
      </Drawer>
      {dragging && (
        <div
          aria-hidden="true"
          className="pointer-events-none fixed inset-3 z-30 flex flex-col items-center justify-center gap-2 rounded-xl border-2 border-dashed border-link bg-canvas/85"
        >
          <UploadIcon className="h-10 w-10 text-link" />
          <p className="text-lg font-semibold">Drop to upload</p>
          <p className="text-sm text-muted">PDF or TXT, up to 10 MiB</p>
        </div>
      )}
    </div>
  );
}
