import type { NextConfig } from "next";

function getBackendApiOrigin(): string {
  const configuredOrigin = process.env.BACKEND_API_ORIGIN;
  if (!configuredOrigin) {
    if (process.env.NODE_ENV === "production") {
      throw new Error(
        "BACKEND_API_ORIGIN is required for production builds and must be an HTTP(S) origin.",
      );
    }
    return "http://localhost:8000";
  }

  if (configuredOrigin !== configuredOrigin.trim()) {
    throw new Error("BACKEND_API_ORIGIN must not contain surrounding whitespace.");
  }

  let origin: URL;
  try {
    origin = new URL(configuredOrigin);
  } catch {
    throw new Error(
      "BACKEND_API_ORIGIN must be an absolute HTTP(S) origin without credentials, path, query, or fragment.",
    );
  }

  if (
    !["http:", "https:"].includes(origin.protocol) ||
    !origin.hostname ||
    origin.username ||
    origin.password ||
    origin.pathname !== "/" ||
    origin.search ||
    origin.hash
  ) {
    throw new Error(
      "BACKEND_API_ORIGIN must be an absolute HTTP(S) origin without credentials, path, query, or fragment.",
    );
  }
  if (process.env.NODE_ENV === "production" && origin.protocol !== "https:") {
    throw new Error("BACKEND_API_ORIGIN must use HTTPS for production builds.");
  }

  return origin.origin;
}

const backendApiOrigin = getBackendApiOrigin();

const nextConfig: NextConfig = {
  async rewrites() {
    return [
      {
        source: "/api/:path*",
        destination: `${backendApiOrigin}/api/:path*`,
      },
    ];
  },
};

export default nextConfig;
