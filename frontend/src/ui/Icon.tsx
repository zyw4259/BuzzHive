import type { SVGProps } from "react";

/** 16×16 网格上的线性图标，线宽 1.5，端点和拐角都是圆的。颜色跟随文字。 */
const PATHS = {
  search: "M7.25 12.5a5.25 5.25 0 1 0 0-10.5 5.25 5.25 0 0 0 0 10.5ZM11 11l3 3",
  back: "M9.5 3.5 5 8l4.5 4.5",
  forward: "M6.5 3.5 11 8l-4.5 4.5",
  external: "M6.5 3.5h6v6M12.5 3.5l-7 7",
  refresh: "M13.25 8a5.25 5.25 0 1 1-1.54-3.71M13.25 2.5v2.75H10.5",
  close: "m4 4 8 8M12 4l-8 8",
  now: "M8 4.5V8l2.25 1.5M14 8A6 6 0 1 1 2 8a6 6 0 0 1 12 0Z",
  alert: "M8 6v3M8 11.25v.01M7.13 2.5a1 1 0 0 1 1.74 0l5 8.75A1 1 0 0 1 13 12.75H3a1 1 0 0 1-.87-1.5l5-8.75Z",
  enter: "M13 4v3.5a2 2 0 0 1-2 2H3.5M6 7 3.5 9.5 6 12",
  globe:
    "M8 14.25A6.25 6.25 0 1 0 8 1.75a6.25 6.25 0 0 0 0 12.5ZM1.75 8h12.5M8 1.75c1.66 1.7 2.5 3.78 2.5 6.25S9.66 12.55 8 14.25M8 1.75C6.34 3.45 5.5 5.53 5.5 8s.84 4.55 2.5 6.25",
  chat: "M13.25 9.75a1.5 1.5 0 0 1-1.5 1.5H6.5l-3.25 2.5V4.25a1.5 1.5 0 0 1 1.5-1.5h7a1.5 1.5 0 0 1 1.5 1.5Z",
  code: "M5.5 4.5 2 8l3.5 3.5M10.5 4.5 14 8l-3.5 3.5",
  trend: "M2 11.5 6 7.5l2.5 2.5L14 4.5M10.25 4.5H14v3.75",
  crown: "M2.5 5.5 5.25 8 8 3.5 10.75 8 13.5 5.5l-1 7h-9Z",
  pulse: "M1.75 8.5h2.5l1.75-4 3 8 1.75-4h3.5",
  info: "M8 14.25A6.25 6.25 0 1 0 8 1.75a6.25 6.25 0 0 0 0 12.5ZM8 7.25v4M8 4.9v.1",
  down: "M4 6.25 8 10.25l4-4",
  grid: "M2.75 2.75h4v4h-4ZM9.25 2.75h4v4h-4ZM2.75 9.25h4v4h-4ZM9.25 9.25h4v4h-4Z",
  history: "M2.75 8A5.25 5.25 0 1 0 4.3 4.3M2.5 2.25v2.5H5M8 5.25V8l1.9 1.25",
  spark: "M8 2.25 9.4 6.6 13.75 8 9.4 9.4 8 13.75 6.6 9.4 2.25 8 6.6 6.6Z",
  check: "m3.5 8.5 3 3 6-6.5",
  download: "M8 2.5v7.75M4.75 7.25 8 10.5l3.25-3.25M3 13.25h10",
} as const;

export type IconName = keyof typeof PATHS;

interface IconProps extends Omit<SVGProps<SVGSVGElement>, "name"> {
  name: IconName;
  size?: number;
}

export function Icon({ name, size = 16, ...rest }: IconProps) {
  return (
    <svg
      width={size}
      height={size}
      viewBox="0 0 16 16"
      fill="none"
      stroke="currentColor"
      strokeWidth={1.5}
      strokeLinecap="round"
      strokeLinejoin="round"
      aria-hidden="true"
      {...rest}
    >
      <path d={PATHS[name]} />
    </svg>
  );
}

/** 品牌标记：一个蜂巢格，里面是一份由长到短的榜单。 */
export function Logo({ size = 24 }: { size?: number }) {
  return (
    <svg width={size} height={size} viewBox="0 0 24 24" aria-hidden="true">
      <path d="M12 1.6 21 6.8v10.4l-9 5.2-9-5.2V6.8z" fill="var(--honey)" />
      <rect x="7.4" y="8.1" width="9.2" height="1.9" rx=".95" fill="var(--ink)" />
      <rect x="7.4" y="11.05" width="6.6" height="1.9" rx=".95" fill="var(--ink)" />
      <rect x="7.4" y="14" width="4" height="1.9" rx=".95" fill="var(--ink)" />
    </svg>
  );
}
