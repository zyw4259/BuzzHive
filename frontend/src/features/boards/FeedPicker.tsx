import type { FeedStatus } from "@/api/client";
import { Icon } from "@/ui/Icon";
import { Segmented } from "@/ui/Segmented";

import styles from "./FeedBoard.module.css";

interface FeedPickerProps {
  source: string;
  feeds: readonly Pick<FeedStatus, "slug" | "name" | "section">[];
  value: string;
  onChange: (slug: string) => void;
}

export function FeedPicker({ source, feeds, value, onChange }: FeedPickerProps) {
  if (feeds.length < 2) return null;
  if (feeds.some((feed) => feed.section)) {
    return (
      <label className={styles.section}>
        板块
        <select
          aria-label={`${source} 板块`}
          value={value}
          onChange={(event) => { onChange(event.target.value); }}
        >
          {feeds.map((feed) => (
            <option key={feed.slug} value={feed.slug}>{feed.section ?? "全站"}</option>
          ))}
        </select>
        <Icon name="down" size={14} />
      </label>
    );
  }
  return (
    <Segmented
      size="sm"
      label={`${source}的榜单`}
      options={feeds.map((item) => ({ value: item.slug, label: item.name.split(" ").at(-1) ?? item.name }))}
      value={value}
      onChange={onChange}
    />
  );
}
