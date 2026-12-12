// Copyright (c) 2026 Martin.Bechard@DevConsult.ca
// AI attribution: Generated with AI assistance.
// Responsibility: Builds deterministic local React dashboard assets.

import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";
import { resolve } from "node:path";

export default defineConfig({
  root: resolve(import.meta.dirname, "frontend"),
  base: "/",
  plugins: [react()],
  build: {
    outDir: resolve(import.meta.dirname, "codex_backlog/static"),
    emptyOutDir: false,
    cssCodeSplit: false,
    rollupOptions: {
      input: resolve(import.meta.dirname, "frontend/react.html"),
      output: {
        codeSplitting: false,
        entryFileNames: "react-dashboard.js",
        assetFileNames: asset => asset.name?.endsWith(".css") ? "react-dashboard.css" : "react-[name][extname]"
      }
    }
  }
});
