# Git 核心服务实施计划

日期：2026-12-06。状态：本机实现及两个独立 Agent 验证已完成；第二台真实设备按用户决定后续接入。

目标是以统一项目入口管理私有 Git 托管，以及本机和多设备上的 clone、分支与 worktree。首版采用 Gitea 原生进程与 SQLite，新增独立 `git-service` 和设备 Agent，复用当前网关、前端技术栈和本机生命周期管理。

本文保留已确认的实施契约。实际命令与运维方式见[使用指南](git-service.md)，本次范围、验证结果和后续设备接入见[验收记录](git-service-validation.md)。

## 1. 交付范围与默认决策

首版按单管理员、可信设备、macOS / Apple Silicon 环境实施。仓库协作者由 Gitea 的账号与仓库权限管理。项目控制台先服务管理员，团队级项目授权在引入多用户身份后扩展。

| 项目 | 实施决定 |
| --- | --- |
| 统一入口 | 网关应用 `/projects/`，展示项目、仓库、工作区、设备与任务 |
| 托管服务 | Gitea，固定发布版本和校验摘要，原生运行，数据库使用 SQLite |
| 项目服务 | 独立 Python 进程 `git-service`，业务数据使用独立 SQLite |
| 设备执行 | 本机和远端使用同一 Agent 协议，Agent 主动领取任务并执行本地 Git |
| 前端 | 复用仓库现有 Vue / TypeScript 与组件，增加项目页面构建入口 |
| Git 传输 | SSH 或 HTTPS 直接访问 Gitea 的正式地址 |
| 身份与凭据 | 项目管理员会话、Agent 设备令牌、Gitea API 凭据、Git SSH/HTTPS 凭据各有用途 |
| 已有项目 | 显式登记原位置，保存已有 remote 绑定，新增托管关系由用户选择 |
| 第一批写操作 | clone、fetch、创建分支/worktree、选定文件提交、普通 push、仅快进更新 |

首个里程碑交付私有托管与本机完整工作流。本次已用两个独立本机 Agent 验证设备登记、执行与状态恢复，并完成备份恢复；真实第二台设备及其网络接入留待后续验收。MCP、Forgejo 适配、CI/CD、网页冲突编辑器以及跨设备传递未提交文件列入后续扩展。

## 2. 当前项目接入依据

| 现有实现 | 可复用部分 | 接入工作 |
| --- | --- | --- |
| [应用登记](../src/local_llm_deploy/gateway/app_registry.py) | `kind: http`、前缀挂载、首页发现、本地应用配置 | 注册 `/projects/`，保持资源与 API 在挂载路径下可访问 |
| [应用认证](../src/local_llm_deploy/gateway/mounted_auth.py) | 应用 cookie、同源校验、`signed-v1` 上游认证 | 增加应用级显式登录策略，项目服务验证签名、时间窗和 nonce |
| [MCP Hub 控制器](../src/local_llm_deploy/mcp_hub/controller.py) | CLI/Web 共用配置和生命周期操作，服务停止时仍可管理 | 建立 Git 服务控制器和网关管理接口 |
| [生命周期类型](../src/local_llm_deploy/lifecycle/types.py) | `ServiceSpec`、PID、日志、HTTP ready、process/launchd | 为 Git 服务和 Gitea 分别构造启动描述 |
| [runner](../src/local_llm_deploy/lifecycle/runner.py) 与 [CLI](../src/local_llm_deploy/cli.py) | 现有启停命令 | 将 MCP Hub 特例收敛为小型核心服务分派，明确模型配置依赖 |
| [原生设备网关](../src/local_llm_deploy/gateway/native_devices.py) | 配对、心跳、在线状态的设计经验 | Git 设备独立身份、工作区模型、任务领取与执行结果协议 |
| [前端](../frontend/README.md) | Vue、构建产物发布、组件与浏览器验证 | 增加项目页面及管理入口，构建检查覆盖新产物 |

当前应用会话支持局域网同源自动登录。项目应用默认使用显式管理员凭据建立会话，并由配置校验固定该策略。现有应用继续使用各自配置策略。

当前 HTTP handler 会完整缓冲请求体，普通应用挂载还拒绝 chunked 上传。因此 8888 承接有界管理请求和状态数据，Git pack、SSH 和 LFS 通过托管服务的独立入口传输。

