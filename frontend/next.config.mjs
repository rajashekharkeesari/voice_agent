/** @type {import('next').NextConfig} */
const BOT_URL = (process.env.BOT_API_URL || "http://127.0.0.1:7860").replace(/\/+$/, "");

const isStaticExport = process.env.STATIC_EXPORT === "1";

const nextConfig = {
  reactStrictMode: true,
  devIndicators: false,
  compress: true,
  productionBrowserSourceMaps: false,
  experimental: {
    optimizePackageImports: ["lucide-react"],
  },
  ...(isStaticExport
    ? {
        output: "export",
        trailingSlash: true,
      }
    : {
        async rewrites() {
          // Only proxy locally when no explicit NEXT_PUBLIC_API_URL is configured.
          if (process.env.NEXT_PUBLIC_API_URL) {
            return [];
          }
          return [
            { source: "/start", destination: `${BOT_URL}/start` },
            { source: "/status", destination: `${BOT_URL}/status` },
            { source: "/sessions/:id/api/:path*", destination: `${BOT_URL}/sessions/:id/api/:path*` },
            { source: "/api/:path*", destination: `${BOT_URL}/api/:path*` },
          ];
        },
      }),
};

export default nextConfig;
