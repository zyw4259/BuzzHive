/**
 * 后端接口的类型化封装。
 *
 * 类型来自后端导出的 OpenAPI 定义（npm run gen:api），所以接口一改，
 * 这里用错的地方在编译时就会报出来。
 */
import type { components } from "./schema";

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

/** 接口调用失败。status 为 0 表示根本没连上服务。 */
export class ApiError extends Error {
  readonly status: number;

  constructor(status: number, message: string) {
    super(message);
    this.name = "ApiError";
    this.status = status;
  }

  get unreachable(): boolean {
    return this.status === 0;
  }
}

type Params = Record<string, string | number | undefined>;

interface RequestOptions {
  params?: Params;
  method?: "GET" | "POST";
  signal?: AbortSignal;
}

async function request<T>(path: string, options: RequestOptions = {}): Promise<T> {
  const query = new URLSearchParams();
  for (const [key, value] of Object.entries(options.params ?? {})) {
    if (value !== undefined) query.set(key, String(value));
  }
  const url = query.size > 0 ? `${path}?${query.toString()}` : path;

  let response: Response;
  try {
    response = await fetch(url, {
      method: options.method ?? "GET",
      signal: options.signal ?? null,
      headers: { Accept: "application/json" },
    });
  } catch (cause) {
    if (cause instanceof DOMException && cause.name === "AbortError") throw cause;
    throw new ApiError(0, "连不上 BuzzHive 服务");
  }

  if (!response.ok) {
    throw new ApiError(response.status, await describeFailure(response));
  }
  return (await response.json()) as T;
}

async function describeFailure(response: Response): Promise<string> {
  // 开发时后端没启动，Vite 的转发会返回 502
  if (response.status === 502 || response.status === 504) return "连不上 BuzzHive 服务";
  try {
    const body: unknown = await response.json();
    if (typeof body === "object" && body !== null && "detail" in body) {
      const { detail } = body;
      if (typeof detail === "string") return detail;
    }
  } catch {
    // 不是 JSON，落到下面的通用说法
  }
  return `服务返回了错误（${response.status}）`;
}

const slug = encodeURIComponent;

export const api = {
  wall: (args: { at?: string | undefined; limit?: number }, signal?: AbortSignal) =>
    request<Wall>("/api/v1/wall", { params: { at: args.at, limit: args.limit }, signal }),

  board: (
    feed: string,
    args: { at?: string | undefined; limit?: number },
    signal?: AbortSignal,
  ) =>
    request<Board>(`/api/v1/feeds/${slug(feed)}/board`, {
      params: { at: args.at, limit: args.limit },
      signal,
    }),

  timeline: (
    args: { hours: number; bucketMinutes: number; feed?: string | undefined },
    signal?: AbortSignal,
  ) =>
    request<TimelineData>("/api/v1/timeline", {
      params: { hours: args.hours, bucket_minutes: args.bucketMinutes, feed: args.feed },
      signal,
    }),

  search: (q: string, signal?: AbortSignal) =>
    request<SearchHit[]>("/api/v1/search", { params: { q, limit: 30 }, signal }),

  feeds: (signal?: AbortSignal) => request<FeedStatus[]>("/api/v1/feeds", { signal }),

  runs: (feed: string, signal?: AbortSignal) =>
    request<FetchRun[]>(`/api/v1/feeds/${slug(feed)}/runs`, { params: { limit: 24 }, signal }),

  runNow: (feed: string) =>
    request<FetchReport>(`/api/v1/admin/feeds/${slug(feed)}/run`, { method: "POST" }),
};