`ServiceSpec` 描述一个进程的主要 HTTP 地址。Gitea 可复用 HTTP 就绪检查及 PID 归属检查，SSH 监听另做启动预检与功能探测。Agent 为主动连接进程，使用专用进程监督和心跳观测，避免为其增加人为的 HTTP 就绪端口。

## 3. 运行结构与状态归属

```mermaid
flowchart TD
    UI[项目页面 /projects/] --> GW[8888 网关]
    GW --> GS[git-service]
    GS --> DB[(项目与任务 SQLite)]
    GS -->|托管 API| GT[Gitea]
    AG[本机或远端 Agent] -->|登记、领取任务、上报| GW
    AG -->|本地 Git| WS[clone / worktree]
    AG -->|Git SSH / HTTPS| GT
    GT -->|事件通知| GS
```

- Gitea 拥有托管仓库、账号权限、PR、Issue 和托管数据库。项目服务通过 API 读取和操作，仓库内部文件由 Gitea 管理。
- `git-service` 拥有项目关系、设备授权、工作区摘要、任务与审计。仓库摘要标记采集时间，设备离线时显示最后观测结果。
- Agent 拥有本机路径映射、设备凭据、任务执行日志和 Git 子进程。中心发送已登记 workspace ID，Agent 在允许的根目录内解析实际路径。
- 网关拥有访问入口及本机服务控制。Git 服务停止后，独立管理入口仍可读取配置、启动服务和查看日志。

`git-service` 与 `gitea` 是两个同级受管理进程，各有 controller、PID、日志和 LaunchAgent。Git 服务可独立启动，自身健康与 Gitea HTTP、SSH、仓库存储的可用性分别报告。Gitea 离线时仍可读取已有项目和工作区信息，托管操作返回明确的不可用状态。

托管 API 首版实现 Gitea 一个适配器，接口覆盖仓库创建/查询、连接验证和 PR 摘要。后续需要第二种托管产品时再扩展适配层。

## 4. 数据模型与持久化

| 对象 | 关键字段与约束 |
| --- | --- |
| Project | 稳定 ID、名称、描述、归档状态、revision，可绑定多个 Repository |
| Repository | 稳定 ID、托管实例 ID、provider repository ID、显示名称、remote 绑定；URL 和仓库名称允许变化 |
| Device | 稳定 ID、设备名称、Agent/协议版本、能力、令牌校验值、最后心跳、撤销时间 |
| Workspace | 稳定 ID、Repository ID、Device ID、设备本地路径、clone 标识、Git common dir、主/附加 worktree 类型 |
| WorkspaceSnapshot | HEAD、分支、upstream、修改计数、冲突/合并状态、ahead/behind、采集序号、采集时间、最近 fetch 时间 |
| Job | ID、操作类型、执行方、目标仓库/设备/工作区、结构化参数、前置条件、幂等键、状态、attempt、领取凭据、时间和结果 |
| AuditEvent | 操作者、操作目标、job ID、结果摘要与时间，敏感参数脱敏 |

一个 clone 的多个 worktree 共享同一个设备内 clone 标识。另一个设备上的 clone 拥有自己的标识。跨设备仓库关联使用明确 Repository ID，并由管理员确认已有仓库的绑定。路径、remote URL、目录名只作为登记线索。

工作区登记覆盖普通仓库、`.git` 文件形式的 linked worktree、detached HEAD、空仓库和缺失 upstream。子模块单独登记为可操作工作区后再执行写操作。对 dirty、冲突、正在 merge/rebase 的状态给出具体操作约束。

移除登记只移除管理关系。删除托管仓库或设备目录使用独立操作，首版先提供归档和移除登记。

项目服务保存配置与元数据，Git 工作目录继续位于设备上。建议存储布局如下，实际端口和绝对路径在安装阶段校验后写入私有配置。

```text
data/git-service/
  config.json                 # schema_version、revision、监听与托管实例配置
  state.sqlite3               # 项目、仓库、设备、工作区摘要、任务、审计
  secrets/                    # 应用验证密钥、Gitea API 凭据等
data/gitea/
  custom/conf/app.ini         # 托管配置
  data/                       # SQLite、LFS、附件等，由配置明确实际位置
  repositories/               # 托管 Git 仓库
run/git-service.pid
run/gitea.pid
logs/git-service.log
logs/gitea.log

~/.local-llm/git-agent/        # 每台执行设备自己的状态目录，可配置
  config.json                 # 中心地址、允许根目录、设备身份
  token                       # 本设备令牌
  state.sqlite3               # workspace 映射与执行账本
```

