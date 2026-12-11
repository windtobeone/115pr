# 115 VPS 云端直推离线下载服务 (`u115-vps-relay`) — 架构与 API 契约文档

> **项目路径**：`/root/115pr`  
> **版本**：`v2.1.0`  
> **运行形态**：Docker 容器（Python 3.12-alpine，零第三方依赖，ARM64/AMD64 原生支持）+ 宿主机原生 Nginx HTTPS 反代（`115.kimwingo.kdns.fr`）  
> **客户端兼容**：无缝对接 Chrome/Edge 油猴脚本 `115-magnet-offline.user.js` (`v1.2.0`)，也可通过独立 `/ui` 控制台或任意 HTTP 客户端调用。  
> **文档状态**：已定稿，代码实现与本文档严格保持 100% 同步。

---

## 1. 架构设计与边界

```mermaid
flowchart LR
    S["Chrome / Edge 油猴脚本 v1.2.0<br/>或任意 HTTP 客户端 (X-Relay-Token)"] -->|"HTTPS POST /api/v1/tasks"| N["宿主机原生 Nginx<br/>listen 10.0.1.146:443 ssl http2<br/>115.kimwingo.kdns.fr"]
    N -->|"proxy_pass http://127.0.0.1:11580"| D["Docker 容器 (u115-vps-relay)<br/>U115_EXEC_MODE=direct_115<br/>U115_ADMIN_AUTH=1"]
    D -->|"独立席位 Cookie (默认 app=tv)<br/>串行 >=1.5s + 911 零重试熔断"| C15["115 官方接口<br/>115.com / webapi.115.com<br/>qrcodeapi / passportapi"]
    B["管理员浏览器访问 /ui"] -->|"Token 登录门禁验证"| N
```

### 核心特性
1. **默认云端直推（`U115_EXEC_MODE=direct_115`）**：容器内 `Direct115Engine` 串行消费 `queued` 任务队列，利用持久化独立终端 Cookie 直接提交 `/?ct=offline&ac=space` 与 `/web/lixian/?ct=lixian&ac=add_task_url(s)`。工作线程内置网络异常捕获与退避保护，避免偶发超时导致后台消费线程退出；`direct_115` 模式下 `/api/v1/worker/poll` 禁止向外部浏览器 Worker 派发任务，防止抢单错配。同时保留 `worker_relay` 模式供特殊调试切换。
2. **独立席位扫码零互踢（支持本地辅助取码导入）**：默认使用 `tv`（电视端）独立名额，支持 `wechatmini`、`alipaymini`、`android`、`linux`、`web`，与桌面端 115 官方浏览器 / Chrome 网页端零互踢共存。当 VPS 出口被 `qrcodeapi.115.com` / `webapi.115.com` 高防拦截时，可通过 `tools/local_tv_login.py` 在本地家宽获取 `tv` 独立席位 Cookie 并经 `POST /api/v1/115/import_cookies` 推送至服务端，或在 `/ui` 手动导入 Cookie 与手动填入默认保存目录 `wpPathId`。
3. **严格 911 / 99 零重试熔断**：只要任何 115 接口返回 `errcode=911` 或 `99`（或发生 HTML 登录跳转），立即进入熔断停机状态（`haltedReason` 落盘持久化），拒绝继续触发任何 115 写请求或自动重试，直到用户重新扫码或显式调用 `/api/v1/115/reset_halt`。
4. **闲置零请求与节流保护**：写操作严格串行且间隔 `>= 1.5s`；仅在 `/ui` 活跃查看或存在提交/活跃下载窗口内按 `>= 20s` 节流同步 `task_lists`，空闲状态 0 请求；目录浏览 `GET /api/v1/115/dirs` 具备 `30s` 短期内存缓存，避免 `/ui` 连续点选重复触发上游请求。
5. **公网反代安全防线（`U115_ADMIN_AUTH=1`）**：
   - 所有 `/api/v1/*` 接口使用 `hmac.compare_digest` 常量时间校验 `X-Relay-Token`；`/ui` 页面源码不预填任何密钥，访问后由前端门禁框验证正确 Token 方可加载控制台。
   - **防爆破限流**：服务端内置 `AuthRateLimiter`（仅当 TCP 来源为回环地址时信任 `X-Real-IP` / `X-Forwarded-For`），同一客户端 IP 在 `60s` 内鉴权失败达 `10` 次即临时锁定 `300s`（返回 `429 rate_limited`），鉴权成功即清零计数；同时在 Nginx 网关层叠加 `limit_req` 限流与 `444` 漏洞扫描阻断。
   - **文件权限与安全头**：落盘的数据目录权限收紧为 `0700`，`u115_vps_state.json` 与 `queue_state.json` 收紧为 `0600`；所有 HTTP 响应附加 `X-Content-Type-Options: nosniff`、`X-Frame-Options: DENY`、`Referrer-Policy: same-origin`，并支持 `U115_CORS_ORIGIN` 环境变量收敛跨域来源。

---

## 2. 项目目录结构

