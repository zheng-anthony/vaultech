"use client";

import { useRef } from "react";
import { PlusIcon } from "@/components/icons";
import type { UploadStatus } from "@/hooks/use-document-upload";

const PROGRESS_LABELS: Record<UploadStatus, string> = {
  idle: "",
  preparing: "Preparing upload…",
  uploading: "Uploading…",
  processing: "Processing…",
  success: "uploaded.",
  error: "",
};

type DocumentUploadProps = {
  fileName: string | null;
  status: UploadStatus;
  error: string | null;
  busy: boolean;
  onFileSelected: (file: File) => void;
};

export function DocumentUpload({ fileName, status, error, busy, onFileSelected }: DocumentUploadProps) {
  const inputRef = useRef<HTMLInputElement>(null);
  const message = status === "success" ? `${fileName} ${PROGRESS_LABELS.success}` : PROGRESS_LABELS[status];

  return (
    <section aria-label="Upload a document" className="flex flex-col gap-3">
      <input
        ref={inputRef}
        type="file"
        accept=".pdf,.txt"
        className="sr-only"
        tabIndex={-1}
        aria-hidden="true"
        onChange={(event) => {
          const file = event.target.files?.[0];
          event.target.value = "";
          if (file) onFileSelected(file);
        }}
      />
      <button
        type="button"
        disabled={busy}
        title="Upload a PDF or TXT file, up to 10 MiB"
        onClick={() => inputRef.current?.click()}
        className="inline-flex h-14 w-fit items-center gap-3 rounded-2xl bg-raised px-5 text-sm font-semibold shadow-sm hover:brightness-95 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-link disabled:cursor-not-allowed disabled:opacity-50 dark:hover:brightness-125"
      >
        <PlusIcon />
        Upload
      </button>
      <div role="status" aria-live="polite" className="min-w-0 text-xs leading-relaxed text-muted empty:hidden">
        {message}
      </div>
      {error && (
        <p role="alert" className="text-sm font-semibold text-danger">
          {error}
        </p>
      )}
    </section>
  );
}
