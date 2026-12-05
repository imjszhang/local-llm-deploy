# JS Mesh

面向个人 AI 工作环境的统一平台，连接模型推理、MCP 工具、应用入口、多设备 Agent 与 Git 项目管理。模型服务提供统一 API 网关。支持 llama.cpp、Ollama、Transformers Embedding、MLX Rerank、mlx-whisper 和 Qwen3-TTS（MLX）；当前主要验证平台为 macOS / Apple Silicon。

控制层使用 Python 标准库，不需要安装模型推理依赖。模型服务运行在各自的虚拟环境中。

## 快速开始

```bash
python3 -m venv .venv
.venv/bin/python -m pip install 'pip==25.3'
.venv/bin/python -m pip install -e .
./manage.sh registry init
./manage.sh config validate
./manage.sh list
```

已有 `models.json` 时跳过 `registry init`；重构不要求迁移已有权重或重写注册表。

模型下载需要下载依赖，推理依赖按需安装，见 [部署指南](docs/deployment.md)。

```bash
.venv/bin/python -m pip install -e '.[download]'
./manage.sh download <模型键> --dry-run
./manage.sh download <模型键>
./manage.sh plan <模型键>
./manage.sh start <模型键>
./manage.sh status --probe
./manage.sh start serve-ui
```

