import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";

const backend = process.env.AMY_BACKEND_URL ?? "http://localhost:8500";

export default defineConfig({
  plugins: [react()],
  build: { chunkSizeWarningLimit: 1200 },
  server: {
    proxy: {
      "/api": backend,
      "/health": backend,
      "/mcp": backend,
      "/images": backend,
    },
  },
});
