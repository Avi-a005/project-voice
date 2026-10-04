import type { NextConfig } from "next";

// In development the dashboard proxies /api/* to the API so cookies stay
// first-party. In the Docker deployment, Caddy performs the same routing.
const apiUrl = process.env.API_INTERNAL_URL ?? "http://127.0.0.1:8000";

const securityHeaders = [
  { key: "X-Content-Type-Options", value: "nosniff" },
  { key: "X-Frame-Options", value: "DENY" },
  { key: "Referrer-Policy", value: "strict-origin-when-cross-origin" },
  { key: "Permissions-Policy", value: "camera=(), geolocation=(), microphone=(self)" },
];

const config: NextConfig = {
  output: "standalone",
  poweredByHeader: false,
  reactStrictMode: true,
  // Keep `next dev` from writing extra instruction files into the app folder.
  agentRules: false,
  // Extra hosts allowed to load `next dev` assets, e.g. this machine's LAN
  // address when opening the dashboard from another device ("172.16.70.201").
  allowedDevOrigins: process.env.DEV_ALLOWED_HOSTS?.split(",").map((h) => h.trim()).filter(Boolean),
  async rewrites() {
    return [{ source: "/api/:path*", destination: `${apiUrl}/:path*` }];
  },
  async headers() {
    return [{ source: "/:path*", headers: securityHeaders }];
  },
};

export default config;
