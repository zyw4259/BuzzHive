import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useEffect, useRef, useState } from "react";

import {
  api,
  type EditionBrief,
  type EditionKind,
  type ShelfSlot,
} from "@/api/client";
import { editorialQuery, recentEditionsQuery, shelfQuery } from "@/api/queries";
import { formatClock } from "@/lib/format";
import { useNow } from "@/lib/hooks";
import {
  formatElapsed,
  formatSize,
  KINDS,
  periodDigits,
  periodName,
  periodNearness,
  reportTitle,
  type ScopeChoice,
  scopeKey,
  scopeName,
  slotAt,
  viewOf,
  writerName,
} from "@/lib/report";
import { Button, LinkButton } from "@/ui/Button";
import { Icon } from "@/ui/Icon";
import { PlatformIcon } from "@/ui/PlatformIcon";
import { Segmented } from "@/ui/Segmented";
import { Skeleton } from "@/ui/Skeleton";

import { type ReportJob, useReportJobs } from "./jobs";
import styles from "./ReportPanel.module.css";
import { Steps } from "./Steps";

interface ReportPanelProps {
  scope: ScopeChoice;
  sourceName?: string | undefined;
  initialKind: EditionKind;
  /** 正在看的时刻；null 表示现在 */
  moment: number | null;
  open: boolean;
  onClose: () => void;
}

/** 面板上要用到的「一版」：报架上的摘要，或者刚生成完的那一版，取它们共有的几项。 */
type Issue = Pick<
  EditionBrief,
  | "id"
  | "status"
  | "revision"
  | "final"
  | "headline"
  | "writer"
  | "model"
  | "report"
  | "finished_at"
>;

/**
 * 「解读报告」面板。上半是要解读什么（范围跟着正在看的榜，档期跟着正在看的时刻，可以改），
 * 下半随这一期的状态变：还没生成过、正在生成、已经有一份报告、上一次没有生成出来。
 */
