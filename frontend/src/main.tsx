import "@/styles/base.css";

import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { RouterProvider } from "@tanstack/react-router";
import { StrictMode } from "react";
import { createRoot } from "react-dom/client";

import { ApiError } from "@/api/client";
import { createAppRouter } from "@/router";

const queryClient = new QueryClient({
  defaultOptions: {
    queries: {
      // 地址写错这类问题重试也没用；连不上服务才值得再试
      retry: (failures, error) =>
        failures < 2 && (!(error instanceof ApiError) || error.unreachable || error.status >= 500),
      refetchOnWindowFocus: true,
    },
  },
});

const router = createAppRouter(queryClient);

const root = document.getElementById("root");
if (!root) throw new Error("页面里没有 #root 元素");

createRoot(root).render(
  <StrictMode>
    <QueryClientProvider client={queryClient}>
      <RouterProvider router={router} />
    </QueryClientProvider>
  </StrictMode>,
);
