import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { useState } from "react";
import { describe, expect, it } from "vitest";

import type { FeedRef, Story, StoryMember } from "@/api/client";
import { indexFeeds } from "@/lib/stories";

import { StoryRow } from "./StoryRow";

function feed(slug: string, source: string, name: string): FeedRef {
  return {
    slug,
    name,
    kind: "ranking",
    item_type: "hot_topic",
    category: "general",
    source_slug: source,
    source_name: name,
    source_homepage: `https://${source}.test`,
    heat_label: null,
  };
}

const FEEDS = indexFeeds([feed("toutiao-hot", "toutiao", "今日头条"), feed("baidu-hot", "baidu", "百度")]);

function member(feedSlug: string, rank: number, title: string): StoryMember {
  return {
    feed_slug: feedSlug,
    item_id: `${feedSlug}-${String(rank)}`,
    rank,
    previous_rank: rank,
    title,
    url: `https://${feedSlug}.test/${String(rank)}`,
    heat: null,
    published_at: null,
    first_seen_at: "2026-12-12T03:00:00Z",
    extra: {},
    score: 1 / (10 + rank),
  };
}

const MERGED: Story = {
  id: "story-1",
  heat: 60,
  score: 1 / 11 + 1 / 14,
  sources: 2,
  first_seen_at: "2026-12-12T03:00:00Z",
  members: [
    member("toutiao-hot", 1, "官方通报旅客衣服被高铁车门夹住"),
    member("baidu-hot", 4, "官方通报“旅客衣服被高铁车门夹住”"),
  ],
};

function Harness({ story }: { story: Story }) {
  const [open, setOpen] = useState(false);
  return (
    <StoryRow
      story={story}
      position={1}
      feeds={FEEDS}
      boards={new Map()}
      open={open}
      onToggle={() => {
        setOpen((value) => !value);
      }}
    />
  );
}

describe("StoryRow", () => {
  it("在几个平台上的事件：写出各平台的位置，点开能看到各平台的原标题", async () => {
    render(<Harness story={MERGED} />);

    const row = screen.getByRole("button", { expanded: false });
    expect(row).toHaveTextContent("头条第 1，百度第 4");
    expect(row).toHaveTextContent("2 个平台");
    expect(screen.getByRole("img", { name: "热度 60" })).toBeInTheDocument();
    // 收起时，各平台的链接既看不见也不能用键盘走到（inert；jsdom 的角色查询不理会它，所以直接查属性）
    const original = screen.getByText("官方通报“旅客衣服被高铁车门夹住”");
    expect(original.closest("[inert]")).not.toBeNull();

    await userEvent.click(row);

    expect(row).toHaveAttribute("aria-expanded", "true");
    expect(original.closest("[inert]")).toBeNull();
    expect(original.closest("a")).toHaveAttribute("href", "https://baidu-hot.test/4");
  });

  it("只在一个平台上的事件，整行就是原文链接", () => {
    const single: Story = { ...MERGED, sources: 1, heat: 33, members: [member("baidu-hot", 1, "马来西亚总理拒绝配合")] };
    render(<Harness story={single} />);

    expect(screen.getByRole("link", { name: /马来西亚总理拒绝配合/ })).toHaveAttribute(
      "href",
      "https://baidu-hot.test/1",
    );
    expect(screen.queryByRole("button")).not.toBeInTheDocument();
  });
});
