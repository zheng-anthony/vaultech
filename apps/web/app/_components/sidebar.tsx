"use client";

import type { ComponentProps } from "react";
import { FILE_VIEWS } from "@/lib/file-views";
import type { FileView, ViewCount } from "@/lib/file-views";
import { Wordmark } from "@/components/wordmark";
import { AccountChip } from "./account-chip";
import { DocumentUpload } from "./document-upload";
import { VIEW_ICONS } from "./view-icons";

type SidebarProps = {
  view: FileView;
  counts: Record<FileView, ViewCount>;
  onViewChange: (view: FileView) => void;
  upload: ComponentProps<typeof DocumentUpload>;
};

export function Sidebar({ view, counts, onViewChange, upload }: SidebarProps) {
  return (
    <div className="flex flex-col gap-6">
      <div className="px-3 pt-1">
        <Wordmark />
      </div>
      <DocumentUpload {...upload} />
      <nav aria-label="File views">
        <ul className="flex flex-col gap-0.5">
          {FILE_VIEWS.map((item) => {
            const active = item.value === view;
            const { count, complete } = counts[item.value];
            const ViewIcon = VIEW_ICONS[item.value];
            return (
              <li key={item.value}>
                <button
                  type="button"
                  aria-current={active ? "page" : undefined}
                  onClick={() => onViewChange(item.value)}
                  className="flex h-10 w-full items-center gap-3 rounded-full px-4 text-sm hover:bg-ink/10 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-link aria-[current=page]:bg-selected aria-[current=page]:font-semibold aria-[current=page]:text-selected-ink"
                >
                  <ViewIcon className="h-5 w-5 shrink-0" />
                  <span className="flex-1 text-left">{item.label}</span>
                  <span className="tabular-nums text-xs">
                    {count}
                    {complete ? "" : "+"}
                  </span>
                </button>
              </li>
            );
          })}
        </ul>
      </nav>
      <AccountChip />
    </div>
  );
}
