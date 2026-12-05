# Video Remake 视频工作台

`video-remake` 的项目、成片和审阅页通过网关的 HTTP 应用注册机制挂载到
[http://127.0.0.1:8888/remake/](http://127.0.0.1:8888/remake/)。
网关首页会自动出现 **Video Remake** 入口。原始视频学习库仍位于 `/video/`。

## 原生设备网关（推荐）

多设备登记由 `8888` 的同一个 Python 网关进程直接处理，应用类型为 `device-gateway`。
推荐入口为 `/remake-gateway/`（video-remake）和 `/js-video/`（js-video）；无需为设备网关另开 `8787` 或 `8790` 监听进程。
两个协议分别保存元数据，目录为 `data/device-gateways/video-remake/` 与 `data/device-gateways/js-video/`，互不混用身份和登记库。
这些目录是本机私有数据，不提交 Git。项目、素材和交付文件仍保存在各制作设备。

| 入口 | 承载方式 | 内容 |
| --- | --- | --- |
| `/remake-gateway/` | `8888` 进程内 | video-remake 设备、配对和项目索引 |
| `/js-video/` | `8888` 进程内 | js-video 设备、项目及交付摘要 |
| `/remake/` | 转发至独立的 `8786` 工作台 | 本机 video-remake 项目、制作与视频文件 |

设备网关与 `/remake/` 制作工作台用途不同。安装原生设备网关后，已有 `8786` 工作台仍独立运行。

### 安装与旧登记迁移

在 local-llm-deploy 目录执行。先用 `--dry-run` 查看将使用的入口和数据目录：

```bash
python3 scripts/install-device-gateways.py \
  --js-video-repo /path/js-video \
  --remake-repo /path/remake \
  --dry-run
```

正式迁移前，停止旧 video-remake `8787` 设备网关及已运行的 js-video `8790` 设备网关，并暂停其进程管理器的自动重启。
保留旧登记文件；不要停止 `/remake/` 对应的 `8786` 制作工作台。安装器检测到旧网关仍在监听时会拒绝迁移。

```bash
python3 scripts/install-device-gateways.py \
  --js-video-repo /path/js-video \
  --remake-repo /path/remake
./manage.sh stop serve-ui
./manage.sh start serve-ui
```

也可只提供其中一个仓库参数。`--gateway URL` 指定统一网关的 HTTP(S) 根地址，用于生成入口地址；不接受应用子路径。
脚本显式导入旧登记，保留网关和设备身份、凭据校验值、未失效配对及心跳状态；没有旧登记时才初始化。
它不会删除源登记，也不会覆盖已变化的原生登记。应用配置备份写入 `data/device-gateway-backups/`，实际备份位置在执行结果中返回。

脚本只写入状态和应用配置，**不会重启网关**。首次安装或更新网关 Python 代码后，依次执行 `./manage.sh stop serve-ui`、`./manage.sh start serve-ui` 载入新代码，无需重启模型或制作工作台。
代码已载入后，仅更新原生应用登记会热刷新，无需为此重启。`restart` 子命令目前不支持 `serve-ui`。
随后检查 `/remake-gateway/api/gateway/health`、`/js-video/api/gateway/health` 及管理页面中的设备身份和新心跳。
已通过同一统一入口连接的设备可沿用身份和设备凭据；仍直连旧端口的设备需要更新网关地址并保留原身份和凭据。
安装脚本不会替远端设备修改登记文件，也不自动重新配对。

### 回退

回退前先暂停相关登记写入，另存当前 `data/device-gateways/<protocol>/` 状态及应用配置。
必须保留原生运行期间的新心跳、登记、撤销、配对消耗和项目摘要，并核对这些更新如何转入待恢复的旧登记库。
仅恢复安装前的应用配置备份和旧 registry 会造成状态回退，甚至重新启用已经撤销的设备凭据；不要直接覆盖当前状态。

完成状态核对后，再恢复安装器返回的应用配置备份及相应旧登记，按原方式启动旧设备网关。挂载配置会热刷新；若同时回退网关代码，再依次执行 `./manage.sh stop serve-ui`、`./manage.sh start serve-ui`。
原生状态和旧源登记应继续保留，直到确认设备重新上报正常。

## 制作工作台安装与启动

需要 macOS、Node.js 22 及以上，以及已有 `cli/web.js` 的 `video-remake` checkout。
在当前网关目录运行：

```bash
python3 scripts/install-video-remake.py --repo /path/to/video-remake
```

默认使用 PATH 中的 Node、回环地址 `127.0.0.1:8786` 和本机网关 `8888`。
可用 `--node /absolute/path/to/node`、`--port 8786`、`--gateway http://127.0.0.1:8888` 覆盖。
脚本会先验证网关认证，安装专用 LaunchAgent，等待健康检查，然后热注册 `/remake/`。
无需重启网关或任何模型。重复运行相同配置会复用已启动的 job；配置不同或端口被其他进程占用时会停止并提示检查。

LaunchAgent 名为 `com.local-llm-deploy.video-remake`，登录时启动、异常退出时重启。
应用在 `video-remake` checkout 中运行，不需要构建，也不复制视频。标准输出与错误日志分别在
`logs/video-remake.stdout.log` 和 `logs/video-remake.stderr.log`。

本机注册记录位于忽略的 `data/gateway-apps.json`。`.api-key` 只在安装脚本内读取并放入注册请求头，
不会写入浏览器、LaunchAgent 或日志。此 HTTP 应用的浏览语义与已有应用一致，网关没有额外增加模型认证。

## 路由契约

| 网关 | 本地应用 | 用途 |
| --- | --- | --- |
| `/remake/` | `127.0.0.1:8786/` | 项目与视频工作台 |
| `/remake/api/health` | `127.0.0.1:8786/api/health` | 健康检查 |
| `/remake/api/projects` | `127.0.0.1:8786/api/projects` | 项目与视频列表 |

网关剥离 `/remake` 前缀，保留查询参数。页面资源和 API 使用相对 URL，因此直连与网关路径均可用。
媒体请求的 `Range`、`HEAD`、`Content-Range`、`Accept-Ranges` 和下载响应头透传，支持视频拖动和下载。
网关自身使用分块响应，不转发上游 `Content-Length`。

## 维护与卸下

```bash
launchctl print gui/$(id -u)/com.local-llm-deploy.video-remake
launchctl kickstart -k gui/$(id -u)/com.local-llm-deploy.video-remake
```

修改服务代码后可用第二条命令重启该应用。此 job 独立于模型生命周期，不参加 `manage.sh stop --all`。

彻底卸下时先删网关入口，再卸载本应用：

```bash
./manage.sh apps remove video-remake
launchctl bootout gui/$(id -u)/com.local-llm-deploy.video-remake
rm ~/Library/LaunchAgents/com.local-llm-deploy.video-remake.plist
```

CLI 删除入口后网关会在下一次注册表刷新时更新。也可以带模型 API Key 调用
`DELETE /gateway-api/v1/apps/video-remake` 立即刷新。

## 设备网关认证

原生 `device-gateway` 使用 `auth.gateway=console`，由统一网关直接验证管理会话，不需要下游进程或 `bearer-file`。
生成配对码、查看管理索引和撤销设备通过原生页面或 API 完成；video-remake 的 `gateway:*` CLI 仍只管理旧独立网关的本地登记库。

浏览器使用统一网关应用会话，遵循既有本机和可信局域网同源会话策略。设备登记与心跳仍使用配对码和各设备凭据；video-remake 的只读 `/status` 状态页可匿名访问。客户端提交的无效凭据不会回退到自动会话。

旧独立设备网关的 HTTP 挂载仍可使用 `auth.gateway=console`、`auth.upstream=bearer-file`，通过 `auth.token_file` 指定下游管理员令牌文件。
只有这种兼容代理方式需要服务端读取并转发下游 Bearer 凭据；凭据文件应设置为 `0600`，配置保存在本机应用登记库。


## 多设备工作台代理

在本机 `data/gateway-apps.json` 的 video-remake 设备网关挂载项中配置 `device_workbenches` 对象：键为已登记设备的永久 ID，值为此代理主机可达的工作台 HTTP(S) 地址。
原生挂载使用 `console` 认证；旧 HTTP 挂载使用 `console` / `bearer-file` 认证。安装器会保留既有映射。
上游地址不接受凭据、查询参数或片段，映射属于本机私有配置，不提交仓库。撤销设备后，其代理入口也会失效。

统一网关在设备网关挂载前缀下提供 `api/v1/device-workbenches` 入口发现接口，以及 `workbenches/<设备ID>/` 转发路径。发现接口只返回相对入口，不暴露上游地址；两者均要求设备网关应用会话或统一网关凭据，工作台上游不会收到统一网关 Cookie、管理员令牌或认证断言。映射由管理员显式配置，设备上报的地址不会自动变成代理目标。

video-remake 使用相对入口生成卡片链接，保留“局域网直连”。工作台的页面、API、媒体和子页面沿设备路径访问；统一网关代理请求流量，不同步或保存项目文件，也不会开启项目索引。第一阶段针对支持相对路径的 video-remake 工作台，不提供任意网站地址改写或通用网络隧道。直接打开代理书签但会话已过期时，需要先从设备网关页面登录。
