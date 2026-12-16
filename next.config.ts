import type { NextConfig } from "next";
// proxyClientMaxBodySize: the auth proxy buffers request bodies (default 10 MB); document uploads allow up to 25 MB, so a larger file was silently truncated.
const config: NextConfig = { serverExternalPackages: ["@langchain/groq", "groq-sdk"], experimental: { proxyClientMaxBodySize: "30mb" } };
export default config;
