# -*- coding: utf-8 -*-
"""
115 跨浏览器与 VPS 云端直推离线下载独立 Web UI 监控看板模板加载器（Web Admin HIG 标准）
"""

import json
import os

_APP_DIR = os.path.dirname(os.path.abspath(__file__))
_UI_DIR = os.path.join(_APP_DIR, "ui")
_HIG_DIR = os.path.join(_APP_DIR, "hig")

UI_STATIC_ASSETS = {
    "/ui/tokens/hig-tokens.css": (_HIG_DIR, "tokens/hig-tokens.css", "text/css; charset=utf-8"),
    "/ui/styles/hig-base.css": (_HIG_DIR, "styles/hig-base.css", "text/css; charset=utf-8"),
    "/ui/styles/hig-components.css": (_HIG_DIR, "styles/hig-components.css", "text/css; charset=utf-8"),
    "/ui/dashboard.css": (_UI_DIR, "dashboard.css", "text/css; charset=utf-8"),
    "/ui/dashboard.js": (_UI_DIR, "dashboard.js", "application/javascript; charset=utf-8"),
}


def read_ui_asset(url_path):
    """按白名单读取 Web UI 静态资源字节与 Content-Type."""
    spec = UI_STATIC_ASSETS.get(url_path)
    if not spec:
        return None, None
    base_dir, rel_path, content_type = spec
    full_path = os.path.join(base_dir, rel_path)
    if not os.path.isfile(full_path):
        return None, None
    with open(full_path, "rb") as f:
        return f.read(), content_type


def render_dashboard_html(default_token, admin_auth=False, exec_mode="worker_relay"):
    """读取 app/ui/index.html 并注入运行配置（U115_ADMIN_AUTH=1 时不注入默认密钥）."""
    tpl_path = os.path.join(_UI_DIR, "index.html")
    with open(tpl_path, "r", encoding="utf-8") as f:
        tpl = f.read()
    safe_token = "" if admin_auth else str(default_token or "")
    return (
        tpl
        .replace("__TOKEN_JSON__", json.dumps(safe_token))
        .replace("__ADMIN_AUTH_JSON__", "true" if admin_auth else "false")
        .replace("__EXEC_MODE_JSON__", json.dumps(str(exec_mode or "worker_relay")))
    )
