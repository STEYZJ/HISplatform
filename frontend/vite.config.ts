import path from "node:path";
import tailwindcss from "@tailwindcss/vite";
import react from "@vitejs/plugin-react";
import { defineConfig } from "vite";

export default defineConfig({
  plugins: [react(), tailwindcss()],
  resolve: {
    alias: {
      "@": path.resolve(import.meta.dirname, "."),
    },
  },
  server: {
    port: 5174,
    proxy: {
      "/api": {
        target: "http://127.0.0.1:8010",
        changeOrigin: true,
      },
    },
  },
  build: {
    rolldownOptions: {
      output: {
        codeSplitting: {
          groups: [
            {
              name: "react-vendor",
              priority: 50,
              test: /node_modules[\\/](?:react|react-dom|react-router|react-router-dom|scheduler|@remix-run[\\/]router|@tanstack[\\/](?:react-query|query-core|react-table|table-core))[\\/]/,
            },
            {
              name: "react-aria",
              priority: 40,
              test: /node_modules[\\/](?:react-aria-components|react-aria|react-stately|@react-aria|@react-stately|@react-types|@internationalized|@floating-ui)[\\/]/,
            },
            {
              name: "recharts",
              priority: 30,
              test: /node_modules[\\/](?:recharts|recharts-scale|victory-vendor|d3-[^\\/]+|internmap|decimal\.js(?:-light)?|react-smooth|es-toolkit|tiny-invariant)[\\/]/,
            },
            {
              name: "icons",
              priority: 25,
              test: /node_modules[\\/]@remixicon[\\/]/,
            },
            {
              name: "ai-sdk",
              priority: 20,
              test: /node_modules[\\/](?:ai|@ai-sdk)[\\/]/,
            },
            {
              name: "motion",
              priority: 15,
              test: /node_modules[\\/](?:motion|motion-dom|motion-utils|framer-motion)[\\/]/,
            },
          ],
        },
      },
    },
  },
});
