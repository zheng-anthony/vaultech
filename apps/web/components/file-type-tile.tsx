import { FileEmptyIcon, TextLinesIcon } from "@/components/icons";

const TILE_CLASSES = "flex h-9 w-9 shrink-0 items-center justify-center rounded-lg";

export function FileTypeTile({ contentType }: { contentType: string }) {
  if (contentType === "application/pdf") {
    return (
      <span aria-hidden="true" className={`${TILE_CLASSES} bg-pdf text-[11px] font-bold tracking-tight text-white`}>
        PDF
      </span>
    );
  }
  if (contentType.startsWith("text/plain")) {
    return (
      <span aria-hidden="true" className={`${TILE_CLASSES} bg-txt text-white`}>
        <TextLinesIcon className="h-5 w-5" />
      </span>
    );
  }
  return (
    <span aria-hidden="true" className={`${TILE_CLASSES} bg-raised text-muted`}>
      <FileEmptyIcon className="h-5 w-5" />
    </span>
  );
}
