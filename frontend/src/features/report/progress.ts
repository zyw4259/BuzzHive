import { api, editionEventsUrl, type Edition, type EditionProgress } from "@/api/client";

export function isActive(status: string): status is "queued" | "running" {
  return status === "queued" || status === "running";
}

const POLL_MS = 3000;
const QUIET_MS = 6000;

interface Listener {
  progress: (snapshot: EditionProgress) => void;
  complete: (edition: Edition) => void;
}

function openStream(id: string) {
  if (typeof EventSource === "undefined") return null;
  try {
    return new EventSource(editionEventsUrl(id));
  } catch {
    // 浏览器策略可能禁止建立流式连接，普通 HTTP 查询仍可用。
    return null;
  }
}

function isProgress(value: unknown): value is EditionProgress {
  return typeof value === "object" && value !== null &&
    "seq" in value && Number.isInteger(value.seq) &&
    "status" in value && typeof value.status === "string" && isActive(value.status) &&
    "steps" in value && typeof value.steps === "object" && value.steps !== null;
}

/** 每个刊期共用一个进度通道。断流时轮询兜底，慢请求不会覆盖更新的推送。 */
export function followEdition(id: string, initialSeq: number, listener: Listener): () => void {
  let latest = initialSeq;
  let heard = Date.now();
  let closed = false;
  let pending: AbortController | undefined;
  const source = openStream(id);

  function accept(snapshot: EditionProgress) {
    if (closed || !isActive(snapshot.status) || !Number.isInteger(snapshot.seq) || snapshot.seq <= latest) return;
    latest = snapshot.seq;
    listener.progress(snapshot);
  }

  async function refresh() {
    if (closed || pending) return;
    pending = new AbortController();
    const controller = pending;
    // 代理可能保持半开连接，超时后让下一轮轮询接手。
    const timeout = window.setTimeout(() => { controller.abort(); }, 15_000);
    try {
      const edition = await api.edition(id, controller.signal);
      if (controller.signal.aborted) return;
      if (!isActive(edition.status)) {
        stop();
        listener.complete(edition);
      } else if (edition.progress) {
        accept(edition.progress);
      }
    } catch {
      // 网络错误由下次轮询恢复。
    } finally {
      window.clearTimeout(timeout);
      pending = undefined;
    }
  }

  function onProgress(event: MessageEvent<string>) {
    try {
      const snapshot: unknown = JSON.parse(event.data);
      if (!isProgress(snapshot)) return;
      heard = Date.now();
      accept(snapshot);
    } catch {
      // 不完整的消息不会阻止轮询。
    }
  }

  function onDone() {
    // 终态由详情接口提供。关闭 SSE，避免服务端正常结束后浏览器自动重连。
    source?.close();
    heard = Number.NEGATIVE_INFINITY;
    void refresh();
  }

  source?.addEventListener("progress", onProgress);
  source?.addEventListener("done", onDone);
  const timer = window.setInterval(() => {
    if (!source || Date.now() - heard >= QUIET_MS) void refresh();
  }, POLL_MS);

  function stop() {
    if (closed) return;
    closed = true;
    window.clearInterval(timer);
    pending?.abort();
    source?.removeEventListener("progress", onProgress);
    source?.removeEventListener("done", onDone);
    source?.close();
  }
  return stop;
}
