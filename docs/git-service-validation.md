# Git 服务验收记录

日期：2026-12-06。范围：本机部署、同机两个独立 Agent 的协议验证，以及随后完成的 Mac Studio 与 MacBook Pro 真实跨设备接入。同机双 Agent 测试与真实设备验收分别记录。两台设备随后完成 JS Mesh 名称与路径迁移，保留既有设备身份。

## 已部署

| 组件 | 入口与状态 |
| --- | --- |
| 项目工作台 | `http://127.0.0.1:8888/projects/`，显式管理员登录 |
| 服务管理 | `http://127.0.0.1:8888/git-admin/`，根管理员凭据 |
| Git 项目服务 | `127.0.0.1:8900`，独立 SQLite、LaunchAgent |
| Gitea | `http://127.0.0.1:3001`，内置 SSH `127.0.0.1:2222`、LaunchAgent |
| 本机 Agent | `~/.js-mesh/git-agent/`，独立 LaunchAgent，允许目录为本项目根目录 |
| MacBook Pro Agent | `~/.js-mesh/git-agent/`，独立 LaunchAgent，允许目录为 `/Users/jszhang/github`，经 SSH 隧道连接中心 |

已在工作台登记 `js-mesh` 项目、原有远端及当前本机工作区。登记和状态采集不修改 Git 历史或 remote。

固定版本为 Gitea **28.4.0 / darwin-arm64**，SHA256：`6c098261255badcfd2ae4c532ae5e388b475d80af728788474bf8270335a6d32`。3000 端口已有服务，因此本次 Gitea 使用 3001。

Gitea 初始管理员为 `git-admin`，密码保存在 `data/git-service/secrets/gitea-admin.txt`，未写入版本控制或日志。生产 API 令牌范围为 `write:repository,write:user,read:issue`；`write:user` 是 Gitea 创建本人仓库端点所需权限。设备的 Git SSH/HTTPS 身份独立配置，新增设备应按指南添加自己的 SSH 公钥。

## 验证结果

| 验证层 | 结果 |
| --- | --- |
| Python | 48 个模块、462 项测试：440 项通过、22 项按条件跳过（MCP 依赖环境 18 项、显式 launchd 4 项），无失败、错误或超时。每个模块在独立进程运行，避免既有 AgentMonitor 后台扫描线程跨模块累积；报告为 `work_dir/git-validation/python-modules.json` |
| Python 静态检查 | `ruff check src tests scripts/compat` 通过 |
| 前端 | 17 个测试文件、105 项测试通过；TypeScript、ESLint 和构建一致性检查通过 |
| 真实 Gitea | 私有仓库 SSH clone/commit/push/fetch、匿名访问拒绝、未授权 SSH key 拒绝、重复安装、生产 API token 创建仓库通过 |
| 两个独立 Agent | 经真实网关签名会话创建项目和私有仓库，两个独立状态目录配对；共 12 个任务完成 |
| 真实 MacBook Pro | 独立设备令牌与专用 Git SSH 密钥；私有验收仓库 clone、preview、commit、push、fetch、status 通过，远端 HEAD 核对一致 |
| SSH 隧道恢复 | 主动结束隧道进程后由 LaunchAgent 自动重连，排队的状态任务继续成功，设备恢复在线 |
| 恢复 | commit/push 回执丢失后恢复；中心重启、设备撤销、原 attempt 结果核对通过 |
| 备份恢复 | 停服一致备份恢复到独立目录，恢复后的 Git HEAD 与原仓库相同 |
| 升级流程 | 使用同版本二进制包装器验证备份、恢复副本演练、迁移和切换编排；未进行跨 Gitea 版本兼容性验证 |
| 浏览器 | 实际 Chrome 验证显式登录、工作区展示、页签、刷新保留会话、管理页 plan；1440px 与 390px 页面无横向溢出或 JavaScript 错误 |

双 Agent 场景使用设备 A clone、预览并创建首个提交、创建 linked worktree、push，设备 B clone 和快进更新；模拟 push 已成功但结果上报丢失，重启 Agent 后发送已保存结果，远端历史没有重复提交。新建的空仓库须先创建首个提交，再创建基于该提交的 worktree。

中央服务与 Agent 测试还覆盖签名重放、跨设备授权、过期租约、common dir 写锁、目录与 Git 参数边界、文件名中的通配符、提交暂存竞态，以及人工核对后迟到回执。

可重跑的真实集成验证：

```bash
.venv/bin/python -m tests.smoke.git_hosting \
  --binary work_dir/gitea-download/gitea-28.4.0-darwin-arm64 \
  --output work_dir/gitea-download/hosting-smoke.json
.venv/bin/python -m tests.smoke.git_projects \
  --binary work_dir/gitea-download/gitea-28.4.0-darwin-arm64 \
  --output work_dir/git-validation/projects.json
```

测试使用临时仓库、临时端口及测试身份，完成后清理临时服务。报告与浏览器截图保存在被 Git 忽略的 `work_dir/git-validation/`；托管报告在 `work_dir/gitea-download/hosting-smoke.json`。

## 真实设备接入与后续验证

已接入用户确认的 `JS的MacBook Pro`（`jszhang@jsdemacbook-pro.local`，接入时局域网地址为 `192.168.0.114`）。中心 Mac Studio 维持 SSH 反向隧道：MacBook Pro 的 loopback `18888` 转发至中心网关 `8888`，`3001` 与 `2222` 分别转发至中心 Gitea HTTP 和 SSH 端口。Gitea 继续仅监听 loopback。验收仓库与报告保留，报告位置为 `work_dir/macbook-onboarding/verification.json`。

两端均使用用户 LaunchAgent，需要对应用户登录、设备唤醒和网络可达。本次验证了主动终止 SSH 隧道进程后的自动重连；未将其视为真实网络分区、跨公网或 HTTPS 证书部署的验收。JS Mesh 名称迁移及备份位置见[迁移记录](js-mesh-migration.md#2026-12-06-实际切换记录)。

功能、运维命令、构建后重新登记资源、备份恢复和升级方法见[使用指南](git-service.md)。
