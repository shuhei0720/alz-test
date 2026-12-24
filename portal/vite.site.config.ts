import react from "@vitejs/plugin-react";
import { defineConfig } from "vite";

// 公開の紹介ページと、初期設定の画面（site/）。GitHub Pages に置く（.github/workflows/portal.yaml）。
export default defineConfig({
  root: "site",
  // GitHub Pages では、リポジトリの名前の下に置かれるので、ファイルは相対の場所で指す。
  base: "./",
  publicDir: "../public",
  plugins: [react()],
  build: {
    outDir: "../dist",
    emptyOutDir: true,
    rollupOptions: {
      input: ["site/index.html", "site/setup.html", "site/protect.html", "site/update.html"],
    },
  },
});
