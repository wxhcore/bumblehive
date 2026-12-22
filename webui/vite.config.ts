import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";
import { viteStaticCopy } from "vite-plugin-static-copy";

export default defineConfig({
  clearScreen: false,
  plugins: [
    react(),
    viteStaticCopy({
      targets: ["cmaps", "standard_fonts", "wasm"].map(folder => ({
        src: `node_modules/pdfjs-dist/${folder}`,
        dest: "pdfjs",
        rename: { stripBase: 2 },
      })),
    }),
  ],
  server: {
    host: "127.0.0.1",
    port: 1420,
    strictPort: true,
  },
});