```text
u115-vps-relay/
├── Dockerfile                    # python:3.12-alpine 零外部依赖镜像
├── docker-compose.yml            # 绑定 127.0.0.1:11580:11580，挂载 ./data
├── .env.example                  # U115_RELAY_TOKEN 示例配置
├── .gitignore
├── README.md
├── docs/
│   └── architecture.md           # 本文档
├── nginx/
│   ├── 115.kimwingo.kdns.fr.conf.example  # 双网卡精确绑定 10.0.1.146:80/443 + 扫描拦截与限流
│   └── u115_limits.conf.example           # /etc/nginx/conf.d/u115_limits.conf 限流区配置
├── app/
│   ├── u115_relay_server.py      # 核心 HTTP 服务 + Direct115Engine + RelayStore + AuthRateLimiter
│   ├── dashboard_ui.py           # 零依赖 Web UI 入口模板注入器（加载 app/ui/index.html）
│   ├── watch_tasks.py            # 终端进度监控 CLI 工具
│   ├── relay_config.json         # 默认非敏感配置模板
│   ├── ui/                       # Web Admin HIG 合规项目前端源码（--target 审计目录）
│   │   ├── index.html            # HIG 壳层页面（Sidebar + Glass Header + 固定占位筛选栏 + 固定列宽表格 + Option A 分页 + Plan B 确认窗）
│   │   ├── dashboard.css         # 仅引用 --hig-* 语义 Token 的防抖应用样式（固定高度空态防塌陷）
│   │   └── dashboard.js          # 看板交互（签名比对防轮询重绘 + 事件级滚动锁 + Tab 焦点陷阱 + 单例 Toast + Light/Dark 切换）
│   └── hig/                      # 上游 web-admin-hig 静态资产副本
│       ├── tokens/hig-tokens.css # Web Admin HIG 设计 Token（Light / Dark）
│       └── styles/               # hig-base.css + hig-components.css
├── tools/
│   └── local_tv_login.py         # 零依赖本地家宽一次性 tv 席位扫码推送工具
└── tests/
    └── test_vps_e2e.py           # 独立端到端测试套件（VR-01 ~ VR-10）
```

---

## 3. HTTP API 契约

- 除 `GET /health` 与 `GET /ui`（静态门禁页）外，**所有 `/api/v1/*` 接口必须携带请求头 `X-Relay-Token: <U115_RELAY_TOKEN>`**。鉴权失败返回 `401`；同一 IP 在 `60s` 内连续失败 `10` 次将触发 `429 rate_limited` 锁定 `300s`。

| 方法与路径 | 鉴权 | 功能描述 |
| :--- | :--- | :--- |
| `GET /health` | 否 | 服务健康检查，返回 `execMode`、`workerOnline`、`queuedCount` 及 `vps` 登录/熔断脱敏状态 |
| `GET /ui` | 门禁 | 实时监控与管理控制台（基于 Web Admin HIG 规范，支持 Light/Dark 主题、固定列宽表格、Option A 分页、Plan B 退出确认与单例 Toast；`U115_ADMIN_AUTH=1` 时不注入默认密钥） |
| `GET /ui/tokens/*`, `/ui/styles/*`, `/ui/dashboard.css`, `/ui/dashboard.js` | 否 | 静态前端 HIG 样式与脚本资源（零密钥、浏览器缓存 `no-cache`） |
| `POST /api/v1/tasks` | 是 | 提交任务 `{ links[], sourceUrl?, sourceTitle?, wpPathId?, waitMs? }`，同步等待回执（最多 15s）；返回对齐油猴脚本的 `result.code`（`success` / `exists` / `partial` / `need_verify_911` / `need_login` / `error`）及 `successCount`、`existsCount`、`failedCount` |
| `GET /api/v1/tasks/{id}` | 是 | 查询单条任务详情 |
| `POST /api/v1/tasks/{id}/retry` | 是 | 重新排队执行失败任务 |
| `GET /api/v1/dashboard` | 是 | 返回统计、`pushedTasks`、`cloudTasks` 及 `vps` 状态，并唤醒 20s 活跃看版状态；`normalize_cloud_task` 支持 `display_status="finished"` 归入 `done`，防止秒传交接中间态出现 `⏳ 下载成功`，`updatedAt` 取 `max(add_time, last_update)` |
| `POST /api/v1/dashboard/refresh` | 是 | 手动触发一次云端 `task_lists` 同步（节流 `>= 3s`） |
| `GET /api/v1/stats` | 是 | 返回队列计数与最近 20 条记录 |
| `GET /api/v1/115/status` | 是 | 返回当前独立席位授权状态、线程存活 `workerAlive`、脱敏 `uid`、默认目录与 `haltedReason` |
| `GET /api/v1/115/qr/start?app=tv` | 是 | 向 `qrcodeapi.115.com` 申请扫码会话并缓存签名 |
| `GET /api/v1/115/qr/image?uid=...` | 是 | 代理返回官方二维码 PNG 图片流（前端通过 Blob URL 安全展示） |
| `GET /api/v1/115/qr/poll?uid=...` | 是 | 轮询扫码确认状态；`status=2` 时自动调用 `passportapi` 换取并持久化 Cookie |
| `POST /api/v1/115/import_cookies` | 是 | 导入独立席位 Cookie `{ cookies? \| cookieString?, appSlot?, uid? }`（至少需含 `UID` 与 `CID`/`SEID`），持久化并重置熔断 |
| `POST /api/v1/115/logout` | 是 | 清除持久化 115 Cookie 与熔断态 |
| `GET /api/v1/115/dirs?cid=0` | 是 | 调用 `webapi.115.com/files` 列出目录树供选择默认云下载位置（同 `cid` 内存缓存 `30s`） |
| `POST /api/v1/115/default_dir` | 是 | 持久化默认离线目录 `{ wpPathId, wpPathName }` |
| `POST /api/v1/115/reset_halt` | 是 | 解除 911 / 99 风控熔断停机锁 |
| `GET /api/v1/worker/poll` / `POST /api/v1/worker/result` / `POST /api/v1/worker/sync_cloud` | 是 | `worker_relay` 模式兼容接口（`direct_115` 模式下 `/worker/poll` 不派发任务，防止外部浏览器抢单） |

