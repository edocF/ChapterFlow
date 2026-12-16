import { defineConfig } from "vitest/config";
import react from "@vitejs/plugin-react";

export default defineConfig({
  plugins: [react()],
  server: { headers: { "Content-Security-Policy": "frame-src 'self'" }, proxy: {
    "/api": { target: "http://127.0.0.1:8000" },
    "^/(turns|books)(/|$)": { target: "http://127.0.0.1:8000", changeOrigin: true,
      configure(proxy) {
        // ChapterFlow checks Origin against the upstream Host. Vite is the same-origin entry.
        proxy.on("proxyReq", (request, incoming) => {
          const origin = incoming.headers.origin;
          if (!origin) return;
          if (origin === `http://${incoming.headers.host}` || origin === `https://${incoming.headers.host}`) {
            request.setHeader("Origin", "http://127.0.0.1:8000");
          }
        });
      } },
  } },
  build: {
    rollupOptions: {
      onwarn(warning, warn) {
        if (warning.code === "INVALID_ANNOTATION" && warning.id?.includes("node_modules/zod/")) return;
        warn(warning);
      },
      output: {
        manualChunks(id) {
          if (id.includes("@json-render") || id.includes("node_modules/zod")) return "chapter-renderer";
          return undefined;
        },
      },
    },
  },
  test: {
    environment: "jsdom",
    setupFiles: ["./src/test/setup.ts"],
    css: true,
  },
});
