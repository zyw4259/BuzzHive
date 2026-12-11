# BuzzHive 资讯聚合与智能推送系统 — 系统设计说明书

| 项 | 内容 |
|---|---|
| 版本 | v0.3 |
| 日期 | 2026-12-12 |
| 状态 | 采集链路与网页（热榜、榜单详情、数据源）已实现并通过测试，见第 18 节。其余部分是设计，尚未编码 |
| 当前范围 | **只做资讯采集，不接入大模型。** 摘要、综述、语义向量等依赖模型的能力一律不实现；文中只在 6.5 节说明将来可以接在哪里 |

**章节**：1 概述 · 2 需求 · 3 设计原则与关键决策 · 4 总体架构 · 5 领域模型 · 6 核心机制 · 7 数据设计 · 8 接口与前端 · 9 可靠性 · 10 安全与合规 · 11 可观测性 · 12 技术选型 · 13 测试 · 14 部署与工程化 · 15 数据源清单（实测）· 16 迭代计划与风险 · 17 待确认事项 · 18 实现状态 · 附录 设计模式对照

---

## 1. 概述

### 1.1 问题与回答

| 痛点 | 根因 | BuzzHive 的回答 |
|---|---|---|
| 信息分散，要逐个平台去看 | 各平台互不相通，没有统一入口 | 多源采集，统一成一种数据模型，一个入口阅读 |
| 没有重点，不知道什么重要 | 各平台热度值不可比；同一件事在多个平台重复出现 | 跨平台事件聚合 + 统一热度评分 |
| 变化快，昨天和本周的内容难回看 | 热榜是瞬时状态，平台自己不保留历史 | 榜单快照 + 不可变的日报、周报归档（「时光机」），可按时间检索 |
| 关注特定领域要每天手动搜 | 没有持续生效的个人规则 | 主题频道 + 关键词规则 + 定时或实时推送到用户常用的渠道 |

### 1.2 定位

BuzzHive 是一个可扩展的资讯聚合与推送平台：把分散在各平台的热点统一采集、去重聚合、评分排序，再按每个用户的订阅规则定时或实时送达。

名字的隐喻与数据流一致：采集器是蜜蜂，数据源是花，蜂巢负责加工，产出的蜂蜜是简报。

同类开源项目大致分三类：源适配层（如 RSSHub，只解决「取」）、热榜阅读器（如 newsnow，只看当下）、热榜加关键词推送脚本（如 TrendRadar）。BuzzHive 在它们之上多做四件事：**事件级聚合**（同一件事只出现一次）、**跨平台重要性排序**、**历史回看**、**规则化的个人订阅**。

### 1.3 目标与非目标

**目标**
- 三类读者开箱可用：金融、技术、综合热点各有预置主题。
- 新增数据源、推送渠道的成本极低，且不改动核心代码。
- 任何外部依赖（数据源、推送通道）失效时，系统其余部分照常工作。
- 架构规范到可以逐层讲清楚：每个模块的职责、依赖方向、失败时的行为都有明确答案。

**非目标**
- 不做全文转载与存档：只保存标题、链接、平台提供的摘要与指标，阅读正文跳转原站。
- 不绕过登录、付费墙或反爬机制。
- 不做原生移动端、评论社交、付费与多租户。

### 1.4 统一语言（术语表）

代码、数据库、界面、文档统一使用以下词汇。

| 术语 | 英文 | 含义 |
|---|---|---|
| 数据源 | Source | 一个平台，如微博、GitHub |
| 订阅源 | Feed | 数据源下一个可抓取的列表。榜单型（ranking）有位次；流型（stream）按时间排列 |
| 条目 | Item | Feed 中的一条原始内容：热搜词、文章、代码仓库、帖子、快讯 |
| 事件 | Story | 讲同一件事的若干条目的聚合，可跨平台 |
| 榜单快照 | RankSnapshot | 某榜单在某一时刻的完整位次记录 |
| 主题 | Topic | 面向一类读者的内容频道（金融、技术、综合、自定义），由若干 Feed 加权组成 |
| 刊期 | Edition | 某主题某一档期（晨报、晚报、周报）的公共简报。发布后不可变 |
| 订阅 | Subscription | 用户的一条规则：要什么内容、何时发、发到哪里 |
| 简报 | Digest | 一次订阅触发后生成的个人化内容 |
| 渠道 | Channel | 用户的一个推送终点：邮箱、飞书机器人、Telegram 等 |
| 投递 | Delivery | 一份简报发往一个渠道的发送记录 |

---

## 2. 需求

### 2.1 角色

| 角色 | 典型诉求 |
|---|---|
| 投资者、金融从业者 | 开盘前看到隔夜要闻；关注的公司或关键词出现时立刻知道 |
| 开发者 | 每天的 GitHub Trending 前十及其说明；技术社区热帖；本周值得看的项目 |
| 大众读者 | 今天各平台都在讨论什么；昨天、上周错过了什么 |
| 管理员 | 哪个数据源坏了；抓取有没有积压 |
| AI 助手（可选） | 通过 MCP 工具查询热榜、事件、刊期 |

### 2.2 功能需求

优先级采用 MoSCoW 法：Must 必须有，Should 应该有，Could 有余力再做，Won't 本期不做。

| 编号 | 需求 | 优先级 |
|---|---|---|
| FR-01 | 多源采集：以插件方式接入数据源，支持榜单型与流型 Feed，按各自周期自动抓取 | Must |
| FR-02 | 首批数据源覆盖金融、技术、综合三个领域，不少于 10 个（清单见第 15 节） | Must |
| FR-03 | 热榜墙：按 Feed 展示当前榜单及位次变化，自动刷新 | Must |
| FR-04 | 时光机：查看任一榜单在过去任一时刻的样子；按日期回看日报、周报 | Must |
| FR-05 | 去重：同一数据源内的重复、近重复条目合并 | Must |
| FR-06 | 事件聚合：不同平台讲同一件事的条目聚成一个事件 | Should |
| FR-07 | 统一热度：跨平台可比的事件热度评分与排序 | Should |
| FR-08 | 条目说明：展示平台自带的摘要与指标；GitHub 仓库附项目描述、语言、star 数 | Must |
| FR-09 | 主题与刊期：预置金融、技术、综合三个主题；按档期自动生成晨报、晚报、周报 | Must |
| FR-10 | 订阅：选择主题、数据源、关键词（包含与排除）、条数、发送时间与时区 | Must |
| FR-11 | 推送渠道：邮件、群机器人 Webhook（飞书、钉钉、企业微信）；渠道须先验证 | Must |
| FR-12 | 更多渠道：Telegram、个人 RSS 输出 | Should |
| FR-13 | 实时提醒：关键词命中或事件热度越线时即时推送，带去抖、每日上限、免打扰时段 | Should |
| FR-14 | 检索：按关键词检索事件，可限定时间范围、主题、来源 | Should |
| FR-15 | 账号：注册、登录、个人设置（时区、语言） | Must |
| FR-16 | 运维后台：数据源健康度、手动触发抓取、抓取与投递记录 | Must |
| FR-17 | 阅读状态：已读、收藏、不感兴趣，并据此做兴趣加权 | Could |
| FR-18 | MCP Server：AI 助手以工具方式查询热榜、事件、刊期 | Could |
| FR-19 | 用户自助添加 RSS 源 | Could |
| — | AI 解读（模型生成的摘要、「为什么重要」、综述、译述）、语义检索 | 暂缓 |
| — | 原生移动端、评论社交、全文存档、付费与多租户 | Won't |

### 2.3 非功能需求

每条都写成可验证的指标，并指明由哪个机制保证。

| 质量属性 | 场景与指标 | 实现机制（章节） |
|---|---|---|
| 时效性 | 榜单型 Feed 从平台更新到本系统可见，P95 ≤ 15 分钟 | 分级抓取周期、自适应调度（6.1） |
| 故障隔离 | 任一数据源持续失败时，其余数据源的成功率与延迟不受影响 | 每源独立任务、并发舱壁、熔断（6.1、9） |
| 准时性 | 定时简报在设定时间 ±5 分钟内发出的比例 ≥ 99%；调度进程重启后补发错过的触发 | 到期表轮询、错过触发的宽限策略（6.8） |
| 不重不漏 | 同一份简报对同一渠道至多送达一次；可重试错误至多重试 5 次 | 幂等键、Outbox、幂等消费者（6.9、9） |
| 可扩展性 | 新增数据源：只新增 1 个文件或 1 段 YAML，核心代码零改动。新增渠道：1 个类 | 端口与适配器、注册表（4.5、6.1） |
| 性能 | 热榜与刊期查询 P95 < 200 ms；检索 P95 < 800 ms（单机） | 索引设计、HTTP 缓存（7） |
| 成本 | 不依赖任何按量计费的外部服务即可完整运行 | 全部功能基于规则与统计，不调用模型 |
| 可维护性 | 领域层单测覆盖率 ≥ 90%；分层依赖规则在 CI 中自动检查 | 六边形分层、import-linter（4.5、13） |
| 可追溯性 | 任一条简报内容可追溯到：选了哪些事件、来自哪些条目、哪次抓取 | 溯源字段、trace_id 贯穿（11） |
| 安全 | 渠道凭据加密存储；用户提供的 URL 不能被用来探测内网 | AES-GCM、SSRF 防护（10） |
| 可部署性 | 一条命令启动全部组件 | Docker Compose（14） |

### 2.4 容量估算

选型以数字为依据，而不是以「显得高级」为依据。

| 量 | 估算 | 依据 |
|---|---|---|
| Feed 数 | 约 30 | 15 个数据源，部分有多个榜单 |
| 抓取次数 | 约 3,000 次/天 | 热榜 10 分钟一次，快讯 5 分钟，慢榜 30–60 分钟 |
| 新条目 | 3,000–5,000 条/天 | 榜单每天换榜数次，加上快讯流 |
| 榜单快照行 | 约 8 万行/天，约 2,800 万行/年 | 榜单型 Feed × 约 40 条 × 抓取次数；内容没变则不写 |
| 事件 | 1,500–3,000 个/天 | 多数条目各自成为一个事件，少数被归并 |
| 用户与投递 | 课程规模：用户 ≤ 100，投递 ≤ 1,000 次/天 | — |

**结论**：这是万级日数据量、个位数 QPS 的系统。单个 PostgreSQL 实例加一个工作进程就有两个数量级的余量；Kafka、Elasticsearch、Kubernetes 在这个规模下只带来成本。演进路线见 3.2 中的「放弃的方案」。

---

## 3. 设计原则与关键决策

### 3.1 设计原则

