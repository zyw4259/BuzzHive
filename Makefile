# BuzzHive：整个项目的常用命令。
# 更细的命令在 backend/Makefile（make -C backend help）和 frontend/package.json 里。

.PHONY: help install db worker web dev-api dev-web api-types check

help:        ## 列出全部命令
	@grep -E '^[a-z-]+:.*## ' $(MAKEFILE_LIST) | awk -F ':.*## ' '{printf "  make %-10s %s\n", $$1, $$2}'

install:     ## 安装后端与前端的依赖
	$(MAKE) -C backend install
	cd frontend && npm install

db:          ## 启动开发数据库（Docker）并建表
	$(MAKE) -C backend db-up migrate

worker:      ## 开始采集，常驻运行
	$(MAKE) -C backend worker

web:         ## 构建网页并启动，然后打开 http://127.0.0.1:8787
	cd frontend && npm run build
	$(MAKE) -C backend api

dev-api:     ## 开发用：只启动接口（8787 端口）
	$(MAKE) -C backend api

dev-web:     ## 开发用：前端开发服务器，http://127.0.0.1:5173，保存即生效
	cd frontend && npm run dev

api-types:   ## 后端接口改动后，重新生成前端用的类型
	$(MAKE) -C backend openapi
	cd frontend && npm run gen:api

check:       ## 全部检查：后端（规范、类型、架构、测试）与前端（类型、规范、测试、构建）
	$(MAKE) -C backend check
	cd frontend && npm run check && npm run build
