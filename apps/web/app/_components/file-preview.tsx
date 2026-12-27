"use client";

import { useEffect, useState } from "react";
import { DownloadIcon, ExternalLinkIcon } from "@/components/icons";
import { Modal } from "@/components/ui/modal";
import { contentUrl, getContentError } from "@/lib/api/files";
import type { FileSummary } from "@/lib/api/files";
import { outlineButtonClassName } from "@/components/ui/button-styles";

type PreviewState = { status: "checking" } | { status: "ready" } | { status: "error"; message: string };

function PreviewBody({ file }: { file: FileSummary }) {
  const [state, setState] = useState<PreviewState>({ status: "checking" });
  const [attempt, setAttempt] = useState(0);

  useEffect(() => {
    const controller = new AbortController();
    getContentError(file.key, controller.signal)
      .then((message) => setState(message === null ? { status: "ready" } : { status: "error", message }))
      .catch(() => {
        if (!controller.signal.aborted) {
          setState({ status: "error", message: "Unable to load the preview. Please try again." });
        }
      });
    return () => controller.abort();
  }, [file.key, attempt]);

  function handleRetry() {
    setState({ status: "checking" });
    setAttempt((current) => current + 1);
  }

  if (state.status === "checking") {
    return <p role="status" className="py-10 text-sm">Loading preview…</p>;
  }

  if (state.status === "error") {
    return (
      <div role="alert" className="flex flex-col items-start gap-4 py-10">
        <p className="text-sm">{state.message}</p>
        <button type="button" onClick={handleRetry} className={outlineButtonClassName}>
          Retry
        </button>
      </div>
    );
  }

  return (
    <div className="flex h-full flex-col gap-2">
      <iframe src={contentUrl(file.key, "inline")} title={file.filename} className="min-h-0 w-full flex-1 rounded-md bg-white" />
      <p className="text-xs">Not showing? Use Open in new tab or Download.</p>
    </div>
  );
}

type FilePreviewProps = {
  file: FileSummary | null;
  onClose: () => void;
};

export function FilePreview({ file, onClose }: FilePreviewProps) {
  return (
    <Modal
      open={file !== null}
      onClose={onClose}
      title={file?.filename ?? ""}
      actions={
        file && (
          <>
            <a href={contentUrl(file.key, "attachment")} className={outlineButtonClassName}>
              <DownloadIcon className="h-4 w-4" />
              Download
            </a>
            <a href={contentUrl(file.key, "inline")} target="_blank" rel="noopener" className={outlineButtonClassName}>
              <ExternalLinkIcon className="h-4 w-4" />
              Open in new tab
            </a>
          </>
        )
      }
    >
      {file && <PreviewBody key={file.key} file={file} />}
    </Modal>
  );
}