---

## 4. 宿主环境与持久化契约

- **容器环境变量**：
  - `U115_IN_DOCKER=1`
  - `U115_RELAY_HOST=0.0.0.0`、`U115_RELAY_PORT=11580`
  - `U115_DATA_DIR=/app/data`（落盘 `queue_state.json` 与 `u115_vps_state.json`，目录 `0700`、文件 `0600`）
  - `U115_EXEC_MODE=direct_115`
  - `U115_ADMIN_AUTH=1`
  - `U115_CORS_ORIGIN`（可选，默认 `*`，可配置为 `https://115.kimwingo.kdns.fr`）
  - `U115_RELAY_TOKEN`（必填，来自 `.env`）
- **宿主机双网卡 Nginx 避坑规范（`nginx/115.kimwingo.kdns.fr.conf.example`）**：
  - `enp0s6` (`10.0.0.251:443`) 由 `xray-linux-arm64` 占用；`enp1s0` (`10.0.1.146`) 承接公网 `161.153.100.87` 流量。
  - 配置**必须显式绑定** `listen 10.0.1.146:80;` 与 `listen 10.0.1.146:443 ssl http2;`，严禁写成 `listen 443 ssl;` 通配。
  - 遵循宿主机站点规范：限流区置于 `/etc/nginx/conf.d/u115_limits.conf`，站点配置置于 `/etc/nginx/sites-available/u115-relay` 并软链至 `/etc/nginx/sites-enabled/u115-relay`。
  - 证书直接复用 `/root/cert/kimwingo.kdns.fr/fullchain.pem` 与 `/root/cert/kimwingo.kdns.fr/privkey.pem`。

---

## 5. 端到端自动化验证矩阵（`tests/test_vps_e2e.py`）

- **VR-01**：`/health` 与 `X-Relay-Token` 401 安全防线验证
- **VR-02**：离线排队持久化到 `queue_state.json` 及服务重启恢复验证
- **VR-03**：`worker_relay` 兼容模式租约超时防丢单验证
- **VR-04**：VPS `direct_115` 完整闭环 — 独立席位 `tv` 扫码授权 + 二维码图片代理 + Cookie 落盘 + 目录浏览设置默认 `wp_path_id` + 云端直连提交 + `task_lists` 融合进度展示 + 911 零重试熔断锁定与手动解锁恢复
- **VR-05**：`admin_auth=1` 公网安全门禁 — `/ui` 零密钥泄露检查 + 真实 Headless Chrome + CDP 交互验证错误密钥拦截与正确密钥解锁仪表盘
- **VR-06**：CMD 实时终端 `app/watch_tasks.py --once` 读取环境变量/配置输出进度状态验证
- **VR-07**：公网安全加固验证 — 连续 `10` 次无效 Token 触发 `429 rate_limited` 锁定且独立来源 IP 不受影响、成功请求重置计数、状态文件 `0600` 权限收敛，以及 `list_dirs` `30s` 缓存命中验证
- **VR-08**：本地 `tv` 取码导入闭环验证 — `POST /api/v1/115/import_cookies` 校验与 `tools/local_tv_login.py` 本地扫码换取 `tv` Cookie 推送至 VPS 后直推成功
- **VR-09**：线程防崩与模式隔离验证 — `115.com/?ct=offline&ac=space` 瞬时超时不导致 `Direct115Worker` 线程退出（后续任务恢复正常直推），且 `direct_115` 模式下 `/api/v1/worker/poll` 不会向外部浏览器 Worker 派发任务
- **VR-10**：云端状态与时间戳归一化验证 — `display_status="finished"` 归入 `done (100%)`、中间交接态不出现 `⏳ 下载成功`，且 `updatedAt` 取 `max(add_time, last_update)`
