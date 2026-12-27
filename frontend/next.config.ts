import type { NextConfig } from "next";

// The browser only ever talks to this Next.js origin. /api/* is
// proxied to the FastAPI backend so there is no CORS surface and the
// backend URL is a server-side setting, not shipped to clients.
// Set API_URL in production (e.g. https://api.testify.example);
// locally it defaults to the uvicorn dev server.
const API_URL = (process.env.API_URL ?? "http://127.0.0.1:8000").replace(
  /\/$/,
  "",
);

const nextConfig: NextConfig = {
  // Standalone server bundle for the production Docker image
  // (frontend/Dockerfile); local dev is unaffected.
  output: "standalone",
  cacheComponents: true,
  partialPrefetching: true,
  turbopack: {
    rules: {
      "*.css": {
        loaders: ["@tailwindcss/turbopack"],
        as: "*.css",
      },
    },
  },
  async rewrites() {
    return [
      {
        source: "/api/:path*",
        destination: `${API_URL}/api/:path*`,
      },
    ];
  },
};

export default nextConfig;
