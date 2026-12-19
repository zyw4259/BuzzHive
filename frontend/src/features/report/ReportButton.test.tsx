import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import type { ReactNode } from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import {
  api,
  ApiError,
  type Edition,
  type EditionBrief,
  type Editorial,
  type Shelf,
  type ShelfSlot,
} from "@/api/client";
import { ToastProvider } from "@/ui/Toast";

import { ReportJobsProvider } from "./jobs";
import { ReportButton } from "./ReportButton";

vi.mock("@/api/client", async (original) => {
  const actual = await original<typeof import("@/api/client")>();
  return {
    ...actual,
    api: {
      ...actual.api,
      editorial: vi.fn(),
      shelf: vi.fn(),
      recentEditions: vi.fn(),
      requestEdition: vi.fn(),
      edition: vi.fn(),
    },
  };
});

const mocked = vi.mocked(api);

// ---------------------------------------------------------------- 造数据

const DAY = 86_400_000;
/** 北京时间 2026-12-12 15:00 */
const NOW = Date.parse("2026-12-12T15:00:00+08:00");

function period(
  kind: "daily" | "weekly",
  key: string,
  first: string,
  last: string,
) {
  const start = Date.parse(`${first}T00:00:00+08:00`);
  const end = Date.parse(`${last}T00:00:00+08:00`) + DAY;
  return {
    kind,
    key,
    label: key,
    first_day: first,
    last_day: last,
    start: new Date(start).toISOString(),
    end: new Date(end).toISOString(),
  };
}

function day(
  key: string,
  entries: number,
  edition: EditionBrief | null = null,
): ShelfSlot {
  return {
    period: period("daily", key, key, key),
    entries,
    closed: key !== "2026-12-12",
    edition,
  };
}

const REPORT = {
  pages: 4,
  size: 412_345,
  url: "/api/v1/editions/e1/report.pdf",
  download_url: "/api/v1/editions/e1/report.pdf?download=1",
  cover_url: "/api/v1/editions/e1/cover.png",
};

function brief(overrides: Partial<EditionBrief> = {}): EditionBrief {
  return {
    id: "e1",
    scope_key: "all",
    scope_label: "全网",
    kind: "daily",
    period_key: "2026-12-12",
    revision: 1,
    status: "published",
    final: false,
    headline: "新模型同时登上六个平台",
    lead: "导语",
    writer: "model",
    model: "some-model",
    report: REPORT,
    requested_at: "2026-12-12T06:40:00Z",
    finished_at: "2026-12-12T06:41:00Z",
    ...overrides,
  };
}

function shelf(
  today: ShelfSlot = day("2026-12-12", 1278),
  scope = "all",
): Shelf {
  return {
    scope: {
      key: scope,
      kind: "all",
      value: null,
      label: "全网",
      category: null,
      sources: 15,
    },
    daily: [day("2026-12-10", 0), day("2026-12-11", 900), today],
    weekly: [
      {
        period: period("weekly", "2026-W49", "2026-11-30", "2026-12-06"),
        entries: 0,
        closed: true,
        edition: null,
      },
      {
        period: period("weekly", "2026-W50", "2026-12-07", "2026-12-13"),
        entries: 1529,
        closed: false,
        edition: null,
      },
    ],
  };
}

const EDITORIAL: Editorial = {
  model: "some-model",
  timezone: "Asia/Shanghai",
  today: period("daily", "2026-12-12", "2026-12-12", "2026-12-12"),
  this_week: period("weekly", "2026-W50", "2026-12-07", "2026-12-13"),
  scopes: [
    {
      key: "all",
      kind: "all",
      value: null,
      label: "全网",
      category: null,
      sources: 15,
    },
    {
      key: "source:weibo",
      kind: "source",
      value: "weibo",
      label: "微博",
      category: "general",
      sources: 1,
    },
  ],
};

