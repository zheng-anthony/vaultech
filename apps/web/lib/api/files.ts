export type FileSummary = {
  key: string;
  filename: string;
  contentType: string;
  status: string;
  sizeBytes: number;
  lastModified: string;
};

export type FilesResponse = { files: FileSummary[]; nextToken: string | null };

export type SnippetSegment = { text: string; match: boolean };

export type SearchMatch = "content" | "filename";

export type SearchResult = FileSummary & {
  snippet: SnippetSegment[] | null;
  matchedIn: SearchMatch[];
};

export type ContentDisposition = "inline" | "attachment";

export function contentUrl(key: string, disposition: ContentDisposition): string {
  return `/files/content?${new URLSearchParams({ key, disposition })}`;
}

export async function getContentError(key: string, signal: AbortSignal): Promise<string | null> {
  const response = await fetch(contentUrl(key, "inline"), {
    redirect: "manual",
    cache: "no-store",
    signal,
  });
  if (response.type === "opaqueredirect") return null;

  const data: unknown = await response.json().catch(() => null);
  return typeof data === "object" && data !== null && "message" in data && typeof data.message === "string"
    ? data.message
    : `Unable to load the preview (HTTP ${response.status}).`;
}

function isFileSummary(value: unknown): value is FileSummary {
  return (
    typeof value === "object" && value !== null &&
    "key" in value && typeof value.key === "string" &&
    "filename" in value && typeof value.filename === "string" &&
    "contentType" in value && typeof value.contentType === "string" &&
    "status" in value && typeof value.status === "string" &&
    "sizeBytes" in value && typeof value.sizeBytes === "number" &&
    Number.isSafeInteger(value.sizeBytes) && value.sizeBytes >= 0 &&
    "lastModified" in value && typeof value.lastModified === "string" &&
    Number.isFinite(Date.parse(value.lastModified))
  );
}

export async function getFiles(continuationToken?: string): Promise<FilesResponse> {
  const query = continuationToken
    ? `?${new URLSearchParams({ continuationToken })}`
    : "";
  const response = await fetch(`/files${query}`, { cache: "no-store" });
  const data: unknown = await response.json().catch(() => null);

  if (!response.ok) {
    throw new Error(
      typeof data === "object" && data !== null && "message" in data && typeof data.message === "string"
        ? data.message
        : `Unable to load files (HTTP ${response.status}). Please try again.`,
    );
  }

  if (
    typeof data !== "object" ||
    data === null ||
    !("files" in data) ||
    !Array.isArray(data.files) ||
    !data.files.every(isFileSummary) ||
    !("nextToken" in data) ||
    !(data.nextToken === null || (typeof data.nextToken === "string" && data.nextToken.length > 0))
  ) {
    throw new Error("The API returned an unexpected response.");
  }

  return { files: data.files, nextToken: data.nextToken };
}

function isSnippetSegment(value: unknown): value is SnippetSegment {
  return (
    typeof value === "object" && value !== null &&
    "text" in value && typeof value.text === "string" &&
    "match" in value && typeof value.match === "boolean"
  );
}

function isSearchResult(value: unknown): value is SearchResult {
  return (
    isFileSummary(value) &&
    "snippet" in value &&
    (value.snippet === null || (Array.isArray(value.snippet) && value.snippet.every(isSnippetSegment))) &&
    "matchedIn" in value &&
    Array.isArray(value.matchedIn) &&
    value.matchedIn.every((place) => place === "content" || place === "filename")
  );
}

export async function searchFiles(query: string, signal: AbortSignal): Promise<SearchResult[]> {
  const response = await fetch(`/files/search?${new URLSearchParams({ q: query })}`, {
    cache: "no-store",
    signal,
  });
  const data: unknown = await response.json().catch(() => null);

  if (!response.ok) {
    throw new Error(
      typeof data === "object" && data !== null && "message" in data && typeof data.message === "string"
        ? data.message
        : `Unable to search (HTTP ${response.status}). Please try again.`,
    );
  }

  if (
    typeof data !== "object" ||
    data === null ||
    !("results" in data) ||
    !Array.isArray(data.results) ||
    !data.results.every(isSearchResult)
  ) {
    throw new Error("The API returned an unexpected response.");
  }

  return data.results;
}
