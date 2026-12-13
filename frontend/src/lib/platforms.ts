/**
 * 各平台的图标与简称。
 *
 * 图标是平台自己的：取自它官网声明的 favicon 或主屏图标（Linux.do 的官网拦下了自动请求，
 * 它的图标经搜索引擎的图标服务取得），原图在 `src/assets/platforms/`。商标归各平台所有，
 * 这里只用来标明一条内容来自哪里。
 *
 * 自带方形底色的图标（知乎、Hacker News 等）铺满整个方块；只是一个图形的（微博的眼睛、
 * 百度的熊掌等）放在白色底板上，这样一排图标的外形和大小都一致。
 */

import baidu from "@/assets/platforms/baidu.png";
import bilibili from "@/assets/platforms/bilibili.svg";
import bloomberg from "@/assets/platforms/bloomberg.png";
import csdn from "@/assets/platforms/csdn.png";
import eastmoney from "@/assets/platforms/eastmoney.png";
import github from "@/assets/platforms/github.svg";
import hackernews from "@/assets/platforms/hackernews.png";
import juejin from "@/assets/platforms/juejin.png";
import linuxdo from "@/assets/platforms/linuxdo.png";
import sinaFinance from "@/assets/platforms/sina-finance.png";
import toutiao from "@/assets/platforms/toutiao.png";
import v2ex from "@/assets/platforms/v2ex.png";
import wallstreetcn from "@/assets/platforms/wallstreetcn.png";
import weibo from "@/assets/platforms/weibo.png";
import zhihu from "@/assets/platforms/zhihu.png";

export interface Platform {
  /** 地方小时用的简称：来源按钮、位置说明 */
  short: string;
  /** 平台自己的图标。不认识的平台没有，图标位置改用名字的第一个字 */
  icon?: string;
  /**
   * 图标只是一个图形、没有自己的底色时，放在白色底板上，这是图形占底板的比例。
   * 图形的原图已经裁到边，所以这个比例在各平台之间可比；圆形和扁长的图形看起来偏小，给得大一些。
   */
  plate?: number;
}

const PLATFORMS: Record<string, Platform> = {
  weibo: { short: "微博", icon: weibo, plate: 0.78 },
  zhihu: { short: "知乎", icon: zhihu },
  baidu: { short: "百度", icon: baidu, plate: 0.7 },
  toutiao: { short: "头条", icon: toutiao, plate: 0.84 },
  bilibili: { short: "B站", icon: bilibili, plate: 0.74 },
  github: { short: "GitHub", icon: github, plate: 0.74 },
  hackernews: { short: "HN", icon: hackernews },
  linuxdo: { short: "Linux.do", icon: linuxdo, plate: 0.8 },
  v2ex: { short: "V2EX", icon: v2ex },
  csdn: { short: "CSDN", icon: csdn },
  juejin: { short: "掘金", icon: juejin, plate: 0.76 },
  bloomberg: { short: "彭博", icon: bloomberg },
  "sina-finance": { short: "新浪", icon: sinaFinance },
  wallstreetcn: { short: "华尔街见闻", icon: wallstreetcn, plate: 0.8 },
  eastmoney: { short: "东财", icon: eastmoney },
};

export function platformOf(sourceSlug: string, sourceName: string): Platform {
  return PLATFORMS[sourceSlug] ?? { short: sourceName };
}