SQLite 使用事务、版本化 schema 和有界忙等待。设备上报按设备及工作区序号接收，旧快照不得覆盖新快照。项目元数据更新采用 revision 前置条件。运行数据、凭据与备份纳入 Git 忽略，敏感文件使用当前用户读写权限。

## 5. 接口与认证契约

以下 URL 为拟定接口。业务响应包含稳定 ID、revision/observed_at，列表分页，diff 和日志设置大小上限及截断标记。

| 入口 | 用途与授权 |
| --- | --- |
| `/projects/` | 项目 UI，`kind: http` 挂载到 loopback Git 服务 |
| `/projects/api/v1/gateway-session` | 复用应用会话入口，项目应用显式登录 |
| `/projects/api/v1/projects`、`repositories`、`workspaces` | 管理关系、读取快照、仓库摘要，验证应用授权 |
| `/projects/api/v1/jobs`、`jobs/<id>` | 提交结构化操作、查询进度与结果 |
| `/git-admin/`、`/git-admin-api/v1/` | 网关直接提供服务配置、plan/start/stop/restart/status/logs，使用管理员认证 |
| `/git-agent-api/v1/` | 设备配对、心跳、任务领取、续租、完成和快照上报，验证设备令牌 |
| Git 服务内部 webhook 路径 | 校验 Gitea 签名和 delivery ID，刷新托管摘要 |

网关对 Agent 路径做精确路由、请求大小限制与有限转发，保留设备认证给 Git 服务验证，剥离客户端伪造的内部授权头。Agent 令牌仅访问本设备获授工作区及任务。管理员通过项目服务签发有时效、一次性配对码，设备完成登记后得到独立令牌。撤销后停止领取与续租，已在设备执行的 Git 操作由管理员核对实际结果；旧令牌的迟到报告不能恢复设备权限或自动更新任务终态。

项目服务在 loopback 监听，浏览器管理 API 验证 `signed-v1`，拒绝缺失、过期和重放断言。设备 API 验证设备令牌，配对入口验证一次性配对码，webhook 验证 Gitea 签名，各类凭据仅适用于对应入口。挂载静态资源通过构建 manifest 明确允许匿名读取的文件，业务 API 始终校验对应权限。前端使用挂载路径内的相对 URL，认证启动和刷新深链接均纳入浏览器验收。

Gitea API 凭据保存于服务端，按实际端点使用最小范围授权。设备通过自身 SSH key 或 Git credential helper 访问仓库。浏览器和设备不接收网关管理员根密钥。远端 Agent 配置可信 HTTPS 地址或受保护的专用网络入口，证书验证默认开启。

Gitea webhook 使用签名和 delivery ID 去重，定期 API 对账补齐遗漏事件。首版本机流程先以 API 对账实现，webhook 在多设备阶段加入。托管事件只刷新托管状态，本地修改仍依赖 Agent 上报。

## 6. Git 操作与任务恢复

Agent 使用 argv 列表调用系统 Git，按操作类型验证参数。路径必须属于已登记工作区或允许的 clone 目标根目录，检查符号链接解析、路径穿越、选项注入和 remote 配置。禁用交互式凭据提示，缺少凭据时任务返回可操作错误。仓库 hooks 与 Git 配置可能执行本机程序，因此登记和写权限限于管理员认可的仓库，执行身份为该设备用户。

状态采集使用机器可解析的 Git 输出，例如 `status --porcelain=v2 --branch -z` 与 `worktree list --porcelain`。ahead/behind 同时展示最近 fetch 时间。读取 diff 时关闭外部 diff/textconv 执行，返回内容按纯文本转义。

第一批操作契约如下。

