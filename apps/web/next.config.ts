import type { NextConfig } from "next";

const nextConfig: NextConfig = {
  async rewrites() {
    const apiBaseUrl = (
      process.env.API_BASE_URL ?? "http://127.0.0.1:3001"
    ).replace(/\/+$/, "");

    return [
      { source: "/files", destination: `${apiBaseUrl}/files/` },
      { source: "/files/presign", destination: `${apiBaseUrl}/files/presign` },
      { source: "/files/confirm", destination: `${apiBaseUrl}/files/confirm` },
      { source: "/auth/session", destination: `${apiBaseUrl}/auth/session` },
      { source: "/auth/login", destination: `${apiBaseUrl}/auth/login` },
    ];
  },
};

export default nextConfig;
