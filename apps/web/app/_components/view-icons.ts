import type { ComponentType } from "react";
import { AlertIcon, ClockIcon, FilesIcon, SpinnerIcon } from "@/components/icons";
import type { FileView } from "@/lib/file-views";

export const VIEW_ICONS: Record<FileView, ComponentType<{ className?: string }>> = {
  all: FilesIcon,
  recent: ClockIcon,
  pending: SpinnerIcon,
  failed: AlertIcon,
};
