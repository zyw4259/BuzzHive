import type { QueryClient } from "@tanstack/react-query";
import { createRootRouteWithContext, createRoute, createRouter } from "@tanstack/react-router";

import { boardQuery, feedsQuery, timelineQuery, wallQuery } from "@/api/queries";
import { AppShell } from "@/features/shell/AppShell";
import { CATEGORIES, type Category } from "@/lib/board";
import { DEFAULT_RANGE, fromParam, RANGE_KEYS, type RangeKey } from "@/lib/time";
import { FeedPage } from "@/pages/FeedPage";
import { NotFoundPage } from "@/pages/NotFoundPage";
import { SourcesPage } from "@/pages/SourcesPage";
import { WallPage } from "@/pages/WallPage";

/*
 * 网址里的状态：
 *   at     回看的时刻（不带就是「现在」）
 *   range  时间线的跨度
 *   cat    只看哪个领域（仅首页）
 * 这些都写在网址里，所以某个时刻的榜单可以直接发链接给别人，刷新也不会丢。
 */

interface RouterContext {
  queryClient: QueryClient;
}

/** 榜单详情页的网址参数。全部可选：不带参数就是「现在、默认跨度」。 */
export interface FeedSearch {
  at?: string | undefined;
  range?: RangeKey | undefined;
}

/** 首页的网址参数。 */
export interface WallSearch extends FeedSearch {
  cat?: Category | undefined;
}

/** 提前取数据但不等结果：失败了也没关系，页面自己的查询会再取并显示错误。 */
function warm(request: Promise<unknown>): void {
  request.catch(() => undefined);
}

const validAt = (value: unknown) => (fromParam(value) === null ? undefined : (value as string));

const validRange = (value: unknown) =>
  RANGE_KEYS.includes(value as RangeKey) && value !== DEFAULT_RANGE ? (value as RangeKey) : undefined;

const validCategory = (value: unknown) =>
  CATEGORIES.some((category) => category.value === value) ? (value as Category) : undefined;

const rootRoute = createRootRouteWithContext<RouterContext>()({
  component: AppShell,
  notFoundComponent: NotFoundPage,
});

const wallRoute = createRoute({
  getParentRoute: () => rootRoute,
  path: "/",
  validateSearch: (raw: Record<string, unknown>): WallSearch => ({
    at: validAt(raw.at),
    range: validRange(raw.range),
    cat: validCategory(raw.cat),
  }),
  loaderDeps: ({ search }) => ({ at: search.at, range: search.range }),
  // 页面先出来，数据到了再填进去
  loader: ({ context, deps }) => {
    warm(context.queryClient.query(wallQuery(deps.at)));
    warm(context.queryClient.query(timelineQuery(deps.range ?? DEFAULT_RANGE)));
    warm(context.queryClient.query(feedsQuery()));
  },
  component: WallPage,
});

const feedRoute = createRoute({
  getParentRoute: () => rootRoute,
  path: "/feeds/$slug",
  validateSearch: (raw: Record<string, unknown>): FeedSearch => ({
    at: validAt(raw.at),
    range: validRange(raw.range),
  }),
  loaderDeps: ({ search }) => ({ at: search.at, range: search.range }),
  loader: ({ context, deps, params }) => {
    warm(context.queryClient.query(boardQuery(params.slug, deps.at)));
    warm(context.queryClient.query(timelineQuery(deps.range ?? DEFAULT_RANGE, params.slug)));
  },
  component: FeedPage,
});

const sourcesRoute = createRoute({
  getParentRoute: () => rootRoute,
  path: "/sources",
  loader: ({ context }) => {
    warm(context.queryClient.query(feedsQuery()));
  },
  component: SourcesPage,
});

const routeTree = rootRoute.addChildren([wallRoute, feedRoute, sourcesRoute]);

export function createAppRouter(queryClient: QueryClient) {
  return createRouter({
    routeTree,
    context: { queryClient },
    // 鼠标指到链接上就开始取那一页的数据，点下去时多半已经到了
    defaultPreload: "intent",
    defaultPreloadStaleTime: 0,
    scrollRestoration: true,
  });
}

declare module "@tanstack/react-router" {
  interface Register {
    router: ReturnType<typeof createAppRouter>;
  }
}