1. **领域居中，技术在外。** 去重、聚合、评分、规则匹配这些业务规则写成不依赖任何框架的纯代码；数据库、HTTP、消息通道都是可替换的适配器。
2. **变化点全部插件化。** 数据源、推送渠道、渲染格式这三处最常变，新增都不需要改核心。
3. **够用的最简基础设施。** 一个 PostgreSQL 同时承担业务库、调度的到期表、事件发件箱、全文检索。每省掉一个组件，就少一类故障和一份运维。
4. **假定外部依赖都会失败。** 数据源会改版，网络会超时，Webhook 会失效。每一处都有隔离、重试、熔断、降级四道防线中适用的那几道。
5. **至少一次投递 + 幂等处理 = 恰好一次的效果。** 不追求分布式事务，靠唯一约束和幂等键保证重复执行无害。
6. **不依赖大模型。** 当前版本不接入任何模型，采集、去重、排序、简报全部由规则与统计完成。将来若要加模型能力，只是在已有流程上多挂一个可选步骤，拿掉它系统照常工作。
7. **架构规则可执行。** 分层依赖与模块边界由 CI 里的工具检查，不只写在文档里。

### 3.2 关键决策一览

| # | 决策点 | 选择 | 理由 | 放弃的方案及原因 |
|---|---|---|---|---|
| D1 | 架构风格 | 模块化单体 + 六边形架构 + 事件驱动管线 | 边界清晰、可独立测试，又没有分布式系统的部署与一致性成本。模块边界就是将来拆服务的切分线 | 微服务：规模不匹配，演示与调试困难。传统三层：业务逻辑与框架耦合，难以插件化 |
| D2 | 存储与调度 | PostgreSQL 一库：关系 + JSONB + 全文，兼作调度的到期表与事件发件箱 | 调度状态、事件与业务数据同库，状态可直接用 SQL 观察；少一个有状态组件 | Redis + Celery：多一个组件，且 Celery 对 asyncio 支持弱。Kafka：日数据量万级，用不上。规模到每秒千级任务时再把队列换成 Redis 或 NATS，端口不变 |
| D3 | 模块间通信 | 领域事件 + 事务性 Outbox | 业务写入与事件登记在同一事务里，进程崩溃不丢事件 | 提交后再入队：两步之间崩溃就丢。模块间同步直调：耦合，且一处失败拖垮整条链 |
| D4 | 调度 | 到期表 + 定时 tick（默认 30 秒） | 抓取周期与发送时间是数据，可在界面修改、可按用户时区；进程重启后自然补偿 | 代码里写死 cron：改周期要发版。进程内定时器：重启即丢 |
| D5 | 重要性排序 | 倒数排名融合（RRF）+ 时间衰减 | 各平台热度值量纲不同，位次才可比；RRF 不需要训练数据 | 直接比较平台热度值：量纲不同。学习排序：没有标注数据 |
| D6 | 事件聚合 | URL 与标题 SimHash 两级规则判定 | 规则不需要任何模型，成本为零，每一次归并都能说出原因 | 只合并标题完全相同的条目：各平台措辞略有差别，召回太低。语义向量：需要引入并运维一个模型，本期不做 |
| D7 | AI 解读 | 暂不实现，只保留扩展点（6.5） | 先把采集与聚合做扎实；当前明确不接大模型 | — |
| D8 | 个人化 | 公共刊期每主题只算一次，个人规则在候选池内筛选 | 选稿只算一次，个人简报只是一次过滤，订阅再多也很快；同一主题下每个人看到的重点一致 | 为每条订阅各自从头选稿：重复计算 |
| D9 | 历史回看 | 榜单快照时序表 + 不可变刊期 | 热榜是瞬时状态，不存就没有；不可变保证回看结果稳定 | 只存条目不存位次：无法还原当时的榜单 |
| D10 | 前后端契约 | 后端自动生成 OpenAPI 3.1，前端据此生成类型 | 接口变更在编译期暴露 | 手写接口文档与类型：必然漂移 |

---

## 4. 总体架构

### 4.1 系统上下文

```mermaid
flowchart LR
    reader(["读者<br/>投资者 / 开发者 / 大众"])
    admin(["管理员"])
    agent(["AI 助手<br/>经 MCP 查询"])
    subgraph ext_src["外部数据源"]
        direction TB
        s1["综合热榜<br/>微博 知乎 百度 头条 B站"]
        s2["技术社区<br/>GitHub HN Linux.do CSDN V2EX 掘金 Reddit"]
        s3["金融资讯<br/>Bloomberg 新浪财经 华尔街见闻 东方财富"]
    end
    bh["BuzzHive<br/>采集 · 聚合 · 评分 · 推送"]
    subgraph ext_out["外部服务"]
        direction TB
        push["推送通道<br/>邮件 飞书 钉钉 企业微信 Telegram"]
    end
    ext_src -- "官方 API / RSS / 公开接口" --> bh
    bh -- "简报 提醒" --> push
    push --> reader
    reader -- "阅读 订阅 检索" --> bh
    admin -- "数据源与任务运维" --> bh
    agent -- "MCP 工具调用" --> bh
```

### 4.2 运行时视图

一个代码库，三种进程角色。它们无状态，全部状态在 PostgreSQL 里，因此任何进程都可以随时重启或多开。

```mermaid
flowchart TB
    browser["Web SPA<br/>React + TypeScript"]
    subgraph app["BuzzHive 应用（同一代码库，三种进程角色）"]
        api["api<br/>FastAPI：REST + SSE + MCP"]
        worker["worker<br/>抓取 / 入库管线 / 投递"]
        sched["scheduler<br/>定时 tick：到期的 Feed、刊期、订阅"]
    end
    pg[("PostgreSQL<br/>业务数据 + 到期表 + 发件箱")]
    ext["外部：数据源 / 推送通道"]
    browser -- "HTTPS" --> api
    api --> pg
    sched -- "领取到期项" --> pg
    pg -- "发件箱事件：SKIP LOCKED" --> worker
    worker --> pg
    worker -- "出站 HTTP：限速 重试 熔断" --> ext
    api -. "LISTEN / NOTIFY 驱动 SSE" .-> pg
```

| 进程 | 职责 | 伸缩方式 |
|---|---|---|
| api | 对外接口；只做读查询与轻量写入，重活一律入队 | 多开，前面加反向代理 |
| worker | 执行抓取与事件处理。抓取受每主机限速与每数据源并发上限约束；事件由发件箱中继逐条投递给订阅方 | 多开 |
| scheduler | 时钟。每个 tick 从到期表领取到期项，本身不做业务。当前与 worker 跑在同一个进程里 | 可多开：领取用 `SKIP LOCKED`，不会重复 |

### 4.3 限界上下文

按领域驱动设计划分六个限界上下文。**内容**与**编辑**是核心域，是这个产品区别于同类的地方；采集、订阅、投递是支撑域；身份是通用域。

| 上下文 | 类型 | 职责 | 聚合根 |
|---|---|---|---|
| ingestion 采集 | 支撑域 | 管理数据源与 Feed，按周期抓取，产出原始条目 | Source、Feed、FetchRun |
| content 内容 | **核心域** | 标准化、去重、事件聚合、热度评分、榜单快照 | Item、Story |
| editorial 编辑 | **核心域** | 主题定义；按档期选稿、编排、生成刊期 | Topic、Edition |
| subscription 订阅 | 支撑域 | 订阅规则、调度、把刊期筛成个人简报、实时提醒匹配 | Subscription、Digest |
| delivery 投递 | 支撑域 | 渠道管理与验证、渲染、发送、重试 | Channel、Delivery |
| identity 身份 | 通用域 | 账号、认证、权限 | User |

另有两个不属于任何上下文的包：`shared`（共享内核：实体基类、领域事件基类、时钟、ID）与 `platform`（技术底座：数据库、工作单元、Outbox、配置、日志）。

上下文之间只通过领域事件交互：

```mermaid
flowchart LR
    clock(("时钟"))
    ing["ingestion 采集<br/>Source · Feed · FetchRun"]
    con["content 内容（核心域）<br/>Item · Story · RankSnapshot"]
    edi["editorial 编辑（核心域）<br/>Topic · Edition"]
    sub["subscription 订阅<br/>Subscription · Digest"]
    del["delivery 投递<br/>Channel · Delivery"]
    idn["identity 身份<br/>User"]
    clock -- "到期 Feed" --> ing
    ing -- "FeedFetched" --> con
    con -- "StoryChanged" --> sub
    clock -- "到期档期" --> edi
    con -. "查询：窗口内的事件" .-> edi
    edi -- "EditionPublished" --> sub
    clock -- "到期订阅" --> sub
    sub -- "DigestReady" --> del
    idn -. "用户与权限" .-> sub
    idn -. "用户与权限" .-> del
```

| 领域事件 | 发布方 | 订阅方及其动作 |
|---|---|---|
| FeedFetched | ingestion | content：标准化、去重、写榜单快照 |
| ItemsIngested | content | content：归并到事件、重算热度（下一阶段） |
| StoryChanged | content | subscription：匹配实时提醒。api：经 SSE 广播 |
| EditionPublished | editorial | subscription：为「刊期一出就发」的订阅生成简报 |
| DigestReady | subscription | delivery：建立投递记录并发送 |
| DeliveryDead | delivery | 站内通知：提示用户该渠道已失效 |
| FeedDegraded | ingestion | 向管理员渠道告警 |

### 4.4 分层与依赖规则

每个上下文内部都是六边形结构：领域在最里面，用例围绕领域，适配器在最外面并实现用例定义的端口。

```mermaid
flowchart LR
    subgraph inbound["入站适配器（entrypoints）"]
        rest["REST / SSE"]
        jobs["任务处理器"]
        cli["CLI"]
        mcp["MCP Server"]
    end
    subgraph core["限界上下文内部"]
        appl["application<br/>用例 + 端口接口"]
        dom["domain<br/>实体 · 值对象 · 领域服务 · 领域事件"]
        appl --> dom
    end
    subgraph outbound["出站适配器（adapters）"]
        repo["仓储：SQLAlchemy"]
        srcs["数据源插件"]
        noti["通知器 / 渲染器"]
        queue["Outbox 中继"]
    end
    inbound --> appl
    outbound -. "实现端口（依赖倒置）" .-> appl
```

四条规则，全部写成 import-linter 契约，在 CI 中强制：

