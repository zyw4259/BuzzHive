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
