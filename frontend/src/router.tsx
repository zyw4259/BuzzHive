import type { QueryClient } from "@tanstack/react-query";
import {
  createRootRouteWithContext,
  createRoute,
  createRouter,
  lazyRouteComponent,
} from "@tanstack/react-router";

import {
  boardQuery,
  feedsQuery,
  storiesQuery,
  timelineQuery,
  wallQuery,
} from "@/api/queries";
import { BoardsLayout } from "@/features/boards/BoardsLayout";
import { MergedBoard } from "@/features/boards/MergedBoard";
import { AppShell } from "@/features/shell/AppShell";
import { CATEGORIES, type Category } from "@/lib/board";
import {
  DEFAULT_TIMELINE_RANGE,
  fromParam,
  RANGE_KEYS,
  type RangeKey,
} from "@/lib/time";
import { NotFoundPage } from "@/pages/NotFoundPage";

/*
 * 网址里的状态：
 *   at     回看的时刻（不带就是「现在」）
 *   range  滚动榜和时间线的跨度；未指定表示实时，回看时只影响时间线
 *   cat    只看哪个领域（不带就是全网）
 *   sort   主榜的排序（不带就是按热度）
 * 这些都写在网址里，所以某个时刻的榜单可以直接发链接给别人，刷新也不会丢。
 *
 * 热榜的两个视图（各平台合成的主榜、单个平台的榜单）共用一个没有路径的外层：
 * 页头、时间卡片、来源一排和右栏都在外层里，切换视图时只换中间那张卡片。
 */

interface RouterContext {
  queryClient: QueryClient;
}

/** 热榜两个视图共用的网址参数。全部可选：不带参数就是「现在、全网、默认跨度」。 */
export interface BoardsSearch {
  at?: string | undefined;
  range?: RangeKey | undefined;
  cat?: Category | undefined;
  sort?: StorySort | undefined;
}

export type StorySort = "new";

/** 提前取数据但不等结果：失败了也没关系，页面自己的查询会再取并显示错误。 */
function warm(request: Promise<unknown>): void {
  request.catch(() => undefined);
}

const validAt = (value: unknown) =>
  fromParam(value) === null ? undefined : (value as string);

const validRange = (value: unknown) =>
  RANGE_KEYS.includes(value as RangeKey)
    ? (value as RangeKey)
    : undefined;

const validCategory = (value: unknown) =>
  CATEGORIES.some((category) => category.value === value)
    ? (value as Category)
    : undefined;

const rootRoute = createRootRouteWithContext<RouterContext>()({
  component: AppShell,
  notFoundComponent: NotFoundPage,
});

const boardsRoute = createRoute({
  getParentRoute: () => rootRoute,
  id: "boards",
  validateSearch: (raw: Record<string, unknown>): BoardsSearch => ({
    at: validAt(raw.at),
    range: validRange(raw.range),
    cat: validCategory(raw.cat),
    sort: raw.sort === "new" ? "new" : undefined,
  }),
  loaderDeps: ({ search }) => ({ at: search.at, cat: search.cat, range: search.range, sort: search.sort }),
  // 页面先出来，数据到了再填进去
  loader: ({ context, deps }) => {
    warm(context.queryClient.query(storiesQuery(deps.at, deps.cat, deps.range, deps.sort)));
    warm(context.queryClient.query(wallQuery(deps.at)));
    warm(context.queryClient.query(feedsQuery()));
  },
  component: BoardsLayout,
});

const mergedRoute = createRoute({
  getParentRoute: () => boardsRoute,
  path: "/",
  loaderDeps: ({ search }) => ({ range: search.range }),
  loader: ({ context, deps }) => {
    warm(context.queryClient.query(timelineQuery(deps.range ?? DEFAULT_TIMELINE_RANGE)));
  },
  component: MergedBoard,
});

const feedRoute = createRoute({
  getParentRoute: () => boardsRoute,
  path: "/feeds/$slug",
  loaderDeps: ({ search }) => ({ at: search.at, range: search.range }),
  loader: ({ context, deps, params }) => {
    warm(context.queryClient.query(boardQuery(params.slug, deps.at, deps.range)));
    warm(
      context.queryClient.query(
        timelineQuery(deps.range ?? DEFAULT_TIMELINE_RANGE, params.slug),
      ),
    );
  },
  component: lazyRouteComponent(() => import("@/features/boards/FeedBoard"), "FeedBoard"),
});

const sourcesRoute = createRoute({
  getParentRoute: () => rootRoute,
  path: "/sources",
  loader: ({ context }) => {
    warm(context.queryClient.query(feedsQuery()));
  },
  component: lazyRouteComponent(() => import("@/pages/SourcesPage"), "SourcesPage"),
});

const routeTree = rootRoute.addChildren([
  boardsRoute.addChildren([mergedRoute, feedRoute]),
  sourcesRoute,
]);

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
