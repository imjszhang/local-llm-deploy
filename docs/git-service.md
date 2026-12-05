# Git 项目管理与私有托管

Git 项目入口位于 `/projects/`。它关联项目、Gitea 私有仓库和各设备的 clone / worktree，并记录 Git 操作任务。`/git-admin/` 提供独立的服务配置、启停与日志入口。

首版使用单管理员项目控制台、Gitea 账号权限、设备专用 Agent 令牌。当前部署目标为 macOS / Apple Silicon。多设备协议先使用两个独立 Agent 状态目录验证，随后已接入真实 MacBook Pro，并完成跨设备 Git 操作和 SSH 隧道自动重连验证。两台设备已迁移至 JS Mesh 名称与路径，保留原设备身份。实际验收结果见[本次交付记录](git-service-validation.md)。

## 安装与启动

控制层和 Agent 使用 Python 标准库及系统 Git。前端构建使用现有 `frontend/` 环境，生产运行使用已构建资源。

从项目根目录运行安装预览。安装器默认选择固定 Gitea 发布版本，下载后校验摘要。默认 HTTP 端口为 `3001`、内置 SSH 为 `2222`、Git 项目服务为 `8900`，8888 继续提供统一入口。

```bash
./manage.sh git-service install --dry-run
./manage.sh git-service install
./manage.sh plan gitea
./manage.sh plan git-service
./manage.sh start gitea
./manage.sh start git-service
./manage.sh status --core --json
```

也可以使用 `python3 scripts/install-gitea.py --dry-run`。已有下载文件可通过 `--binary /absolute/path/gitea --sha256 <摘要>` 指定。安装器会检查路径、端口和配置冲突，重复安装读取已有状态。配置中实际 HTTP/SSH 地址决定生成的 clone URL。

安装结果返回 Gitea 初始管理员凭据文件的路径，文件只允许当前用户读写。Gitea API 令牌由安装过程保存到项目服务的秘密目录。需要通过 Gitea 网页给实际执行设备配置 SSH 公钥，或在设备上使用 Git credential helper 配置 HTTPS 凭据。

首次载入网关新代码，需要按现有部署方式重启 `serve-ui`，再打开 `/git-admin/` 与 `/projects/`。后续应用登记更新沿用网关热刷新。

更新项目页面资源后，重新登记构建清单中的资源哈希；该命令也可用于修改监听地址后的入口登记。

```bash
npm --prefix frontend run build:projects
./manage.sh git-service mount
```

```bash
./manage.sh stop serve-ui
./manage.sh start serve-ui
```

服务按具名入口独立管理。

```bash
./manage.sh restart git-service
./manage.sh logs git-service --no-follow --lines 100
./manage.sh logs gitea --no-follow --lines 100
./manage.sh stop git-service
./manage.sh stop gitea
```

`./manage.sh list --core` 和 `status --core` 在模型配置缺失或损坏时仍可查询基础服务。`stop --all` 使用原有模型范围。连接已有 Gitea 时配置 `gitea.management=external`，生命周期由原部署管理。

## 登记设备与工作区

在项目页面创建设备配对码。配对码十分钟有效，使用一次后失效。每台设备安装本 Python 包后执行以下命令，`--root` 指定 Agent 允许操作的本机根目录，可重复传入。

```bash
./manage.sh git-agent --home ~/.js-mesh/git-agent pair \
  --url http://127.0.0.1:8888 \
  --code <页面生成的配对码> \
  --name 本机 \
  --root /absolute/path/to/projects
./manage.sh git-agent --home ~/.js-mesh/git-agent run
```

另一台设备使用可以访问的中心地址。远端部署使用可信 HTTPS 或受保护的专用网络，Agent 默认验证证书。设备主动领取任务，中心无需主动访问设备的 HTTP 端口。

当前 MacBook Pro 通过中心发起的 SSH 反向隧道接入，Agent 使用 `http://127.0.0.1:18888`，对应中心网关 `8888`；远端 loopback `3001`、`2222` 分别连接中心 Gitea HTTP、SSH。它的允许目录为 `/Users/jszhang/github`，设备状态和令牌保存在 `~/.js-mesh/git-agent`。Agent 与隧道由两端用户 LaunchAgent 管理，休眠或退出登录期间可能离线。此设备已经配对，不应再次执行 pair 覆盖现有身份。