function edition(overrides: Partial<Edition> = {}): Edition {
  return {
    id: "e2",
    scope_key: "all",
    scope_label: "全网",
    period: period("daily", "2026-12-12", "2026-12-12", "2026-12-12"),
    revision: 1,
    status: "queued",
    final: false,
    cutoff: null,
    requested_at: "2026-12-12T07:00:00Z",
    started_at: null,
    finished_at: null,
    writer: null,
    model: null,
    prompt_version: null,
    usage: null,
    notes: [],
    error: null,
    report: null,
    content: null,
    materials: [],
    stats: null,
    progress: {
      status: "queued",
      stage: null,
      seq: 0,
      steps: {},
      preview: null,
      note: null,
      elapsed_ms: 0,
      error: null,
    },
    revisions: [],
    ...overrides,
  };
}

const PUBLISHED = edition({
  status: "published",
  writer: "model",
  model: "some-model",
  finished_at: "2026-12-12T07:01:30Z",
  progress: null,
  report: { ...REPORT, url: "/api/v1/editions/e2/report.pdf" },
  content: {
    headline: "刚写好的那一版",
    lead: "",
    highlights: [],
    sections: [],
    watch: [],
    refs: [],
  },
});

function mount(ui: ReactNode) {
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
  });
  return render(
    <QueryClientProvider client={client}>
      <ToastProvider>
        <ReportJobsProvider>{ui}</ReportJobsProvider>
      </ToastProvider>
    </QueryClientProvider>,
  );
}

const panel = () => within(screen.getByRole("dialog", { name: "解读报告" }));

beforeEach(() => {
  vi.setSystemTime(NOW);
  mocked.editorial.mockResolvedValue(EDITORIAL);
  mocked.shelf.mockResolvedValue(shelf());
  mocked.recentEditions.mockResolvedValue([]);
});

afterEach(() => {
  vi.useRealTimers();
  vi.clearAllMocks();
});

// ---------------------------------------------------------------- 测试

