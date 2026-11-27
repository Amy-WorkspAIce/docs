import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";

// In dev, proxy API calls to the backend (uvicorn on :8500).
const backend = process.env.AMY_BACKEND_URL ?? "http://localhost:8500";

export default defineConfig({
  plugins: [react()],
  // The editor (TipTap/ProseMirror) is most of the bundle; one file is fine for a self-hosted app.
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
