import { useEffect, useId, useRef, useState } from "react";

import type { Story } from "@/api/client";
import { type FeedIndex, perSource, placeOf } from "@/lib/stories";
import type { RangeKey } from "@/lib/time";
import { Icon } from "@/ui/Icon";

import styles from "./HeatHelp.module.css";

/** 「热度怎么算」：点开是一段说明，再用主榜上的一件事当例子算一遍。 */
export function HeatHelp({ sample, feeds, range }: { sample: Story | undefined; feeds: FeedIndex; range: RangeKey | undefined }) {
  const [open, setOpen] = useState(false);
  const root = useRef<HTMLDivElement>(null);
  const id = useId();

  useEffect(() => {
    if (!open) return;
    const onPointer = (event: PointerEvent) => {
      if (event.target instanceof Node && !root.current?.contains(event.target)) setOpen(false);
    };
    const onKey = (event: KeyboardEvent) => {
      if (event.key === "Escape") setOpen(false);
    };
    document.addEventListener("pointerdown", onPointer);
    document.addEventListener("keydown", onKey);
    return () => {
      document.removeEventListener("pointerdown", onPointer);
      document.removeEventListener("keydown", onKey);
    };
  }, [open]);

  const places = sample ? perSource(sample, feeds) : [];
  const title = sample?.members[0]?.title ?? "";

  return (
    <div className={styles.help} ref={root}>
      <button
        type="button"
        className={styles.trigger}
        aria-expanded={open}
        aria-controls={id}
        onClick={() => {
          setOpen((value) => !value);
        }}
      >
        <Icon name="info" />
        热度怎么算
      </button>
      <div className={styles.pop} id={id} role="dialog" aria-label="热度怎么算" data-open={open} inert={!open}>
        <h3 className={styles.heading}>热度怎么算</h3>
        <p>
          每个平台按名次给分，第 <code>n</code> 名得 <code>1 / (10 + n)</code>
          。快讯没有名次，按第 15 名算，平台标了「重要」的按第 3 名算；快讯站之间互相转载很常见，所以快讯来源的分再乘
          0.6。
        </p>
        {range ? (
          <>
            <p>同一时刻每个平台只取最高分，再跨平台相加。综合分按峰值 45%、时段平均分 35%、各平台最高分之和 20% 计算。{range === "7d" && "近 7 天分成七段连续的 24 小时，取最强一段，再加其余六段得分之和的 1/6。"}</p>
            <p>右侧是综合分换算的热度，满分 100。各平台的最高名次未必出现在同一时刻。</p>
          </>
        ) : (
          <p>同一件事在不同平台的分相加，同一平台的几个榜只取最好的一个；三个平台同时第一记为 100。出现的平台越多，排得越靠前。</p>
        )}
        {!range && sample && places.length > 0 && (
          <p className={styles.example}>
            例：<b>{title.length > 22 ? `${title.slice(0, 22)}…` : title}</b>
            <br />
            {places.map((place, index) => (
              <span key={place.feed.slug}>
                {index > 0 && "，"}
                {placeOf(place.member, place.feed, feeds)} 得 <code className="tnum">{place.member.score.toFixed(3)}</code>
              </span>
            ))}
            {places.length > 1 && (
              <>
                ，合计 <code className="tnum">{sample.score.toFixed(3)}</code>
              </>
            )}
            ，换算成热度 <b className="tnum">{sample.heat}</b>。
          </p>
        )}
      </div>
    </div>
  );
}
