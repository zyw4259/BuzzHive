import { afterEach, expect, it, vi } from "vitest";

import { api, ApiError } from "./client";

afterEach(() => { vi.unstubAllGlobals(); });

it("按接口模板安全填充路径并忽略缺省参数", async () => {
  const fetch = vi.fn<typeof window.fetch>().mockResolvedValue(Response.json({}));
  vi.stubGlobal("fetch", fetch);
  await api.board("a/b?你好", { limit: 20, at: null });
  expect(fetch.mock.calls[0]?.[0]).toBe("/api/v1/feeds/a%2Fb%3F%E4%BD%A0%E5%A5%BD/board?limit=20");
  expect(fetch.mock.calls[0]?.[1]?.method).toBe("GET");
});

it("请求报告发送 JSON，并保留额度拒绝的状态和说明", async () => {
  const fetch = vi.fn<typeof window.fetch>().mockResolvedValue(Response.json({ detail: "今日已达上限" }, { status: 429 }));
  vi.stubGlobal("fetch", fetch);
  const body = { scope: "all", kind: "daily", period: "2026-12-16" } as const;
  await expect(api.requestEdition(body)).rejects.toMatchObject({ status: 429, message: "今日已达上限" });
  const init = fetch.mock.calls[0]?.[1];
  expect(init?.method).toBe("POST");
  expect(init?.body).toBe(JSON.stringify(body));
  expect(new Headers(init?.headers).get("content-type")).toBe("application/json");
});

it("取消请求时保留原错误，网络中断与无效响应分别处理", async () => {
  const abort = new DOMException("cancel", "AbortError");
  const fetch = vi.fn<typeof window.fetch>().mockRejectedValueOnce(abort)
    .mockRejectedValueOnce(new TypeError("offline"))
    .mockResolvedValueOnce(new Response("<html>"));
  vi.stubGlobal("fetch", fetch);
  await expect(api.feeds()).rejects.toBe(abort);
  await expect(api.feeds()).rejects.toMatchObject({ unreachable: true });
  await expect(api.feeds()).rejects.toBeInstanceOf(ApiError);
});
