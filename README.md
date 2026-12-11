# BuzzHive

把各平台的热榜汇总在一处，并且能把时间拨回去看。

目前从 15 个数据源（综合、技术、金融）定时抓取 16 个榜单，去重入库，每次变化存一份快照。网页上可以并排看全部榜单、拖动时间线回看任一时刻、搜索收录过的标题。不接入大模型。

设计与实现状态见 [docs/DESIGN.md](docs/DESIGN.md)，其中第 18 节是当前进度。

## 快速开始

需要 [uv](https://docs.astral.sh/uv/)、Node.js 22 以上和 Docker。在仓库根目录：

```bash
make install     # 安装后端与前端的依赖
make db          # 启动开发数据库并建表
make worker      # 开始采集。常驻运行，占一个终端
```

另开一个终端：

```bash
make web         # 构建网页并启动
```

然后打开 <http://127.0.0.1:8787>。第一轮采集大约需要半分钟，页面会自己更新。

## 页面

| 页面 | 能做什么 |
|---|---|
| 热榜 | 全部榜单并排。拖动上方的时间线回看任一时刻，网址随之变化，可以直接发给别人 |
| 榜单详情 | 点榜单名进入。完整的 50 条，带摘要和平台指标；「上一份 / 下一份」逐份快照翻看 |
| 数据源 | 每个榜单抓得怎么样，最近的抓取记录，手动抓一次 |
| 搜索 | 按 `⌘K`（或 `Ctrl K`、`/`）。按名字找榜单，或按文字找收录过的条目 |

## 开发

```bash
make dev-api     # 接口，8787 端口
make dev-web     # 网页开发服务器，http://127.0.0.1:5173，保存即生效
make check       # 后端与前端的全部检查
make api-types   # 后端接口改动后，重新生成前端用的类型
make help        # 列出全部命令
```

目录结构：

```
backend/    采集、入库、接口（Python）。命令行见 uv run buzzhive --help
frontend/   网页（React + TypeScript）
deploy/     开发数据库的 Compose 文件
docs/       设计文档
```

不想装数据库，也可以只看抓取结果（在 `backend/` 目录下）：

```bash
uv run buzzhive sources                        # 有哪些数据源
uv run buzzhive preview github-trending-daily  # 直接抓一次并打印
```

离线或演示时设置 `BUZZHIVE_HTTP_MODE=replay`，抓取改为回放录制好的样本，不访问网络。

## 新增数据源

结构规整的 JSON 接口或 RSS，只需在 `backend/src/buzzhive/ingestion/adapters/sources/catalog.yaml` 里加一段配置。需要特殊处理的，在同目录下新增一个模块，用 `@register("名字")` 注册适配器。两种方式都不需要改动已有代码，网页上也会自动出现这个榜单。

加完后在 `backend/` 下运行 `uv run buzzhive record <feed>` 录制样本，契约测试会自动覆盖它。
