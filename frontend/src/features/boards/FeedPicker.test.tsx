import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { expect, it, vi } from "vitest";

import { FeedPicker } from "./FeedPicker";

it("Linux.do 用独立的榜单地址在全站和板块间切换", async () => {
  const feeds = [
    { slug: "linuxdo-top-daily", name: "Linux.do 每日热帖", section: null },
    { slug: "linuxdo-develop", name: "Linux.do 开发调优", section: "开发调优" },
  ];
  const onChange = vi.fn();
  const props = { source: "Linux.do", feeds, onChange };
  const { rerender } = render(<FeedPicker {...props} value="linuxdo-top-daily" />);
  const picker = screen.getByRole("combobox", { name: "Linux.do 板块" });
  expect(picker).toHaveDisplayValue("全站");
  await userEvent.selectOptions(picker, "开发调优");
  expect(onChange).toHaveBeenLastCalledWith("linuxdo-develop");
  rerender(<FeedPicker {...props} value="linuxdo-develop" />);
  expect(picker).toHaveDisplayValue("开发调优");
  await userEvent.selectOptions(picker, "全站");
  expect(onChange).toHaveBeenLastCalledWith("linuxdo-top-daily");
});

it("没有板块的 GitHub 仍按日榜、周榜切换", async () => {
  const feeds = [
    { slug: "daily", name: "GitHub Trending 日榜", section: null },
    { slug: "weekly", name: "GitHub Trending 周榜", section: null },
  ];
  const onChange = vi.fn();
  render(<FeedPicker source="GitHub" feeds={feeds} value="daily" onChange={onChange} />);
  expect(screen.getByRole("radio", { name: "日榜" })).toBeChecked();
  await userEvent.click(screen.getByRole("radio", { name: "周榜" }));
  expect(onChange).toHaveBeenCalledWith("weekly");
});