打开 [http://localhost:8888/](http://localhost:8888/) 进入应用首页，从这里打开知识库、视频库、运行监控、AI 探员总部和自行登记的入口。监控与模型对话在内置应用 `/monitor/`，探员总部在 `/agents/`；旧地址 `/monitor.html`、`/agents.html` 会跳到对应入口。通过本机地址访问时自动连接，网关在服务端读取 `.api-key`，根 Key 不传入浏览器；远程访问通过“访问设置”输入凭据。模型对话工作区支持本地推理测试，在“测试设置”中按模型配置思考开关、推理强度与预算，详见 [思考控制](docs/chat-reasoning.md)。启动无需 Node；前端开发和构建见 [frontend/README.md](frontend/README.md)。

局域网 MCP 服务由独立的 **MCP Hub** 提供，默认端口 `8899`，首个服务为 ComfyUI。首页的 [MCP Hub 管理页](http://127.0.0.1:8888/mcp-hub/) 可配置服务、独立启停、创建设备令牌及查看任务和日志；该页面使用管理员根密钥登录，Hub 离线时仍可管理。安装与客户端接入见 [MCP Hub 指南](docs/mcp-hub.md)。

多设备视频制作推荐使用 `8888` 原生设备网关：video-remake 入口为 `/remake-gateway/`，js-video 为 `/js-video/`，两者与统一网关在同一进程运行并各自保存登记元数据，无需独立的 `8787` / `8790` 服务。原 `/remake/` 制作工作台仍由独立 `8786` 服务提供。安装、旧登记迁移与回退要求见 [视频工作台与设备网关](docs/video-remake.md)。

## 日常管理

```bash
./manage.sh registry list
./manage.sh registry merge patch.json
./manage.sh config show --resolved
./manage.sh models --json
./manage.sh register <模型键> --path models/<安装目录> --quant <量化>
./manage.sh start <模型键> --port 8002 --model-dir models/<安装目录>
./manage.sh stop <模型键>
./manage.sh stop --all
./manage.sh logs <模型键>
./manage.sh remove <模型键> --quant <量化> --dry-run
```

`list/status/models` 为只读查询，失效 PID 记录由 `reconcile` 显式清理。Ollama 与外部服务默认只连接，不由 `stop --all` 停止。

## 统一 API

```bash
curl http://localhost:8888/v1/chat/completions \
  -H 'Content-Type: application/json' \
  -H 'Authorization: Bearer <API-Key>' \
  -d '{"model":"<模型键或别名>","messages":[{"role":"user","content":"你好"}]}'
```

网关提供 Chat、Embedding、Rerank、Whisper 和 TTS 路由。显式未知模型返回 404，离线模型返回 503。省略 `model` 时必须配置明确的默认模型；不存在默认配置时返回 400。

同一模型可通过注册表 `default_for: ["chat"]` 或 `DEFAULT_CHAT_MODEL` 等环境变量成为默认模型。模型的能力和具体后端分别声明，新增同类模型通常只需要修改注册表。

## 引擎更新

llama.cpp 的源码与模型权重分开管理。新构建采用明确 commit，旧构建保留用于回退。

```bash
./manage.sh engine register stable --directory /path/to/verified/llama.cpp --default
./manage.sh engine update candidate --revision <40位commit>
./manage.sh engine verify candidate
# 按 upgrade.md 完成真实模型验证后再选择默认版本
./manage.sh engine use candidate
./manage.sh engine rollback
```

模型可设置 `engine_profile` 绑定特定构建，`CPP_DIR` / `--cpp-dir` 仍可覆盖。详见 [升级指南](docs/upgrade.md)。

## 目录导航

```text
src/js_mesh/  核心实现：CLI、模型管理、网关、服务
config/examples/      可入库的配置模板
frontend/             监控前端源码、构建配置与浏览器测试
static/               已构建的监控页面及前端资源
templates/            模型推理提示模板
requirements/         分环境的依赖安装入口
constraints/          已验证的依赖版本
tests/                core / gateway / lifecycle / services / smoke
scripts/              维护工具及已有 launchd 启动入口
scripts/compat/       已迁移的旧手动命令
tools/                ffmpeg 等运行辅助入口
docs/                 部署、开发、架构、升级与验收文档
```

日常操作统一使用 `./manage.sh`；已安装包也提供 `js-mesh`。原根目录的手动脚本已移至 `scripts/compat/`，参数用法保留，旧根路径不再提供。新旧命令对照见 [旧命令迁移](scripts/compat/README.md)。新增业务代码放入 `src/`，文件放置规则见 [仓库目录说明](docs/architecture.md#仓库目录)。

根目录受版本控制的文件由 29 个减少到 11 个：README、`pyproject.toml`、两份忽略规则、`manage.sh` / `llm.py` / `bootstrap.py`，以及现有服务依赖的四个 Python 启动入口。依赖安装直接使用 `requirements/`，部署说明直接使用 `docs/deployment.md`。

真实配置 `models.json` / `engines.json` / `.api-key` / `.hf-env` 与 `models/`、`run/`、`logs/`、虚拟环境及引擎构建属于本地部署数据。它们继续沿用现有路径，不随源码目录整理迁移；配置模板说明见 [config/README.md](config/README.md)。

## 文档

- [架构与模块职责](docs/architecture.md)
- [部署与环境安装](docs/deployment.md)
- [Qwen3-TTS 独立服务部署](docs/qwen3-tts-deployment.md)（统一入口 8888，模型服务 8008）
- [API 与认证](docs/api-guide.md)
- [开发和测试](docs/development.md)
- [迁移说明](docs/migration.md)
- [兼容契约](docs/compatibility.md)
- [升级与回退](docs/upgrade.md)
- [验证记录](docs/validation.md)
- [重构计划](docs/refactoring-plan.md)
- [监控控制台实施与验收](docs/monitor-ui-plan.md)
- [Video Remake 视频工作台接入](docs/video-remake.md)
- [独立 MCP Hub 与 ComfyUI 接入](docs/mcp-hub.md)
- [Git 项目管理与私有托管](docs/git-service.md) · [实施计划](docs/git-service-plan.md)

### 本地模型对话

打开 [模型对话工作区](http://127.0.0.1:8888/monitor/#/chat)，本机自动连接（远程访问需设置凭据），选择 Chat 模型即可多轮交流、调整参数、停止/重新生成、查看用量与导出测试记录。监控页模型详情也提供“进入对话”入口。

会话自动保存到本机 `data/chat-history.sqlite3`，刷新或重启后可恢复；整个 `data/` 目录不提交 GitHub。凭据仍只存页面内存。保存范围与备份见 [会话存储](docs/chat-history.md)。停止接收不保证后端立即结束。操作及统计口径见 [前端使用说明](frontend/README.md#模型对话)。

### 独立知识库入口

`/knowledge/` 挂载独立运行的 js-knowledge-collector，默认上游为 `http://127.0.0.1:18790`，在 `models.json` 的 `knowledge.upstream` 中配置。先在 Collector 目录运行 `DB_PATH=/实际路径/data.db node cli/cli.js serve --host 127.0.0.1 --port 18790`，再验证 `/knowledge/api/v1/stats.json`；必须使用已有文章库。

本机网页服务由 LaunchAgent `com.js-knowledge-collector.web` 管理，日志位于 `~/.js-knowledge-collector/logs/web.log`。它独立于采集和调度服务；只启动采集服务不会自动提供网页。修改挂载配置后，网关通常在 30 秒内刷新。

## 从 Local LLM Deploy 迁移

项目现名 **JS Mesh**。新安装使用 `js-mesh` 命令、`js_mesh` Python 包及 `JS_MESH_*` 环境变量；`local-llm` 命令、旧模块入口与旧环境变量保留兼容。浏览器存储键、设备 ID、鉴权协议和 API 路径保持兼容。已有部署需按[改名迁移指南](docs/js-mesh-migration.md)迁移服务配置及数据目录，不能仅重命名运行中的部署目录。