1. `domain` 不得导入 `application`、`adapters`、`entrypoints`、`platform`，也不得导入任何做 I/O 的第三方库（sqlalchemy、httpx、fastapi 等）。
2. `application` 不得导入 `adapters` 与 `entrypoints`。它只认识自己定义的端口（`typing.Protocol`）。
3. 上下文之间只能导入对方的事件定义（`<上下文>/events.py`），不得触碰对方的 `domain`、`application` 与 `adapters`。将来需要同步查询时，再为被查询方增加公开门面。
4. 只有组合根（`entrypoints/bootstrap.py`）能同时看见端口与适配器，由它完成依赖注入。

**读路径的务实例外**：写操作严格守边界；只读查询（如「事件详情连带刊期信息」）允许查询服务跨上下文读表，避免为了纯洁性把一次 JOIN 拆成多次调用。这是轻量的读写分离（CQRS）。

REST、任务处理器、CLI、MCP 四种入口调用的是同一批用例。这正是六边形架构的价值：加一种入口不需要动业务代码。

### 4.5 代码结构

```
BuzzHive/
├── backend/
│   ├── pyproject.toml               # 依赖、ruff、pyright、import-linter 契约
│   ├── Makefile                     # make check / test / worker / api …
│   ├── src/buzzhive/
│   │   ├── shared/                  # 共享内核：领域事件基类、时钟、ID、基础枚举
│   │   ├── ingestion/               # 采集上下文（已实现）
│   │   │   ├── events.py            # 对外发布的事件：FeedFetched、FeedDegraded
│   │   │   ├── domain/              # Feed、熔断器、调度策略、令牌桶、原始条目（纯逻辑）
│   │   │   ├── application/         # 用例 FetchFeed 等；端口定义
│   │   │   └── adapters/
│   │   │       ├── sources/         # 每个数据源一个模块 + catalog.yaml
│   │   │       ├── http/            # httpx 客户端；录制与回放
│   │   │       └── persistence/     # 表定义与仓储
│   │   ├── content/                 # 内容上下文（已实现入库与榜单快照；聚合与评分待做）
│   │   ├── platform/                # 数据库、工作单元、Outbox、配置、日志
│   │   └── entrypoints/             # cli、worker、api、bootstrap（组合根）
│   ├── migrations/                  # Alembic
│   └── tests/                       # unit/、contract/、integration/、fixtures/cassettes/
├── deploy/compose.yaml              # 开发数据库
└── docs/DESIGN.md                   # 本文档
```

`editorial`、`subscription`、`delivery`、`identity` 四个上下文与 `frontend/` 属于后续阶段，目录尚未创建，届时沿用同样的三层结构。

---

## 5. 领域模型

```mermaid
classDiagram
    direction LR
    class Source {
        +slug
        +category
        +health
    }
    class Feed {
        +kind
        +interval
        +next_run_at
        +schedule_next()
    }
    class Item {
        +external_id
        +title
        +url
        +item_type
        +metrics
    }
    class Story {
        +title
        +heat
        +peak_heat
        +absorb(item)
        +rescore(now)
    }
    class RankSnapshot {
        +captured_at
        +rank
        +heat_value
    }
    class Topic {
        +slots
        +sections
    }
    class Edition {
        +kind
        +period
        +overview
        +publish()
    }
    class Subscription {
        +filter
        +schedule
        +mode
        +next_fire_at
        +matches(story)
    }
    class Digest {
        +entries
    }
    class Channel {
        +type
        +verified
    }
    class Delivery {
        +idempotency_key
        +status
        +attempts
    }
    class User

    Source "1" o-- "*" Feed
    Source "1" --> "*" Item : 产出
    Feed "1" --> "*" RankSnapshot : 记录
    RankSnapshot "*" --> "1" Item
    Story "1" o-- "1..*" Item : 聚合
    Topic "*" --> "*" Feed : 加权包含
    Topic "1" --> "*" Edition : 发布
    Edition "*" --> "*" Story : 收录
    User "1" --> "*" Subscription
    User "1" --> "*" Channel
    Subscription "*" --> "0..1" Topic : 关注
    Subscription "1" --> "*" Digest : 生成
    Digest "1" --> "*" Delivery
    Delivery "*" --> "1" Channel
```

几个建模要点：

- **Item 归属于 Source 而不是 Feed。** 同一个仓库会同时出现在 GitHub 日榜与周榜，它是同一个 Item；Feed 与 Item 的关系由「在榜记录」和快照表达。
- **Story 是聚合的中心。** 热度挂在 Story 上，而不是挂在 Item 上，这样同一件事无论被多少平台报道，只计一次分、只在简报里出现一次。
- **Item 有类型**：`hot_topic`（热搜词）、`article`、`flash`（快讯）、`repo`、`post`、`video`。类型决定展示方式与可用的指标，例如仓库展示语言与 star 数，热搜词展示平台热度。
- **Edition 发布后不可变。** 需要重新生成时产生新的修订号，旧版保留。这保证了「昨天的日报」今天再看仍是昨天那一份。
- **Subscription 自己知道是否匹配一个 Story**（`matches`），规则逻辑留在领域对象里，不散落在 SQL 和服务代码中。

---

## 6. 核心机制

### 6.1 数据源插件框架

**接入层级。** 每个数据源选可用的最高层级；越往下越容易失效。

| 层级 | 方式 | 例子 | 稳定性 |
|---|---|---|---|
| T1 | 官方 API | Hacker News、V2EX、GitHub REST、Reddit OAuth | 高 |
| T2 | 官方 RSS / Atom | Bloomberg、Linux.do | 高 |
| T3 | 公开 JSON 接口（无官方文档） | 微博、知乎、百度、头条、B站、CSDN、掘金、华尔街见闻 | 中，随时可能变 |
| T4 | 解析 HTML | GitHub Trending | 中，页面改版即失效 |
| T5 | 自建 RSSHub（预留，未接入） | 作为 T3、T4 失效时的备用路由 | 取决于社区维护 |

**适配器只做一件事：取回并解析成统一的原始条目。** 限速、超时、重试、熔断、指标、落库都由框架包在外面，所以一个适配器通常只有三四十行。

```python
@dataclass(frozen=True, slots=True)
class RawEntry:
    external_id: str                     # 平台内唯一标识
    title: str
    url: str
    rank: int | None = None              # 榜单位次；流型 Feed 为 None
    heat: float | None = None            # 平台原始热度，仅在同一平台内可比
    excerpt: str | None = None           # 平台自带的说明或摘要
    author: str | None = None
    published_at: datetime | None = None
    extra: Mapping[str, Any] = field(default_factory=dict)   # star 数、评论数、语言等


class SourceAdapter(Protocol):
    async def fetch(self, config: Mapping[str, Any], http: HttpClient) -> Sequence[RawEntry]: ...
```

Feed 的名称、类型、周期、最少条数写在目录文件 `catalog.yaml` 里，适配器只收到属于自己的那段 `config`。

适配器用装饰器注册到注册表，核心代码按 `feeds.adapter` 字段查表取用，因此**新增数据源不需要修改任何已有文件**（开闭原则）。

**声明式数据源。** 结构规整的 JSON 接口和 RSS 不必写代码，在目录里写一段 YAML 即可，由 `json`、`rss` 两个通用适配器解释执行。16 个 Feed 中有 8 个是这样接入的：

```yaml
- slug: v2ex-hot
  name: V2EX 最热主题
  kind: ranking
  item_type: post
  adapter: json            # 通用的声明式适配器
  interval: 30m
  min_entries: 3
  config:
    url: https://www.v2ex.com/api/topics/hot.json
    items: ""              # 列表所在的点分路径，空串表示根
    fields:
      external_id: id
      title: title
      url: url
      author: member.username
      published_at: { path: created, format: epoch_s }
    extra:
      replies: replies
```

字段既可以写路径，也可以写模板（如 `https://juejin.cn/post/{content.content_id}`）或带格式转换（数字、时间戳、本地时间）。

**一次抓取的固定流程**（模板方法，适配器只填中间一步）：

1. 取令牌：每个目标主机一个令牌桶，保证请求间隔；每个数据源一个并发上限（舱壁），一个源卡住不占满工作进程。
2. 调用 `adapter.fetch()`，带总超时。出站请求统一使用如实标识身份的 User-Agent。
3. 瞬时错误（网络错误、5xx、429）按指数退避加抖动重试，遵守 `Retry-After`。
4. **解析漂移检查**：条数少于该源的最少预期，或必填字段缺失比例过高，判为 `ParseDrift`。这类错误不重试，直接计入熔断并告警，因为它意味着对方改版了。
5. 计算内容指纹，在同一事务里写入 Feed 状态、抓取记录和携带全部条目的 `FeedFetched` 事件。
6. 计算下一次抓取时间。

**熔断器**，每个 Feed 一个：

```mermaid
stateDiagram-v2
    [*] --> CLOSED
    CLOSED --> OPEN: 连续失败达到 5 次
    OPEN --> HALF_OPEN: 冷却 30 分钟后放行一次探测
    HALF_OPEN --> CLOSED: 探测成功
    HALF_OPEN --> OPEN: 探测失败，冷却时间加倍，上限 6 小时
```

**自适应调度。** 每个 Feed 有基准周期。内容哈希连续不变时把周期逐步拉长（每次乘 1.5，最长到基准的 4 倍），一旦变化立即恢复基准；失败时指数退避直到熔断。效果是对慢榜少打扰、对快榜保持新鲜，对方的负担和自己的成本都更低。

**回放模式。** 出站 HTTP 层可切换为「回放」实现，从录制好的响应文件读取数据。它同时服务三件事：契约测试、离线开发、**答辩现场演示不受网络与对方接口波动影响**。

### 6.2 标准化与去重

- **URL 规范化**：协议与主机名小写；去掉默认端口与片段；去掉公认的跟踪参数（`utm_*`、`spm`、`gclid` 等）。`from`、`ref` 这类在不少网站里有实际含义的参数不动。
- **身份**：`(source_id, external_id)` 唯一。平台没有稳定 ID 时，用规范化 URL 或规范化标题的哈希。
- **写入即去重**：`INSERT ... ON CONFLICT DO UPDATE`，重复条目只更新指标与最后在榜时间。这一步同时让抓取任务天然幂等。
- **近重复**（下一阶段）：对规范化标题（去标点、空白、表情，全角转半角）取字符三元组计算 64 位 SimHash，汉明距离不超过 3 视为近重复。

### 6.3 事件聚合

（下一阶段实现。入口已经就绪：条目首次入库时会发布 `ItemsIngested` 事件。）

目标是把「微博热搜词」「知乎问题」「财经快讯」中讲同一件事的条目归到同一个 Story。只用规则，不用任何模型。采用单遍增量聚类，新条目到来时即时归并：

