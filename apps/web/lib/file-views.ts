import type { FileSummary } from "@/lib/api/files";

export type FileView = "all" | "recent" | "pending" | "failed";

export const FILE_VIEWS: { value: FileView; label: string; empty: string }[] = [
  { value: "all", label: "All files", empty: "No documents yet. Upload or drop a PDF or TXT file here, up to 10 MiB." },
  { value: "recent", label: "Recent", empty: "Nothing uploaded in the last 7 days." },
  { value: "pending", label: "Processing", empty: "No files are processing." },
  { value: "failed", label: "Failed", empty: "No failed uploads." },
];

const RECENT_DAYS = 7;
const DAY_MS = 24 * 60 * 60 * 1000;

function isRecent(file: FileSummary, now: number): boolean {
  return now - Date.parse(file.lastModified) < RECENT_DAYS * DAY_MS;
}

export function matchesView(file: FileSummary, view: FileView, now: number): boolean {
  if (view === "all") return true;
  if (view === "recent") return isRecent(file, now);
  return file.status === view;
}

export type ViewCount = { count: number; complete: boolean };

export function countViews(files: FileSummary[], hasMorePages: boolean, now: number): Record<FileView, ViewCount> {
  const hasOlderFile = files.some((file) => !isRecent(file, now));
  const counts = {} as Record<FileView, ViewCount>;
  for (const { value } of FILE_VIEWS) {
    counts[value] = {
      count: files.filter((file) => matchesView(file, value, now)).length,
      complete: !hasMorePages || (value === "recent" && hasOlderFile),
    };
  }
  return counts;
}
