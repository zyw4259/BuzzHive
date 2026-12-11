import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { useState } from "react";
import { describe, expect, it, vi } from "vitest";

import { Segmented } from "./Segmented";

const OPTIONS = [
  { value: "all", label: "全部" },
  { value: "tech", label: "技术" },
  { value: "finance", label: "金融" },
] as const;

type Value = (typeof OPTIONS)[number]["value"];

function Harness({ onChange }: { onChange: (value: Value) => void }) {
  const [value, setValue] = useState<Value>("all");
  return (
    <Segmented
      label="领域"
      options={OPTIONS}
      value={value}
      onChange={(next) => {
        setValue(next);
        onChange(next);
      }}
    />
  );
}

describe("Segmented", () => {
  it("是一组带名称的单选项，当前值被选中", () => {
    render(<Harness onChange={vi.fn()} />);

    expect(screen.getByRole("radiogroup", { name: "领域" })).toBeInTheDocument();
    expect(screen.getAllByRole("radio")).toHaveLength(3);
    expect(screen.getByRole("radio", { name: "全部" })).toBeChecked();
  });

  it("点击某一段就选中它", async () => {
    const onChange = vi.fn();
    render(<Harness onChange={onChange} />);

    await userEvent.click(screen.getByText("金融"));

    expect(onChange).toHaveBeenCalledExactlyOnceWith("finance");
    expect(screen.getByRole("radio", { name: "金融" })).toBeChecked();
  });

  it("用方向键在各段之间切换", async () => {
    const onChange = vi.fn();
    render(<Harness onChange={onChange} />);

    await userEvent.tab();
    expect(screen.getByRole("radio", { name: "全部" })).toHaveFocus();
    await userEvent.keyboard("{ArrowRight}");

    expect(onChange).toHaveBeenLastCalledWith("tech");
    expect(screen.getByRole("radio", { name: "技术" })).toBeChecked();
  });

  it("滑块的位置由选中项的序号决定", async () => {
    render(<Harness onChange={vi.fn()} />);
    const group = screen.getByRole("radiogroup");

    expect(group.style.getPropertyValue("--index")).toBe("0");
    await userEvent.click(screen.getByText("金融"));
    expect(group.style.getPropertyValue("--index")).toBe("2");
    expect(group.style.getPropertyValue("--count")).toBe("3");
  });
});