```
对每个新条目 i，在最近 72 小时的活跃事件里查找：
  1. 规范化 URL 与某事件的成员相同        → 并入（强信号，例如 HN 帖子指向某 GitHub 仓库）
  2. 标题 SimHash 与某成员的汉明距离 ≤ 3  → 并入（同一件事在不同平台上措辞相近）
  3. 以上都不满足                          → 新建事件
```

说明：

- 这套规则能合并链接相同或标题相近的条目。措辞差别大的同一件事、中英文报道的同一件事合并不了，这是当前方案明确的局限。
- 汉明距离阈值 3 是起始值。实现时会标注一批条目对，用准确率与召回率来定（见 13 节）。聚合宁可漏并，不可错并：漏并只是多出现一条，错并会把两件事说成一件。
- 72 小时窗口之外的事件转为归档状态，不再参与归并，检索时仍可查到。

### 6.4 统一热度

（下一阶段实现。）

各平台的热度值量纲不同，不能直接相加；但位次是可比的。因此用检索领域的倒数排名融合（Reciprocal Rank Fusion）：

```
位次信号    R(s)    = Σ_{数据源 p}  w_p · max_{p 的各榜单 f}  1 / (k + rank_f(s))      k = 10
时间衰减    D(s,t)  = 0.5 ^ ((t − 最后在榜时间) / 6 小时)
热度        H(s,t)  = 100 · min(1, R(s) / R_ref) · D(s,t)
```

- 对同一数据源的多个榜单取最大值再跨源求和，所以一件事出现在越多**不同平台**上分数越高，而同一平台的多个榜单不会重复计分。这正是「跨平台共振」的量化。
- `w_p` 是数据源权重，由主题配置给出（金融主题里 Bloomberg 的权重高于微博）。
- `R_ref` 是标定常数，取「同时位列三个主要平台第一」的位次信号，对应热度 100。
- 事件还在榜时不衰减，掉榜后每 6 小时减半。
- 流型 Feed 没有位次，给一个默认的伪位次（15）；平台自己标了「重要」的快讯给更靠前的伪位次（3）。适配器已经把平台的重要标记放进了条目的 `extra.important`。

**刊期选稿**用窗口得分，兼顾峰值与持续时间：

```
窗口得分    W(s) = 窗口内峰值热度 · (1 + ln(1 + 窗口内在榜小时数))
```

按窗口得分从高到低选取，并限制同一数据源入选的条数，避免前十条全来自一个平台。

### 6.5 AI 解读（暂不实现）

当前版本不接入大模型，也不调用任何模型服务。原设计里打算交给模型的四件事，现在这样处理：

| 原本交给模型 | 现在的做法 |
|---|---|
| 事件摘要、「为什么重要」 | 直接展示平台自带的摘要与指标：知乎的问题描述、GitHub 的仓库说明、RSS 的摘要、快讯正文。热搜词通常没有摘要，就只显示标题与热度 |
| 分类与标签 | 用数据源所属的领域（技术、金融、综合），以及平台自带的标签（新浪财经的栏目、B 站的分区） |
| 刊期的「今日要点」综述 | 用模板生成导语 |
| 聚合时的语义判断 | 只用 URL 与 SimHash 两级规则（6.3） |

**扩展点。** 将来若要加入 AI 解读，不需要改动已有流程：新增一个订阅 `StoryChanged` 事件的处理器，把结果写进它自己的表即可。没有这个处理器时，系统的其他部分不受任何影响。用领域事件解耦各个步骤，为的就是这种时候不必返工。

### 6.6 时光机

写入与回看已经实现：命令行的 `buzzhive board <feed> --at <时刻>` 和接口的 `at` 参数都可用。

- **写入**：榜单型 Feed 每次抓取成功后，若内容哈希与上一份快照不同，写入一份完整快照（榜单、时刻、位次、条目、平台热度）。
- **回看某时刻的榜单**：取该 Feed 在目标时刻之前最近的一份快照。
- **位次轨迹**：按条目查它在某榜单上的全部快照，前端画成折线，可以看出一件事是如何升温又降温的。
- **保留策略**（待实现）：30 天内全量保留；30 天到 1 年每小时保留一份；1 年以上每天保留一份。当前快照表是普通表，数据量增长后改为按月分区，降采样和清理以分区为单位进行。
- **刊期归档**：晨报、晚报、周报发布后不可变，按日期与周次建立归档页。

### 6.7 刊期生成

**主题**定义三样东西：由哪些 Feed 按什么权重组成；有哪些档期（默认每天 07:00 晨报、18:00 晚报，每周一 07:00 周报，时区 Asia/Shanghai，均可配置）；版面由哪些栏目组成。

| 主题 | 栏目蓝图 |
|---|---|
| 技术 | 要闻（跨源热度前 5）· GitHub Trending 前 10（附仓库说明）· 社区热帖（Linux.do、V2EX、HN、Reddit、CSDN） |
| 金融 | 市场要闻（前 8）· 国际视角（Bloomberg）· 快讯精选 |
| 综合 | 全网热点前 10 · 各平台独有话题 |

**生成步骤**：

1. 以 `(主题, 类型, 档期起点)` 为唯一键「取或建」，并加锁，保证并发下只生成一次。
2. 取窗口内与该主题的 Feed 有关联的事件，算窗口得分。
3. 按栏目蓝图逐栏选稿，并限制同一数据源入选的条数；保留前 50 作为候选池，版面只展示各栏的前若干条。
4. 用模板生成导语：本期事件总数、各栏目的头条。
5. 标记为已发布，登记 `EditionPublished` 事件。

周报对过去七天各期入选的事件按一周的窗口得分重新排序选稿，输入是日报的产物而不是原始条目。

### 6.8 订阅与规则

一条订阅回答四个问题：

| 问题 | 字段 | 说明 |
|---|---|---|
| 要什么 | `topic_id`、`filter` | 关注某主题，再叠加过滤规则；也可以不选主题，纯关键词订阅 |
| 什么形式 | `mode` | `digest`：定时简报。`alert`：实时提醒 |
| 何时 | `schedule` | 简报：「刊期一出就发」或「每天、每周几的某个本地时刻」加时区。提醒：免打扰时段与每日上限 |
| 发到哪 | 关联的渠道 | 可多个 |

**过滤规则**是一段 JSON：

```json
{
  "feeds":      { "include": ["github-trending-daily", "linuxdo-top"], "exclude": [] },
  "keywords":   { "any": ["AI", "Rust"], "none": ["招聘"] },
  "languages":  ["zh", "en"],
  "min_heat":   30,
  "top_n":      10
}
```

规则用**规格模式**实现：每种条件是一个规格对象，可以与、或、非组合；同一棵规格树既能编译成内存谓词（实时提醒逐个事件判断），也能编译成 SQL 条件（简报批量筛选）。两种编译结果的等价性由性质测试保证。

**调度**。每条订阅有 `next_fire_at`（UTC）。scheduler 每分钟取出到期且启用的订阅（`FOR UPDATE SKIP LOCKED`），登记任务，并按用户时区（IANA 时区库，自动处理夏令时）算出下一次触发时间。进程停机期间错过的触发，在恢复后两小时宽限期内补发一次，超过则跳过并记录。

**简报生成**：
- 关注主题的订阅：取该主题最近一期尚未发给这条订阅的刊期，在它的 50 条候选池里按过滤规则筛选，取前 N 条；导语沿用刊期的。
- 纯关键词订阅：直接在窗口内的事件里按规则筛选，导语用模板。
- 筛选结果为空时按用户设置决定不发或发一条「今日无匹配」。

**实时提醒**。触发条件为新事件命中关键词规则，或事件热度首次越过用户设定的阈值。约束：同一事件对同一订阅只提醒一次；每条订阅有每日上限；免打扰时段内的提醒攒到时段结束后合并成一条。

### 6.9 推送投递

渲染与发送是两个正交的变化点，各自一组策略：

- **渲染器**：同一个简报视图模型，渲染成 HTML 邮件、Markdown、飞书卡片、纯文本。
- **通知器**：邮件（SMTP）、飞书、钉钉、企业微信、Telegram、通用 Webhook。每种渠道声明自己偏好的格式与长度上限，超长时自动分段。

个人 RSS 输出是拉取式渠道，不走投递流程，由接口直接提供带令牌的订阅地址。

**投递状态机**：

```mermaid
stateDiagram-v2
    [*] --> PENDING
    PENDING --> SENDING: 工作进程取出
    PENDING --> SKIPPED: 内容为空或订阅已停用
    SENDING --> SENT: 通道确认成功
    SENDING --> RETRY: 可重试错误
    RETRY --> SENDING
    SENDING --> DEAD: 永久错误
    RETRY --> DEAD: 重试耗尽
    SENT --> [*]
    DEAD --> [*]
    SKIPPED --> [*]
```

- **幂等**：幂等键为 `hash(简报 ID, 渠道 ID)`，数据库唯一约束。同一事件被重复消费时，第二次插入冲突，直接忽略。
- **错误分类**：网络错误、5xx、429 属于可重试错误；其余 4xx 与凭据失效属于永久错误，重试没有意义。
- **重试间隔**：最多 5 次，依次为 1 分钟、5 分钟、15 分钟、1 小时、3 小时，各加随机抖动。
- **永久失败**：进入 DEAD 并发出 `DeliveryDead`，站内提示用户；同一渠道连续多次永久失败则自动停用。
- **渠道验证**：邮箱走确认链接；Webhook 走「发一条含验证码的测试消息，用户回填」。未验证的渠道不投递，避免系统被当作骚扰工具。
- **退订**：每封邮件带签名的一键退订链接。

### 6.10 两条主流程

**采集与入库**（已实现）：

```mermaid
sequenceDiagram
    autonumber
    participant S as 调度循环
    participant DB as PostgreSQL
    participant F as FetchFeed 用例
    participant A as SourceAdapter
    participant O as Outbox 中继
    participant C as IngestEntries 用例

    S->>DB: 每个 tick 领取到期的 Feed（SKIP LOCKED），把 next_run_at 推后一个租期
    S->>F: 并发执行，受每数据源并发上限约束
    F->>A: fetch()，HTTP 层负责限速、超时、重试
    A-->>F: RawEntry 列表
    F->>F: 去重、统一位次、条数校验、计算内容指纹
    F->>DB: 同一事务：Feed 状态 + 抓取记录 + FeedFetched 事件
    F->>O: 唤醒中继
    O->>DB: 取一条未投递的事件（SKIP LOCKED）
    O->>C: 调用订阅方
    C->>DB: 同一事务：幂等登记 + 条目 + 在榜记录 + 榜单快照 + ItemsIngested 事件
    O->>DB: 标记该事件已投递
```

事件聚合与热度评分接在 `ItemsIngested` 之后，属于下一阶段。

