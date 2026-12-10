# -*- coding: utf-8 -*-
"""
115 云下载 CMD 实时进度监控终端 (纯 Python 3 标准库)

用法:
  python watch_tasks.py                    # 默认每 2 秒刷新，优先展示本工具推送任务（无推送时展示云端列表）
  python watch_tasks.py --tab cloud        # 查看 115 云端全部最新任务
  python watch_tasks.py --tab pushed       # 仅查看本工具推送的任务
  python watch_tasks.py --once             # 单次输出并退出（适合脚本与测试）
"""

import argparse
import json
import os
import sys
import time
import urllib.error
import urllib.request

RELAY_DIR = os.path.dirname(os.path.abspath(__file__))
DEFAULT_CONFIG_PATH = os.path.join(RELAY_DIR, "relay_config.json")


def load_config(config_path):
    cfg = {
        "host": "127.0.0.1",
        "port": 11580,
        "token": "u115-local-relay-token",
    }
    if os.path.exists(config_path):
        try:
            with open(config_path, "r", encoding="utf-8") as f:
                loaded = json.load(f)
            if isinstance(loaded, dict):
                cfg.update(loaded)
        except Exception:
            pass
    return cfg


def fmt_bytes(n):
    try:
        v = float(n or 0)
    except Exception:
        return "--"
    if v <= 0:
        return "--"
    units = ["B", "KB", "MB", "GB", "TB"]
    idx = 0
    while v >= 1024 and idx < len(units) - 1:
        v /= 1024.0
        idx += 1
    return f"{v:.0f}{units[idx]}" if idx == 0 else f"{v:.2f}{units[idx]}"


def fmt_rate(n):
    try:
        v = float(n or 0)
    except Exception:
        return ""
    if v <= 0:
        return ""
    return fmt_bytes(v) + "/s"


def render_bar(percent, width=16):
    pct = max(0.0, min(100.0, float(percent or 0)))
    filled = int(round(pct / 100.0 * width))
    return "[" + ("#" * filled) + ("-" * (width - filled)) + f"] {pct:5.1f}%"


def stage_label(stage, status_text):
    prefix = {
        "done": "[已完成]",
        "downloading": "[下载中]",
        "waiting": "[等待中]",
        "queued": "[排队中]",
        "failed": "[失  败]",
    }.get(stage, f"[{stage}]")
    if status_text and status_text not in ("已完成", "下载中", "等待中", "排队待推", "下载失败"):
        return f"{prefix} {status_text}"
    return prefix


def fetch_dashboard(base_url, token, timeout=5):
    req = urllib.request.Request(
        base_url.rstrip("/") + "/api/v1/dashboard",
        headers={"X-Relay-Token": token},
        method="GET",
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8"))


def format_screen(data, tab, limit):
    lines = []
    worker_str = f"在线 ({data.get('workerCount', 0)} 标签)" if data.get("workerOnline") else "未打开 (请启动 115 浏览器)"
    cloud = data.get("cloud") or {}
    quota_str = str(cloud.get("quota")) if cloud.get("quota") is not None else "--"
    space_str = cloud.get("spaceSize") or "--"
    updated_at = cloud.get("updatedAt") or 0
    sync_str = time.strftime("%H:%M:%S", time.localtime(updated_at / 1000.0)) if updated_at else "尚未同步"

    pushed = data.get("pushedTasks") or []
    cloud_tasks = data.get("cloudTasks") or []

    effective_tab = tab
    if effective_tab == "auto":
        effective_tab = "pushed" if pushed else "cloud"

    rows = pushed if effective_tab == "pushed" else cloud_tasks

    c_down = sum(1 for r in rows if r.get("stage") == "downloading")
    c_wait = sum(1 for r in rows if r.get("stage") in ("waiting", "queued"))
    c_done = sum(1 for r in rows if r.get("stage") == "done")
    c_fail = sum(1 for r in rows if r.get("stage") == "failed")

    lines.append("=" * 96)
    lines.append(f" 115 云下载实时进度终端  |  115 Worker: {worker_str}  |  配额: {quota_str}  |  空间: {space_str}")
    lines.append(
        f" 视图: {'本工具推送' if effective_tab == 'pushed' else '115 云端全部'} ({len(rows)} 条)"
        f"  |  下载中:{c_down}  等待/排队:{c_wait}  已完成:{c_done}  失败:{c_fail}  |  同步:{sync_str}"
    )
    lines.append("=" * 96)

    if not rows:
        lines.append("  (暂无任务记录；推送磁力或打开 115.com 后将自动显示)")
    else:
        for idx, item in enumerate(rows[:limit], 1):
            bar = render_bar(item.get("percent", 0))
            st = stage_label(item.get("stage", "waiting"), item.get("statusText", ""))
            size_s = fmt_bytes(item.get("size", 0))
            rate_s = fmt_rate(item.get("rateDownload", 0))
            name = str(item.get("name") or item.get("infoHash") or "未命名").replace("\n", " ")
            if len(name) > 42:
                name = name[:39] + "..."
            extra = f" | {size_s}" if size_s != "--" else ""
            if rate_s:
                extra += f" | {rate_s}"
            lines.append(f" {idx:2d}. {bar}  {st:<12}  {name}{extra}")
            fail_reason = str(item.get("failReason") or "").strip()
            if fail_reason:
                lines.append(f"     └─ 原因: {fail_reason}")

    lines.append("-" * 96)
    lines.append(" 提示: 按 Ctrl+C 退出 | 也可在浏览器打开 Web UI 看板: http://127.0.0.1:11580/ui")
    return "\n".join(lines)


def main():
    parser = argparse.ArgumentParser(description="115 云下载 CMD 实时进度看板")
    parser.add_argument("--config", default=DEFAULT_CONFIG_PATH)
    parser.add_argument("--url", default=None, help="中继地址，例如 http://127.0.0.1:11580")
    parser.add_argument("--token", default=None, help="X-Relay-Token")
    parser.add_argument("--tab", choices=["auto", "pushed", "cloud"], default="auto")
    parser.add_argument("--interval", type=float, default=2.0, help="刷新间隔(秒)")
    parser.add_argument("--limit", type=int, default=20, help="最多显示条数")
    parser.add_argument("--once", action="store_true", help="单次输出并退出")
    args = parser.parse_args()

    # Windows 控制台启用 UTF-8 避免乱码
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

    cfg = load_config(args.config)
    port = os.environ.get("U115_RELAY_PORT") or cfg.get("port", 11580)
    base_url = args.url or f"http://127.0.0.1:{port}"
    token = args.token or os.environ.get("U115_RELAY_TOKEN") or cfg.get("token", "u115-local-relay-token")

    while True:
        try:
            data = fetch_dashboard(base_url, token)
            output = format_screen(data, args.tab, args.limit)
        except urllib.error.HTTPError as e:
            output = f"[ERROR] 服务返回 HTTP {e.code}，请检查 Token 是否与 .env / relay_config.json 一致。"
        except Exception as e:
            output = f"[OFFLINE] 无法连接服务 {base_url} ({e})，请检查容器或中继运行状态。"

        if not args.once:
            os.system("cls" if os.name == "nt" else "clear")
        print(output, flush=True)

        if args.once:
            return 0 if "[ERROR]" not in output and "[OFFLINE]" not in output else 1
        try:
            time.sleep(max(0.5, args.interval))
        except KeyboardInterrupt:
            return 0


if __name__ == "__main__":
    sys.exit(main())