| 操作 | 执行约束与结果 |
| --- | --- |
| 登记已有工作区 | 校验真实仓库根目录和 common dir，显示 remote 候选，管理员确认关联 |
| clone | 指定 Repository ID、设备和目标目录；按设备与规范化目标路径加锁，检测已有目录，部分失败保留任务归属及可恢复状态 |
| fetch | 指定 remote，更新远端跟踪引用并发布新快照 |
| 创建分支/worktree | 指定基准 commit 和受控路径，校验名称、占用分支和目标目录 |
| 选定文件提交 | 预览路径、diff 与 HEAD；执行前重新验证 HEAD、index 和选定文件状态，明确提交全部内容；已有 staged 内容冲突时返回可理解的拒绝原因 |
| push | 明确 remote、本地 ref、远端 ref 和预期本地 HEAD，普通 push，返回远端 ref 观测结果 |
| 仅快进更新 | fetch 后校验干净工作区和祖先关系，分叉或冲突进入待处理状态 |

初版提交按完整文件选择，后续再增加逐 hunk 暂存。写任务按设备内 canonical Git common dir 串行执行，覆盖同一 clone 的所有 worktree，并保留 Git 自身锁检查。编辑器或外部 Git 不受 Agent 锁控制，执行前后再次核对前置条件与结果。

任务状态为 `queued → leased → running → succeeded / failed`，另有 `cancelled` 和 `uncertain`。设备任务绑定指定 Device，托管仓库创建等操作由项目服务执行并记录独立的执行方。clone 和创建 worktree 先预留 Workspace ID，标记为待创建，再由 Agent 建立本地路径并幂等确认登记。clone 成功后记录 common dir，后续写操作使用 common dir 锁；worktree 创建同时持有原仓库 common dir 锁和目标路径锁，统一锁顺序。

中心事务领取时绑定 device、attempt 与随机领取凭据，续租和结果上报必须匹配。每设备 Agent 只运行一个受监督实例，首版一次执行一个 Git 作业，并在本地账本中记录开始、子进程身份、前后 HEAD 和结果。

- 同一幂等键和相同请求返回已有 job，相同键搭配不同内容返回冲突。
- 只读采集允许有界重试。写任务领取后发生断连、进程退出或租约过期，先进入 `uncertain`，暂停同一 clone 后续写任务。
- 恢复时读取 Agent 执行账本和实际仓库状态核对。commit 不能仅凭提交消息认定成功，push 需核对目标远端 ref，无法证明结果时交管理员处理。
- Agent 收到重复 job 时复用本地账本结果。租约到期后，仍允许原设备以原 attempt 提交对账结果；已被明确替代的 attempt 只能补充审计信息，不能覆盖新结果。恢复执行前先确认旧子进程已退出，避免并行重复操作。
- 排队任务可以取消。运行任务支持尽力终止，最终状态以子进程和 Git 状态核对为准，连接关闭不直接判定取消成功。

首版使用中心 SQLite 和设备本地账本即可实现上述契约。首个本机写操作阶段就完成恢复机制，再复用到远端设备。

## 7. 代码落点

下列模块按阶段实际需要创建，命名可在实现时随现有接口调整。

```text
src/local_llm_deploy/
  git_service/
    config.py                 # 独立配置、revision、路径与托管实例定义
    store.py                  # 项目关系、快照、任务和 schema 迁移
    controller.py             # CLI/Web 共用生命周期操作
    server.py                 # 项目 API、设备 API、静态资源服务
    hosting.py                # Gitea API 适配与对账
    gitea_controller.py        # Gitea 独立进程、HTTP/SSH 观察与部署配置
    jobs.py                   # 任务状态、领取与恢复
  git_agent/
    cli.py                    # 登记、前台运行、状态和本机服务安装
    client.py                 # 配对、心跳、领取与上报
    workspace.py              # 本地登记、Git 状态与操作
    journal.py                # 执行账本、设备内锁和恢复
  gateway/git_admin.py        # 服务离线时的管理与 Agent 精确转发
  lifecycle/core_services.py  # 少量静态 descriptor/controller 分派

frontend/src/features/projects/
frontend/vite.projects.config.ts
frontend/scripts/export-projects.mjs
static/projects.html
static/projects-assets/
scripts/install-gitea.py
config/examples/git-service.json.example
```

复用 `backends/builders.py` 生成 `git-service` 与 `gitea` 的启动描述。核心服务分派先覆盖 MCP Hub、Git 服务和本项目托管的 Gitea，声明配置依赖与管理方式。`serve-ui` 和模型原有入口只在实际需要处接入。

