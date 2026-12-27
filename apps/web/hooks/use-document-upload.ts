"use client";

import { useEffect, useRef, useState } from "react";
import { uploadDocument } from "@/lib/api/uploads";

export type UploadStatus = "idle" | "preparing" | "uploading" | "processing" | "success" | "error";

export function useDocumentUpload(onUploaded: () => void) {
  const [fileName, setFileName] = useState<string | null>(null);
  const [status, setStatus] = useState<UploadStatus>("idle");
  const [error, setError] = useState<string | null>(null);
  const abortRef = useRef<AbortController | null>(null);
  const busy = status === "preparing" || status === "uploading" || status === "processing";

  useEffect(() => () => abortRef.current?.abort(), []);

  async function upload(file: File) {
    if (busy) return;
    setFileName(file.name);
    setError(null);
    setStatus("preparing");
    const controller = new AbortController();
    abortRef.current = controller;
    try {
      await uploadDocument(
        file,
        {
          onUploading: () => setStatus("uploading"),
          onProcessing: () => setStatus("processing"),
        },
        controller.signal,
      );
      setStatus("success");
      onUploaded();
    } catch (error) {
      if (error instanceof DOMException && error.name === "AbortError") return;
      setError(error instanceof Error ? error.message : "Unable to upload the document.");
      setStatus("error");
    }
  }

  return { fileName, status, error, busy, upload };
}
