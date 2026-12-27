import { FilesWorkspace } from "@/app/_components/files-workspace";
import { PasswordGate } from "@/app/_components/password-gate";

export default function Home() {
  return (
    <div className="min-h-screen bg-canvas text-ink">
      <PasswordGate>
        <FilesWorkspace />
      </PasswordGate>
    </div>
  );
}
