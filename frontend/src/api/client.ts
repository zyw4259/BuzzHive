/**
 * 后端接口的类型化封装。
 *
 * 类型来自后端导出的 OpenAPI 定义（npm run gen:api），所以接口一改，
 * 这里用错的地方在编译时就会报出来。
 */
import { get, post, type Query } from "./http";
import type { components } from "./schema";

export { ApiError } from "./http";

type Schemas = components["schemas"];

export type FeedRef = Schemas["FeedRefOut"];
export type Entry = Schemas["BoardEntryOut"];
export type Board = Schemas["BoardOut"];
export type Wall = Schemas["WallOut"];
export type TimelineData = Schemas["TimelineOut"];
export type SearchHit = Schemas["SearchHitOut"];
export type FeedStatus = Schemas["FeedOut"];
export type FetchRun = Schemas["FetchRunOut"];
export type FetchReport = Schemas["FetchReportOut"];
export type Stories = Schemas["StoriesOut"];
export type Story = Schemas["StoryOut"];
export type StoryMember = Schemas["StoryMemberOut"];
export type Editorial = Schemas["EditorialOut"];
export type ScopeInfo = Schemas["ScopeOut"];
export type Period = Schemas["PeriodOut"];
export type EditionKind = Schemas["EditionKind"];
export type Edition = Schemas["EditionOut"];
export type EditionBrief = Schemas["EditionBriefOut"];
export type EditionProgress = Schemas["ProgressOut"];
export type ReportFile = Schemas["ReportOut"];
export type Shelf = Schemas["ShelfOut"];
export type ShelfSlot = Schemas["SlotOut"];

export const api = {
  wall: (query: Query<"/api/v1/wall">, signal?: AbortSignal) =>
    get("/api/v1/wall", { query, signal }),

  stories: (query: Query<"/api/v1/stories">, signal?: AbortSignal) =>
    get("/api/v1/stories", { query, signal }),

  board: (slug: string, query: Query<"/api/v1/feeds/{slug}/board">, signal?: AbortSignal) =>
    get("/api/v1/feeds/{slug}/board", { path: { slug }, query, signal }),

  timeline: (query: Query<"/api/v1/timeline">, signal?: AbortSignal) =>
    get("/api/v1/timeline", { query, signal }),

  search: (q: string, signal?: AbortSignal) =>
    get("/api/v1/search", { query: { q, limit: 30 }, signal }),

  feeds: (signal?: AbortSignal) => get("/api/v1/feeds", { signal }),

  runs: (slug: string, signal?: AbortSignal) =>
    get("/api/v1/feeds/{slug}/runs", { path: { slug }, query: { limit: 24 }, signal }),

  runNow: (slug: string) => post("/api/v1/admin/feeds/{slug}/run", { path: { slug } }),

  editorial: (signal?: AbortSignal) => get("/api/v1/editorial", { signal }),

  shelf: (scope: string, signal?: AbortSignal) =>
    get("/api/v1/editions/shelf", { query: { scope }, signal }),

  edition: (id: string, signal?: AbortSignal) =>
    get("/api/v1/editions/{edition_id}", { path: { edition_id: id }, signal }),

  recentEditions: (signal?: AbortSignal) =>
    get("/api/v1/editions", { query: { limit: 6 }, signal }),

  requestEdition: (body: Schemas["EditionRequestIn"]) => post("/api/v1/editions", { body }),
};

export const editionEventsUrl = (id: string) => `/api/v1/editions/${encodeURIComponent(id)}/events`;