**刊期与投递**（设计）：

```mermaid
sequenceDiagram
    autonumber
    participant S as scheduler
    participant E as editorial
    participant U as subscription
    participant D as delivery
    participant N as Notifier

    S->>E: 到期档期（主题、类型、档期起点）
    E->>E: 取或建，唯一键加锁，保证只生成一次
    E->>E: 取窗口内事件，算窗口得分，按栏目选稿并去同质化
    E->>E: 用模板生成导语
    E->>U: EditionPublished
    U->>U: 对「刊期一出就发」的订阅逐个套用过滤规则，生成 Digest
    S->>U: 到期订阅（指定了发送时刻的）同样生成 Digest
    U->>D: DigestReady
    D->>D: 为每个渠道建 Delivery，幂等键唯一
    D->>N: 渲染为渠道格式并发送
    N-->>D: 成功记 SENT，可重试错误退避重试，永久错误记 DEAD 并提示用户
```

---

## 7. 数据设计

### 7.1 实体关系

```mermaid
erDiagram
    users ||--o{ subscriptions : owns
    users ||--o{ channels : owns
    sources ||--o{ feeds : has
    sources ||--o{ items : yields
    feeds ||--o{ fetch_runs : logs
    feeds ||--o{ feed_entries : lists
    items ||--o{ feed_entries : listed_in
    feeds ||--o{ rank_snapshots : captures
    items ||--o{ rank_snapshots : ranked_in
    stories ||--o{ items : groups
    topics ||--o{ topic_feeds : includes
    feeds ||--o{ topic_feeds : member_of
    topics ||--o{ editions : publishes
    editions ||--o{ edition_entries : contains
    stories ||--o{ edition_entries : featured_in
    topics ||--o{ subscriptions : followed_by
    subscriptions ||--o{ digests : produces
    subscriptions ||--o{ subscription_channels : routes_to
    channels ||--o{ subscription_channels : used_by
    digests ||--o{ deliveries : sent_as
    channels ||--o{ deliveries : receives

    feeds {
        uuid id PK
        uuid source_id FK
        text slug UK
        text kind "ranking 或 stream"
        text adapter "注册表中的适配器名"
        jsonb config
        int interval_sec
        timestamptz next_run_at
        text breaker_state
        int consecutive_failures
        timestamptz last_success_at
    }
    items {
        uuid id PK
        uuid source_id FK
        text external_id "与 source_id 联合唯一"
        uuid story_id FK
        text item_type
        text title
        text url
        text excerpt
        jsonb metrics "star、评论数、平台热度"
        bigint simhash
        tsvector title_tsv
        timestamptz first_seen_at
    }
    stories {
        uuid id PK
        text title
        float heat
        float peak_heat
        int item_count
        int source_count
        text status "active 或 archived"
        timestamptz first_seen_at
        timestamptz last_on_board_at
    }
    rank_snapshots {
        uuid feed_id PK
        timestamptz captured_at PK
        int rank PK
        uuid item_id FK
        float heat_value
    }
    editions {
        uuid id PK
        uuid topic_id FK
        text kind "morning、evening、weekly"
        timestamptz period_start
        int revision
        text overview
        text status
    }
    subscriptions {
        uuid id PK
        uuid user_id FK
        uuid topic_id FK
        text mode "digest 或 alert"
        jsonb filter
        jsonb schedule
        text timezone
        timestamptz next_fire_at
        boolean enabled
    }
    deliveries {
        uuid id PK
        uuid digest_id FK
        uuid channel_id FK
        text idempotency_key UK
        text status
        int attempts
        timestamptz next_retry_at
        text last_error
    }
```

### 7.2 表清单

| 上下文 | 表 | 说明 |
|---|---|---|
| identity | `users` | 邮箱、密码哈希、角色、时区、语言 |
| ingestion | `sources`、`feeds` | 数据源与订阅源；`feeds` 同时是抓取的到期表 |
| ingestion | `fetch_runs` | 每次抓取的结果、耗时、条数、错误。原始条目随 `FeedFetched` 事件保存在发件箱里，可用于重放与排错 |
| content | `items`、`stories` | 条目、事件（`stories` 在下一阶段实现） |
| content | `feed_entries` | 条目在某 Feed 上的在榜记录：首次与最后在榜时间、最高位次。查在榜时长不必扫快照 |
| content | `rank_snapshots` | 榜单快照时序表 |
| content | `user_story_states` | 已读、收藏、不感兴趣 |
| editorial | `topics`、`topic_feeds` | 主题、主题与 Feed 的加权关系 |
| editorial | `editions`、`edition_entries` | 刊期及其候选池（含栏目、位置、是否上版面） |
| subscription | `subscriptions`、`digests` | 订阅；`subscriptions` 同时是发送的到期表。简报存入选事件与渲染所需的快照 |
| delivery | `channels`、`subscription_channels`、`deliveries` | 渠道（配置加密）、订阅与渠道的关联、投递记录 |
| platform | `outbox_events`、`processed_events` | 事务性发件箱；幂等消费者的已处理登记 |

当前已建的表有八张：`sources`、`feeds`、`fetch_runs`、`items`、`feed_entries`、`rank_snapshots`、`outbox_events`、`processed_events`，由迁移脚本 `migrations/versions/0001_*.py` 创建。其余表在对应阶段加入。

### 7.3 约定与索引

- 主键统一用 UUIDv7：按时间有序，对 B 树索引友好，对外不暴露数量。时间一律 `timestamptz`，存 UTC。
- 并发修改同一个 Feed 时用行锁（`SELECT … FOR UPDATE`）串行化。

| 表 | 约束与索引 | 用途 |
|---|---|---|
| `items` | `UNIQUE (source_id, external_id)` | 写入即去重 |
| `items` | `GIN (title_tsv)`（检索阶段加入） | 关键词检索 |
| `stories` | `(last_on_board_at)`，仅 `status = 'active'`；`(heat DESC)` | 聚类时取活跃事件；热度排序 |
| `feeds` | `(next_run_at)`，仅启用且未熔断 | 调度取到期 Feed |
| `rank_snapshots` | 主键 `(feed_id, captured_at, rank)`；`(item_id, captured_at)` | 回看榜单；位次轨迹 |
| `editions` | `UNIQUE (topic_id, kind, period_start, revision)` | 刊期只生成一次 |
| `subscriptions` | `(next_fire_at)`，仅启用 | 调度取到期订阅 |
| `deliveries` | `UNIQUE (idempotency_key)`；`(status, next_retry_at)` | 不重复投递；取待重试 |
| `outbox_events` | 未中继的部分索引 | 中继取事件 |
| `processed_events` | 主键 `(consumer, event_id)` | 消费幂等 |

**中文检索**不依赖数据库的中文分词扩展：应用层用 jieba 分词，把词序列按 `simple` 配置写入 `tsvector`；查询串同样分词。（检索阶段实现。）

---

## 8. 接口与前端

### 8.1 REST 接口

约定：前缀 `/api/v1`；游标分页；错误体采用 RFC 9457（Problem Details）；时间用 ISO 8601；可缓存的读接口带 ETag；OpenAPI 3.1 文档由代码自动生成。

| 分组 | 方法与路径 | 说明 |
|---|---|---|
| 认证 | `POST /auth/register` · `POST /auth/login` · `POST /auth/refresh` · `GET /me` | 短期访问令牌，刷新令牌放 httpOnly Cookie 并轮换 |
| 目录 | `GET /sources` · `GET /feeds` · `GET /topics` | 可订阅的内容目录 |
| 热榜 | `GET /feeds/{id}/board?at=` | 当前榜单；带 `at` 参数即时光机 |
| 事件 | `GET /stories?topic=&from=&to=&sort=` · `GET /stories/{id}` | 事件列表；详情含各平台条目与位次轨迹 |
| 检索 | `GET /search?q=&from=&to=&topic=` | 关键词检索 |
| 刊期 | `GET /editions?topic=&kind=&date=` · `GET /editions/{id}` | 归档与阅读 |
| 订阅 | `/subscriptions` 增删改查 · `POST /subscriptions/{id}/preview` · `POST /subscriptions/{id}/test-send` | 预览不发送；试发立即发一次 |
| 渠道 | `/channels` 增删改查 · `POST /channels/{id}/verify` | 渠道验证 |
| 投递 | `GET /deliveries?subscription=` | 我的投递记录 |
| 阅读状态 | `PUT /stories/{id}/state` | 已读、收藏、不感兴趣 |
| 实时 | `GET /stream`（SSE） | 榜单更新、突发事件 |
| 输出 | `GET /rss/{token}.xml` | 个人 RSS |
| 管理 | `GET /admin/feeds/health` · `POST /admin/feeds/{id}/run` · `GET /admin/jobs` | 仅管理员 |

**已实现的接口**（Feed 用 slug 而不是 ID 标识）：

| 方法与路径 | 说明 |
|---|---|
| `GET /wall?at=&limit=` | 全部榜单的前几条，首页用；带 `at` 即时光机 |
| `GET /feeds/{slug}/board?at=&limit=` | 单个榜单。每条带上一份快照里的位次；响应里有前一份、后一份快照的时刻，界面据此逐份翻看 |
| `GET /timeline?hours=&bucket_minutes=&feed=` | 变化时间线：各时段有多少榜单更新、新上榜多少条 |
| `GET /search?q=` | 在收录过的条目里按标题或摘要查找 |
| `GET /feeds` · `GET /feeds/{slug}/runs` | 各 Feed 的运行状况与最近的抓取记录 |
| `POST /admin/feeds/{slug}/run` | 立即抓取一次 |
| `GET /healthz` | 存活检查 |

其余接口在对应阶段加入。认证尚未实现，所以管理接口目前只应在本机使用。

前端构建之后，接口进程会把网页一并提供出来（同一个端口），所以演示只需要启动一个进程。

### 8.2 MCP Server（Could）

以只读工具暴露 `search_stories`、`get_board`、`get_story`、`get_edition`，令牌鉴权。它只是又一个入站适配器，调用的是 REST 接口背后的同一批查询用例。

### 8.3 前端

**信息架构**

| 页面 | 内容 | 状态 |
|---|---|---|
| 热榜 | 全部榜单按领域分组并列；位次变化标记；每分钟自动刷新；时间线可拖动回看任一时刻 | 已实现 |
| 榜单详情 | 单个榜单的完整内容：摘要、作者、平台指标、在榜时长；可逐份快照翻看 | 已实现 |
| 数据源 | 各榜单的抓取状况、最近的抓取记录、手动抓取 | 已实现 |
| 搜索 | 全局搜索面板：按名字找榜单，按文字找收录过的条目，并可跳到它在榜的那个时刻 | 已实现 |
| 今日 | 所选主题的最新刊期：导语，各栏目的事件 | 待实现 |
| 事件详情 | 各平台的相关条目、位次轨迹、时间线 | 待实现 |
| 订阅、渠道 | 订阅向导；添加与验证推送渠道 | 待实现 |