计划提供 `./manage.sh plan|start|stop|restart|status|logs git-service` 及对应 `gitea` 操作，补齐 foreground 与 daemon 的现有运行方式。安装器支持固定版本、已有二进制、独立数据目录、明确端口和 dry-run。配置支持连接已有 Gitea，此模式下其生命周期归原部署管理，本项目拒绝对该实例执行启停和升级。

`status` 汇总应展示已配置但停止的核心服务，并提供独立核心服务查询入口，使损坏的模型配置不影响查询。新增核心服务 key 与现有模型重名时报告冲突，安装前解决命名。`stop --all` 保持现有模型范围，核心服务通过具名命令控制。用户需同时启动整套 Git 组件时，由显式 Git 管理操作按 Gitea、Git 服务、Agent 的依赖顺序编排。

## 8. 分阶段工作与验收

### P0：固定接口和验证接入基础

交付项目/仓库/工作区/job 的 schema、API 错误与认证契约、安装配置样例及小范围核心服务分派。确认 Gitea HTTP/SSH 地址、数据目录、运行用户和 Agent 允许根目录的配置方式。

验收覆盖配置冲突、旧配置默认值、模型配置损坏时核心服务可启动、现有 MCP Hub CLI 行为，以及配置/查询的只读语义。检查当前 monitor 的 app kind 校验与后端输出契约，新应用接入通过现有 DTO。

### P1：部署与管理 Gitea

实现可重复安装、固定版本/摘要、SQLite、HTTP 与 SSH 端口预检、独立启动描述、日志与生命周期操作。首次管理员创建通过本机受限流程完成，秘密写入受限文件，安装流程记录每一步实际结果。托管地址固定后生成 clone URL，网页登录及 Git 认证使用 Gitea 自身体系。

验收在独立测试数据目录创建私有仓库，完成 SSH clone、commit、push、fetch，以及用户权限拒绝。验证重复安装、端口冲突和失败后重新运行，完成第一次托管数据备份与恢复。实施时记录具体 Gitea/Git 版本和平台。

### P2：项目服务、只读 Agent 与项目页面

实现 Project/Repository/Device/Workspace 存储、Gitea API 连接、已有仓库登记、本机 Agent 配对与状态上报。提供项目列表、项目详情、工作区列表、分支/修改/diff、Gitea 仓库和 PR 链接。应用显式登录、静态资源发布和离线服务管理在此阶段完成。

验收使用现有目录结构的临时 Git 夹具，覆盖空仓库、dirty、detached HEAD、linked worktree、缺失 upstream、路径含空格与 Unicode、设备掉线、重复和乱序快照。刷新页面和重启服务后项目关系可恢复。浏览器验证相对路径、会话过期、未授权访问和深链接。

### P3：本机写操作完整流程

实现持久任务领取、Agent 执行账本、common dir 写锁、前置条件校验，以及第 6 节的操作集合。仓库创建与本地项目绑定保存操作记录，Gitea 创建成功而本地写入中断时按托管实例和仓库唯一标识对账恢复。

验收完成“创建项目 → 创建私有仓库 → 本机 clone → 预览并创建首个提交 → 创建分支/worktree → push → 页面确认结果”。加入 Git 服务和 Agent 中断、重复点击、领取成功但响应丢失、commit 完成但结果丢失、push 完成但返回超时、外部 Git 改变 HEAD、两个 worktree 并发写的场景。结果不确定时界面显示待核对状态，后续写任务受阻直到恢复。

**P3 完成为首个可用里程碑。** 用户能够完成私有托管和本机工作区的日常流程，恢复机制已经覆盖实际写操作。

### P4：第二台设备与跨设备管理

将同一 Agent 安装到第二台设备，完成 HTTPS/受保护网络接入、独立令牌、允许目录、协议版本协商、领取能力匹配、断线重连和撤销。项目页显示每个工作区的设备、采集时间、最近 fetch 和任务归属。加入 Gitea webhook 和定期对账。

验收两台设备在同一项目上各自 clone 和 worktree，完成设备 A 提交/push、设备 B fetch/快进更新。测试 B 离线排队、重连、令牌撤销、重复事件、中心重启和旧 Agent 协议拒绝。多设备同步通过已提交 Git 历史进行，未提交修改状态在界面明确展示。

### P5：交付部署、升级与恢复

完成部署指南、API/认证说明、运维入口、备份恢复流程和最终验收记录。按备份批次记录 Git 服务、Gitea、Agent 协议与数据库版本，验证有任务运行时的维护操作。