export function ReportPanel({
  scope,
  sourceName,
  initialKind,
  moment,
  open,
  onClose,
}: ReportPanelProps) {
  const key = scopeKey(scope);
  const projects = scope.src === "github";
  const [kind, setKind] = useState<EditionKind>(initialKind);
  // 读者自己翻到的那一期；null 表示跟着正在看的时刻走
  const [picked, setPicked] = useState<string | null>(null);
  const now = useNow();
  const client = useQueryClient();
  const { jobs, track } = useReportJobs();

  const editorial = useQuery({ ...editorialQuery(), enabled: open });
  const shelf = useQuery({ ...shelfQuery(key), enabled: open });
  const recent = useQuery({ ...recentEditionsQuery(), enabled: open });

  const slots: readonly ShelfSlot[] =
    (kind === "daily" ? shelf.data?.daily : shelf.data?.weekly) ?? [];
  const chosen =
    picked === null
      ? -1
      : slots.findIndex((slot) => slot.period.key === picked);
  const index = chosen >= 0 ? chosen : slotAt(slots, moment ?? now);
  const slot = slots[index];
  const periodKey = slot?.period.key;

  const job = jobs.find(
    (other) =>
      other.scope === key && other.kind === kind && other.period === periodKey,
  );
  const working = job !== undefined && job.result === null;
  // 刚生成完的以任务带回来的那一版为准：报架要等下一次取数才更新
  const issue: Issue | null = job?.result
    ? { ...job.result, headline: job.result.content?.headline ?? null }
    : (slot?.edition ?? null);
  const view = working ? "working" : viewOf(slot, issue);

  const request = useMutation({
    mutationFn: (period: string) =>
      api.requestEdition({ kind, period, scope: key }),
    onSuccess: (edition) => {
      track(edition);
      void client.invalidateQueries({ queryKey: ["shelf", key] });
    },
  });

  // 报架上这一期正在生成、而这里还没盯着它（比如刷新过页面）：接着盯
  const orphan =
    !job &&
    (slot?.edition?.status === "queued" || slot?.edition?.status === "running")
      ? slot.edition.id
      : null;
  const adopting = useRef<string | null>(null);
  useEffect(() => {
    if (orphan === null || adopting.current === orphan) return;
    adopting.current = orphan;
    api
      .edition(orphan)
      .then(track)
      .catch(() => {
        adopting.current = null;
      });
  }, [orphan, track]);

  const label = editorial.data?.scopes.find((item) => item.key === key);
  const name = label?.label ?? scopeName(scope, sourceName);
  const title = reportTitle(name, kind);
  const unit = kind === "daily" ? "天" : "周";
  const nearness = slot ? periodNearness(kind, slots.length - 1 - index) : null;

  const step = (delta: number) => {
    const next = slots[index + delta];
    if (!next) return;
    request.reset();
    setPicked(next.period.key);
  };
  const generate = () => {
    if (periodKey !== undefined) request.mutate(periodKey);
  };

  const others = (recent.data ?? [])
    .filter((item) => item.report && item.id !== issue?.id)
    .slice(0, 4);

  return (
    <div className={styles.panel}>
      <header className={styles.top}>
        <div>
          <h3 className={styles.title}>解读报告</h3>
          <p className={styles.about}>
            {projects
              ? "开源报 · 热门项目 Top 10、项目用途与选型对照"
              : "让模型读完这段时间的榜单，排成一份 PDF。"}
          </p>
        </div>
        <button
          type="button"
          className={styles.close}
          aria-label="关闭"
          onClick={onClose}
        >
          <Icon name="close" />
        </button>
      </header>

      <div className={styles.ticket}>
        <div className={styles.scope}>
          {scope.src !== undefined ? (
            <PlatformIcon source={scope.src} name={name} size={34} />
          ) : (
            <span className={styles.glyph} aria-hidden="true">
              <Icon name={scope.cat ? "grid" : "globe"} size={18} />
            </span>
          )}
          <div className={styles.what}>
            <b>{name}</b>
            <span className="tnum">
              {projects
                ? `Trending ${kind === "weekly" ? "周榜" : "日榜"}`
                : label
                  ? label.kind === "source"
                    ? "这一个平台的榜单"
                    : `${label.sources} 个平台的榜单`
                  : "正在看的这张榜"}
            </span>
          </div>
          <Segmented
            size="xs"
            label="日报还是周报"
            options={KINDS}
            value={kind}
            onChange={(next) => {
              request.reset();
              setKind(next);
              setPicked(null);
            }}
          />
        </div>

        <div className={styles.period}>
          <button
            type="button"
            className={styles.turn}
            aria-label={`前一${unit}`}
            disabled={index <= 0}
            onClick={() => {
              step(-1);
            }}
          >
            <Icon name="back" />
          </button>
          <div className={styles.when} aria-live="polite">
            {slot ? (
              <>
                <strong className="tnum">{periodName(slot.period)}</strong>
                {nearness && <span>{nearness}</span>}
              </>
            ) : (
              <Skeleton width="9em" height={16} />
            )}
          </div>
          <button
            type="button"
            className={styles.turn}
            aria-label={`后一${unit}`}
            disabled={index < 0 || index >= slots.length - 1}
            onClick={() => {
              step(1);
            }}
          >
            <Icon name="forward" />
          </button>
        </div>
      </div>

      {shelf.isPending && (
        <div className={styles.loading} role="status" aria-label="正在加载">
          <Skeleton width="70%" />
          <Skeleton width="52%" />
          <Skeleton height={40} />
        </div>
      )}

      {shelf.isError && !shelf.data && (
        <div className={styles.trouble} role="alert">
          <p>{shelf.error.message}</p>
          <Button
            icon="refresh"
            onClick={() => {
              void shelf.refetch();
            }}
          >
            再试一次
          </Button>
        </div>
      )}

      {slot && view === "compose" && (
        <div className={styles.compose}>
          <dl className={styles.facts}>
            <div>
              <dt>素材</dt>
              <dd className="tnum">
                这一{unit}有 <b>{slot.entries.toLocaleString("en-US")}</b>{" "}
                {projects ? "个仓库上榜" : "条在榜"}
                {slot.closed ? "" : `，这一${unit}还没过完，写到现在为止`}
              </dd>
            </div>
            <div>
              <dt>撰写</dt>
              <dd>
                {editorial.data === undefined ? (
                  <Skeleton width="10em" />
                ) : editorial.data.model ? (
                  <>
                    <b>{editorial.data.model}</b>
                    {projects ? "，结合仓库简介和可用的 README 解读" : "，每句话标出依据"}
                  </>
                ) : projects ? (
                  "还没有配置模型，保留仓库简介原文"
                ) : (
                  "还没有配置模型，会按规则生成一份简版"
                )}
              </dd>
            </div>
          </dl>
          <Button
            variant="solid"
            icon="spark"
            className={styles.go}
            busy={request.isPending}
            onClick={generate}
          >
            生成{title}
          </Button>
          {request.isError ? (
            <p className={styles.error} role="alert">
              {request.error.message}
            </p>
          ) : (
            <p className={styles.note}>
              通常一两分钟。可以关掉这个面板，写好了会提醒你。
            </p>
          )}
        </div>
      )}

      {slot && view === "empty" && (
        <div className={styles.blank}>
          <p>这一{unit}没有采集到内容，写不出报告。</p>
          <span>用上面的箭头换一{unit}看看。</span>
        </div>
      )}

      {view === "working" && job && <Working job={job} />}

      {slot && view === "ready" && issue?.report && (
        <Ready
          issue={issue}
          projects={projects}
          title={title}
          unit={unit}
          fellBack={
            issue.writer === "template" && Boolean(editorial.data?.model)
          }
          busy={request.isPending}
          error={request.isError ? request.error.message : null}
          onAgain={generate}
        />
      )}

      {slot && view === "failed" && (
        <div className={styles.trouble} role="alert">
          <p>
            <b>上一次没有生成出来。</b>
            {job?.result?.error ?? ""}
          </p>
          <Button
            variant="solid"
            icon="refresh"
            busy={request.isPending}
            onClick={generate}
          >
            再试一次
          </Button>
          {request.isError && (
            <span className={styles.error}>{request.error.message}</span>
          )}
        </div>
      )}

      {others.length > 0 && (
        <section className={styles.recent} aria-label="最近的报告">
          <h4>最近的报告</h4>
          <ul>
            {others.map((item) => (
              <li key={item.id}>
                <a href={item.report?.url} target="_blank" rel="noreferrer">
                  <span className={styles.name}>
                    {reportTitle(item.scope_label, item.kind)}
                  </span>
                  <span className={`${styles.issue ?? ""} tnum`}>
                    {periodDigits(item.period_key)}
                  </span>
                  <span className={`${styles.pages ?? ""} tnum`}>
                    {item.report?.pages} 页
                  </span>
                  <Icon name="external" size={14} />
                </a>
              </li>
            ))}
          </ul>
        </section>
      )}
    </div>
  );
}

/** 正在生成：六步的进度，模型写出标题之后把标题显示出来。 */
function Working({ job }: { job: ReportJob }) {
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
function Ready({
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
