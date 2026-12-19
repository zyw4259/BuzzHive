import { KINDS, periodDigits, periodName, reportTitle } from "@/lib/report";
import { Button } from "@/ui/Button";
import { Icon } from "@/ui/Icon";
import { PlatformIcon } from "@/ui/PlatformIcon";
import { Segmented } from "@/ui/Segmented";
import { Skeleton } from "@/ui/Skeleton";

import styles from "./ReportPanel.module.css";
import { Ready, Working } from "./ReportResult";
import { type ReportSelection, useReportPanel } from "./useReportPanel";

interface ReportPanelProps extends ReportSelection {
  onClose: () => void;
}

export function ReportPanel(props: ReportPanelProps) {
  const { scope, onClose } = props;
  const projects = scope.src === "github";
  const {
    editorial, shelf, label, name, title, kind, chooseKind, index, slots, slot, unit, nearness,
    step, view, issue, job, request, recovery, generate, others,
  } = useReportPanel(props);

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
            onChange={chooseKind}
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
      {view === "working" && !job && (
        recovery.isError ? (
          <div className={styles.trouble} role="alert">
            <p>暂时无法获取报告进度，任务仍可能在后台运行。</p>
            <Button icon="refresh" onClick={() => { void recovery.refetch(); }}>重新连接</Button>
          </div>
        ) : (
          <p className={styles.loading} role="status">正在恢复进度…</p>
        )
      )}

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
