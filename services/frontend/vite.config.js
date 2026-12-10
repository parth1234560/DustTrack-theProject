import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";

// In development, /api is proxied to a locally running backend so the
// frontend code is identical to production (where Nginx does the proxying).
export default defineConfig({
  plugins: [react()],
  server: {
    port: 5173,
    proxy: {
      "/api": { target: process.env.VITE_DEV_BACKEND_URL || "http://localhost:8000", changeOrigin: true }
    }
  },
  build: { sourcemap: false, outDir: "dist" }
});