原设计把「热榜墙」和「时光机」分成两个页面。实现时合成了一个：时间线就在热榜页上，拖动它整页的内容跟着变。回看不必先离开正在看的东西。

回看的时刻、时间线的跨度、筛选的领域都写在网址里（`?at=…&range=…&cat=…`），所以某个时刻的榜单可以直接发链接，刷新也不会丢。

**视觉设计**

只有浅色一套。整个界面围绕一件事组织：**正在看的是哪个时刻**。

| 方面 | 做法 | 理由 |
|---|---|---|
| 颜色 | 白底、墨蓝文字。蜜色只表示「热」（热度条、新上榜、选中的时刻），朱红只表示「出了问题」 | 页面上没有装饰性的颜色，所以这两种颜色一出现就有含义 |
| 热度 | 每一行下面铺一根蜜色的条，长度是这一条的热度占榜首的比例 | 一眼能看出热度是集中在头部还是大家差不多，不用读数字 |
| 字体 | 西文与数字用 Archivo 可变字体：大号时间收窄到 70% 宽，字标用宽体，位次用等宽数字。中文用系统字体 | 热榜标题的用字没有边界，中文网络字体要几兆。Archivo 只接管基本拉丁字符，弯引号等留给中文字体，避免在中文里变成半宽 |
| 布局 | 榜单之间只靠留白分隔，没有卡片和边框 | 榜单本身已经是整齐的行，再套一层框是重复 |
| 圆角与阴影 | 圆角按层级取四个值；阴影只给浮在页面上的东西（搜索面板、提示） | 层级关系靠这两样表达，不是一个值用到底 |

设计令牌集中在 `frontend/src/styles/tokens.css`，组件只引用令牌，不写具体色值。

**交互上的几处处理**

| 场景 | 处理 |
|---|---|
| 拖动时间线 | 手上的位置立即反映在指针和时间读数上；数据按固定节奏跟上；网址在停手后才写。三者节奏不同，所以拖动跟手，浏览器历史也不会被塞满 |
| 时刻变化时榜单重排 | 每一行从旧位置滑到新位置（FLIP 技术，只动 transform），新出现的行淡入，热度条的长度同时过渡 |
| 回看过的时刻 | 过去的数据不会再变，取到一次就一直缓存，来回拖动时瞬间显示 |
| 新数据还没到 | 先保留旧内容，超过约 0.2 秒还没到才变淡，避免每次都闪一下 |
| 进入另一页 | 鼠标指到链接上就开始取那一页的数据；页面之间用浏览器的视图过渡淡入淡出 |
| 页面向下滚动 | 时间线吸在窗口顶部，看着下面的榜单也能调时间 |
| 键盘 | 时间线是标准的滑块（方向键、Home、End）；`⌘K` 或 `/` 打开搜索；分段控件是原生的单选组 |
| 减少动态效果 | 系统开启「减少动态效果」时，所有过渡和位移动画都关闭 |
| 出错与空白 | 连不上服务、榜单不存在、这个时刻没有数据，各有说明，并告诉读者下一步可以做什么 |

**安全**：抓来的标题、摘要一律作为文本渲染；条目链接在前端再检查一次，只放行 http(s) 地址。

---

## 9. 可靠性设计

逐个失效模式给出检测手段与对策。

| 失效模式 | 影响 | 如何发现 | 对策 |
|---|---|---|---|
| 某数据源改版或拒绝访问 | 该 Feed 数据变旧 | 解析漂移检查、连续失败计数 | 熔断并发出 `FeedDegraded` 事件；其余数据源不受影响 |
| 工作进程在抓取中途崩溃 | 已领取的 Feed 没人处理 | 租期到期 | 领取只是把 `next_run_at` 推后一个租期（5 分钟），到期后会被重新领取；处理器全部幂等，重跑无害 |
| 写库成功但发事件前崩溃 | 下游收不到通知 | — | 不会发生：事件与业务写入在同一事务（Outbox） |
| 事件或任务被重复执行 | 重复条目、重复推送 | — | 唯一约束、幂等键、`processed_events` 登记 |
| 推送通道故障 | 简报发不出 | 通道返回码 | 退避重试；永久错误停用渠道并站内提示 |
| 调度进程停机 | 错过触发 | 心跳指标 | 恢复后扫描到期表，宽限期内补发 |
| 数据库不可用 | 全部停止 | 健康检查 | 容器自动重启；每日逻辑备份；进程恢复后从到期表与发件箱自然续跑 |
| 抓到的内容含恶意文本 | 页面脚本注入 | — | 所有外来文本输出时转义；条目链接只接受 http(s) 地址 |
| 时区与夏令时 | 发送时间错位 | 测试 | 存 UTC，用 IANA 时区计算本地时刻 |

**Outbox 与幂等消费的实现要点**：

- 用例在工作单元（Unit of Work）提交时，把聚合产生的领域事件与业务数据写进同一个事务。
- 中继是工作进程里的一个循环：抓取完成时在进程内被唤醒，另有 2 秒轮询兜底。它用 `SKIP LOCKED` 取一条未投递的事件，逐个调用订阅方，全部成功后标记已投递；失败则记下错误并指数退避重试，不阻塞其他事件。
- 订阅方处理器在自己的事务里先插入 `(consumer, event_id)`；主键冲突说明处理过，直接返回。
- 「订阅方处理成功」与「标记已投递」不在同一个事务里，两者之间进程崩溃就会重复投递。订阅方的幂等登记正是为此而设，集成测试里专门模拟了这种情况。

---

## 10. 安全与合规

### 10.1 安全

| 方面 | 措施 |
|---|---|
| 认证 | 邮箱加密码，argon2id 哈希；短期访问令牌加可轮换的刷新令牌；登录接口限速 |
| 授权 | 两种角色（用户、管理员）；所有资源访问校验归属，不能只靠 ID 不可猜 |
| 机密 | 密钥只经环境变量注入，不进仓库；渠道凭据（Webhook 地址、机器人令牌）用 AES-GCM 加密存储，日志与接口返回中脱敏 |
| SSRF | 用户填写的 Webhook 与 RSS 地址：只允许 https；解析 DNS 后拒绝内网、环回、链路本地地址；重定向后再次校验 |
| XSS | 抓取内容一律按纯文本转义后渲染；配置内容安全策略（CSP） |
| 滥用 | 渠道必须验证后才投递；邮件带一键退订；每用户订阅数与提醒频率有上限 |
| 隐私 | 只收集邮箱与设置；注销即级联删除 |

### 10.2 合规与抓取礼仪

- 优先官方 API 与 RSS；遵守各平台的频率限制；出站请求使用可识别的 User-Agent。实测 15 个数据源在如实标识（`BuzzHive/0.1`）下全部可以访问，不需要伪装成浏览器。
- 微博的热搜接口不带 Referer 会返回 403，适配器在请求头里填了微博站点自身的地址。这是否合适请你判断（第 17 节）；去掉这个数据源只需要在目录里删掉一段。
- 第 15 节里标为 T3 的接口没有官方文档，平台可以随时变更或限制。本项目将其用于课程学习与演示，访问频率保持在每个接口每 5–10 分钟一次的量级。
- 不绕过登录、付费墙与反爬措施。接口拒绝访问就把该源标记为不可用，而不是想办法绕过。
- 只保存标题、链接、平台提供的摘要与指标；界面与推送中始终标明来源并链接回原文。Bloomberg 正文有付费墙，只使用其 RSS 提供的标题与摘要。
- 用户自己的凭据（例如 GitHub Token、Reddit OAuth）只用于其授权范围内的访问。

---

## 11. 可观测性

本节是设计。当前实现的是文本日志、`fetch_runs` 审计表，以及命令行 `buzzhive status` 和接口 `GET /feeds` 提供的运行状况；指标与追踪在后续阶段加入。

**日志**：结构化 JSON；每条带 `trace_id`，并在「API 请求 → 任务 → 出站调用」之间传递（任务载荷里携带追踪上下文）。

**指标**（Prometheus 格式）：

| 指标 | 含义 |
|---|---|
| `feed_freshness_seconds{feed}` | 距上次成功抓取的时间，时效性的直接度量 |
| `fetch_total{feed,outcome}` | 抓取成功、失败、解析漂移的次数 |
| `pipeline_lag_seconds` | 条目从抓到到完成聚合的延迟 |
| `outbox_pending` · `queue_depth{queue}` | 事件与任务是否积压 |
| `delivery_total{channel,status}` | 各渠道的投递结果 |
| `digest_on_time_ratio` | 准时率，对应 2.3 的准时性指标 |

**追踪**：OpenTelemetry 自动埋点 FastAPI、SQLAlchemy、httpx。导出端可选，不配置时不产生开销。

**溯源**：简报条目 → 事件 → 成员条目 → 抓取记录，全部有外键或字段可查。后台提供「这条内容是怎么来的」视图。

---

## 12. 技术选型

已实现部分的版本由 `backend/uv.lock` 与 `frontend/package-lock.json` 锁定。

| 层 | 选型 | 选它的理由 | 状态 |
|---|---|---|---|
| 语言与工具链 | Python 3.14；uv 管理依赖与解释器；ruff 做检查与格式化；pyright 严格模式 | 抓取与数据处理生态最完整；全量类型标注让端口接口有静态保障；3.14 内置 `uuid.uuid7()` | 已用 |
| Web 框架 | FastAPI + Pydantic v2 | 原生异步；类型即契约；自动生成 OpenAPI | 已用 |
| 数据访问 | SQLAlchemy 2（Core，异步，psycopg 3）+ Alembic | 仓储里手写行与对象的转换（数据映射器），领域对象不认识数据库 | 已用 |
| 数据库 | PostgreSQL 16 | 见 D2 | 已用 |
| 调度与事件 | 自己实现：到期表 + 定时 tick；Outbox 中继 | 采集链路只需要这两样，各约百行，机制完全讲得清。出现需要排队的长任务时再评估是否引入任务队列库 | 已用 |
| 抓取 | httpx（HTTP/2、连接池、代理）；selectolax（lexbor 后端）解析 HTML；feedparser 解析 RSS | 轻量，够用 | 已用 |
| 韧性 | 令牌桶限速、熔断器、自适应调度、重试，全部自己实现 | 这些是采集域的核心规则，自己实现才能做性质测试、讲得清楚 | 已用 |
| 模板 | Jinja2 | 邮件 HTML 与 Markdown 渲染 | 待用 |
| 中文分词 | jieba | 应用层分词，数据库不需要装扩展 | 待用 |
| 前端 | React 19 + TypeScript + Vite；TanStack Router 与 Query；CSS Modules + 设计令牌；openapi-typescript 生成接口类型 | 类型安全贯通前后端：后端接口一改，前端用错的地方编译时就报出来。组件样式全部自己写，没有用现成的组件库 | 已用 |
| 实时 | SSE | 只需服务端到浏览器的单向推送，比 WebSocket 简单，浏览器自动重连 | 待用 |
| 可观测 | 标准库 logging；后续加 OpenTelemetry 与 Prometheus 格式指标 | 行业通用标准 | 部分 |
| 测试 | 后端：pytest、Hypothesis、Testcontainers，HTTP 用自带的录制回放机制。前端：Vitest + Testing Library | 见 13 节 | 已用 |
| 架构守护 | import-linter | 把 4.4 的规则变成可执行的检查 | 已用 |
| 交付 | Docker Compose；GitHub Actions | 一条命令启动；提交即验证 | 部分 |

