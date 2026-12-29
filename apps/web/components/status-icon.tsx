import { AlertIcon, CheckCircleIcon, InfoIcon, SpinnerIcon } from "@/components/icons";

const STATUS_LABELS: Record<string, string> = {
  uploaded: "Ready",
  processed: "Ready",
  pending: "Processing",
  failed: "Failed",
};

function statusLabel(status: string): string {
  return STATUS_LABELS[status] ?? "Unavailable";
}

export function StatusIcon({ status }: { status: string }) {
  const label = statusLabel(status);
  const icon =
    (status === "uploaded" || status === "processed") ? <CheckCircleIcon className="h-5 w-5 text-ok" />
    : status === "pending" ? <SpinnerIcon className="h-5 w-5 animate-spin text-muted motion-reduce:animate-none" />
    : status === "failed" ? <AlertIcon className="h-5 w-5 text-danger" />
    : <InfoIcon className="h-5 w-5 text-muted" />;
  return (
    <span role="img" aria-label={label} title={label} className="inline-flex">
      {icon}
    </span>
  );
}