名称迁移时保留旧路径兼容链接和 Git SSH 主机信任身份。具体切换范围及回退备份见[JS Mesh 迁移记录](js-mesh-migration.md)。

macOS 可为已配对的 Agent 安装独立 LaunchAgent。

```bash
./manage.sh git-agent --home ~/.js-mesh/git-agent daemon install
./manage.sh git-agent --home ~/.js-mesh/git-agent status
./manage.sh git-agent --home ~/.js-mesh/git-agent daemon uninstall
```

验证两个独立 Agent 时，为第二个 Agent 指定不同的 `--home`、名称和允许目录，并单独配对。每个状态目录有自己的设备身份、凭据、工作区映射和任务账本。

在项目页创建项目，创建 Gitea 私有仓库或关联已有 remote，再选择目标设备登记已有工作区或执行 clone。一个项目可以关联多个仓库，同一仓库可以在多台设备拥有多个 clone / worktree。项目 ID 与仓库 ID 独立于目录和 URL。

## 日常 Git 操作

页面展示分支、HEAD、修改状态、最后观测时间和最近 fetch 时间。ahead/behind 根据设备已经获取的远端跟踪引用计算。设备离线时保留最后快照并显示设备状态。

操作支持状态采集、diff、fetch、创建分支、创建 worktree、按完整文件提交、普通 push 和仅快进更新。提交前先选择文件并预览，执行时检查 HEAD、index 和文件内容是否仍与预览一致。发生变化时重新采集和预览。

同一个 clone 的多个 worktree 共用写锁。每个设备首版一次运行一个 Git 作业。设备使用自身 Git 身份、SSH key 和 credential helper 执行命令。缺少凭据时返回错误，服务不会停在交互式密码提示。

移除工作区登记只移除管理记录。项目支持归档，实际设备目录和托管仓库的删除需在对应工具中显式处理。

## 任务状态与恢复

任务按 `queued → leased → running → succeeded / failed` 流转，也可能进入 `cancelled` 或 `uncertain`。请求幂等键防止重复点击创建重复操作。设备执行账本保存任务身份和结果，回执丢失后重新发送已保存结果。

任务失联或租约到期后进入 `uncertain`，同一 clone 的后续写任务暂停。设备恢复连接时，以原 attempt 和领取凭据补报并核对实际结果。单纯租约过期不会重新执行写操作。

若 Agent 执行账本无法证明完成结果，在任务页查看错误、设备日志、当前 HEAD 和远端 ref。确认旧进程已退出后，通过人工核对入口记录结论和说明，再允许后续写任务。人工核对调用需要 `confirmed_stopped=true`、`status` 和 `note`。

设备撤销后旧令牌无法领取、续租或完成任务。已经运行的 Git 子进程可能仍需在设备侧核对。撤销不会自动重建身份，重新接入需要新的配对。

## 配置、接口与凭据

`./manage.sh git-service config` 显示当前配置。保存修改时提供包含当前 revision 的 JSON 文件，配置冲突会要求重新加载。

```bash
./manage.sh git-service config --file /absolute/path/git-service.json
```

修改 `git-service` 的监听地址后，重新登记应用并重启服务。已安装的托管 Gitea 会对照 `app.ini` 校验 HTTP/SSH 地址、端口和数据目录；仅修改控制台配置不会自动迁移已有实例，配置不一致时启动和重启会拒绝执行，重启不会先停止现有进程。需要变更这些值时，先备份并停止服务，在独立恢复目录同步调整配置与 `data/gitea/custom/conf/app.ini`，验证后再切换。

