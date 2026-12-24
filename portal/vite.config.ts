import react from "@vitejs/plugin-react";
import { defineConfig } from "vite";

// ビルドした結果は、API のパッケージの中（src/alzportal/static）に置く。API が、画面のファイルとして返す。
// 手元で画面を作るときは `npm run dev` で起動し、API（python -m alzportal --demo）へは下の設定で中継する。
export default defineConfig({
  plugins: [react()],
  build: {
    outDir: "../src/alzportal/static",
    emptyOutDir: true,
    // 図（Mermaid）は、図のある文書を開いたときだけ読み込む。大きいので、警告のしきい値を上げておく。
    chunkSizeWarningLimit: 1500,
  },
  server: {
    proxy: { "/api": "http://127.0.0.1:8000", "/setup": "http://127.0.0.1:8000" },
  },
});