describe("解读按钮", () => {
  it("没点开之前只是一个按钮，不发任何请求", () => {
    mount(<ReportButton scope={{}} moment={null} />);

    expect(screen.getByRole("button", { name: "解读" })).toHaveAttribute(
      "aria-expanded",
      "false",
    );
    expect(screen.queryByText("解读报告")).not.toBeInTheDocument();
    expect(mocked.editorial).not.toHaveBeenCalled();
    expect(mocked.shelf).not.toHaveBeenCalled();
    expect(mocked.recentEditions).not.toHaveBeenCalled();
  });

  it("点开是一张面板：范围跟着这张榜，档期是今天，写明用哪个模型", async () => {
    const user = userEvent.setup();
    mount(<ReportButton scope={{}} moment={null} />);

    await user.click(screen.getByRole("button", { name: "解读" }));

    expect(await panel().findByText("12月12日 周六")).toBeInTheDocument();
    expect(mocked.shelf).toHaveBeenCalledWith("all", expect.anything());
    expect(panel().getByText("全网")).toBeInTheDocument();
    expect(panel().getByText("15 个平台的榜单")).toBeInTheDocument();
    expect(panel().getByText("今天")).toBeInTheDocument();
    expect(panel().getByText("1,278")).toBeInTheDocument();
    expect(panel().getByText(/这一天还没过完/)).toBeInTheDocument();
    expect(await panel().findByText("some-model")).toBeInTheDocument();
    expect(panel().getByRole("button", { name: "生成全网日报" })).toBeEnabled();
    // 光是点开面板不会调模型
    expect(mocked.requestEdition).not.toHaveBeenCalled();
  });

  it("解读单个平台时，范围是这个平台", async () => {
    const user = userEvent.setup();
    mocked.shelf.mockResolvedValue(
      shelf(day("2026-12-12", 214), "source:weibo"),
    );
    mount(
      <ReportButton scope={{ src: "weibo" }} sourceName="微博" moment={null} />,
    );

    await user.click(screen.getByRole("button", { name: "解读" }));

    expect(
      await panel().findByRole("button", { name: "生成微博日报" }),
    ).toBeInTheDocument();
    expect(mocked.shelf).toHaveBeenCalledWith(
      "source:weibo",
      expect.anything(),
    );
    expect(panel().getByText("这一个平台的榜单")).toBeInTheDocument();
  });

  it("正在回看哪一天，默认就解读哪一天", async () => {
    const user = userEvent.setup();
    mount(
      <ReportButton
        scope={{}}
        moment={Date.parse("2026-12-11T09:30:00+08:00")}
      />,
    );

    await user.click(screen.getByRole("button", { name: "解读" }));

    expect(await panel().findByText("12月11日 周五")).toBeInTheDocument();
    expect(panel().getByText("昨天")).toBeInTheDocument();
    expect(panel().queryByText(/还没过完/)).not.toBeInTheDocument(); // 那一天已经结束
  });

  it("从 GitHub 周榜打开是周报，也能切到昨天的日榜项目", async () => {
    const user = userEvent.setup();
    mocked.shelf.mockResolvedValue(shelf(day("2026-12-12", 12), "source:github"));
    mocked.requestEdition.mockRejectedValueOnce(new Error("测试请求"));
    mount(
      <ReportButton
        scope={{ src: "github" }}
        sourceName="GitHub"
        initialKind="weekly"
        moment={null}
      />,
    );
    await user.click(screen.getByRole("button", { name: "解读" }));
    expect(await panel().findByText("本周")).toBeInTheDocument();
    expect(panel().getByRole("button", { name: "生成GitHub周报" })).toBeEnabled();
    expect(panel().getByText("Trending 周榜")).toBeInTheDocument();
    expect(panel().getByText(/项目用途/)).toBeInTheDocument();

    await user.click(panel().getByRole("radio", { name: "日报" }));
    expect(panel().getByText("Trending 日榜")).toBeInTheDocument();
    expect(panel().getByText("今天")).toBeInTheDocument();
    await user.click(panel().getByRole("button", { name: "前一天" }));
    expect(panel().getByText("昨天")).toBeInTheDocument();
    await user.click(panel().getByRole("button", { name: "生成GitHub日报" }));
    expect(mocked.requestEdition).toHaveBeenCalledWith({
      kind: "daily",
      period: "2026-12-11",
      scope: "source:github",
    });
  });

  it("箭头翻到别的一天；没有数据的那天写不出报告", async () => {
    const user = userEvent.setup();
    mount(<ReportButton scope={{}} moment={null} />);
    await user.click(screen.getByRole("button", { name: "解读" }));
    await panel().findByText("12月12日 周六");

    expect(panel().getByRole("button", { name: "后一天" })).toBeDisabled(); // 已经是今天
    await user.click(panel().getByRole("button", { name: "前一天" }));
    expect(panel().getByText("12月11日 周五")).toBeInTheDocument();
    await user.click(panel().getByRole("button", { name: "前一天" }));

    expect(panel().getByText("12月10日 周四")).toBeInTheDocument();
    expect(
      panel().getByText("这一天没有采集到内容，写不出报告。"),
    ).toBeInTheDocument();
    expect(
      panel().queryByRole("button", { name: /^生成/ }),
    ).not.toBeInTheDocument();
    expect(panel().getByRole("button", { name: "前一天" })).toBeDisabled(); // 报架到头了
  });

  it("切到周报", async () => {
    const user = userEvent.setup();
    mount(<ReportButton scope={{}} moment={null} />);
    await user.click(screen.getByRole("button", { name: "解读" }));
    await panel().findByText("12月12日 周六");

    await user.click(panel().getByRole("radio", { name: "周报" }));

    expect(panel().getByText("12月7日 – 12月13日")).toBeInTheDocument();
    expect(panel().getByText("本周")).toBeInTheDocument();
    expect(
      panel().getByRole("button", { name: "生成全网周报" }),
    ).toBeInTheDocument();
  });

  it("没有配置模型时照实说：会按规则生成简版", async () => {
    const user = userEvent.setup();
    mocked.editorial.mockResolvedValue({ ...EDITORIAL, model: null });
    mount(<ReportButton scope={{}} moment={null} />);

    await user.click(screen.getByRole("button", { name: "解读" }));

    expect(
      await panel().findByText("还没有配置模型，会按规则生成一份简版"),
    ).toBeInTheDocument();
  });

  it("点了「生成」才调模型；其间按钮是进度表，写好了给出报告", async () => {
    const user = userEvent.setup();
    mocked.requestEdition.mockResolvedValue(edition());
    mocked.edition.mockResolvedValue(
      edition({
        status: "running",
        progress: {
          status: "running",
          stage: "write",
          seq: 5,
          steps: {
            gather: { feeds: 16, entries: 1414 },
            cluster: { stories: 1278 },
            select: { selected: 40 },
          },
          preview: {
            headline: "正在写的标题",
            lead: "",
            highlights: [],
            sections: [],
            watch: [],
          },
          note: null,
          elapsed_ms: 12_000,
          error: null,
        },
      }),
    );
    mount(<ReportButton scope={{}} moment={null} />);
    await user.click(screen.getByRole("button", { name: "解读" }));

    vi.useFakeTimers({ shouldAdvanceTime: true });
    vi.setSystemTime(NOW);
    await user.click(
      await panel().findByRole("button", { name: "生成全网日报" }),
    );

    expect(mocked.requestEdition).toHaveBeenCalledWith({
      kind: "daily",
      period: "2026-12-12",
      scope: "all",
    });
    expect(await panel().findByText("正在生成全网日报")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "排队中" })).toBeInTheDocument();

    // 这个测试环境里没有 SSE，进度靠定时去取
    await act(() => vi.advanceTimersByTimeAsync(3100));
    expect(mocked.edition).toHaveBeenCalledWith("e2", expect.any(AbortSignal));
    expect(await panel().findByText("入选 40 件")).toBeInTheDocument();
    expect(panel().getByText("正在写的标题")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "撰写中" })).toBeInTheDocument();

    // 写好了：面板开着，当场换成报告，不再另外提醒
    mocked.edition.mockResolvedValue(PUBLISHED);
    await act(() => vi.advanceTimersByTimeAsync(3100));

    expect(await panel().findByText("刚写好的那一版")).toBeInTheDocument();
    expect(panel().getByRole("link", { name: "打开报告" })).toHaveAttribute(
      "href",
      "/api/v1/editions/e2/report.pdf",
    );
    expect(screen.getByRole("button", { name: "解读" })).toBeInTheDocument();
    expect(screen.queryByText("全网日报写好了")).not.toBeInTheDocument();
  });

  it("面板关着的时候写好了：按钮亮灯，并用一条提示叫人", async () => {
    const user = userEvent.setup();
    mocked.requestEdition.mockResolvedValue(edition());
    mocked.edition.mockResolvedValue(PUBLISHED);
    mount(<ReportButton scope={{}} moment={null} />);
    await user.click(screen.getByRole("button", { name: "解读" }));

    vi.useFakeTimers({ shouldAdvanceTime: true });
    vi.setSystemTime(NOW);
    await user.click(
      await panel().findByRole("button", { name: "生成全网日报" }),
    );
    await panel().findByText("正在生成全网日报");
    await user.keyboard("{Escape}");
    expect(screen.getByRole("button", { name: "排队中" })).toHaveAttribute(
      "aria-expanded",
      "false",
    );

    await act(() => vi.advanceTimersByTimeAsync(3100));

    expect(
      await screen.findByRole("button", { name: "报告好了" }),
    ).toBeInTheDocument();
    const toast = screen.getByText("全网日报写好了");
    expect(
      within(toast).getByRole("link", { name: "打开报告" }),
    ).toHaveAttribute("href", "/api/v1/editions/e2/report.pdf");

    // 点开看过之后，按钮回到平常的样子
    await user.click(screen.getByRole("button", { name: "报告好了" }));
    expect(await panel().findByText("刚写好的那一版")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "解读" })).toBeInTheDocument();
  });

  it("这一期已经有报告：直接给出来，带缩略图、页数和下载", async () => {
    const user = userEvent.setup();
    mocked.shelf.mockResolvedValue(shelf(day("2026-12-12", 1278, brief())));
    mount(<ReportButton scope={{}} moment={null} />);

    await user.click(screen.getByRole("button", { name: "解读" }));

    expect(
      await panel().findByText("新模型同时登上六个平台"),
    ).toBeInTheDocument();
    expect(panel().getByText(/全网日报 · 第 1 版/)).toBeInTheDocument();
    expect(panel().getByText("未定稿")).toBeInTheDocument();
    expect(panel().getByText(/4 页 · 403 KB/)).toBeInTheDocument();
    expect(panel().getByText(/some-model/)).toBeInTheDocument();
    expect(panel().getByRole("link", { name: "打开报告" })).toHaveAttribute(
      "href",
      REPORT.url,
    );
    expect(panel().getByRole("link", { name: "打开报告" })).toHaveAttribute(
      "target",
      "_blank",
    );
    expect(panel().getByRole("link", { name: "下载 PDF" })).toHaveAttribute(
      "href",
      REPORT.download_url,
    );
    expect(
      panel().getByRole("link", { name: "打开全网日报" }).querySelector("img"),
    ).toHaveAttribute("src", REPORT.cover_url);
    expect(
      panel().queryByRole("button", { name: /^生成/ }),
    ).not.toBeInTheDocument();

    // 重新生成是读者自己点的，得到新的一版
    mocked.requestEdition.mockResolvedValue(edition({ id: "e3", revision: 2 }));
    await user.click(panel().getByRole("button", { name: "重新生成" }));
    expect(mocked.requestEdition).toHaveBeenCalledWith({
      kind: "daily",
      period: "2026-12-12",
      scope: "all",
    });
    expect(await panel().findByText("正在生成全网日报")).toBeInTheDocument();
  });

  it("配了模型却没有用上：规则简版照实标出来，并指向报告里写的原因", async () => {
    const user = userEvent.setup();
    mocked.shelf.mockResolvedValue(
      shelf(
        day("2026-12-12", 1278, brief({ writer: "template", model: null })),
      ),
    );
    mount(<ReportButton scope={{}} moment={null} />);

    await user.click(screen.getByRole("button", { name: "解读" }));

    expect(await panel().findByText(/规则简版/)).toBeInTheDocument();
    expect(await panel().findByText("这一版没有用上模型")).toBeInTheDocument();
  });

  it("本来就没有配置模型时，规则简版不需要另外解释", async () => {
    const user = userEvent.setup();
    mocked.editorial.mockResolvedValue({ ...EDITORIAL, model: null });
    mocked.shelf.mockResolvedValue(
      shelf(
        day("2026-12-12", 1278, brief({ writer: "template", model: null })),
      ),
    );
    mount(<ReportButton scope={{}} moment={null} />);

    await user.click(screen.getByRole("button", { name: "解读" }));

    expect(await panel().findByText(/规则简版/)).toBeInTheDocument();
    expect(panel().queryByText("这一版没有用上模型")).not.toBeInTheDocument();
  });

  it("上一次没有生成出来：说明白，可以再试", async () => {
    const user = userEvent.setup();
    mocked.shelf.mockResolvedValue(
      shelf(
        day(
          "2026-12-12",
          1278,
          brief({ status: "failed", report: null, headline: null }),
        ),
      ),
    );
    mocked.requestEdition.mockResolvedValue(edition({ id: "e4", revision: 2 }));
    mount(<ReportButton scope={{}} moment={null} />);

    await user.click(screen.getByRole("button", { name: "解读" }));

    expect(
      await panel().findByText("上一次没有生成出来。"),
    ).toBeInTheDocument();
    await user.click(panel().getByRole("button", { name: "再试一次" }));
    expect(mocked.requestEdition).toHaveBeenCalledOnce();
  });

  it("请求被拒绝时把原因写出来", async () => {
    const user = userEvent.setup();
    mocked.requestEdition.mockRejectedValue(
      new ApiError(429, "过去 24 小时已经生成了 60 版，达到上限，请稍后再试"),
    );
    mount(<ReportButton scope={{}} moment={null} />);
    await user.click(screen.getByRole("button", { name: "解读" }));

    await user.click(
      await panel().findByRole("button", { name: "生成全网日报" }),
    );

    expect(await panel().findByRole("alert")).toHaveTextContent("达到上限");
    expect(panel().getByRole("button", { name: "生成全网日报" })).toBeEnabled();
  });

  it("报架上这一期正在生成（比如刷新过页面）：接着显示进度", async () => {
    const user = userEvent.setup();
    mocked.shelf.mockResolvedValue(
      shelf(
        day(
          "2026-12-12",
          1278,
          brief({ id: "e2", status: "running", report: null, headline: null }),
        ),
      ),
    );
    mocked.edition.mockResolvedValue(
      edition({
        status: "running",
        progress: {
          status: "running",
          stage: "typeset",
          seq: 9,
          steps: {},
          preview: null,
          note: null,
          elapsed_ms: 60_000,
          error: null,
        },
      }),
    );
    mount(<ReportButton scope={{}} moment={null} />);

    await user.click(screen.getByRole("button", { name: "解读" }));

    expect(await panel().findByText("正在生成全网日报")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "排版中" })).toBeInTheDocument();
    expect(mocked.requestEdition).not.toHaveBeenCalled(); // 接着盯，不是再生成一次
  });

  it("重连时报告已经完成，直接展示结果，不重复提交", async () => {
    const user = userEvent.setup();
    mocked.shelf.mockResolvedValue(
      shelf(day("2026-12-12", 1278, brief({ id: "e2", status: "running", report: null }))),
    );
    mocked.edition.mockRejectedValueOnce(new ApiError(0, "offline")).mockResolvedValue(PUBLISHED);
    mount(<ReportButton scope={{}} moment={null} />);
    await user.click(screen.getByRole("button", { name: "解读" }));
    await user.click(await panel().findByRole("button", { name: "重新连接" }));
    expect(await panel().findByText("刚写好的那一版")).toBeInTheDocument();
    expect(mocked.requestEdition).not.toHaveBeenCalled();
  });

  it("最近的报告列在下面，点开是 PDF", async () => {
    const user = userEvent.setup();
    mocked.recentEditions.mockResolvedValue([
      brief({
        id: "r1",
        scope_label: "微博",
        period_key: "2026-12-11",
        report: { ...REPORT, pages: 3, url: "/r1.pdf" },
      }),
      brief({
        id: "r2",
        scope_label: "全网",
        kind: "weekly",
        period_key: "2026-W49",
        report: { ...REPORT, url: "/r2.pdf" },
      }),
    ]);
    mount(<ReportButton scope={{}} moment={null} />);

    await user.click(screen.getByRole("button", { name: "解读" }));

    const recent = within(
      await panel().findByRole("region", { name: "最近的报告" }),
    );
    const links = recent.getAllByRole("link");
    expect(links.map((link) => link.getAttribute("href"))).toEqual([
      "/r1.pdf",
      "/r2.pdf",
    ]);
    expect(links[0]).toHaveTextContent("微博日报");
    expect(links[0]).toHaveTextContent("12-11");
    expect(links[0]).toHaveTextContent("3 页");
    expect(links[1]).toHaveTextContent("全网周报");
    expect(links[1]).toHaveTextContent("W49");
  });

  it("Esc 或点「关闭」收起面板，焦点回到按钮上", async () => {
    const user = userEvent.setup();
    mount(<ReportButton scope={{}} moment={null} />);
    const trigger = screen.getByRole("button", { name: "解读" });

    await user.click(trigger);
    await panel().findByText("12月12日 周六");
    await user.click(panel().getByRole("button", { name: "关闭" }));
    expect(trigger).toHaveAttribute("aria-expanded", "false");
    expect(trigger).toHaveFocus();

    await user.click(trigger);
    await user.keyboard("{Escape}");
    await waitFor(() => {
      expect(trigger).toHaveAttribute("aria-expanded", "false");
    });
    expect(trigger).toHaveFocus();
  });

  it("连不上服务时说明白，可以再试", async () => {
    const user = userEvent.setup();
    mocked.shelf.mockRejectedValueOnce(new ApiError(0, "连不上 BuzzHive 服务"));
    mount(<ReportButton scope={{}} moment={null} />);

    await user.click(screen.getByRole("button", { name: "解读" }));

    expect(await panel().findByRole("alert")).toHaveTextContent(
      "连不上 BuzzHive 服务",
    );
    await user.click(panel().getByRole("button", { name: "再试一次" }));
    expect(await panel().findByText("12月12日 周六")).toBeInTheDocument();
  });
});
