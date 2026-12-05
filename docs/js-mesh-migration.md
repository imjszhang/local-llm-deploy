# 从 Local LLM Deploy 迁移到 JS Mesh

JS Mesh 包含模型服务、统一 API 网关、MCP Hub、应用入口、设备 Agent 和 Git 项目管理。仓库和发行包名称为 `js-mesh`，Python 实现为 `js_mesh`，新命令为 `js-mesh`，服务命名空间为 `com.js-mesh.*`。旧命令及 Python 包提供兼容入口，迁移完成后日常配置使用新名称。

## 范围与迁移原则

本机 checkout 从 `local-llm-deploy` 改为 `js-mesh`，用户状态从 `~/.local-llm` 搬到 `~/.js-mesh`，远端 Agent 安装从 `~/.local/share/local-llm-deploy` 搬到 `~/.local/share/js-mesh`。切换后可在旧位置保留指向新目录的兼容符号链接。

这些目录需要移动原数据，不能重新初始化：保留设备 ID、令牌、任务账本、Git 仓库、Gitea 数据库、应用签名密钥和模型数据。API 路由、端口和协议身份不因产品改名而变化。密码和令牌中的字符不可做名称替换。

两台设备上的 Agent 与中心隧道都需要处理。Agent 的 LaunchAgent label 包含状态目录哈希，移动后应重新计算；必须先卸载旧服务，防止同一设备同时出现两个执行实例。

## 文件迁移工具

`scripts/migrate-name.py` 使用 Python 标准库，默认只输出扫描结果，不停启服务、不移动目录、不改 SQLite 或秘密文件。

```bash
python3 scripts/migrate-name.py \
  --old-root /Users/jszhang/github/my/local-llm-deploy \
  --new-root /Users/jszhang/github/my/js-mesh \
  --home /Users/jszhang \
  --plan /private/path/js-mesh-plan.json
```

计划包括当前用户的 `com.local-llm-deploy.*.plist` 和 checkout 内现存的 `models.json`、`engines.json`、`data/gateway-apps.json`、`data/git-service/config.json`。它只展示文件路径、摘要与待审阅事项，不输出配置内容或凭据。审阅时应确认所有列出的 LaunchAgent 都属于此次迁移，特别是位于其他仓库中的视频与知识库工作台。

工具转换 plist 的程序参数、工作目录、日志路径、已知路径环境变量，以及序列化在 `LOCAL_LLM_SERVICE_SPEC` 中的服务描述。配置 JSON 仅转换已知路径字段，且路径必须等于旧根或位于旧根之下；不改描述、远端 URL、设备身份或密钥值。

## 切换顺序

1. 记录两台设备已加载的服务和当前健康状态。暂停新写任务，确认没有执行中或结果不确定的 Git 写任务。
2. 停止两端 Agent、SSH 隧道及此次涉及的中心服务；保持旧文件和目录位置不变。
3. 备份 Gitea、项目数据库、Agent 账本和相关配置。通过 SQLite backup API 或在停服后复制，不能单独复制正在写入的数据库主文件。
4. 生成并审阅计划，然后应用：

   ```bash
   python3 scripts/migrate-name.py \
     --apply /private/path/js-mesh-plan.json \
     --backup /private/path/js-mesh-file-backup
   ```

   备份目录必须不存在。工具检查计划中的输入摘要与目标冲突，并拒绝改写仍已加载的旧、新 LaunchAgent。备份原文和输出文件权限为 `0600`。执行失败时先检查已完成的文件，不要直接重复运行旧计划。

5. 移动 checkout、用户状态和远端安装目录，建立旧路径兼容链接。核对 Python 虚拟环境中的绝对 shebang、editable 安装及 `PYTHONPATH`，需要时重新安装包或重建环境。
6. 单独处理 Gitea `app.ini` 的路径字段及生成的仓库 hooks。不要把 Gitea 内部密钥、SSH 主机密钥或账号凭据当作品牌字段修改。核对 SSH 配置和本机启动命令。
7. 对 Agent 已登记的工作区路径及中心工作区记录做结构化迁移；保留设备 ID、令牌和任务历史。清理或归档已停进程的运行记录，再启动新服务。只恢复切换前已加载的服务。
8. 验证统一入口、模型 API、MCP、各应用入口及两端设备心跳。用独立验收仓库验证 Git 状态、提交、推送和 SSH 自动重连，然后恢复新写任务。

工具的 `directory_moves` 是待执行清单，不代表目录已移动。`manual_review` 记录不自动处理的部分，包括数据库中的工作区路径、生成 hooks、外部应用配置及 Git remote。

## 回退

先卸载此次启动的新服务，确认没有未完成写任务。文件备份目录中 `plan.json` 的第 N 个条目对应 `NNNN.original` 原文；恢复这些原文及原文件名，移除此次创建的新版 plist，再还原目录移动和兼容链接，最后恢复原先已加载的服务。

文件工具备份不包含数据库或模型数据。若切换后已经产生业务写入，不能简单用旧数据库覆盖，应先核对新增任务、提交及设备账本。迁移验收期间保留原始配置备份和旧入口，稳定后再单独清理。
