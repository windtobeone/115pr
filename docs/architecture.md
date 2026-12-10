# 115 VPS 云端直推离线下载服务 (`u115-vps-relay`) — 架构与 API 契约文档

> **项目路径**：`D:\development\u115-vps-relay`  
> **版本**：`v2.0.0`  
> **运行形态**：Docker 容器（Python 3.12-alpine，零第三方依赖，ARM64/AMD64 原生支持）+ 宿主机原生 Nginx HTTPS 反代（`115.kimwingo.kdns.fr`）  
> **客户端兼容**：无缝对接 Chrome/Edge 油猴脚本 [115-magnet-offline.user.js](file:///d:/development/monkey/src/115-magnet-offline.user.js) (`v1.2.0`)，也可通过独立 `/ui` 控制台或任意 HTTP 客户端调用。  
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
1. **默认云端直推（`U115_EXEC_MODE=direct_115`）**：容器内 `Direct115Engine` 串行消费 `queued` 任务队列，利用持久化独立终端 Cookie 直接提交 `/?ct=offline&ac=space` 与 `/web/lixian/?ct=lixian&ac=add_task_url(s)`。同时向后兼容 `worker_relay` 模式供特殊调试。
2. **独立席位扫码零互踢**：默认使用 `tv`（电视端）独立名额，支持 `wechatmini`、`alipaymini`、`android`、`linux`、`web`，与桌面端 115 官方浏览器 / Chrome 网页端零互踢共存。
3. **严格 911 / 99 零重试熔断**：只要任何 115 接口返回 `errcode=911` 或 `99`（或发生 HTML 登录跳转），立即进入熔断停机状态（`haltedReason` 落盘持久化），拒绝继续触发任何 115 写请求或自动重试，直到用户重新扫码或显式调用 `/api/v1/115/reset_halt`。
4. **闲置零请求与节流保护**：写操作严格串行且间隔 `>= 1.5s`；仅在 `/ui` 活跃查看或存在提交/活跃下载窗口内按 `>= 20s` 节流同步 `task_lists`，空闲状态 0 请求。
5. **公网反代安全防线（`U115_ADMIN_AUTH=1`）**：所有 `/api/v1/*` 接口强制验证 `X-Relay-Token`；`/ui` 页面源码不预填任何密钥，访问后由前端门禁框验证正确 Token 方可加载控制台。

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
│   └── 115.kimwingo.kdns.fr.conf.example  # 双网卡精确绑定 10.0.1.146:80/443 配置
├── app/
│   ├── u115_relay_server.py      # 核心 HTTP 服务 + Direct115Engine + RelayStore
│   ├── dashboard_ui.py           # 零依赖 Web UI 控制台（门禁 + 扫码 + 目录选择器 + 熔断提示）
│   ├── watch_tasks.py            # 终端进度监控 CLI 工具
│   └── relay_config.json         # 默认非敏感配置模板
└── tests/
    └── test_vps_e2e.py           # 独立端到端测试套件（VR-01 ~ VR-06）
```

---

## 3. HTTP API 契约

- 除 `GET /health` 与 `GET /ui`（静态门禁页）外，**所有 `/api/v1/*` 接口必须携带请求头 `X-Relay-Token: <U115_RELAY_TOKEN>`**。

| 方法与路径 | 鉴权 | 功能描述 |
| :--- | :--- | :--- |
| `GET /health` | 否 | 服务健康检查，返回 `execMode`、`workerOnline`、`queuedCount` 及 `vps` 登录/熔断脱敏状态 |
| `GET /ui` | 门禁 | 实时监控与管理控制台（`U115_ADMIN_AUTH=1` 时不注入默认密钥，先渲染 Token 登录锁） |
| `POST /api/v1/tasks` | 是 | 提交任务 `{ links[], sourceUrl?, sourceTitle?, wpPathId?, waitMs? }`，同步等待回执（最多 15s） |
| `GET /api/v1/tasks/{id}` | 是 | 查询单条任务详情 |
| `POST /api/v1/tasks/{id}/retry` | 是 | 重新排队执行失败任务 |
| `GET /api/v1/dashboard` | 是 | 返回统计、`pushedTasks`、`cloudTasks` 及 `vps` 状态，并唤醒 20s 活跃看版状态 |
| `POST /api/v1/dashboard/refresh` | 是 | 手动触发一次云端 `task_lists` 同步（节流 `>= 3s`） |
| `GET /api/v1/stats` | 是 | 返回队列计数与最近 20 条记录 |
| `GET /api/v1/115/status` | 是 | 返回当前独立席位授权状态、脱敏 `uid`、默认目录与 `haltedReason` |
| `GET /api/v1/115/qr/start?app=tv` | 是 | 向 `qrcodeapi.115.com` 申请扫码会话并缓存签名 |
| `GET /api/v1/115/qr/image?uid=...` | 是 | 代理返回官方二维码 PNG 图片流（前端通过 Blob URL 安全展示） |
| `GET /api/v1/115/qr/poll?uid=...` | 是 | 轮询扫码确认状态；`status=2` 时自动调用 `passportapi` 换取并持久化 Cookie |
| `POST /api/v1/115/logout` | 是 | 清除持久化 115 Cookie 与熔断态 |
| `GET /api/v1/115/dirs?cid=0` | 是 | 调用 `webapi.115.com/files` 列出目录树供选择默认云下载位置 |
| `POST /api/v1/115/default_dir` | 是 | 持久化默认离线目录 `{ wpPathId, wpPathName }` |
| `POST /api/v1/115/reset_halt` | 是 | 解除 911 / 99 风控熔断停机锁 |
| `GET /api/v1/worker/poll` / `POST /api/v1/worker/result` / `POST /api/v1/worker/sync_cloud` | 是 | 保留的 `worker_relay` 兼容接口 |

---

## 4. 宿主环境与持久化契约

- **容器环境变量**：
  - `U115_IN_DOCKER=1`
  - `U115_RELAY_HOST=0.0.0.0`、`U115_RELAY_PORT=11580`
  - `U115_DATA_DIR=/app/data`（落盘 `queue_state.json` 与 `u115_vps_state.json`）
  - `U115_EXEC_MODE=direct_115`
  - `U115_ADMIN_AUTH=1`
  - `U115_RELAY_TOKEN`（必填，来自 `relay/.env` 或 `.env`）
- **宿主机双网卡 Nginx 避坑规范（`nginx/115.kimwingo.kdns.fr.conf.example`）**：
  - `enp0s6` (`10.0.0.251:443`) 由 `xray-linux-arm64` 占用；`enp1s0` (`10.0.1.146`) 承接公网 `161.153.100.87` 流量。
  - 配置**必须显式绑定** `listen 10.0.1.146:80;` 与 `listen 10.0.1.146:443 ssl http2;`，严禁写成 `listen 443 ssl;` 通配。
  - 证书直接复用 `/root/cert/kimwingo.kdns.fr/fullchain.pem` 与 `/root/cert/kimwingo.kdns.fr/privkey.pem`。

---

## 5. 端到端自动化验证矩阵（`tests/test_vps_e2e.py`）

- **VR-01**：`/health` 与 `X-Relay-Token` 401 安全防线验证
- **VR-02**：离线排队持久化到 `queue_state.json` 及服务重启恢复验证
- **VR-03**：`worker_relay` 兼容模式租约超时防丢单验证
- **VR-04**：VPS `direct_115` 完整闭环 — 独立席位 `tv` 扫码授权 + 二维码图片代理 + Cookie 落盘 + 目录浏览设置默认 `wp_path_id` + 云端直连提交 + `task_lists` 融合进度展示 + 911 零重试熔断锁定与手动解锁恢复
- **VR-05**：`admin_auth=1` 公网安全门禁 — `/ui` 零密钥泄露检查 + 真实 Headless Chrome + CDP 交互验证错误密钥拦截与正确密钥解锁仪表盘
- **VR-06**：CMD 实时终端 `app/watch_tasks.py --once` 读取环境变量/配置输出进度状态验证
