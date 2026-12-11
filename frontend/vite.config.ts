import { fileURLToPath, URL } from "node:url";

import react from "@vitejs/plugin-react";
import { defineConfig } from "vitest/config";

// 开发时页面由 Vite 提供，/api 转发给后端；构建后的产物由后端进程直接提供。
const API = process.env.BUZZHIVE_API ?? "http://127.0.0.1:8787";

export default defineConfig({
  plugins: [react()],
  resolve: {
    alias: { "@": fileURLToPath(new URL("./src", import.meta.url)) },
  },
  server: {
    host: "127.0.0.1",
    port: 5173,
    strictPort: true,
    proxy: { "/api": API },
  },
  build: { target: "es2023" },
  test: {
    environment: "jsdom",
    // 时间的显示跟时区有关，测试固定在一个时区里跑，结果才稳定
    env: { TZ: "Asia/Shanghai" },
    setupFiles: ["src/test/setup.ts"],
    css: { modules: { classNameStrategy: "non-scoped" } },
  },
});
