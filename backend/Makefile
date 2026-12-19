# BuzzHive 后端常用命令。全部通过 uv 运行，不需要手动激活虚拟环境。

COMPOSE := docker compose -f ../deploy/compose.yaml

.PHONY: help install db-up db-down migrate check lint types arch test test-fast cov worker api record openapi

help:            ## 列出全部命令
	@grep -E '^[a-z-]+:.*## ' $(MAKEFILE_LIST) | awk -F ':.*## ' '{printf "  make %-10s %s\n", $$1, $$2}'

install:         ## 安装依赖（含 Python 3.14）
	uv sync --locked

db-up:           ## 启动开发数据库
	$(COMPOSE) up -d --wait

db-down:         ## 停止开发数据库（数据保留在卷里）
	$(COMPOSE) down

migrate:         ## 把数据库迁移到最新版本
	uv run alembic upgrade head

check: lint types arch test  ## 提交前的全部检查：规范、类型、架构规则、测试

lint:            ## 代码规范与格式
	uv run ruff check src tests migrations
	uv run ruff format --check src tests migrations

types:           ## 类型检查（严格模式）
	uv run pyright

arch:            ## 架构依赖规则（见 docs/ARCHITECTURE.md）
	uv run lint-imports

test:            ## 全部测试；集成测试需要 Docker 在运行
	uv run pytest -q

test-fast:       ## 只跑不需要数据库的测试
	uv run pytest -q tests/unit tests/contract

cov:             ## 测试覆盖率
	uv run pytest -q --cov=buzzhive --cov-report=term-missing:skip-covered

worker:          ## 启动工作进程（定时抓取）
	uv run buzzhive worker

api:             ## 启动 HTTP 接口，文档在 http://127.0.0.1:8787/docs
	uv run buzzhive api

openapi:         ## 导出接口定义，供前端生成类型
	uv run buzzhive openapi > ../frontend/src/api/openapi.json

record:          ## 重新录制全部数据源的样本
	uv run buzzhive record
