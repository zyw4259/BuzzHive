/** 把数字和时间变成界面上的文字。所有时间都按浏览器所在的时区显示。 */

const WEEKDAYS = ["星期日", "星期一", "星期二", "星期三", "星期四", "星期五", "星期六"] as const;

const MINUTE = 60_000;
const HOUR = 60 * MINUTE;
const DAY = 24 * HOUR;

const pad = (value: number) => String(value).padStart(2, "0");

function trimZero(text: string): string {
  return text.replace(/\.0$/, "");
}

/** 热度一类的大数：1234 → 1,234；12345 → 1.2万；13040000 → 1304万；2.5 亿 → 2.5亿。 */
export function formatCount(value: number): string {
  const n = Math.round(value);
  if (n >= 1e8) return `${trimZero((n / 1e8).toFixed(n >= 1e10 ? 0 : 1))}亿`;
  if (n >= 1e6) return `${Math.round(n / 1e4)}万`;
  if (n >= 1e4) return `${trimZero((n / 1e4).toFixed(1))}万`;
  return n.toLocaleString("en-US");
}

/** 23:42 */
export function formatClock(time: number): string {
  const d = new Date(time);
  return `${pad(d.getHours())}:${pad(d.getMinutes())}`;
}

/** 12月11日 星期五 */
export function formatDate(time: number): string {
  return `${formatDay(time)} ${formatWeekday(time)}`;
}

/** 星期五 */
export function formatWeekday(time: number): string {
  return WEEKDAYS[new Date(time).getDay()] ?? "";
}

/** 12月11日 */
export function formatDay(time: number): string {
  const d = new Date(time);
  return `${d.getMonth() + 1}月${d.getDate()}日`;
}

function sameDay(a: number, b: number): boolean {
  return new Date(a).toDateString() === new Date(b).toDateString();
}

/** 同一天只写时间，否则带上日期：23:42 或 12月10日 23:42 */
export function formatMoment(time: number, reference: number): string {
  return sameDay(time, reference) ? formatClock(time) : `${formatDay(time)} ${formatClock(time)}`;
}

/** 2026年12月11日 23:42，用于悬停时显示的完整时间 */
export function formatFull(time: number): string {
  const d = new Date(time);
  return `${d.getFullYear()}年${formatDay(time)} ${formatClock(time)}`;
}

/** 一段时长：45 秒 → 不到 1 分钟；90 分钟 → 1 小时 30 分钟；3 天 */
export function formatSpan(ms: number): string {
  const span = Math.abs(ms);
  if (span < MINUTE) return "不到 1 分钟";
  if (span < HOUR) return `${Math.floor(span / MINUTE)} 分钟`;
  if (span < DAY) {
    const hours = Math.floor(span / HOUR);
    const minutes = Math.floor((span % HOUR) / MINUTE);
    return minutes === 0 ? `${hours} 小时` : `${hours} 小时 ${minutes} 分钟`;
  }
  const days = Math.floor(span / DAY);
  const hours = Math.floor((span % DAY) / HOUR);
  return hours === 0 ? `${days} 天` : `${days} 天 ${hours} 小时`;
}

/** 粗略的时长，只取最大的一个单位：3 分钟、2 小时、5 天 */
export function formatSpanShort(ms: number): string {
  const span = Math.abs(ms);
  if (span < MINUTE) return "不到 1 分钟";
  if (span < HOUR) return `${Math.floor(span / MINUTE)} 分钟`;
  if (span < DAY) return `${Math.floor(span / HOUR)} 小时`;
  return `${Math.floor(span / DAY)} 天`;
}

/** 过去的时刻离现在多久：刚刚、3 分钟前、2 小时前、5 天前 */
export function formatAgo(time: number, now: number): string {
  const elapsed = now - time;
  if (elapsed < MINUTE) return "刚刚";
  return `${formatSpanShort(elapsed)}前`;
}

/** 将来的时刻还有多久：马上、40 秒后、3 分钟后 */
export function formatUntil(time: number, now: number): string {
  const remaining = time - now;
  if (remaining <= 0) return "马上";
  if (remaining < MINUTE) return `${Math.ceil(remaining / 1000)} 秒后`;
  return `${formatSpanShort(remaining)}后`;
}

/** 抓取周期：每 10 分钟、每 6 小时 */
export function formatEvery(seconds: number): string {
  if (seconds < 60) return `每 ${seconds} 秒`;
  if (seconds < 3600) return `每 ${Math.round(seconds / 60)} 分钟`;
  const hours = seconds / 3600;
  return `每 ${Number.isInteger(hours) ? hours : hours.toFixed(1)} 小时`;
}

/** 只放行 http(s) 链接。抓来的内容不可信，别让 javascript: 之类的地址进到 href 里。 */
export function safeHref(url: string): string | undefined {
  try {
    const { protocol } = new URL(url);
    return protocol === "https:" || protocol === "http:" ? url : undefined;
  } catch {
    return undefined;
  }
}
