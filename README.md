# 115 VPS 云端直推离线下载服务 (`u115-vps-relay`)

轻量级、零第三方依赖的 Python 3.12 Docker 服务：直接部署在 ARM64 / AMD64 VPS 上，结合独立终端席位扫码授权（如 `tv` 电视端，与桌面客户端零互踢），在公网安全提供 115 磁力/电驴离线提交、默认目录配置与实时进度监控看板（`https://115.kimwingo.kdns.fr`）。

可配合独立油猴脚本 `115-magnet-offline.user.js` (`v1.2.0`) 在任意电脑浏览器资源站一键推送，也可直接通过 `/ui` 看板或 API 使用。

## 架构文档

详见 [docs/architecture.md](docs/architecture.md)。

## VPS 快速部署步骤（ARM64 / AMD64 Docker + 原生 Nginx）

1. **配置强随机 Token**：
   ```bash
   cp .env.example .env
   # 生成随机密钥示例: openssl rand -hex 24
   vim .env
   ```
2. **构建并启动容器**（仅对宿主机暴露 `127.0.0.1:11580`，数据落盘 `./data`）：
   ```bash
   docker compose up -d --build
   ```
3. **配置宿主机原生 Nginx**（已绑定 `10.0.1.146:80/443`，避开 `10.0.0.251:443` 端口占用、复用 `*.kimwingo.kdns.fr` 证书并启用网关限流与扫描阻断）：
   ```bash
   sudo cp nginx/u115_limits.conf.example /etc/nginx/conf.d/u115_limits.conf
   sudo cp nginx/115.kimwingo.kdns.fr.conf.example /etc/nginx/sites-available/u115-relay
   sudo ln -sf /etc/nginx/sites-available/u115-relay /etc/nginx/sites-enabled/u115-relay
   sudo nginx -t && sudo systemctl reload nginx
   ```
4. **扫码授权与目录设置**：
   - 打开 `https://115.kimwingo.kdns.fr/ui`；
   - 在登录门禁输入 `.env` 中的 `U115_RELAY_TOKEN`；
   - 点击 **`📱 扫码授权 (tv)`** 用手机 115 App 扫码确认；若 VPS 出口被 `qrcodeapi.115.com` 高防拦截，可在本地家宽电脑运行 `python3 tools/local_tv_login.py --server https://115.kimwingo.kdns.fr` 扫码并自动将 `tv` 席位 Cookie 推送至 VPS（或在弹窗内手动粘贴导入 Cookie）；
   - 点击 **`📁 默认目录`** 选择默认离线保存目录（若 `webapi.115.com` 不可达，可在弹窗底部直接输入目标文件夹 `CID` 保存）。
5. **（可选）容器内终端实时查看队列进度**：
   ```bash
   docker exec -it u115-relay python /app/watch_tasks.py --once
   ```

## 运行本地自动化测试

```bash
python3 tests/test_vps_e2e.py
```
