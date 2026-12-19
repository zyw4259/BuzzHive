# BuzzHive 开发与维护

BuzzHive 是一个模块化单体。API 和 worker 运行同一套 Python 包，使用同一个 PostgreSQL。React 应用由 API 提供静态文件，也可以在开发时单独运行。抓取、查询和报告生成各有独立的模块与测试。

## 从哪里开始改

下表中的后端路径相对 `backend/src/buzzhive/`，前端路径相对 `frontend/src/`。

| 要改的功能 | 实现入口 | 重点测试 |
|---|---|---|
| 新平台、抓取、调度 | `ingestion/module.py`、`ingestion/adapters/sources/`、`entrypoints/worker.py` | `test_source_adapters.py`、`test_pipeline.py` |
| 去重、入库、重试 | `content/application/ingest_entries.py`、`content/adapters/persistence/repositories.py`、`platform/outbox.py` | `test_board_storage.py`、`test_runtime.py` |
| 实时榜、回看、时间线 | `content/adapters/persistence/boards.py`、`content/domain/stories.py` | `test_pipeline.py`、`test_stories.py` |
| 滚动榜与报告取材 | `content/adapters/persistence/windows.py`、`content/application/window_stories.py` | `test_window_stories.py`、`test_editions.py` |
| 报告、模型、PDF | `editorial/module.py`、`editorial/application/`、`editorial/adapters/report/` | `test_editions.py`、`test_report_renderer.py` |
| HTTP 请求、响应与流式进度 | `entrypoints/api.py`、`entrypoints/http/` | `make check-api`、`test_editions.py` |
| 页面导航、查询和缓存 | `router.tsx`、`api/`、`features/boards/useBoardData.ts` | `http.test.ts`、`queries.test.ts`、`useBoardData.test.tsx` |
| 报告面板、后台提醒 | `features/report/useReportPanel.ts`、`jobs.tsx`、`progress.ts` | `ReportButton.test.tsx`、`progress.test.ts` |

## 进程与依赖

```mermaid
flowchart LR
  UI[浏览器] -->|JSON / SSE / PDF| API[FastAPI]
  API --> F[采集 ingestion]
  API --> B[榜单 content]
  API --> R[报告 editorial]
  W[worker] --> F
  W --> R
  F -->|抓取记录与事件| PG[(PostgreSQL)]
  PG -->|FeedFetched| D[发件箱中继]
  D -->|同事务入库| B
  B -->|快照与条目| PG
  R -->|窗口查询| B
  R -->|任务、进度与 PDF| PG
```

`entrypoints/bootstrap.py` 按进程管理资源。各模块的 `module.py` 组装自己的服务。HTTP 路由通过 `entrypoints/http/deps.py` 请求所需服务。`Container` 只关闭自己创建的引擎和客户端，测试注入的资源仍由测试负责。命令行列目录、预览、录制可以独立于数据库运行。

- `ingestion` 管理平台适配器、抓取记录、退避和熔断。外部请求在数据库事务外执行。
- `content` 处理成功抓取事件并提供榜单。榜单读查询可以连接 `feeds`、`sources` 和 `fetch_runs`，因此这些表的字段变化也要跑榜单集成测试。
- `editorial` 通过 `content/facade.py` 取得窗口内的素材。`application/progress.py` 负责进度和续租，`application/run_edition.py` 负责生成流程。模型连接和 PDF 排版器在第一次执行报告任务时建立。

## 修改时要保持的行为

**写入和投递。** 抓取状态、抓取记录和事件同事务提交。中继锁定一条到期事件，使用一条连接完成去重登记、条目更新、快照写入、后续事件登记和投递确认。处理失败回滚到保存点，然后记录错误和重试时间。新事件类型需在 `Container.relay` 显式登记。映射为 `None` 表示保留事件记录并确认，未知类型留待重试。本地处理器只做数据库工作，避免在持锁期间等待外部服务。

**时间与排名。** `/wall` 和实时 `/stories` 各用一条 SQL 读取整面榜单。每个 Feed 独立限条数，空榜通过抓取记录定位。窗口取材遵循左闭右开区间。多次观测同一快照时，先算各次有效期，再批量读取对应位次。聚合会保留时间间隙。标题指纹采用有界缓存，排序和领域筛选仍按查询计算。全网滚动榜按跨度在进程内缓存最多 30 秒。

**报告和额度。** 读取报架不会触发模型调用。生成请求在短事务内检查同一期的活跃版本、全局 24 小时额度和修订号。事务结束后执行器领取任务。API 默认也运行执行器，分开部署时可设置 `BUZZHIVE_EDITION_RUNNER=false`，由 worker 负责生成。多进程共用队列，每个进程的并发上限单独计算。

**浏览器状态。** `at`、`range`、`cat`、`sort` 保存在 URL。回看时暂停滚动排名，返回现在时恢复所选范围。页面头部和列表共享当前查询批次。报告任务跟随应用外壳，面板关闭和路由切换都可以继续跟踪。进度以服务端序号为准，推送中断时回退到轮询。

## 升级现有数据库

迁移 `0005` 在 `fetch_runs` 上增加两个使用 `feed_id` 和 `finished_at` 的部分索引。`ix_fetch_runs_empty` 定位空榜，`ix_fetch_runs_observations` 支持滚动窗口内未变化和空榜的观测。迁移保留全部数据及原表结构。常规建索引会等待并阻塞该表的写入，大库建议在低峰期暂停抓取并预留磁盘空间。

在核对 `BUZZHIVE_DATABASE_URL` 指向目标环境后，从仓库根目录运行以下命令。

```bash
make -C backend migrate
(cd backend && uv run alembic current && uv run alembic check)
```

升级完重启 API 和 worker，确认 `/healthz` 正常，然后通过 `/api/v1/feeds` 和 `/api/v1/stories` 验证数据库读取。`/healthz` 仅用于进程存活检查。从 `0005` 回退至 `0004` 可在 `backend/` 运行 `uv run alembic downgrade 0004`，只删除这两个索引。

## 提交前验证

```bash
make check-api               # 只读比对 FastAPI 输出、OpenAPI 快照和前端类型
make api-types               # 有意修改 HTTP 合同时重新生成快照和类型
make -C backend test-fast    # 单元与录像契约测试
make check                   # 含依赖规则、类型、测试与生产构建
```

数据库集成测试默认使用 Testcontainers 创建临时 PostgreSQL。Docker 不可用时请检查 pytest 是否报告跳过。`BUZZHIVE_TEST_DATABASE_URL` 只可指向专用测试库，夹具会清空其中的业务表。测试强制关闭真实模型密钥，模型交互使用脚本或离线模板。
