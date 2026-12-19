import { formatClock } from "@/lib/format";
import { useNow } from "@/lib/hooks";
import { formatElapsed, formatSize, writerName } from "@/lib/report";
import { Button, LinkButton } from "@/ui/Button";

import type { ReportJob } from "./jobs";
import styles from "./ReportPanel.module.css";
import { Steps } from "./Steps";
import type { Issue } from "./useReportPanel";

/** 正在生成：六步的进度，模型写出标题之后把标题显示出来。 */
export function Working({ job }: { job: ReportJob }) {
  const now = useNow(1000);
  const headline = job.progress?.preview?.headline ?? "";
  return (
    <div className={styles.working}>
      <div className={styles.status}>
        <b>正在生成{job.title}</b>
        <span className="tnum" aria-label="已用时间">
          {formatElapsed(now - job.startedAt)}
        </span>
      </div>
      <Steps progress={job.progress} />
      {job.progress?.note && <p className={styles.note}>{job.progress.note}</p>}
      {headline !== "" && (
        <p className={styles.screen}>
          <span>标题</span>
          {headline}
        </p>
      )}
      <p className={styles.note}>可以关掉这个面板去看别的，写好了会提醒你。</p>
    </div>
  );
}

interface ReadyProps {
  issue: Issue;
  projects: boolean;
  title: string;
  unit: string;
  /** 配了模型，这一版却是按规则生成的：模型当时没有用上 */
  fellBack: boolean;
  busy: boolean;
  error: string | null;
  onAgain: () => void;
}

/** 已经有一份报告：第一页的缩略图、标题、几页多大，打开或下载。 */
export function Ready({
  issue,
  projects,
  title,
  unit,
  fellBack,
  busy,
  error,
  onAgain,
}: ReadyProps) {
  const report = issue.report;
  if (!report) return null;
  return (
    <div className={styles.ready}>
      <div className={styles.sheet}>
        <a
          className={styles.cover}
          href={report.url}
          target="_blank"
          rel="noreferrer"
          aria-label={`打开${title}`}
        >
          <img
            src={report.cover_url}
            alt=""
            width={96}
            height={136}
            decoding="async"
          />
        </a>
        <div className={styles.info}>
          <p className={styles.kicker}>
            {title} · 第 {issue.revision} 版
            {!issue.final && <span className={styles.draft}>未定稿</span>}
          </p>
          <p className={styles.headline}>{issue.headline}</p>
          <p className={`${styles.meta ?? ""} tnum`}>
            {report.pages} 页 · {formatSize(report.size)}
            <br />
            {writerName(issue)}
            {issue.finished_at
              ? ` · ${formatClock(Date.parse(issue.finished_at))} 生成`
              : ""}
          </p>
        </div>
      </div>
      {fellBack && (
        <p className={styles.fallback}>
          <b>这一版没有用上模型</b>
          {projects
            ? "，保留榜单提供的仓库简介原文。原因写在报告第一页。"
            : "，是按规则生成的简版，只列出最热的事，没有归纳。原因写在报告第一页。"}
        </p>
      )}
      <div className={styles.actions}>
        <LinkButton
          variant="solid"
          icon="external"
          href={report.url}
          target="_blank"
          rel="noreferrer"
        >
          打开报告
        </LinkButton>
        <LinkButton icon="download" href={report.download_url} download>
          下载 PDF
        </LinkButton>
      </div>
      <div className={styles.again}>
        <Button
          variant="ghost"
          size="sm"
          icon="refresh"
          busy={busy}
          onClick={onAgain}
        >
          重新生成
        </Button>
        <span>
          {error ??
            (issue.final
              ? `会成为第 ${issue.revision + 1} 版`
              : `这一${unit}还没过完，可以再生成一版`)}
        </span>
      </div>
    </div>
  );
}
