import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";

import { buildTimeline } from "@/lib/time";

import { Scrubber } from "./Scrubber";

// 两小时的跨度，10 分钟一桶，共 12 个桶；「现在」是北京时间 18:00
const timeline = buildTimeline({
  since: "2026-12-11T08:00:00Z",
  until: "2026-12-11T10:00:00Z",
  bucket_seconds: 600,
  buckets: [{ at: "2026-12-11T09:30:00Z", feeds: 4, changes: 4, new_items: 20 }],
});

const at = (clock: string) => Date.parse(`2026-12-11T${clock}:00Z`);

function setup(value: number | null) {
  const onChange = vi.fn();
  render(<Scrubber timeline={timeline} value={value} onChange={onChange} label="回看的时刻" />);
  return { onChange, slider: screen.getByRole("slider", { name: "回看的时刻" }) };
}

describe("Scrubber", () => {
  it("实时状态下指针在最右端，读作「现在」", () => {
    const { slider } = setup(null);

    expect(slider).toHaveAttribute("aria-valuemax", "12");
    expect(slider).toHaveAttribute("aria-valuenow", "12");
    expect(slider).toHaveAttribute("aria-valuetext", "现在");
  });

  it("回看时读出完整的日期和时间", () => {
    const { slider } = setup(at("09:00"));

    expect(slider).toHaveAttribute("aria-valuenow", "6");
    expect(slider).toHaveAttribute("aria-valuetext", "2026年12月11日 17:00");
  });

  it("左方向键往回退一格，Shift 加方向键退六格", async () => {
    const { onChange, slider } = setup(null);
    slider.focus();

    await userEvent.keyboard("{ArrowLeft}");
    expect(onChange).toHaveBeenLastCalledWith(at("09:50"));

    await userEvent.keyboard("{Shift>}{ArrowLeft}{/Shift}");
    expect(onChange).toHaveBeenLastCalledWith(at("09:00"));
  });

  it("走到最右端就回到「现在」", async () => {
    const { onChange, slider } = setup(at("09:50"));
    slider.focus();

    await userEvent.keyboard("{ArrowRight}");

    expect(onChange).toHaveBeenLastCalledWith(null);
  });

  it("Home 到最早，End 回到现在", async () => {
    const { onChange, slider } = setup(at("09:00"));
    slider.focus();

    await userEvent.keyboard("{Home}");
    expect(onChange).toHaveBeenLastCalledWith(at("08:00"));

    await userEvent.keyboard("{End}");
    expect(onChange).toHaveBeenLastCalledWith(null);
  });

  it("已经在尽头时再按不会重复触发", async () => {
    const { onChange, slider } = setup(null);
    slider.focus();

    await userEvent.keyboard("{ArrowRight}{End}");

    expect(onChange).not.toHaveBeenCalled();
  });

  it("每个桶画一根柱子，上下两层形状相同", () => {
    const { slider } = setup(null);
    expect(slider.querySelectorAll("i")).toHaveLength(24);
  });
});
