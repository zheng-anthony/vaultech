import type { NextConfig } from "next";

const nextConfig: NextConfig = {
  async rewrites() {
    const apiBaseUrl = (
      process.env.API_BASE_URL ?? "http://127.0.0.1:3001"
    ).replace(/\/+$/, "");

    return [
      { source: "/files", destination: `${apiBaseUrl}/files/` },
      { source: "/files/presign", destination: `${apiBaseUrl}/files/presign` },
      { source: "/files/content", destination: `${apiBaseUrl}/files/content` },
      { source: "/files/search", destination: `${apiBaseUrl}/files/search` },
      { source: "/files/status", destination: `${apiBaseUrl}/files/status` },
      { source: "/auth/google/login", destination: `${apiBaseUrl}/auth/google/login` },
      { source: "/auth/google/callback", destination: `${apiBaseUrl}/auth/google/callback` },
      { source: "/auth/me", destination: `${apiBaseUrl}/auth/me` },
      { source: "/auth/logout", destination: `${apiBaseUrl}/auth/logout` },
    ];
  },
};

export default nextConfig;
