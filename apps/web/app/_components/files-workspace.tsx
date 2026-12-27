"use client";

import { useMemo, useRef, useState } from "react";
import type { DragEvent } from "react";
import { Drawer } from "@/components/ui/drawer";
import { MenuIcon, UploadIcon } from "@/components/icons";
import { Wordmark } from "@/components/wordmark";
import { useDocumentUpload } from "@/hooks/use-document-upload";
import { useFiles } from "@/hooks/use-files";
import { countViews } from "@/lib/file-views";
import type { FileView } from "@/lib/file-views";
import { FilesResponse } from "./files-response";
import { Sidebar } from "./sidebar";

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
        <main className="flex-1 bg-panel p-4 sm:p-6 md:my-3 md:mr-3 md:rounded-2xl">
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
