import { FilesWorkspace } from "@/app/_components/files-workspace";
import { SignInGate } from "@/app/_components/sign-in-gate";

export default function Home() {
  return (
    <div className="min-h-screen bg-canvas text-ink">
      <SignInGate>
        <FilesWorkspace />
      </SignInGate>
    </div>
  );
}