| 数据位置 | 用途 |
| --- | --- |
| `data/git-service/config.json` | 监听地址、Gitea 连接、应用绑定和密钥文件引用 |
| `data/git-service/state.sqlite3` | 项目、仓库、设备、工作区快照、任务和审计 |
| `data/git-service/secrets/` | Gitea API 令牌、应用验签密钥、内部令牌、webhook 密钥 |
| `data/gitea/` | Gitea 配置、数据库、仓库、LFS 与附件 |
| `~/.js-mesh/git-agent/` | 当前设备配置、令牌、工作区映射、执行账本及日志 |

这些目录属于本地部署数据。项目页面需要显式管理员登录，应用会话限定在 `/projects/`。网关对项目业务请求签发 `signed-v1`，项目服务校验方法、路径、正文摘要、时间窗和 nonce。Gitea 原生网页与 Git 客户端使用 Gitea 的账号和仓库权限。

| API | 用途 |
| --- | --- |
| `/projects/api/v1/state` | 项目、仓库、设备、工作区、最近任务与托管摘要 |
| `/projects/api/v1/projects` | 项目创建、读取、修改和归档 |
| `/projects/api/v1/repositories` | 创建私有仓库或关联已有仓库 |
| `/projects/api/v1/workspaces` | 登记和移除工作区 |
| `/projects/api/v1/jobs` | 创建与查询 Git 任务 |
| `/projects/api/v1/jobs/<id>/cancel` | 取消排队任务或请求运行任务终止 |
| `/projects/api/v1/jobs/<id>/reconcile` | 管理员核对不确定任务 |
| `/projects/api/v1/pairings` | 创建一次性设备配对码 |
| `/git-agent-api/v1/` | 设备配对、心跳、领取、续租、结果和快照上报 |
| `/git-admin-api/v1/` | 网关提供的配置和本机生命周期管理 |

接口返回 `{"data": ...}`，错误返回 `{"error": "说明", "code": "错误码"}`。列表支持 `offset` 和 `limit`，单次最多 500 项，任务列表默认 100 项。总览返回 `counts` 与 `truncated`，较早任务可通过任务 ID 单独查询。

Gitea webhook 直接访问 Git 服务的 `/webhooks/gitea`，使用 `secrets/webhook.key` 中的秘密配置签名。服务验证 `X-Gitea-Signature` 并按 delivery ID 去重。服务每 30 秒执行有界的后台托管对账，项目总览读取和 webhook 也会触发刷新，托管仓库按 provider ID 查询以适应改名。

## 备份、恢复与升级

先暂停新写任务，核对活动或不确定任务。备份命令的 `--stop` 停止本项目管理的 Gitea 和 Git 服务，备份后保持停止与维护状态，方便检查结果。

```bash
./manage.sh git-service maintenance --pause
./manage.sh git-service backup /absolute/path/to/backups/git-backup --stop
./manage.sh start gitea
./manage.sh start git-service
./manage.sh git-service maintenance --resume
```

备份包含配置、项目数据库、凭据以及 Gitea 数据，并附带校验清单。Agent 目录、实际工作目录及未提交文件需要纳入设备自己的备份。

恢复使用新的空部署目录，检查备份摘要和路径后生成恢复配置，再核对端口、正式 URL、启动文件和网关关联。

```bash
./manage.sh git-service restore /absolute/path/to/backups/git-backup \
  /absolute/path/to/restored-deployment
```

恢复后保持维护状态。先确认仓库历史、项目绑定、撤销设备、任务结果与运行版本，再恢复 Agent 连接并解除维护。

升级命令要求显式提供候选版本、二进制和 SHA256，以及一个尚不存在的备份目录。它会暂停任务、停止两项服务、创建一致备份，在独立恢复副本上演练数据库迁移，通过后安装版本化二进制并迁移当前实例；原二进制与备份保留。完成后服务仍停止，检查结果后再启动并解除维护。

```bash
./manage.sh git-service upgrade --version <固定版本> \
  --binary /absolute/path/to/gitea --sha256 <官方摘要> \
  --backup /absolute/path/to/backups/before-upgrade
./manage.sh start gitea
./manage.sh start git-service
./manage.sh git-service maintenance --resume
```

迁移演练不替代业务验收。实际迁移失败时，按返回的备份路径恢复到新目录；跨数据库 schema 回退使用匹配的数据备份并核对备份之后的变更。