---

## 13. 测试与质量保证

| 层次 | 对象 | 方法 | 目标 |
|---|---|---|---|
| 单元测试 | 领域层：评分、聚类判定、规则匹配、熔断、调度、状态机 | 纯函数测试，不碰 I/O，毫秒级 | 覆盖率 ≥ 90% |
| 性质测试 | 评分与规则 | Hypothesis。例：位次更靠前则得分不降；覆盖平台更多则得分不降；规格树的内存判定与 SQL 结果一致；处理器执行两次与执行一次结果相同 | 关键不变量全覆盖 |
| 契约测试 | 每个数据源适配器 | 用录制的真实响应回放，断言解析结果；每个适配器必须带样本 | 所有适配器 |
| 线上金丝雀 | 数据源接口 | 定时任务对真实接口各取一次，检测改版。允许失败，结果生成报告 | 及早发现漂移 |
| 集成测试 | 仓储、Outbox、调度领取、迁移、工作进程 | Testcontainers 启动真实 PostgreSQL | 主要读写路径 |
| 端到端 | 「抓取 → 聚合 → 刊期 → 投递」全链路 | 回放模式 + 假通知器；前端用 Playwright 走订阅向导 | 两条主流程 |
| 架构测试 | 分层与边界 | import-linter 契约 | 四条规则零违例 |
| 聚类评测 | 事件聚合 | 人工标注的条目对；算准确率、召回率、F1，据此定 SimHash 阈值 | 准确率优先 |

当前后端有 128 个测试：单元与性质测试 67 个、16 个 Feed 的契约测试 39 个、跑在真实 PostgreSQL 上的集成测试 22 个，另有 6 条架构契约。前端有 62 个测试，覆盖时间线换算、文字格式化、榜单推导逻辑，以及分段控件、时间线、时刻状态三处交互。明细见第 18 节。线上金丝雀、端到端测试与聚类评测随对应功能加入。

工程纪律：提交前钩子跑 ruff 与类型检查；提交信息遵循 Conventional Commits；主干开发，短分支加合并请求；CI 不绿不合并。

---

## 14. 部署与工程化

### 14.1 Compose 拓扑

| 服务 | 镜像或来源 | 说明 |
|---|---|---|
| `db` | `postgres:16-alpine` | 数据卷持久化；健康检查。**当前的 Compose 文件里只有这一个服务** |
| `migrate` | 应用镜像 | 一次性容器，执行 Alembic 迁移后退出 |
| `api` | 应用镜像 | FastAPI |
| `worker` | 应用镜像 | 任务执行，内含 Outbox 中继与周期 tick |
| `web` | Caddy + 前端静态产物 | 反向代理 `/api`，自动 HTTPS |
| `rsshub` | 官方镜像，可选 | 备用路由 |

配置遵循十二要素：全部经环境变量注入，由 pydantic-settings 校验，启动时缺项即失败。数据库每日逻辑备份到宿主机目录。

调度循环与发件箱中继都跑在 worker 进程里，不单独起容器。应用进程目前在本机用 uv 运行，容器化在部署阶段完成。

### 14.2 CI 流水线

尚未配置（仓库还没有远端）。本地的等价命令是 `make check`，它执行下面第 1 步的全部检查。

1. 后端：ruff 检查与格式校验 → pyright → import-linter → 单元与性质测试 → 集成测试（PostgreSQL 服务容器）。
2. 前端：类型检查 → 单元测试 → 构建；校验由 OpenAPI 生成的类型没有漂移。
3. 构建镜像；端到端测试以回放模式跑完整链路。
4. 夜间任务：数据源金丝雀，结果生成报告。

### 14.3 本机环境现状（2026-12-11 检查）

| 工具 | 状态 |
|---|---|
| uv 0.12.8、Node 26.7、Docker 29.4、git 2.39 | 已安装，可直接用 |
| Python | 系统自带 3.9.6，版本过低。由 uv 安装并固定 3.14，不动系统 Python |
| PostgreSQL | 未安装，也不需要：开发与测试都用容器，镜像为本机已有的 `postgres:16-alpine` |
| 网络 | 环境变量里配置了本地代理，httpx 会自动使用（已装 SOCKS 支持）。从 Docker Hub 拉镜像很慢，所以没有采用需要另行下载的镜像 |
| 端口 | 8000 已被本机的其他服务占用，BuzzHive 的接口默认用 8787 |
| 仓库 | 尚未 `git init` |

---

## 15. 数据源清单与可行性（实测）

下表为 2026-12-11 在本机网络环境下，对每个接口发一次不带登录态的请求得到的结果。它只说明当天当地可用，不保证长期有效；这也是 6.1 节那套隔离与检测机制存在的原因。

| 领域 | 数据源 | 接入方式 | 层级 | 实测 | 备注 |
|---|---|---|---|---|---|
| 技术 | GitHub Trending（日榜、周榜） | 解析 `github.com/trending` 页面 | T4 | ✅ 取到榜单条目 | 没有官方 Trending API。仓库说明取自页面描述，README 经 GitHub REST API 获取（带令牌可提高限额） |
| 技术 | Hacker News | 官方 Firebase API | T1 | ✅ | — |
| 技术 | Linux.do 每日热帖 | 官方 RSS `/top.rss?period=daily` | T2 | ✅ 30 条 | 同路径的 JSON 接口返回 403，因此用 RSS |
| 技术 | V2EX 热门 | 官方 API | T1 | ✅ | — |
| 技术 | CSDN 热榜 | 公开 JSON | T3 | ✅ 25 条 | — |
| 技术 | 掘金热榜 | 公开 JSON | T3 | ✅ | — |
| 技术 | Reddit | 官方 OAuth API | T1 | ⚠️ 未授权请求返回 403 | 需要注册应用获取凭据后接入；首期可不做 |
| 金融 | Bloomberg Markets | 官方 RSS | T2 | ✅ 20 条，含标题、摘要、时间 | 只用 RSS 提供的内容 |
| 金融 | 新浪财经 7×24 | 公开 JSON | T3 | ✅ | 另一个滚动新闻接口当天返回 503，未采用 |
| 金融 | 华尔街见闻快讯 | 公开 JSON | T3 | ✅ | — |
| 金融 | 东方财富 7×24 | 公开 JSON | T3 | ✅ | — |
| 金融 | 财联社电报 | 需要签名参数 | — | ❌ | 暂不接入 |
| 综合 | 微博热搜 | 公开 JSON，需带 Referer | T3 | ✅ 51 条 | 不带 Referer 返回 403 |
| 综合 | 知乎热榜 | 公开 JSON（`api.zhihu.com`） | T3 | ✅ 30 条 | 网页端接口返回 401，未采用 |
| 综合 | 百度热搜 | 公开 JSON | T3 | ✅ | — |
| 综合 | 今日头条热榜 | 公开 JSON | T3 | ✅ | — |
| 综合 | 哔哩哔哩热门 | 公开 JSON | T3 | ✅ | — |
| 备用 | RSSHub | 自建实例 | T5 | ⚠️ 公共实例返回 403 | 需要自己部署 |

结论：三个领域各有至少四个当前可直接接入的数据源，FR-02 的「不少于 10 个」可以满足。你在需求里点名的平台中，只有 Reddit 需要额外的凭据。

**接入结果**：表中标 ✅ 的 15 个数据源已全部实现，共 16 个 Feed（GitHub 有日榜与周榜两个），在如实标识 User-Agent 的条件下全部抓取成功。Reddit、财联社、RSSHub 未接入。

---

## 16. 迭代计划与风险

### 16.1 迭代

采用「先打通一条竖线，再逐步加宽」的顺序，每个迭代结束都有可演示的成果。周期按每迭代约一周估算，以你的截止日期为准调整。

| 迭代 | 目标 | 可演示的成果 |
|---|---|---|
| I0 骨架 | 仓库、CI、Compose、迁移、六边形骨架、架构检查；一个数据源从抓取到页面打通 | 页面上出现一个真实榜单 |
| I1 采集与热榜 | 插件框架、限速与熔断、声明式源、8 个以上数据源；榜单快照；热榜墙；数据源健康页 | 多平台热榜墙；断开一个源，其余不受影响 |
| I2 内容聚合 | 近重复检测、事件聚合（规则）、热度评分；时光机界面；检索 | 同一事件跨平台合并；回放昨天的榜单 |
| I3 简报与推送 | 刊期生成、订阅、邮件与 Webhook 投递 | 收到一封真实的晨报邮件 |
| I4 打磨 | 实时提醒、周报、更多渠道、可观测、测试达标、回放演示模式、文档 | 完整演示脚本；测试与架构报告 |

**当前进度**：I0 与 I1 已完成，并提前做了 I2 里的时光机界面和按文字检索（第 18 节）。下一步是 I2 剩下的事件聚合与热度评分。

时间不够时按 2.2 的优先级裁剪：先砍 Could，再砍 Should 中的实时提醒与检索。Must 全部落在 I0–I3。

### 16.2 风险

| 风险 | 可能性 | 影响 | 对策 |
|---|---|---|---|
| 非官方接口变更或限制访问 | 高 | 单源失效 | 适配器隔离、契约测试、熔断；数据源数量留有冗余（已接入 15 个，需求是不少于 10 个） |
| 答辩现场网络或接口异常 | 中 | 演示失败 | 回放模式：用录制数据跑完整链路 |
| 境外数据源访问不稳定 | 中 | GitHub、Bloomberg、Reddit 抓取失败 | 出站 HTTP 支持按数据源配置代理；失败不影响其他源 |
| 事件聚合误并 | 中 | 两件事被说成一件 | 阈值偏保守；标注集评测；后台可手工拆分 |
| 范围蔓延 | 高 | 做不完 | MoSCoW 分级；每个迭代结束都可交付 |

