import { defineConfig } from "vite";
import vue from "@vitejs/plugin-vue";

export default defineConfig({
  plugins: [vue()],
  base: "./",
  build: {
    outDir: "dist-projects",
    assetsDir: "projects-assets",
    sourcemap: false,
    rolldownOptions: { input: "projects.html" },
  },
});
