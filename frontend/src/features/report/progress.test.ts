import { afterEach, beforeEach, expect, it, vi } from "vitest";

import { api, type Edition, type EditionProgress } from "@/api/client";

import { followEdition } from "./progress";

class Stream extends EventTarget {
  close = vi.fn();
  emit(seq: number) {
    this.dispatchEvent(new MessageEvent("progress", { data: JSON.stringify(progress(seq)) }));
  }
}

const progress = (seq: number): EditionProgress => ({
  seq, status: "running", stage: "write", steps: {}, preview: null,
  note: null, elapsed_ms: 1000, error: null,
});
const listener = { progress: vi.fn(), complete: vi.fn() };

function pendingEdition() {
  let resolve!: (edition: Edition) => void;
  const promise = new Promise<Edition>((done) => { resolve = done; });
  return { promise, resolve };
}

beforeEach(() => { vi.useFakeTimers(); });
afterEach(() => {
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
  vi.clearAllMocks();
  vi.useRealTimers();
});

it("只接收更新的进度，较慢的轮询不能覆盖 SSE，完成后停止监听", async () => {
  const stream = new Stream();
  vi.stubGlobal("EventSource", function () { return stream; });
  const poll = pendingEdition();
  const get = vi.spyOn(api, "edition").mockReturnValueOnce(poll.promise);
  const stop = followEdition("e1", 1, listener);
  stream.emit(1);
  stream.emit(2);
  await vi.advanceTimersByTimeAsync(9000);
  expect(get).toHaveBeenCalledTimes(1);
  stream.emit(7);
  stream.emit(6);
  poll.resolve({ status: "running", progress: progress(4) } as Edition);
  await vi.advanceTimersByTimeAsync(0);
  expect(listener.progress.mock.calls).toEqual([[progress(2)], [progress(7)]]);

  const finished = { status: "published" } as Edition;
  get.mockResolvedValueOnce(finished);
  stream.dispatchEvent(new Event("done"));
  await vi.advanceTimersByTimeAsync(0);
  stream.emit(9);
  stream.dispatchEvent(new Event("done"));
  await vi.advanceTimersByTimeAsync(9000);
  expect(listener.complete).toHaveBeenCalledExactlyOnceWith(finished);
  expect(listener.progress).toHaveBeenCalledTimes(2);
  expect(get).toHaveBeenCalledTimes(2);
  expect(stream.close).toHaveBeenCalled();
  stop();
});

it("停止监听时中断轮询，迟到的结果不会再通知", async () => {
  vi.stubGlobal("EventSource", undefined);
  const poll = pendingEdition();
  const get = vi.spyOn(api, "edition").mockReturnValueOnce(poll.promise);
  const stop = followEdition("e2", -1, listener);
  await vi.advanceTimersByTimeAsync(3000);
  const signal = get.mock.calls[0]?.[1];
  expect(signal?.aborted).toBe(false);
  stop();
  expect(signal?.aborted).toBe(true);
  poll.resolve({ status: "published" } as Edition);
  await vi.advanceTimersByTimeAsync(9000);
  expect(listener.complete).not.toHaveBeenCalled();
  expect(get).toHaveBeenCalledTimes(1);
});

it("流式连接建立失败时仍能通过轮询取回报告", async () => {
  vi.stubGlobal("EventSource", function () { throw new Error("blocked"); });
  const finished = { status: "published" } as Edition;
  const get = vi.spyOn(api, "edition").mockResolvedValue(finished);
  const stop = followEdition("e3", -1, listener);
  await vi.advanceTimersByTimeAsync(7000);
  expect(get).toHaveBeenCalledTimes(1);
  expect(listener.complete).toHaveBeenCalledExactlyOnceWith(finished);
  stop();
});