---

## 17. 待确认事项

**已确定**：当前不接入大模型；先实现采集部分（2026-12-11）。采集之后先做前端，只做浅色，风格简约（2026-12-12）。

以下各项都有默认值，不确认也不阻塞后续开发。

| # | 事项 | 默认 | 为什么需要你定 |
|---|---|---|---|
| 1 | 截止日期与人数 | 按 4–5 周、1–3 人规划 | 决定 16.1 的裁剪线 |
| 2 | 下一步做什么 | 事件聚合与热度评分（I2） | 也可以先做订阅与推送（I3），让系统能把内容送到人手里 |
| 3 | 首批推送渠道 | 邮件 + 飞书或通用 Webhook | 取决于你和答辩时方便演示的工具 |
| 4 | 课程是否限定语言或框架 | Python 后端 + TypeScript 前端 | 后端已按 Python 实现；若课程另有要求请尽早说 |
| 5 | 微博数据源 | 保留 | 它的接口要求带 Referer 才返回数据（见 10.2） |
| 6 | Reddit | 不接 | 需要你注册 Reddit 应用获取 OAuth 凭据 |
| 7 | 部署目标 | 本机 Docker Compose | 若要公网可访问，需要一台云主机与域名 |
| 8 | 课程要求的文档形式 | 本文档（Markdown + Mermaid） | 若需要 Word 或 PDF 版的需求规格、概要设计、详细设计，可由本文拆分导出 |

---

## 18. 实现状态（2026-12-12）

已经实现的是「采集」这一条竖线，从抓取一直到网页：调度、抓取、入库、查询、展示。没有事件聚合与评分，没有订阅与推送。

### 18.1 已实现

| 部分 | 内容 |
|---|---|
| 数据源 | 15 个数据源、16 个 Feed。共 9 个适配器，其中 `json` 与 `rss` 两个通用适配器覆盖了 8 个 Feed，这 8 个只写了 YAML |
| 采集框架 | 每主机令牌桶限速、指数退避重试、每 Feed 熔断器、自适应调度、解析漂移检测、每数据源并发上限 |
| 调度 | 到期表 + tick，`SKIP LOCKED` 领取，租期机制 |
| 入库 | 标准化；按「数据源 + 平台内 ID」去重；在榜记录；榜单快照 |
| 可靠性 | 事务性发件箱、幂等消费、失败事件退避重试 |
| 时光机 | 回看任一榜单在任一时刻的样子，并给出相对上一份快照的位次变化 |
| 检索 | 按标题或摘要里的文字查找收录过的条目 |
| 网页 | 热榜、榜单详情、数据源三个页面和全局搜索面板（8.3 节） |
| 入口 | 命令行、常驻工作进程、HTTP 接口（同时提供网页） |
| 录制与回放 | 每个 Feed 一份真实响应的录像，用于契约测试、离线运行与演示 |

### 18.2 验证结果

| 项目 | 结果 |
|---|---|
| 真实抓取 | 16 个 Feed 全部成功。一轮入库约 500 个条目 |
| 后端测试 | 128 个全部通过：单元与性质测试 67 个，契约测试 39 个，集成测试 22 个。整体覆盖率 92% |
| 后端静态检查 | pyright 严格模式 0 个错误；import-linter 的 6 条架构契约全部满足 |
| 前端测试 | 62 个全部通过 |
| 前端静态检查 | TypeScript 严格模式与 ESLint（带类型信息的严格规则集）均无报错 |
| 生产构建 | 脚本 377 KB（压缩后 121 KB），样式 29 KB，字体 90 KB |
| 浏览器实测 | 在真实数据上逐项操作过：拖动与键盘操作时间线、逐份翻看快照、搜索、手动抓取、页面切换、连不上服务时的提示与恢复、不存在的榜单与页面。桌面（1440、1024、768）与手机（390）宽度下各页面无横向溢出 |
| 动画 | 时刻切换时确认行位移动画与淡入动画被触发 |

尚未验证的：

- 连续运行数小时以上的表现。时间线目前只有约一小时的数据，24 小时与 7 天跨度下柱子排满时的样子没有看过。
- 熔断器在真实故障下的表现（只用模拟故障测试过）。「抓取受阻」「已暂停」这些状态在界面上的样子没有在真实故障下看过。
- 多个工作进程同时运行。
- Chromium 以外的浏览器。界面用了较新的 CSS 特性（`@starting-style`、视图过渡）；不支持的浏览器上只是没有这些过渡，功能不受影响，但没有实际测过。
- 读屏软件。语义标签和键盘操作都做了，但没有用读屏软件实际走一遍。

开发中发现并修复的缺陷：

- 幂等登记原先用 `rowcount` 判断是否插入成功，而驱动对 INSERT 不保证这个值，导致事件被误判为「已处理」而跳过。现已改用 `RETURNING` 判断，并有集成测试覆盖。
- 手机宽度下页面可以横向滚动几个像素。逐页量页面宽度才发现，截图上看不出来。原因有两处：数据源页表格里一个只给读屏软件看的元素，和时间线上一个隐藏着的悬停标签，都伸出了页面右边。已修复，四种宽度下逐页量过。

### 18.3 与原设计的差异

| 原设计 | 实际 | 原因 |
|---|---|---|
| 接入大模型做摘要、综述、语义判断 | 不接入 | 需求调整 |
| 用 Procrastinate 做任务队列 | 到期表 + Outbox 中继，自己实现 | 采集链路不需要通用的任务队列 |
| PostgreSQL 17 + pgvector | PostgreSQL 16 | 不需要向量；本机已有该镜像，另一个镜像下载很慢 |
| Python ≥ 3.13 | Python 3.14 | 内置 UUIDv7 |
| 原始条目存在 `fetch_runs` 里 | 随事件存在发件箱里 | 事件自带数据，内容上下文不必回头查询采集上下文 |
| 中继由数据库 NOTIFY 唤醒 | 进程内唤醒 + 2 秒轮询 | 调度与中继在同一进程，进程内通知就够了 |
| 快照表按月分区 | 普通表 | 数据量还小 |
| 条件请求（ETag） | 没做 | 多数接口不支持，收益小 |
| structlog、tenacity | 标准库 logging、手写重试 | 减少依赖 |
| 上下文的公开门面 `application/api.py` | 只有事件定义 | 目前没有跨上下文同步查询的需要 |
| Tailwind CSS + shadcn/ui | CSS Modules + 自己写的组件 | 要一套有自己面貌的界面，现成组件库的默认样子正是要避开的 |
| 热榜墙与时光机是两个页面 | 合成一个页面 | 回看时不必离开正在看的内容 |
| 榜单更新用 SSE 推送 | 每分钟轮询 | 榜单最快十分钟才变一次，轮询足够；SSE 留给实时提醒 |
| 检索用全文索引与分词 | `ILIKE` 子串匹配 | 目前只有几千条，子串匹配更直接；数据量上去后换成 7.3 节的方案 |
| TypeScript 最新版 | TypeScript 5.9 | 类型生成工具与 lint 工具还不支持更新的大版本 |

### 18.4 运行方式

在仓库根目录：

```bash
make install     # 安装后端与前端的依赖
make db          # 启动开发数据库（Docker）并建表
make worker      # 开始采集，常驻运行（占一个终端）
make web         # 构建网页并启动，然后打开 http://127.0.0.1:8787
make check       # 后端与前端的全部检查
```

改前端代码时用开发服务器，保存即生效：

```bash
make dev-api     # 接口，8787 端口
make dev-web     # 网页，http://127.0.0.1:5173（另开一个终端）
```

后端接口有改动时，执行 `make api-types` 重新生成前端用的类型。

命令行仍然可用（在 `backend/` 目录下）：

```bash
uv run buzzhive sources                 # 列出数据源与 Feed
uv run buzzhive preview weibo-hot       # 直接抓一次看结果，不需要数据库
uv run buzzhive fetch                   # 抓取全部并入库
uv run buzzhive board weibo-hot --at 2026-12-11T23:00    # 时光机
uv run buzzhive status                  # 各 Feed 的运行状况
```

离线或演示时设置 `BUZZHIVE_HTTP_MODE=replay`，所有抓取都从录像回放，不访问网络。全部配置项见 `backend/src/buzzhive/platform/settings.py`。

### 18.5 接下来

按 16.1 的顺序，下一步是 I2 剩下的部分：近重复检测、事件聚合、热度评分。做完之后，首页可以从「各平台各看各的」变成「同一件事只出现一次，按跨平台热度排序」。

---

## 附录 设计模式对照

| 模式 | 用在哪里 | 解决什么 |
|---|---|---|
| 端口与适配器（六边形） | 每个上下文的 `application` 端口与 `adapters` 实现 | 业务与技术解耦，可替换，可测试 |
| 策略 | 数据源适配器、HTTP 网关（真实 / 回放 / 录制）、通知器、渲染器 | 同一接口，多种可互换实现 |
| 模板方法 | 一次抓取的固定流程，适配器只填 `fetch` | 复用流程，约束扩展点 |
| 注册表与插件 | 适配器与通知器的装饰器注册 | 新增实现不改已有代码 |
| 解释器 | 声明式数据源的字段规格、订阅过滤规则 | 把变化表达为数据 |
| 规格 | 订阅过滤规则的组合，编译为谓词与 SQL | 规则可组合、可复用、可测试 |
| 状态 | 投递状态机、熔断器 | 状态相关行为集中管理 |
| 仓储 + 工作单元 | 聚合的持久化与事务边界 | 领域不感知数据库 |
| 领域事件 + 发布订阅 | 上下文之间的协作 | 松耦合 |
| 事务性发件箱 | 事件与业务数据同事务 | 不丢事件 |
| 幂等消费者 | `processed_events`、投递幂等键 | 重复执行无害 |
| 熔断、舱壁、重试、限流 | 出站调用 | 故障隔离与自愈 |
| 装饰器 | 出站 HTTP 客户端外包裹限速、缓存、指标 | 横切关注点不侵入业务 |
| 门面 | HTTP 网关：适配器只看到一个 `get()` | 隐藏内部复杂度，稳定边界 |
| 空对象 | 回放用的 HTTP 客户端、假通知器 | 测试与演示无需分支判断 |
| 组合根 | `entrypoints/bootstrap.py` | 依赖注入集中在一处 |
