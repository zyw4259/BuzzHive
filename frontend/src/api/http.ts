import type { paths } from "./schema";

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

// 使用生成的路径、参数和成功响应。二进制文件与 SSE 不走 JSON 请求。
type JsonOf<T> = T extends { content: { "application/json": infer Body } } ? Body : never;
type Result<Op> = Op extends { responses: infer R } ? JsonOf<R[keyof R & (200 | 202)]> : never;
type JsonPath<M extends "get" | "post"> = {
  [P in keyof paths]: Result<paths[P][M]> extends never ? never : P;
}[keyof paths];
type Input<Op> = Op extends { parameters: infer Params }
  ? Pick<Params, keyof Params & ("path" | "query")> &
      (Op extends { requestBody: infer Body } ? { body: JsonOf<Body> } : { body?: never }) &
      { signal?: AbortSignal }
  : never;
export type Query<P extends JsonPath<"get">> = NonNullable<paths[P]["get"]["parameters"]["query"]>;

export function get<P extends JsonPath<"get">>(path: P, options: Input<paths[P]["get"]>) {
  return request<Result<paths[P]["get"]>>("GET", path, options);
}

export function post<P extends JsonPath<"post">>(path: P, options: Input<paths[P]["post"]>) {
  return request<Result<paths[P]["post"]>>("POST", path, options);
}

interface RequestOptions {
  path?: Record<string, string>;
  query?: Record<string, string | number | boolean | null | undefined>;
  body?: unknown;
  signal?: AbortSignal;
}

async function request<T>(method: "GET" | "POST", template: string, options: RequestOptions): Promise<T> {
  const path = template.replace(/\{(\w+)\}/g, (_, key: string) => {
    const value = options.path?.[key];
    if (value === undefined) throw new Error(`缺少路径参数 ${key}`);
    return encodeURIComponent(value);
  });
  const query = new URLSearchParams();
  for (const [key, value] of Object.entries(options.query ?? {})) {
    if (value != null) query.set(key, String(value));
  }
  const url = query.size > 0 ? `${path}?${query.toString()}` : path;
  const headers = new Headers({ Accept: "application/json" });
  if (options.body !== undefined) headers.set("Content-Type", "application/json");

  let response: Response;
  try {
    response = await fetch(url, {
      method,
      signal: options.signal,
      headers,
      body: JSON.stringify(options.body),
    });
  } catch (cause) {
    if (options.signal?.aborted || (cause instanceof DOMException && cause.name === "AbortError")) throw cause;
    throw new ApiError(0, "连不上 BuzzHive 服务");
  }
  if (!response.ok) throw new ApiError(response.status, await describeFailure(response));
  try {
    return (await response.json()) as T;
  } catch (cause) {
    if (options.signal?.aborted) throw cause;
    throw new ApiError(response.status, "服务返回的内容无法解析");
  }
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
