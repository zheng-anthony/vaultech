import type { Metadata } from "next";
import "./globals.css";

export const metadata: Metadata = {
  title: "Vaultech | Documents",
  description: "Upload and review your stored documents.",
};

export default function RootLayout({
  children,
}: Readonly<{
  children: React.ReactNode;
}>) {
  return (
    <html lang="en" className="h-full antialiased">
      <body className="flex min-h-full flex-col bg-canvas font-sans text-ink">{children}</body>
    </html>
  );
}