验收从备份恢复到独立目录，确认私有仓库历史、项目绑定、账号权限、设备撤销状态和任务恢复一致。重新签发或核对设备令牌后恢复 Agent 连接。升级失败后能够按已验证版本及一致数据备份恢复。

**P5 完成为完整首版。** 两台设备、私有 Git 托管、统一项目 UI、写任务恢复和运维文档均有实际验收记录。

后续按需求增加 MCP、Forgejo 适配、团队项目权限、受控合并/冲突编辑、逐 hunk 暂存、LFS 专项容量验证及 CI/CD。MCP 调用同一项目/任务 API，并重新明确仓库读写权限。

## 9. 验证与发布顺序

普通自动化验证使用临时仓库、临时端口、假托管 API 与假设备，覆盖数据一致性、认证边界、任务恢复和 Git 参数边界。真实 Gitea 测试使用独立实例及测试账号，macOS launchd 验证遵循仓库现有显式启用方式。

| 层级 | 关键验证 |
| --- | --- |
| core | 稳定身份、schema 迁移、revision 冲突、路径与 remote 校验 |
| lifecycle | 新服务与 MCP Hub 的具名启停、模型配置独立性、重复操作、端口和 PID 归属 |
| gateway | 管理员与设备认证、跨应用授权拒绝、签名重放、请求限额、静态资源和子路径 |
| Git/任务 | Git 夹具实际操作、common dir 并发、部分失败、失联核对、重复任务 |
| frontend | DTO、项目页交互、明确操作预览、任务失败与 uncertain、会话和深链接 |
| smoke | 固定版本 Gitea、SSH 私有仓库流程、两台设备、备份恢复 |

每阶段先完成相关层的验证，再运行受影响的已有检查。最终执行仓库完整 Python 测试与前端 typecheck、test、构建一致性检查，并进行新增流程的浏览器验收。真实服务测试与普通测试分别记录。

发布顺序为准备 Gitea 及地址 → 启动 Git 服务 → 安装本机 Agent → 发布网关与前端 → 登记一个试用项目 → 验收本机流程 → 加入第二台设备。首次载入网关 Python 代码需要按现有方式重启 `serve-ui`，之后应用登记更新沿用热刷新。

Gitea 的固定版本在 P1 开始时从官方发行中选择并验证，计划本身不绑定浮动的 latest。HTTP/SSH 端口和正式 URL 经环境探测后确定，写入配置并用于 clone URL 验收。

## 10. 备份、升级和回退

备份覆盖 Gitea 的仓库、数据库、配置、LFS/附件及必要密钥，同时覆盖项目服务数据库、配置与秘密文件。设备工作目录的未提交内容属于设备备份范围，执行账本随 Agent 状态备份。备份存放在工作目录之外。

维护时先暂停领取新写任务，等待运行任务结束或记录为待核对，再按 Gitea 官方要求停止服务以取得一致备份。记录版本、schema 和备份摘要。恢复后先核对任务和设备撤销状态，再恢复领取。

应用代码兼容当前 schema 时允许切换回上一已验证版本。若发生不向后兼容的数据库迁移，回退使用配套数据备份，并显式核对备份后的新提交、PR、授权与任务变化。恢复到独立目录演练后再切换正式服务。

## 11. 参考资料

- [项目架构](architecture.md)、[开发规范](development.md)、[HTTP 应用认证](http-app-auth.md)、[MCP Hub](mcp-hub.md)。
- [Gitea 二进制安装](https://docs.gitea.com/installation/install-from-binary/)，支持 darwin-arm64 与 SQLite。
- [Gitea 反向代理](https://docs.gitea.com/administration/reverse-proxies/)，包含正式地址和子路径要求。
- [Gitea 配置](https://docs.gitea.com/administration/config-cheat-sheet/)，区分 HTTP、SSH 展示地址与实际监听。
- [Gitea API](https://docs.gitea.com/development/api-usage/) 与 [webhook](https://docs.gitea.com/usage/repository/webhooks/)。
- [Gitea 备份恢复](https://docs.gitea.com/administration/backup-and-restore/)。
- [Git worktree](https://git-scm.com/docs/git-worktree) 与 [Git status](https://git-scm.com/docs/git-status)。
