const path = require("path");

/** @type {import('next').NextConfig} */
const nextConfig = {
  output: "export",
  trailingSlash: true,
  assetPrefix: process.env.NEXT_PUBLIC_ASSET_PREFIX || "",
  outputFileTracingRoot: path.join(__dirname)
};

module.exports = nextConfig;
