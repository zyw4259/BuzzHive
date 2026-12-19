import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, renderHook, waitFor } from "@testing-library/react";
import type { ReactNode } from "react";
import { afterEach, expect, it, vi } from "vitest";

import { api } from "@/api/client";
import { storiesQuery } from "@/api/queries";

import { useBoardData } from "./useBoardData";

afterEach(() => { vi.restoreAllMocks(); });

it("翻到第四屏时换批次，旧批次停止刷新，回看时不带滚动窗口", async () => {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  const at = "2026-12-19T05:00:00Z";
  vi.spyOn(api, "feeds").mockResolvedValue([]);
  vi.spyOn(api, "wall").mockResolvedValue({ at, boards: [] });
  const stories = vi.spyOn(api, "stories").mockResolvedValue({
    at, category: "tech", total: 300, counts: { tech: 150 }, multi_source: 0, stories: [], feeds: [],
  });
  const { result, rerender, unmount } = renderHook(
    ({ snapshot }: { snapshot: boolean }) =>
      useBoardData(snapshot ? at : undefined, "tech", snapshot ? undefined : "6h", "new", false),
    {
      initialProps: { snapshot: false },
      wrapper: ({ children }: { children: ReactNode }) => (
        <QueryClientProvider client={client}>{children}</QueryClientProvider>
      ),
    },
  );
  await waitFor(() => { expect(result.current.stories.isSuccess).toBe(true); });
  for (const expected of [60, 90, 120]) {
    act(() => { result.current.loadMore(); });
    expect(result.current.count).toBe(expected);
  }
  await waitFor(() => { expect(stories).toHaveBeenCalledTimes(2); });
  expect(stories.mock.calls.map(([params]) => params.limit)).toEqual([90, 180]);
  const observers = (limit: number) => client.getQueryCache().find({
    queryKey: storiesQuery(undefined, "tech", "6h", "new", limit).queryKey,
  })?.getObserversCount();
  expect(observers(90)).toBe(0);
  expect(observers(180)).toBe(1);
  rerender({ snapshot: true });
  expect(result.current.count).toBe(30);
  expect(stories.mock.calls.at(-1)?.[0]).toEqual({ at, category: "tech" });
  rerender({ snapshot: false });
  expect(result.current.count).toBe(120);
  expect(result.current.order).toBe("new");
  unmount();
  client.clear();
});
