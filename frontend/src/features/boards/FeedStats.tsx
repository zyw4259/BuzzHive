import type { Board, FeedStatus, Story } from "@/api/client";
import { formatMoment } from "@/lib/format";
import { isLate } from "@/lib/health";
import { RANGES, type RangeKey } from "@/lib/time";

import styles from "./FeedBoard.module.css";

/** 平台自己的热度数值叫什么；有的说法单独看不明白，换个说法。 */
const HEAT_WORDS: Record<string, string> = { 分: "得分", 播放: "播放量" };

export function FeedStats({
  board,
  status,
  cross,
  now,
  range,
}: {
  board: Board;
  status: FeedStatus | undefined;
  cross: ReadonlyMap<string, Story>;
  now: number;
  range: RangeKey | undefined;
}) {
  const ranked = board.feed.kind === "ranking";
  const fresh =
    ranked && board.previous_captured_at !== null
      ? board.entries.filter((entry) => entry.previous_rank === null).length
      : null;
  const shared = board.entries.filter((entry) =>
    cross.has(entry.item_id),
  ).length;
  const label = board.feed.heat_label;
  const late = status ? isLate(status, now) : false;

  return (
    <div className={styles.stats}>
      <span className={styles.stat}>
        {range && `近 ${RANGES[range].label}`}
        <b className="tnum">{board.entries.length}</b>
        {range ? "条热门内容" : ranked ? "条在榜" : "条最新快讯"}
      </span>
      {ranked && board.captured_at && (
        <span className={styles.stat}>
          快照
          <b className="tnum">
            {formatMoment(Date.parse(board.captured_at), now)}
          </b>
        </span>
      )}
      {fresh !== null && (
        <span className={styles.stat}>
          <b className="tnum">{fresh}</b>条新上榜
        </span>
      )}
      {shared > 0 && (
        <span className={styles.stat}>
          <b className="tnum">{shared}</b>条也在别的平台
        </span>
      )}
      {ranked && label && (
        <span className={styles.stat}>
          右边的数字是<b>{range && "峰值"}{HEAT_WORDS[label] ?? label}</b>
        </span>
      )}
      {status && (
        <span className={styles.stat} data-health={late ? "late" : "ok"}>
          {status.breaker_state !== "closed"
            ? "抓取受阻"
            : late
              ? "有一阵没更新"
              : "按时更新"}
        </span>
      )}
    </div>
  );
}
