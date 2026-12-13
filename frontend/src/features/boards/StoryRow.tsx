import { useId } from "react";

import type { Board, Story } from "@/api/client";
import { labelOf, movementOf } from "@/lib/board";
import { formatSpan, safeHref } from "@/lib/format";
import { type FeedIndex, perSource, placeOf } from "@/lib/stories";
import { HeatGauge } from "@/ui/HeatGauge";
import { Icon } from "@/ui/Icon";
import { PlatformIcon, PlatformStack } from "@/ui/PlatformIcon";

import { badgeStyles, LabelBadge, MovePill, RankBadge } from "./Badges";
import styles from "./StoryRow.module.css";

interface StoryRowProps {
  story: Story;
  /** 在主榜上的名次，从 1 开始 */
  position: number;
  feeds: FeedIndex;
  /** 各榜单此刻的快照信息，用来判断「新上榜」；还没取到时为空 */
  boards: ReadonlyMap<string, Board>;
  open: boolean;
  onToggle: () => void;
}

/**
 * 主榜上的一件事：标题、它在哪几个平台上、位次变化、跨平台热度。
 * 只在一个平台上的，整行就是原文链接；在几个平台上的，点开能看到各平台的原标题。
 */
export function StoryRow({ story, position, feeds, boards, open, onToggle }: StoryRowProps) {
  const id = useId();
  const places = perSource(story, feeds);
  const lead = places[0];
  if (!lead) return null;

  const multi = places.length > 1;
  const label = labelOf(lead.member.extra);
  const rolling = story.hours != null;
  const board = rolling ? undefined : boards.get(lead.feed.slug);
  const movement = board && lead.feed.kind === "ranking" ? movementOf(lead.member, board) : null;
  const where = places.map((place) => placeOf(place.member, place.feed, feeds, rolling)).join("，");
  const detail = rolling ? `综合分 ${story.score.toFixed(4)}，峰值热度 ${String(story.peak_heat)}` : places
    .map((place) => `${placeOf(place.member, place.feed, feeds)} 得 ${place.member.score.toFixed(3)}`)
    .join("，");

  const body = (
    <>
      <RankBadge rank={position} top={position <= 3} />
      <span className={styles.body}>
        <span className={styles.title}>
          {lead.member.title}
          {label && <LabelBadge label={label} />}
        </span>
        <span className={styles.meta}>
          <span className={styles.where}>
            <PlatformStack
              platforms={places.map((place) => ({ source: place.feed.source_slug, name: place.feed.source_name }))}
            />
            {where}
          </span>
          <MovePill movement={movement} />
          {story.hours != null && story.hours > 0 && <span>在榜 {formatSpan(story.hours * 3_600_000)}</span>}
          {multi && (
            <span className={`${badgeStyles.pill ?? ""} ${styles.cross ?? ""}`} data-kind="cross">
              {places.length} 个平台
              <Icon name="down" size={12} />
            </span>
          )}
        </span>
      </span>
      <HeatGauge value={story.heat} ratio={story.heat / 100} title={`热度 ${String(story.heat)}：${detail}`} />
    </>
  );

  if (!multi) {
    return (
      <a className={styles.row} href={safeHref(lead.member.url)} target="_blank" rel="noreferrer" data-surface>
        {body}
      </a>
    );
  }

  return (
    <div className={styles.story} data-open={open}>
      <button
        type="button"
        className={styles.row}
        aria-expanded={open}
        aria-controls={id}
        onClick={onToggle}
        data-surface
      >
        {body}
      </button>
      <div className={styles.more} id={id} inert={!open}>
        <div className={styles.clip}>
          <ul className={styles.versions} aria-label="各平台的原标题">
            {story.members.map((member) => {
              const feed = feeds.get(member.feed_slug);
              if (!feed) return null;
              return (
                <li key={`${member.feed_slug}-${member.item_id}`}>
                  <a className={styles.version} href={safeHref(member.url)} target="_blank" rel="noreferrer">
                    <PlatformIcon source={feed.source_slug} name={feed.source_name} size={22} />
                    <span className={styles.place}>{placeOf(member, feed, feeds, rolling)}</span>
                    <span className={styles.original}>{member.title}</span>
                    <Icon name="external" size={14} />
                  </a>
                </li>
              );
            })}
          </ul>
        </div>
      </div>
    </div>
  );
}
