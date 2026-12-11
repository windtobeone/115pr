# -*- coding: utf-8 -*-
"""
115 跨浏览器与 VPS 云端直推一键云下载中继服务 (v2.0.0, 零第三方依赖)

特性:
- 支持双执行模式 (U115_EXEC_MODE):
  1. worker_relay (默认): 本机 115 官方浏览器 Worker 长轮询接单执行
  2. direct_115 (VPS Docker 推荐): 服务端使用独立席位扫码 Cookie (如 tv 槽位) 串行直连 115 官方接口执行，0 互踢、严格 911 零重试熔断
- 全业务接口强制校验 X-Relay-Token；支持 U115_ADMIN_AUTH=1 公网反代下 /ui 登录门禁
- 内置租约锁、持久化队列、115 文件夹浏览、默认目录设置与 Web UI 实时监控看板
"""

import argparse
import hmac
import http.cookies
import http.server
import json
import os
import re
import signal
import socketserver
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

RELAY_DIR = os.path.dirname(os.path.abspath(__file__))
if RELAY_DIR not in sys.path:
    sys.path.insert(0, RELAY_DIR)

from dashboard_ui import read_ui_asset, render_dashboard_html  # noqa: E402

VERSION = "2.0.0"
DEFAULT_CONFIG_PATH = os.path.join(RELAY_DIR, "relay_config.json")
DEFAULT_QUEUE_PATH = os.path.join(RELAY_DIR, "queue_state.json")
DEFAULT_VPS_STATE_PATH = os.path.join(RELAY_DIR, "u115_vps_state.json")
DEFAULT_PID_PATH = os.path.join(RELAY_DIR, "relay.pid")

DEFAULT_HOST = "127.0.0.1"
DEFAULT_PORT = 11580
DEFAULT_TOKEN = "u115-local-relay-token"
DEFAULT_LEASE_SEC = 30.0
DEFAULT_EXEC_MODE = "direct_115"
WORKER_ONLINE_TTL_SEC = 35.0
MAX_HISTORY_RECORDS = 100
MAX_LINKS_PER_TASK = 100
DIR_CACHE_TTL_SEC = 30.0
AUTH_FAIL_WINDOW_SEC = 60.0
AUTH_MAX_FAILURES = 10
AUTH_LOCK_SEC = 300.0
ALLOWED_APP_SLOTS = ("tv", "wechatmini", "alipaymini", "android", "linux", "web")
DEFAULT_115_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36 115Browser/27.0.0.0"
)

RE_BTIH = re.compile(r"xt=urn:btih:([a-fA-F0-9]{40}|[a-zA-Z2-7]{32})", re.IGNORECASE)
RE_ED2K_NAME = re.compile(r"^ed2k://\|file\|([^|]+)\|", re.IGNORECASE)
RE_MAGNET_DN = re.compile(r"[?&]dn=([^&]+)", re.IGNORECASE)


def now_ms():
    return int(time.time() * 1000)


def extract_info_hash(link):
    s = str(link or "").strip()
    m = RE_BTIH.search(s)
    if m:
        return m.group(1).lower()
    return ""


def extract_link_label(link):
    s = str(link or "").strip()
    m_ed = RE_ED2K_NAME.search(s)
    if m_ed:
        return urllib.parse.unquote(m_ed.group(1))
    m_dn = RE_MAGNET_DN.search(s)
    if m_dn:
        return urllib.parse.unquote_plus(m_dn.group(1))
    h = extract_info_hash(s)
    if h:
        return f"magnet: {h[:12]}...{h[-6:]}"
    return s[:64]


def fmt_bytes_human(n):
    try:
        v = float(n or 0)
    except Exception:
        return ""
    if v <= 0:
        return ""
    units = ["B", "KB", "MB", "GB", "TB"]
    idx = 0
    while v >= 1024 and idx < len(units) - 1:
        v /= 1024.0
        idx += 1
    return f"{v:.0f} {units[idx]}" if idx == 0 else f"{v:.2f} {units[idx]}"


def infer_cloud_fail_reason(raw, size, percent, status_text):
    reasons = []
    explicit_err = str(raw.get("error_msg") or raw.get("fail_reason") or raw.get("errtype") or "").strip()
    if explicit_err:
        reasons.append(explicit_err)
    elif status_text and status_text not in ("下载失败", "失败", "failed", "error"):
        reasons.append(status_text)

    try:
        can_appeal = int(raw.get("can_appeal") or 0)
    except Exception:
        can_appeal = 0
    if can_appeal == 1:
        reasons.append("疑似违规或版权受限内容（115 支持申诉）")

    del_path = str(raw.get("del_path") or "").strip()
    delete_file_id = str(raw.get("delete_file_id") or "").strip()
    file_id = str(raw.get("file_id") or "").strip()

    if not reasons:
        if del_path or delete_file_id:
            path_hint = f"（历史目录：{del_path}）" if del_path else ""
            reasons.append(f"原下载文件已被删除或清理失效{path_hint}")
        elif size <= 0 and not file_id:
            reasons.append("磁力元数据未解析成功（死种 / 无可用源 / 解析超时）")
        elif size > 0 and percent <= 0 and not file_id:
            reasons.append(f"已解析文件大小（{fmt_bytes_human(size)}），但下载超时、无可用源或被服务端终止")
        else:
            reasons.append("115 云端任务执行失败")

    try:
        retry_count = int(raw.get("retry_count") or 0)
        retry_limit = int(raw.get("retry_limit") or 0)
    except Exception:
        retry_count, retry_limit = 0, 0
    actions = raw.get("available_actions") if isinstance(raw.get("available_actions"), list) else []
    if retry_limit > 0 and retry_count >= retry_limit:
        reasons.append(f"已达重试上限 ({retry_count}/{retry_limit})")
    elif actions and "retry" not in actions:
        reasons.append("云端不允许直接重试，需在 115 删除旧记录后重新提交")

    return "；".join(reasons)


def normalize_cloud_task(raw):
    if not isinstance(raw, dict):
        return None
    info_hash = str(raw.get("info_hash") or "").strip().lower()
    if not info_hash and raw.get("url"):
        info_hash = extract_info_hash(raw.get("url"))

    status_code = raw.get("status")
    try:
        status_int = int(status_code) if status_code is not None and str(status_code) != "" else 0
    except Exception:
        status_int = 0

    display_status = str(raw.get("display_status") or "").strip().lower()
    status_text = str(raw.get("status_text") or raw.get("waiting_text") or "").strip()

    raw_pct = raw.get("percentDone")
    if raw_pct is None or raw_pct == "":
        raw_pct = raw.get("display_percent", 0)
    try:
        percent = float(raw_pct or 0)
    except Exception:
        percent = 0.0
    percent = max(0.0, min(100.0, percent))

    try:
        rate = int(float(raw.get("rateDownload") or 0))
    except Exception:
        rate = 0

    try:
        size = int(float(raw.get("size") or 0))
    except Exception:
        size = 0

    try:
        peers = int(float(raw.get("peers") or 0))
    except Exception:
        peers = 0

    try:
        left_time = int(float(raw.get("left_time") or 0))
    except Exception:
        left_time = 0

    fail_reason = ""
    # 统一多阶段归一化: done / failed / downloading / waiting
    if status_int == 2 or display_status in ("done", "complete", "completed", "success", "finished") or percent >= 100.0:
        stage = "done"
        percent = 100.0
        if not status_text:
            status_text = "已完成"
    elif status_int < 0 or display_status in ("failed", "error", "illegal", "deleted", "cancel"):
        stage = "failed"
        if not status_text:
            status_text = "下载失败"
        fail_reason = infer_cloud_fail_reason(raw, size, percent, status_text)
    elif status_int == 1 and (display_status == "downloading" or rate > 0 or percent > 0):
        stage = "downloading"
        if not status_text or status_text in ("等待中", "下载成功", "已完成"):
            status_text = "下载中"
    else:
        stage = "waiting"
        if not status_text or status_text in ("下载成功", "已完成"):
            status_text = "分配资源中"

    file_id = str(raw.get("file_id") or "").strip()
    wp_path_id = str(raw.get("wp_path_id") or "").strip()
    dir_cid = wp_path_id if wp_path_id and wp_path_id != "0" else (file_id if file_id and file_id != "0" else "")
    open_dir_url = f"https://115.com/?cid={dir_cid}&offset=0&mode=wangpan" if dir_cid else ""

    def _to_ms(val):
        try:
            num = int(float(val or 0))
            if num <= 0:
                return 0
            return num * 1000 if num < 10_000_000_000 else num
        except Exception:
            return 0

    updated_ms = max(_to_ms(raw.get("last_update")), _to_ms(raw.get("add_time"))) or now_ms()

    actions = raw.get("available_actions") if isinstance(raw.get("available_actions"), list) else []

    return {
        "infoHash": info_hash,
        "name": str(raw.get("name") or "").strip() or extract_link_label(raw.get("url") or "") or info_hash,
        "url": str(raw.get("url") or "").strip(),
        "size": size,
        "percent": round(percent, 1),
        "rateDownload": rate,
        "peers": peers,
        "leftTime": left_time,
        "statusCode": status_int,
        "displayStatus": display_status,
        "stage": stage,
        "statusText": status_text,
        "failReason": fail_reason,
        "delPath": str(raw.get("del_path") or "").strip(),
        "canAppeal": int(raw.get("can_appeal") or 0),
        "canRetry": "retry" in actions,
        "fileId": file_id,
        "wpPathId": wp_path_id,
        "openDirUrl": open_dir_url,
        "updatedAt": updated_ms,
    }


def load_or_create_config(config_path):
    cfg = {
        "host": DEFAULT_HOST,
        "port": DEFAULT_PORT,
        "token": DEFAULT_TOKEN,
        "leaseSeconds": DEFAULT_LEASE_SEC,
    }
    if os.path.exists(config_path):
        try:
            with open(config_path, "r", encoding="utf-8") as f:
                loaded = json.load(f)
            if isinstance(loaded, dict):
                cfg.update(loaded)
        except Exception:
            pass
    else:
        try:
            os.makedirs(os.path.dirname(config_path), exist_ok=True)
            with open(config_path, "w", encoding="utf-8") as f:
                json.dump(cfg, f, ensure_ascii=False, indent=2)
        except Exception:
            pass
    return cfg


def _atomic_write_json(path, payload):
    """原子写入 JSON 并收紧目录 (0700) 与敏感状态文件 (0600) 权限."""
    parent = os.path.dirname(path)
    if parent:
        os.makedirs(parent, mode=0o700, exist_ok=True)
        if os.name == "posix":
            try:
                os.chmod(parent, 0o700)
            except OSError:
                pass
    tmp_path = path + ".tmp"
    with open(tmp_path, "w", encoding="utf-8") as f:
        json.dump(payload, f, ensure_ascii=False, indent=2)
    if os.name == "posix":
        try:
            os.chmod(tmp_path, 0o600)
        except OSError:
            pass
    os.replace(tmp_path, path)


class AuthRateLimiter:
    """按来源 IP 统计鉴权失败次数，在时间窗口内超限即临时锁定防爆破."""

    def __init__(self, window_sec=AUTH_FAIL_WINDOW_SEC, max_failures=AUTH_MAX_FAILURES, lock_sec=AUTH_LOCK_SEC):
        self.window_sec = float(window_sec)
        self.max_failures = int(max_failures)
        self.lock_sec = float(lock_sec)
        self._lock = threading.Lock()
        self._failures = {}
        self._locked_until = {}

    def is_locked(self, client_ip):
        ip = str(client_ip or "unknown")
        now = time.monotonic()
        with self._lock:
            until = self._locked_until.get(ip, 0.0)
            if until > now:
                return True, max(1, int(until - now + 0.999))
            if ip in self._locked_until:
                del self._locked_until[ip]
            return False, 0

    def record_failure(self, client_ip):
        ip = str(client_ip or "unknown")
        now = time.monotonic()
        cutoff = now - self.window_sec
        with self._lock:
            until = self._locked_until.get(ip, 0.0)
            if until > now:
                return True, max(1, int(until - now + 0.999))
            events = [ts for ts in self._failures.get(ip, []) if ts >= cutoff]
            events.append(now)
            if len(events) >= self.max_failures:
                self._failures.pop(ip, None)
                self._locked_until[ip] = now + self.lock_sec
                return True, max(1, int(self.lock_sec + 0.999))
            self._failures[ip] = events
            return False, 0

    def record_success(self, client_ip):
        ip = str(client_ip or "unknown")
        with self._lock:
            self._failures.pop(ip, None)
            self._locked_until.pop(ip, None)


class _NoRedirectHandler(urllib.request.HTTPRedirectHandler):
    """禁止自动跟随 HTTP 重定向，便于识别 115 登录过期跳转."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


class Direct115Engine:
    """VPS 云端直连 115 官方接口执行引擎（独立席位扫码 + 串行提交 + 911 零重试熔断）."""

    def __init__(self, state_path=DEFAULT_VPS_STATE_PATH, endpoints=None, min_write_interval=1.5):
        self.state_path = state_path
        ep = endpoints or {}
        self.site_base = str(ep.get("site_base") or os.environ.get("U115_SITE_BASE") or "https://115.com").rstrip("/")
        self.webapi_base = str(ep.get("webapi_base") or os.environ.get("U115_WEBAPI_BASE") or "https://webapi.115.com").rstrip("/")
        self.qrcode_base = str(ep.get("qrcode_base") or os.environ.get("U115_QRCODE_BASE") or "https://qrcodeapi.115.com").rstrip("/")
        self.passport_base = str(ep.get("passport_base") or os.environ.get("U115_PASSPORT_BASE") or "https://passportapi.115.com").rstrip("/")
        self.min_write_interval = max(0.0, float(min_write_interval))

        self.lock = threading.Lock()
        self.wake_cond = threading.Condition(self.lock)
        self.stop_event = threading.Event()
        self.store = None
        self._worker_thread = None

        self.state = {
            "appSlot": "tv",
            "cookies": {},
            "uid": "",
            "defaultWpPathId": "",
            "defaultWpPathName": "",
            "haltedReason": "",
            "haltedMessage": "",
            "haltedAt": 0,
            "lastLoginAt": 0,
            "lastSyncAt": 0,
        }
        self.qr_sessions = {}
        self._cached_space = {"uid": "", "sign": "", "time": "", "fetchedAt": 0, "spaceSize": ""}
        self._dir_cache = {}
        self._last_write_mono = 0.0
        self._opener = urllib.request.build_opener(_NoRedirectHandler)
        self._load_state()

    def attach_store(self, store):
        self.store = store
        if self._worker_thread is None or not self._worker_thread.is_alive():
            self._worker_thread = threading.Thread(target=self._run_loop, name="Direct115Worker", daemon=True)
            self._worker_thread.start()

    def stop(self):
        self.stop_event.set()
        with self.lock:
            self.wake_cond.notify_all()

    def notify(self):
        with self.lock:
            self.wake_cond.notify_all()

    def _load_state(self):
        if not self.state_path or not os.path.exists(self.state_path):
            return
        try:
            with open(self.state_path, "r", encoding="utf-8") as f:
                loaded = json.load(f)
            if isinstance(loaded, dict):
                for k in self.state:
                    if k in loaded and loaded[k] is not None:
                        self.state[k] = loaded[k]
        except Exception:
            pass

    def _persist_locked(self):
        if not self.state_path:
            return
        try:
            _atomic_write_json(self.state_path, self.state)
        except Exception:
            pass

    def is_logged_in(self):
        with self.lock:
            cookies = self.state.get("cookies") or {}
            return bool(cookies.get("UID") or cookies.get("CID") or cookies.get("SEID"))

    def is_halted(self):
        with self.lock:
            return bool(self.state.get("haltedReason"))

    def is_worker_alive(self):
        t = self._worker_thread
        return bool(t is not None and t.is_alive())

    def get_default_wp_path_id(self):
        with self.lock:
            return str(self.state.get("defaultWpPathId") or "").strip()

    def _masked_uid(self, uid_str):
        s = str(uid_str or "").strip()
        if not s:
            return ""
        if len(s) <= 4:
            return s[0] + "***"
        return s[:3] + "***" + s[-2:]

    def get_status(self):
        with self.lock:
            cookies = self.state.get("cookies") or {}
            logged_in = bool(cookies.get("UID") or cookies.get("CID") or cookies.get("SEID"))
            return {
                "execMode": "direct_115",
                "loggedIn": logged_in,
                "workerAlive": self.is_worker_alive(),
                "appSlot": self.state.get("appSlot") or "tv",
                "uid": self._masked_uid(self.state.get("uid") or ""),
                "defaultWpPathId": self.state.get("defaultWpPathId") or "",
                "defaultWpPathName": self.state.get("defaultWpPathName") or "",
                "haltedReason": self.state.get("haltedReason") or "",
                "haltedMessage": self.state.get("haltedMessage") or "",
                "haltedAt": self.state.get("haltedAt") or 0,
                "lastLoginAt": self.state.get("lastLoginAt") or 0,
                "lastSyncAt": self.state.get("lastSyncAt") or 0,
            }

    def _cookie_header_locked(self):
        cookies = self.state.get("cookies") or {}
        return "; ".join(f"{k}={v}" for k, v in cookies.items() if k and v is not None)

    def _http_request(self, method, url, form_data=None, headers=None, use_cookies=True, timeout=15):
        req_headers = {
            "User-Agent": DEFAULT_115_UA,
            "Accept": "application/json, text/plain, */*",
        }
        if headers:
            req_headers.update(headers)
        if use_cookies:
            with self.lock:
                cookie_str = self._cookie_header_locked()
            if cookie_str:
                req_headers["Cookie"] = cookie_str

        data_bytes = None
        if form_data is not None:
            data_bytes = urllib.parse.urlencode(form_data).encode("utf-8")
            req_headers.setdefault("Content-Type", "application/x-www-form-urlencoded; charset=UTF-8")

        req = urllib.request.Request(url, data=data_bytes, headers=req_headers, method=method.upper())
        try:
            with self._opener.open(req, timeout=timeout) as resp:
                raw_bytes = resp.read()
                set_cookies = resp.headers.get_all("Set-Cookie") or []
                ctype = resp.headers.get("Content-Type") or ""
                return resp.status, raw_bytes, set_cookies, ctype
        except urllib.error.HTTPError as e:
            raw_bytes = b""
            try:
                raw_bytes = e.read()
            except Exception:
                pass
            set_cookies = e.headers.get_all("Set-Cookie") if e.headers else []
            ctype = e.headers.get("Content-Type") if e.headers else ""
            if e.code in (301, 302, 303, 307, 308, 401, 403):
                return e.code, raw_bytes, set_cookies or [], ctype or ""
            raise

    def _http_json(self, method, url, form_data=None, headers=None, use_cookies=True, timeout=15):
        status, raw_bytes, set_cookies, _ = self._http_request(
            method, url, form_data=form_data, headers=headers, use_cookies=use_cookies, timeout=timeout
        )
        if status in (301, 302, 303, 307, 308, 401, 403):
            return {"_http_auth_expired": True, "_status": status}, set_cookies
        text = raw_bytes.decode("utf-8", errors="replace").strip()
        if not text:
            return {}, set_cookies
        if text.startswith("<"):
            return {"_http_auth_expired": True, "_status": status, "_html": True}, set_cookies
        try:
            return json.loads(text), set_cookies
        except Exception:
            return {"_raw_text": text[:300]}, set_cookies

    def _trigger_halt(self, reason, message):
        with self.lock:
            self.state["haltedReason"] = reason
            self.state["haltedMessage"] = message
            self.state["haltedAt"] = now_ms()
            self._cached_space = {"uid": "", "sign": "", "time": "", "fetchedAt": 0, "spaceSize": ""}
            self._dir_cache.clear()
            self._persist_locked()
            self.wake_cond.notify_all()
        if self.store is not None:
            with self.store.lock:
                self.store.worker_cond.notify_all()
                self.store.task_cond.notify_all()

    def reset_halt(self):
        with self.lock:
            self.state["haltedReason"] = ""
            self.state["haltedMessage"] = ""
            self.state["haltedAt"] = 0
            self._persist_locked()
            self.wake_cond.notify_all()
        return {"ok": True, "status": self.get_status()}

    def logout(self):
        with self.lock:
            self.state["cookies"] = {}
            self.state["uid"] = ""
            self.state["haltedReason"] = ""
            self.state["haltedMessage"] = ""
            self.state["haltedAt"] = 0
            self._cached_space = {"uid": "", "sign": "", "time": "", "fetchedAt": 0, "spaceSize": ""}
            self._dir_cache.clear()
            self._persist_locked()
            self.wake_cond.notify_all()
        return {"ok": True, "status": self.get_status()}

    def set_default_dir(self, wp_path_id, wp_path_name=""):
        cid = str(wp_path_id or "").strip()
        if not cid:
            return {"ok": False, "error": "missing_wp_path_id", "message": "wpPathId 不能为空"}
        with self.lock:
            self.state["defaultWpPathId"] = cid
            self.state["defaultWpPathName"] = str(wp_path_name or "").strip()
            self._persist_locked()
        return {"ok": True, "status": self.get_status()}

    def qr_start(self, app_slot="tv"):
        slot = str(app_slot or "tv").strip().lower()
        if slot not in ALLOWED_APP_SLOTS:
            slot = "tv"
        url = f"{self.qrcode_base}/api/1.0/web/1.0/token/"
        try:
            data, _ = self._http_json("GET", url, use_cookies=False, timeout=15)
        except Exception as exc:
            return {"ok": False, "error": "qr_token_failed", "message": f"获取二维码失败: {exc}"}

        inner = data.get("data") if isinstance(data, dict) else None
        if not isinstance(inner, dict) or not inner.get("uid"):
            return {"ok": False, "error": "qr_token_invalid", "message": "115 未返回有效的扫码凭证"}

        uid = str(inner["uid"])
        cutoff = now_ms() - 600000
        with self.lock:
            stale = [k for k, v in self.qr_sessions.items() if v.get("createdAt", 0) < cutoff]
            for k in stale:
                del self.qr_sessions[k]
            self.qr_sessions[uid] = {
                "uid": uid,
                "time": inner.get("time"),
                "sign": str(inner.get("sign") or ""),
                "qrcode": str(inner.get("qrcode") or ""),
                "appSlot": slot,
                "createdAt": now_ms(),
            }
        return {
            "ok": True,
            "uid": uid,
            "appSlot": slot,
            "qrcode": str(inner.get("qrcode") or ""),
            "qrImageUrl": f"/api/v1/115/qr/image?uid={urllib.parse.quote(uid)}",
        }

    def qr_image(self, uid):
        u = str(uid or "").strip()
        if not u:
            return None, "text/plain"
        url = f"{self.qrcode_base}/api/1.0/web/1.0/qrcode?uid={urllib.parse.quote(u)}"
        try:
            status, body, _, ctype = self._http_request("GET", url, use_cookies=False, timeout=15)
            if status == 200 and body:
                return body, ctype or "image/png"
        except Exception:
            pass
        return None, "text/plain"

    def qr_poll(self, uid):
        u = str(uid or "").strip()
        with self.lock:
            sess = dict(self.qr_sessions.get(u) or {})
        if not sess:
            return {"ok": False, "error": "qr_session_not_found", "message": "扫码会话不存在或已过期，请刷新二维码"}

        poll_url = (
            f"{self.qrcode_base}/get/status/?uid={urllib.parse.quote(u)}"
            f"&time={urllib.parse.quote(str(sess.get('time') or ''))}"
            f"&sign={urllib.parse.quote(sess.get('sign') or '')}&_={now_ms()}"
        )
        try:
            res, _ = self._http_json("GET", poll_url, use_cookies=False, timeout=15)
        except Exception as exc:
            return {"ok": False, "error": "qr_poll_failed", "message": f"轮询扫码状态失败: {exc}"}

        inner = res.get("data") if isinstance(res, dict) and isinstance(res.get("data"), dict) else {}
        try:
            status = int(inner.get("status", res.get("status", 0)) or 0)
        except Exception:
            status = 0
        msg = str(inner.get("msg") or res.get("error") or "")

        if status != 2:
            return {"ok": True, "status": status, "message": msg, "loggedIn": False}

        slot = sess.get("appSlot") or "tv"
        login_url = f"{self.passport_base}/app/1.0/{urllib.parse.quote(slot)}/1.0/login/qrcode/"
        try:
            login_res, set_cookies = self._http_json(
                "POST",
                login_url,
                form_data={"account": u, "app": slot},
                use_cookies=False,
                timeout=15,
            )
        except Exception as exc:
            return {"ok": False, "status": 2, "error": "qr_login_failed", "message": f"兑换登录凭证失败: {exc}"}

        merged_cookies = {}
        for header_val in set_cookies:
            sc = http.cookies.SimpleCookie()
            try:
                sc.load(header_val)
                for k, morsel in sc.items():
                    if morsel.value:
                        merged_cookies[k] = morsel.value
            except Exception:
                part = header_val.split(";", 1)[0].strip()
                if "=" in part:
                    ck, cv = part.split("=", 1)
                    merged_cookies[ck.strip()] = cv.strip()

        login_data = login_res.get("data") if isinstance(login_res, dict) else None
        if isinstance(login_data, dict):
            cookie_obj = login_data.get("cookie")
            if isinstance(cookie_obj, dict):
                for k, v in cookie_obj.items():
                    if k and v is not None:
                        merged_cookies[str(k)] = str(v)

        if not (merged_cookies.get("UID") or merged_cookies.get("CID") or merged_cookies.get("SEID")):
            err_msg = ""
            if isinstance(login_res, dict):
                err_msg = str(login_res.get("error") or login_res.get("message") or "")
            return {
                "ok": False,
                "status": 2,
                "error": "qr_no_cookie",
                "message": err_msg or "扫码确认后未获取到有效 Cookie，请重试",
            }

        uid_val = ""
        if isinstance(login_data, dict) and login_data.get("user_id"):
            uid_val = str(login_data["user_id"])
        elif merged_cookies.get("UID"):
            uid_val = str(merged_cookies["UID"]).split("_", 1)[0]

        self._apply_login_cookies(slot, merged_cookies, uid_val=uid_val, qr_uid=u)
        return {"ok": True, "status": 2, "loggedIn": True, "statusInfo": self.get_status()}

    def _apply_login_cookies(self, slot, merged_cookies, uid_val="", qr_uid=None):
        with self.lock:
            self.state["appSlot"] = slot
            self.state["cookies"] = dict(merged_cookies)
            if uid_val:
                self.state["uid"] = uid_val
            self.state["haltedReason"] = ""
            self.state["haltedMessage"] = ""
            self.state["haltedAt"] = 0
            self.state["lastLoginAt"] = now_ms()
            self._cached_space = {"uid": uid_val or self.state.get("uid") or "", "sign": "", "time": "", "fetchedAt": 0, "spaceSize": ""}
            self._dir_cache.clear()
            if qr_uid:
                self.qr_sessions.pop(qr_uid, None)
            self._persist_locked()
            self.wake_cond.notify_all()

        if self.store is not None:
            with self.store.lock:
                self.store.force_sync_requested = True
                self.store.worker_cond.notify_all()

    @staticmethod
    def _parse_cookie_payload(cookies=None, cookie_string=""):
        parsed = {}
        if isinstance(cookies, dict):
            for k, v in cookies.items():
                ks = str(k or "").strip()
                vs = str(v or "").strip()
                if ks and vs:
                    parsed[ks] = vs
        raw_str = str(cookie_string or "").strip()
        if raw_str:
            if raw_str.lower().startswith("cookie:"):
                raw_str = raw_str.split(":", 1)[1].strip()
            if raw_str.startswith("{"):
                try:
                    obj = json.loads(raw_str)
                    if isinstance(obj, dict):
                        for k, v in obj.items():
                            ks = str(k or "").strip()
                            vs = str(v or "").strip()
                            if ks and vs:
                                parsed[ks] = vs
                        return parsed
                except Exception:
                    pass
            for part in raw_str.split(";"):
                seg = part.strip()
                if "=" not in seg:
                    continue
                ck, cv = seg.split("=", 1)
                ck = ck.strip()
                cv = cv.strip()
                if ck and cv:
                    parsed[ck] = cv
        return parsed

    def import_cookies(self, cookies=None, cookie_string="", app_slot="tv", uid=""):
        slot = str(app_slot or "tv").strip().lower()
        if slot not in ALLOWED_APP_SLOTS:
            slot = "tv"
        merged = self._parse_cookie_payload(cookies=cookies, cookie_string=cookie_string)
        if not merged.get("UID") or not (merged.get("CID") or merged.get("SEID")):
            return {
                "ok": False,
                "error": "invalid_cookies",
                "message": "Cookie 必须包含有效的 UID 以及 CID / SEID",
            }
        uid_val = str(uid or "").strip() or str(merged["UID"]).split("_", 1)[0]
        self._apply_login_cookies(slot, merged, uid_val=uid_val)
        return {"ok": True, "loggedIn": True, "statusInfo": self.get_status()}

    def _inspect_115_auth_or_911(self, payload):
        if not isinstance(payload, dict):
            return None
        if payload.get("_http_auth_expired"):
            return "need_login", "115 登录态已失效或触发安全跳转，请重新扫码授权"
        raw_code = payload.get("errcode", payload.get("errno"))
        try:
            code_num = int(raw_code) if raw_code not in (None, "") else 0
        except Exception:
            code_num = 0
        if code_num == 911:
            return "need_verify_911", "触发 115 911 安全验证风控，系统已零重试熔断，请先完成验证或重新扫码后解除锁定"
        if code_num in (98, 99):
            return "need_login", "115 Cookie 登录已失效 (errcode=99)，请重新扫码授权"
        return None

    def _ensure_offline_space(self, force=False):
        now = now_ms()
        with self.lock:
            if (
                not force
                and self._cached_space.get("sign")
                and (now - self._cached_space.get("fetchedAt", 0) < 30000)
            ):
                return dict(self._cached_space), None

        space_url = f"{self.site_base}/?ct=offline&ac=space&_={now}"
        try:
            res, _ = self._http_json(
                "GET",
                space_url,
                headers={"Referer": f"{self.site_base}/"},
                use_cookies=True,
                timeout=15,
            )
        except Exception as exc:
            return None, {"code": "space_request_error", "message": f"获取 115 离线签名超时或失败: {exc}"}
        halt = self._inspect_115_auth_or_911(res)
        if halt:
            reason, msg = halt
            self._trigger_halt(reason, msg)
            return None, {"code": reason, "errcode": 911 if reason == "need_verify_911" else 99, "message": msg}

        if not isinstance(res, dict) or not res.get("sign"):
            return None, {"code": "space_failed", "message": "获取 115 离线签名 (sign/time) 失败"}

        uid_val = str(res.get("uid") or self.state.get("uid") or "").strip()
        if not uid_val and self.state.get("cookies", {}).get("UID"):
            uid_val = str(self.state["cookies"]["UID"]).split("_", 1)[0]
        space_size = ""
        if isinstance(res.get("data"), dict):
            space_size = str(res["data"].get("size_text") or "")
        if not space_size:
            space_size = str(res.get("size_text") or res.get("space_size") or "")
        info = {
            "uid": uid_val,
            "sign": str(res.get("sign") or ""),
            "time": str(res.get("time") or ""),
            "fetchedAt": now,
            "spaceSize": space_size,
        }
        with self.lock:
            if uid_val:
                self.state["uid"] = uid_val
            self._cached_space = info
        return info, None

    def _pace_write_request(self):
        if self.min_write_interval <= 0:
            self._last_write_mono = time.monotonic()
            return
        elapsed = time.monotonic() - self._last_write_mono
        if self._last_write_mono > 0 and elapsed < self.min_write_interval:
            self.stop_event.wait(timeout=(self.min_write_interval - elapsed))
        self._last_write_mono = time.monotonic()

    def _submit_task_direct(self, task):
        links = task.get("links") or []
        if self.is_halted():
            st = self.get_status()
            reason = st["haltedReason"]
            msg = st["haltedMessage"] or "服务端处于风控熔断状态，请解除锁定后重试"
            return "failed", {
                "code": reason,
                "errcode": 911 if reason == "need_verify_911" else 99,
                "message": msg,
                "successCount": 0,
                "existsCount": 0,
                "failedCount": len(links),
                "items": [{"url": u, "status": reason, "message": msg} for u in links],
            }

        space, space_err = self._ensure_offline_space(force=False)
        if space_err:
            return "failed", {
                "code": space_err.get("code", "space_failed"),
                "errcode": space_err.get("errcode"),
                "message": space_err.get("message", "115 签名失败"),
                "successCount": 0,
                "existsCount": 0,
                "failedCount": len(links),
                "items": [],
            }

        wp_path_id = str(task.get("wpPathId") or "").strip() or self.get_default_wp_path_id() or "0"
        self._pace_write_request()
        if self.stop_event.is_set():
            return "failed", {
                "code": "server_stopping",
                "message": "服务正在停止",
                "successCount": 0,
                "existsCount": 0,
                "failedCount": len(links),
                "items": [],
            }

        headers = {
            "Referer": f"{self.site_base}/?tab=offline&mode=wangpan",
            "Origin": self.site_base,
        }

        if len(links) == 1:
            form = {
                "url": links[0],
                "savepath": "",
                "wp_path_id": wp_path_id,
                "uid": space["uid"],
                "sign": space["sign"],
                "time": space["time"],
            }
            url = f"{self.site_base}/web/lixian/?ct=lixian&ac=add_task_url"
            try:
                res, _ = self._http_json("POST", url, form_data=form, headers=headers, use_cookies=True, timeout=20)
            except Exception as exc:
                return "failed", {
                    "code": "request_error",
                    "message": f"请求 115 失败: {exc}",
                    "successCount": 0,
                    "existsCount": 0,
                    "failedCount": 1,
                    "items": [],
                }

            halt = self._inspect_115_auth_or_911(res)
            if halt:
                reason, msg = halt
                self._trigger_halt(reason, msg)
                code_num = 911 if reason == "need_verify_911" else 99
                return "failed", {
                    "code": reason,
                    "errcode": code_num,
                    "message": msg,
                    "successCount": 0,
                    "existsCount": 0,
                    "failedCount": 1,
                    "items": [{"url": links[0], "status": reason, "errcode": code_num, "message": msg}],
                }

            errcode = res.get("errcode", res.get("errno"))
            err_msg = str(res.get("error_msg") or res.get("error") or "")
            if errcode == 10008 or str(errcode) == "10008":
                return "done", {
                    "code": "exists",
                    "errcode": 10008,
                    "message": "任务已存在",
                    "wpPathId": wp_path_id,
                    "successCount": 0,
                    "existsCount": 1,
                    "failedCount": 0,
                    "items": [{"url": links[0], "status": "exists", "errcode": 10008, "message": "任务已存在"}],
                }
            if res.get("state") is True:
                return "done", {
                    "code": "success",
                    "errcode": 0,
                    "message": "已成功提交至 115 云下载",
                    "wpPathId": wp_path_id,
                    "successCount": 1,
                    "existsCount": 0,
                    "failedCount": 0,
                    "items": [{
                        "url": links[0],
                        "status": "success",
                        "name": res.get("name") or "",
                        "info_hash": res.get("info_hash") or "",
                        "message": "已提交",
                    }],
                }
            return "failed", {
                "code": "error",
                "errcode": errcode,
                "message": err_msg or "115 拒绝提交",
                "successCount": 0,
                "existsCount": 0,
                "failedCount": 1,
                "items": [{"url": links[0], "status": "error", "errcode": errcode, "message": err_msg or "115 拒绝提交"}],
            }

        # 批量提交 add_task_urls
        form = {
            "savepath": "",
            "wp_path_id": wp_path_id,
            "uid": space["uid"],
            "sign": space["sign"],
            "time": space["time"],
        }
        for idx, lk in enumerate(links):
            form[f"url[{idx}]"] = lk

        url = f"{self.site_base}/web/lixian/?ct=lixian&ac=add_task_urls"
        try:
            res, _ = self._http_json("POST", url, form_data=form, headers=headers, use_cookies=True, timeout=25)
        except Exception as exc:
            return "failed", {
                "code": "request_error",
                "message": f"批量请求 115 失败: {exc}",
                "successCount": 0,
                "existsCount": 0,
                "failedCount": len(links),
                "items": [],
            }

        halt = self._inspect_115_auth_or_911(res)
        if halt:
            reason, msg = halt
            self._trigger_halt(reason, msg)
            code_num = 911 if reason == "need_verify_911" else 99
            return "failed", {
                "code": reason,
                "errcode": code_num,
                "message": msg,
                "successCount": 0,
                "existsCount": 0,
                "failedCount": len(links),
                "items": [{"url": u, "status": reason, "errcode": code_num, "message": msg} for u in links],
            }

        result_list = res.get("result") if isinstance(res.get("result"), list) else []
        items = []
        ok_count = 0
        exists_count = 0
        fail_count = 0
        for idx, lk in enumerate(links):
            r = result_list[idx] if idx < len(result_list) and isinstance(result_list[idx], dict) else {}
            ec = r.get("errcode", r.get("errno"))
            if str(ec) == "911":
                self._trigger_halt("need_verify_911", "批量提交中触发 115 911 安全验证，已熔断停机")
                return "failed", {
                    "code": "need_verify_911",
                    "errcode": 911,
                    "message": "触发 115 911 安全验证，已零重试熔断",
                    "successCount": ok_count,
                    "existsCount": exists_count,
                    "failedCount": len(links) - ok_count - exists_count,
                    "items": items + [{"url": u, "status": "need_verify_911", "errcode": 911, "message": "911风控"} for u in links[idx:]],
                }
            if str(ec) == "99":
                self._trigger_halt("need_login", "115 登录已失效 (errcode=99)")
                return "failed", {
                    "code": "need_login",
                    "errcode": 99,
                    "message": "115 登录已失效，请重新扫码",
                    "successCount": ok_count,
                    "existsCount": exists_count,
                    "failedCount": len(links) - ok_count - exists_count,
                    "items": [],
                }
            if str(ec) == "10008":
                exists_count += 1
                items.append({"url": lk, "status": "exists", "errcode": 10008, "message": "任务已存在"})
            elif r.get("state") is True:
                ok_count += 1
                items.append({"url": lk, "status": "success", "name": r.get("name") or "", "info_hash": r.get("info_hash") or "", "message": "已提交"})
            else:
                fail_count += 1
                items.append({"url": lk, "status": "error", "errcode": ec, "message": str(r.get("error_msg") or r.get("error") or "提交失败")})

        if res.get("state") is True or ok_count > 0 or exists_count > 0:
            summary_msg = f"批量完成：新增 {ok_count}，已存在 {exists_count}，失败 {fail_count}"
            if fail_count > 0:
                summary_code = "partial"
            elif ok_count > 0 or exists_count == 0:
                summary_code = "success"
            else:
                summary_code = "exists"
            return "done", {
                "code": summary_code,
                "errcode": 0,
                "message": summary_msg,
                "wpPathId": wp_path_id,
                "successCount": ok_count,
                "existsCount": exists_count,
                "failedCount": fail_count,
                "items": items,
            }
        return "failed", {
            "code": "error",
            "errcode": res.get("errcode"),
            "message": str(res.get("error_msg") or res.get("error") or "115 批量提交失败"),
            "successCount": 0,
            "existsCount": 0,
            "failedCount": len(links),
            "items": items,
        }

    def sync_cloud_once(self):
        if not self.is_logged_in() or self.is_halted():
            return False
        space, space_err = self._ensure_offline_space(force=False)
        if space_err or not space:
            return False
        url = f"{self.site_base}/web/lixian/?ct=lixian&ac=task_lists"
        form = {
            "page": "1",
            "uid": space["uid"],
            "sign": space["sign"],
            "time": space["time"],
        }
        try:
            res, _ = self._http_json(
                "POST",
                url,
                form_data=form,
                headers={"Referer": f"{self.site_base}/?tab=offline&mode=wangpan", "Origin": self.site_base},
                use_cookies=True,
                timeout=15,
            )
        except Exception:
            return False

        halt = self._inspect_115_auth_or_911(res)
        if halt:
            reason, msg = halt
            self._trigger_halt(reason, msg)
            return False

        if not isinstance(res, dict) or not isinstance(res.get("tasks"), list):
            return False

        with self.lock:
            self.state["lastSyncAt"] = now_ms()
            self._persist_locked()

        if self.store is not None:
            self.store.sync_cloud_tasks(
                "vps_direct_115",
                {
                    "count": res.get("count", len(res["tasks"])),
                    "quota": res.get("quota"),
                    "total": res.get("total"),
                    "spaceSize": space.get("spaceSize") or "",
                    "tasks": res["tasks"],
                },
            )
        return True

    def list_dirs(self, cid="0"):
        if not self.is_logged_in():
            return {"ok": False, "error": "not_logged_in", "message": "请先扫码授权 115 账号"}
        if self.is_halted():
            return {"ok": False, "error": self.state["haltedReason"], "message": self.state["haltedMessage"]}

        target_cid = str(cid or "0").strip() or "0"
        now_mono = time.monotonic()
        with self.lock:
            cached = self._dir_cache.get(target_cid)
            if cached and (now_mono - cached["fetchedAt"] < DIR_CACHE_TTL_SEC):
                return json.loads(json.dumps(cached["payload"]))

        url = (
            f"{self.webapi_base}/files?aid=1&cid={urllib.parse.quote(target_cid)}"
            f"&o=user_ptime&asc=0&offset=0&show_dir=1&limit=200&natsort=1&format=json"
        )
        try:
            res, _ = self._http_json(
                "GET",
                url,
                headers={"Referer": f"{self.site_base}/"},
                use_cookies=True,
                timeout=15,
            )
        except Exception as exc:
            return {"ok": False, "error": "list_dirs_failed", "message": f"获取目录失败: {exc}"}

        halt = self._inspect_115_auth_or_911(res)
        if halt:
            reason, msg = halt
            self._trigger_halt(reason, msg)
            return {"ok": False, "error": reason, "message": msg}

        if not isinstance(res, dict) or not isinstance(res.get("data"), list):
            return {"ok": False, "error": "invalid_dir_response", "message": str(res.get("error") or "无法读取目录列表")}

        dirs = []
        for item in res["data"]:
            if not isinstance(item, dict):
                continue
            if not item.get("fid") and item.get("cid"):
                dirs.append({
                    "cid": str(item.get("cid")),
                    "name": str(item.get("n") or item.get("name") or item.get("cid")),
                    "pid": str(item.get("pid") or target_cid),
                })

        path_crumbs = []
        raw_path = res.get("path")
        if isinstance(raw_path, list):
            for p in raw_path:
                if isinstance(p, dict):
                    path_crumbs.append({
                        "cid": str(p.get("cid", "0")),
                        "name": str(p.get("name") or "根目录"),
                    })

        result = {"ok": True, "cid": target_cid, "path": path_crumbs, "dirs": dirs}
        with self.lock:
            self._dir_cache[target_cid] = {"fetchedAt": time.monotonic(), "payload": json.loads(json.dumps(result))}
        return result

    def _run_loop(self):
        while not self.stop_event.is_set():
            try:
                store = self.store
                if store is None:
                    self.stop_event.wait(0.2)
                    continue

                logged_in = self.is_logged_in()
                halted = self.is_halted()

                if logged_in or halted:
                    task, sync_needed = store.poll_task("vps_direct_115", label="VPS Cloud Direct", timeout_ms=0)
                    if task is not None:
                        status, result_payload = self._submit_task_direct(task)
                        store.submit_result(task["id"], "vps_direct_115", status, result_payload)
                        if status == "done":
                            self.sync_cloud_once()
                        continue
                    if sync_needed and logged_in and not halted:
                        self.sync_cloud_once()

                with self.lock:
                    self.wake_cond.wait(timeout=0.5)
            except Exception as exc:
                print(f"[Direct115Worker] loop error: {exc}", file=sys.stderr, flush=True)
                self.stop_event.wait(1.0)


class RelayStore:
    def __init__(self, queue_path, lease_seconds=DEFAULT_LEASE_SEC, exec_mode=DEFAULT_EXEC_MODE, direct115=None):
        self.queue_path = queue_path
        self.lease_seconds = float(lease_seconds)
        self.exec_mode = exec_mode if exec_mode in ("worker_relay", "direct_115") else DEFAULT_EXEC_MODE
        self.direct115 = direct115
        self.lock = threading.Lock()
        self.worker_cond = threading.Condition(self.lock)
        self.task_cond = threading.Condition(self.lock)
        self.seq = 0
        self.tasks = {}       # task_id -> task dict
        self.order = []       # list of task_ids in creation order
        self.workers = {}     # worker_id -> { id, lastSeen, label }
        self.cloud_snapshot = {
            "updatedAt": 0,
            "count": 0,
            "quota": None,
            "total": 0,
            "spaceSize": "",
            "tasks": [],
        }
        self.cloud_by_hash = {}
        self.last_dashboard_view_ms = 0
        self.last_task_event_ms = 0
        self.force_sync_requested = False
        self._load_state()

    def _load_state(self):
        if not self.queue_path or not os.path.exists(self.queue_path):
            return
        try:
            with open(self.queue_path, "r", encoding="utf-8") as f:
                data = json.load(f)
            if not isinstance(data, dict):
                return
            self.seq = int(data.get("seq", 0))
            for task in data.get("tasks", []):
                if not isinstance(task, dict) or not task.get("id"):
                    continue
                if task.get("status") == "leased":
                    task["status"] = "queued"
                    task["leasedBy"] = None
                    task["leaseUntil"] = 0
                self.tasks[task["id"]] = task
                self.order.append(task["id"])
        except Exception:
            pass

    def _persist_locked(self):
        if not self.queue_path:
            return
        try:
            os.makedirs(os.path.dirname(self.queue_path), exist_ok=True)
            active_ids = [tid for tid in self.order if self.tasks[tid]["status"] in ("queued", "leased")]
            done_ids = [tid for tid in self.order if self.tasks[tid]["status"] in ("done", "failed")]
            kept_done = done_ids[-MAX_HISTORY_RECORDS:]
            kept_set = set(active_ids) | set(kept_done)
            kept_order = [tid for tid in self.order if tid in kept_set]

            for tid in list(self.tasks.keys()):
                if tid not in kept_set:
                    del self.tasks[tid]
            self.order = kept_order

            payload = {
                "version": VERSION,
                "seq": self.seq,
                "savedAt": now_ms(),
                "tasks": [self.tasks[tid] for tid in self.order],
            }
            _atomic_write_json(self.queue_path, payload)
        except Exception:
            pass

    def _reap_expired_leases_locked(self):
        current = now_ms()
        reaped = False
        for tid in self.order:
            t = self.tasks[tid]
            if t["status"] == "leased" and t.get("leaseUntil", 0) > 0 and current >= t["leaseUntil"]:
                t["status"] = "queued"
                t["leasedBy"] = None
                t["leaseUntil"] = 0
                t["updatedAt"] = current
                t["retries"] = int(t.get("retries", 0)) + 1
                reaped = True
        if reaped:
            self._persist_locked()
            self.worker_cond.notify_all()
        return reaped

    def _active_workers_locked(self):
        cutoff = now_ms() - int(WORKER_ONLINE_TTL_SEC * 1000)
        stale = [wid for wid, info in self.workers.items() if info["lastSeen"] < cutoff]
        for wid in stale:
            del self.workers[wid]
        return list(self.workers.values())

    def _is_direct_online_locked(self):
        return (
            self.exec_mode == "direct_115"
            and self.direct115 is not None
            and self.direct115.is_worker_alive()
            and self.direct115.is_logged_in()
            and not self.direct115.is_halted()
        )

    def _is_worker_online_locked(self):
        if self.exec_mode == "direct_115":
            return self._is_direct_online_locked()
        return len(self._active_workers_locked()) > 0

    def _can_consume_now_locked(self):
        if self.exec_mode == "direct_115":
            return self.direct115 is not None and (self.direct115.is_logged_in() or self.direct115.is_halted())
        return len(self._active_workers_locked()) > 0

    def _should_request_sync_locked(self):
        now = now_ms()
        last_sync = int(self.cloud_snapshot.get("updatedAt", 0) or 0)
        min_manual_gap = 3000 if self.exec_mode == "direct_115" else 1500
        min_auto_gap = 20000 if self.exec_mode == "direct_115" else 4000
        if self.force_sync_requested and (now - last_sync >= min_manual_gap):
            return True
        if now - last_sync < min_auto_gap:
            return False
        has_active_cloud = any(
            t.get("stage") in ("waiting", "downloading")
            for t in (self.cloud_snapshot.get("tasks") or [])
        )
        if self.last_dashboard_view_ms > 0 and (now - self.last_dashboard_view_ms < 20000):
            return True
        if has_active_cloud and self.last_dashboard_view_ms > 0 and (now - self.last_dashboard_view_ms < 60000):
            return True
        if self.last_task_event_ms > 0 and (now - self.last_task_event_ms < 60000):
            return True
        return False

    def request_cloud_refresh(self):
        with self.lock:
            self.force_sync_requested = True
            self.last_dashboard_view_ms = now_ms()
            self.worker_cond.notify_all()
            worker_online = self._is_worker_online_locked()
        if self.direct115 is not None:
            self.direct115.notify()
        return {"ok": True, "workerOnline": worker_online}

    def sync_cloud_tasks(self, worker_id, payload):
        with self.lock:
            now = now_ms()
            if worker_id and worker_id != "vps_direct_115":
                self.workers[worker_id] = {
                    "id": worker_id,
                    "lastSeen": now,
                    "label": self.workers.get(worker_id, {}).get("label", worker_id),
                }
            raw_tasks = payload.get("tasks") if isinstance(payload, dict) else []
            normalized = []
            by_hash = {}
            if isinstance(raw_tasks, list):
                for rt in raw_tasks:
                    nt = normalize_cloud_task(rt)
                    if not nt:
                        continue
                    normalized.append(nt)
                    if nt["infoHash"]:
                        by_hash[nt["infoHash"]] = nt

            self.cloud_snapshot = {
                "updatedAt": now,
                "count": int(payload.get("count") or len(normalized)),
                "quota": payload.get("quota"),
                "total": int(payload.get("total") or payload.get("count") or len(normalized)),
                "spaceSize": str(payload.get("spaceSize") or self.cloud_snapshot.get("spaceSize") or ""),
                "tasks": normalized,
            }
            self.cloud_by_hash = by_hash
            self.force_sync_requested = False
            return {"ok": True, "syncedCount": len(normalized), "updatedAt": now}

    def get_health(self):
        with self.lock:
            self._reap_expired_leases_locked()
            active = self._active_workers_locked()
            worker_online = self._is_worker_online_locked()
            queued = sum(1 for tid in self.order if self.tasks[tid]["status"] == "queued")
            leased = sum(1 for tid in self.order if self.tasks[tid]["status"] == "leased")
            payload = {
                "ok": True,
                "service": "u115-magnet-relay",
                "version": VERSION,
                "execMode": self.exec_mode,
                "workerOnline": worker_online,
                "workerCount": 1 if self._is_direct_online_locked() else len(active),
                "queuedCount": queued,
                "leasedCount": leased,
                "cloudUpdatedAt": self.cloud_snapshot.get("updatedAt", 0),
                "timestamp": now_ms(),
            }
            if self.direct115 is not None:
                payload["vps"] = self.direct115.get_status()
            return payload

    def get_stats(self):
        with self.lock:
            self._reap_expired_leases_locked()
            active = self._active_workers_locked()
            counts = {"queued": 0, "leased": 0, "done": 0, "failed": 0}
            for tid in self.order:
                st = self.tasks[tid]["status"]
                if st in counts:
                    counts[st] += 1
            recent = [self.tasks[tid] for tid in self.order[-20:]]
            return {
                "ok": True,
                "version": VERSION,
                "workerOnline": len(active) > 0,
                "workers": active,
                "counts": counts,
                "cloud": {
                    "updatedAt": self.cloud_snapshot.get("updatedAt", 0),
                    "count": self.cloud_snapshot.get("count", 0),
                    "quota": self.cloud_snapshot.get("quota"),
                    "spaceSize": self.cloud_snapshot.get("spaceSize", ""),
                },
                "recent": list(reversed(recent)),
            }

    def get_dashboard(self):
        with self.lock:
            self._reap_expired_leases_locked()
            now = now_ms()
            prev_view = self.last_dashboard_view_ms
            self.last_dashboard_view_ms = now
            # 若刚打开看板且云端数据较旧，立刻唤醒长轮询中的 Worker 执行同步
            if (now - prev_view > 15000 or self.cloud_snapshot.get("updatedAt", 0) == 0) and self._should_request_sync_locked():
                self.worker_cond.notify_all()
                if self.direct115 is not None:
                    self.direct115.notify()

            active = self._active_workers_locked()
            direct_online = self._is_direct_online_locked()
            worker_online = self._is_worker_online_locked()
            pushed_rows = []
            for tid in reversed(self.order[-80:]):
                t = self.tasks[tid]
                links = t.get("links") or []
                res = t.get("result") or {}
                res_items = res.get("items") if isinstance(res.get("items"), list) else []

                for idx, link in enumerate(links):
                    ih = extract_info_hash(link)
                    item_res = res_items[idx] if idx < len(res_items) and isinstance(res_items[idx], dict) else {}
                    cloud = self.cloud_by_hash.get(ih) if ih else None

                    name = (
                        (cloud and cloud.get("name"))
                        or item_res.get("name")
                        or extract_link_label(link)
                    )
                    size = cloud["size"] if cloud else 0
                    percent = cloud["percent"] if cloud else 0.0
                    rate = cloud["rateDownload"] if cloud else 0
                    peers = cloud["peers"] if cloud else 0
                    open_dir_url = (cloud and cloud.get("openDirUrl")) or ""
                    if not open_dir_url and t.get("wpPathId") and t.get("wpPathId") != "0":
                        open_dir_url = f"https://115.com/?cid={t['wpPathId']}&offset=0&mode=wangpan"

                    is_exists = (item_res.get("status") == "exists" or res.get("code") == "exists")
                    fail_reason = ""

                    # 按优先级合并“本地队列态 + 提交回执态 + 115 云端实时阶段”
                    if t["status"] in ("queued", "leased"):
                        stage = "queued"
                        status_text = "排队待推" if t["status"] == "queued" else "正在提交 115"
                        if self.exec_mode == "direct_115":
                            message = "等待 VPS 控制台扫码授权" if not self._is_direct_online_locked() else "VPS 云端直连处理中"
                        else:
                            message = "等待 115 官方浏览器在线接收" if not active else "115 浏览器处理中"
                    elif t["status"] == "failed" or item_res.get("status") in ("error", "need_verify_911"):
                        stage = "failed"
                        status_text = item_res.get("message") or res.get("message") or "提交失败"
                        message = res.get("message") or status_text
                        errcode_val = res.get("errcode")
                        code_suffix = f" (errcode={errcode_val})" if errcode_val else ""
                        fail_reason = f"提交阶段被 115 拒绝：{message}{code_suffix}"
                    elif cloud is not None:
                        stage = cloud["stage"]
                        status_text = cloud["statusText"]
                        message = item_res.get("message") or ""
                        if stage == "failed":
                            if is_exists:
                                status_text = "任务已存在 (原记录已失败)"
                                fail_reason = (
                                    "重复推送：115 提示任务已存在，因为云端仍保留着历史失败记录；"
                                    + (cloud.get("failReason") or "115 云端任务失败")
                                )
                            else:
                                fail_reason = cloud.get("failReason") or "115 云端任务下载失败"
                        elif stage == "done" and is_exists:
                            status_text = "已完成 (任务已存在)"
                    else:
                        # 已成功提交到 115，但尚未出现在最近一次 cloud_snapshot (page=1) 中
                        stage = "waiting"
                        if is_exists:
                            status_text = "任务已存在 (历史旧任务)"
                        else:
                            status_text = "已提交 115 (等待同步)"
                        message = res.get("message") or ""

                    pushed_rows.append({
                        "taskId": tid,
                        "infoHash": ih,
                        "name": name,
                        "url": link,
                        "size": size,
                        "percent": percent,
                        "rateDownload": rate,
                        "peers": peers,
                        "stage": stage,
                        "statusText": status_text,
                        "failReason": fail_reason,
                        "message": message,
                        "openDirUrl": open_dir_url,
                        "sourceTitle": t.get("sourceTitle") or "",
                        "updatedAt": (cloud and cloud.get("updatedAt")) or t.get("updatedAt") or t.get("createdAt"),
                    })

            return {
                "ok": True,
                "version": VERSION,
                "execMode": self.exec_mode,
                "workerOnline": worker_online,
                "workerCount": 1 if direct_online else len(active),
                "vps": self.direct115.get_status() if self.direct115 is not None else None,
                "cloud": {
                    "updatedAt": self.cloud_snapshot.get("updatedAt", 0),
                    "count": self.cloud_snapshot.get("count", 0),
                    "quota": self.cloud_snapshot.get("quota"),
                    "total": self.cloud_snapshot.get("total", 0),
                    "spaceSize": self.cloud_snapshot.get("spaceSize", ""),
                },
                "pushedTasks": pushed_rows,
                "cloudTasks": list(self.cloud_snapshot.get("tasks", [])),
                "timestamp": now,
            }

    def retry_task(self, task_id):
        with self.lock:
            task = self.tasks.get(task_id)
            if not task:
                return None
            task["status"] = "queued"
            task["leasedBy"] = None
            task["leaseUntil"] = 0
            task["result"] = None
            task["updatedAt"] = now_ms()
            task["retries"] = int(task.get("retries", 0)) + 1
            self.last_task_event_ms = now_ms()
            self._persist_locked()
            self.worker_cond.notify_all()
            res = json.loads(json.dumps(task))
        if self.direct115 is not None:
            self.direct115.notify()
        return res

    def create_task(self, links, source_url="", source_title="", wp_path_id="", wait_ms=8000):
        cleaned = []
        seen = set()
        for item in links:
            if not isinstance(item, str):
                continue
            s = item.strip()
            if not s or s in seen:
                continue
            seen.add(s)
            cleaned.append(s)
            if len(cleaned) >= MAX_LINKS_PER_TASK:
                break

        if not cleaned:
            return None, False

        wait_ms = max(0, min(15000, int(wait_ms or 0)))

        with self.lock:
            self._reap_expired_leases_locked()
            self.seq += 1
            ts = now_ms()
            self.last_task_event_ms = ts
            task_id = f"tsk_{ts}_{self.seq}"
            task = {
                "id": task_id,
                "status": "queued",
                "links": cleaned,
                "sourceUrl": str(source_url or "")[:500],
                "sourceTitle": str(source_title or "")[:200],
                "wpPathId": str(wp_path_id or "").strip(),
                "createdAt": ts,
                "updatedAt": ts,
                "leasedBy": None,
                "leaseUntil": 0,
                "retries": 0,
                "result": None,
            }
            self.tasks[task_id] = task
            self.order.append(task_id)
            self._persist_locked()
            self.worker_cond.notify_all()
            if self.direct115 is not None:
                self.direct115.notify()

            if self._can_consume_now_locked() and wait_ms > 0:
                deadline = time.monotonic() + (wait_ms / 1000.0)
                while True:
                    cur = self.tasks.get(task_id)
                    if not cur or cur["status"] in ("done", "failed"):
                        break
                    remaining = deadline - time.monotonic()
                    if remaining <= 0:
                        break
                    self.task_cond.wait(timeout=min(remaining, 0.5))

            final_task = json.loads(json.dumps(self.tasks[task_id]))
            worker_online_now = self._is_worker_online_locked()
            return final_task, worker_online_now

    def get_task(self, task_id):
        with self.lock:
            self._reap_expired_leases_locked()
            task = self.tasks.get(task_id)
            return json.loads(json.dumps(task)) if task else None

    def poll_task(self, worker_id, label="", timeout_ms=20000):
        timeout_ms = max(0, min(30000, int(timeout_ms or 0)))
        deadline = time.monotonic() + (timeout_ms / 1000.0)

        with self.lock:
            if worker_id != "vps_direct_115":
                self.workers[worker_id] = {
                    "id": worker_id,
                    "lastSeen": now_ms(),
                    "label": label or worker_id,
                }
            while True:
                self._reap_expired_leases_locked()
                found = None
                for tid in self.order:
                    t = self.tasks[tid]
                    if t["status"] == "queued":
                        found = t
                        break

                if found is not None:
                    now = now_ms()
                    found["status"] = "leased"
                    found["leasedBy"] = worker_id
                    found["leaseUntil"] = now + int(self.lease_seconds * 1000)
                    found["updatedAt"] = now
                    self._persist_locked()
                    if worker_id != "vps_direct_115":
                        self.workers[worker_id]["lastSeen"] = now
                    return json.loads(json.dumps(found)), self._should_request_sync_locked()

                if self._should_request_sync_locked():
                    if worker_id != "vps_direct_115":
                        self.workers[worker_id]["lastSeen"] = now_ms()
                    return None, True

                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    if worker_id != "vps_direct_115":
                        self.workers[worker_id]["lastSeen"] = now_ms()
                    return None, False

                wait_slice = min(remaining, 1.0)
                self.worker_cond.wait(timeout=wait_slice)
                if worker_id != "vps_direct_115":
                    self.workers[worker_id]["lastSeen"] = now_ms()

    def submit_result(self, task_id, worker_id, status, result_payload):
        with self.lock:
            task = self.tasks.get(task_id)
            if not task:
                return None
            now = now_ms()
            self.last_task_event_ms = now
            if worker_id and worker_id != "vps_direct_115":
                self.workers[worker_id] = {
                    "id": worker_id,
                    "lastSeen": now,
                    "label": self.workers.get(worker_id, {}).get("label", worker_id),
                }
            final_status = "done" if status == "done" else "failed"
            task["status"] = final_status
            task["leasedBy"] = worker_id or task.get("leasedBy")
            task["leaseUntil"] = 0
            task["updatedAt"] = now
            task["result"] = result_payload if isinstance(result_payload, dict) else {"message": str(result_payload)}
            self._persist_locked()
            self.task_cond.notify_all()
            return json.loads(json.dumps(task))


class ThreadingRelayServer(socketserver.ThreadingMixIn, http.server.HTTPServer):
    daemon_threads = True
    allow_reuse_address = True

    def server_close(self):
        engine = getattr(self, "_direct115_engine", None)
        if engine is not None:
            engine.stop()
        super().server_close()


def make_handler(store, required_token, admin_auth=False, direct115=None, exec_mode=DEFAULT_EXEC_MODE, cors_origin=None, rate_limiter=None):
    resolved_cors = (cors_origin if cors_origin is not None else (os.environ.get("U115_CORS_ORIGIN") or "*")).strip() or "*"
    limiter = rate_limiter if rate_limiter is not None else AuthRateLimiter()
    dashboard_html_bytes = render_dashboard_html(
        "" if admin_auth else required_token,
        admin_auth=admin_auth,
        exec_mode=exec_mode,
    ).encode("utf-8")

    class RelayRequestHandler(http.server.BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, fmt, *args):
            pass

        def _send_security_headers(self):
            self.send_header("Access-Control-Allow-Origin", resolved_cors)
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("X-Frame-Options", "DENY")
            self.send_header("Referrer-Policy", "same-origin")

        def _send_bytes(self, status_code, body_bytes, content_type):
            self.send_response(status_code)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body_bytes)))
            self.send_header("Cache-Control", "no-store")
            self._send_security_headers()
            self.send_header("Connection", "close")
            self.end_headers()
            self.wfile.write(body_bytes)

        def _send_html(self, status_code, body_bytes):
            self._send_bytes(status_code, body_bytes, "text/html; charset=utf-8")

        def _send_json(self, status_code, payload):
            body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            self.send_response(status_code)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self._send_security_headers()
            self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
            self.send_header("Access-Control-Allow-Headers", "Content-Type, X-Relay-Token")
            self.send_header("Connection", "close")
            self.end_headers()
            self.wfile.write(body)

        def _client_ip(self):
            peer = self.client_address[0] if self.client_address else ""
            if peer in ("127.0.0.1", "::1", "::ffff:127.0.0.1"):
                real_ip = (self.headers.get("X-Real-IP") or "").strip()
                if real_ip:
                    return real_ip
                xff = (self.headers.get("X-Forwarded-For") or "").strip()
                if xff:
                    first = xff.split(",", 1)[0].strip()
                    if first:
                        return first
            return peer or "unknown"

        def _check_auth(self):
            client_ip = self._client_ip()
            locked, retry_after = limiter.is_locked(client_ip)
            if locked:
                self._send_json(
                    429,
                    {
                        "ok": False,
                        "error": "rate_limited",
                        "retryAfter": retry_after,
                        "message": f"Too many failed auth attempts, retry after {retry_after}s",
                    },
                )
                return False

            token = self.headers.get("X-Relay-Token", "")
            if not hmac.compare_digest(token.encode("utf-8"), str(required_token or "").encode("utf-8")):
                now_locked, retry_after = limiter.record_failure(client_ip)
                if now_locked:
                    self._send_json(
                        429,
                        {
                            "ok": False,
                            "error": "rate_limited",
                            "retryAfter": retry_after,
                            "message": f"Too many failed auth attempts, retry after {retry_after}s",
                        },
                    )
                else:
                    self._send_json(401, {"ok": False, "error": "unauthorized", "message": "Invalid or missing X-Relay-Token"})
                return False

            limiter.record_success(client_ip)
            return True

        def _read_json_body(self):
            try:
                length = int(self.headers.get("Content-Length", "0"))
            except ValueError:
                return None
            if length <= 0 or length > 4 * 1024 * 1024:
                return {}
            raw = self.rfile.read(length).decode("utf-8", errors="replace")
            try:
                return json.loads(raw)
            except Exception:
                return None

        def do_OPTIONS(self):
            self.send_response(204)
            self._send_security_headers()
            self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
            self.send_header("Access-Control-Allow-Headers", "Content-Type, X-Relay-Token")
            self.send_header("Access-Control-Max-Age", "600")
            self.send_header("Content-Length", "0")
            self.send_header("Connection", "close")
            self.end_headers()

        def do_GET(self):
            parsed = urllib.parse.urlparse(self.path)
            path = parsed.path
            qs = urllib.parse.parse_qs(parsed.query)

            if path in ("/", "/ui", "/ui/"):
                self._send_html(200, dashboard_html_bytes)
                return

            asset_bytes, asset_ctype = read_ui_asset(path)
            if asset_bytes is not None:
                self._send_bytes(200, asset_bytes, asset_ctype)
                return

            if path == "/health":
                self._send_json(200, store.get_health())
                return

            if not self._check_auth():
                return

            if path == "/api/v1/stats":
                self._send_json(200, store.get_stats())
                return

            if path == "/api/v1/dashboard":
                self._send_json(200, store.get_dashboard())
                return

            if path == "/api/v1/115/status":
                if direct115 is None:
                    self._send_json(200, {"execMode": exec_mode, "loggedIn": False})
                else:
                    self._send_json(200, {"ok": True, **direct115.get_status()})
                return

            if path == "/api/v1/115/qr/start":
                if direct115 is None:
                    self._send_json(400, {"ok": False, "error": "not_direct_mode", "message": "当前非 VPS 直连模式"})
                    return
                app_slot = (qs.get("app") or ["tv"])[0]
                res = direct115.qr_start(app_slot=app_slot)
                self._send_json(200 if res.get("ok") else 502, res)
                return

            if path == "/api/v1/115/qr/poll":
                if direct115 is None:
                    self._send_json(400, {"ok": False, "error": "not_direct_mode"})
                    return
                uid = (qs.get("uid") or [""])[0]
                res = direct115.qr_poll(uid)
                self._send_json(200, res)
                return

            if path == "/api/v1/115/qr/image":
                if direct115 is None:
                    self._send_json(400, {"ok": False, "error": "not_direct_mode"})
                    return
                uid = (qs.get("uid") or [""])[0]
                img_bytes, ctype = direct115.qr_image(uid)
                if not img_bytes:
                    self._send_json(404, {"ok": False, "error": "qr_image_unavailable"})
                    return
                self._send_bytes(200, img_bytes, ctype)
                return

            if path == "/api/v1/115/dirs":
                if direct115 is None:
                    self._send_json(400, {"ok": False, "error": "not_direct_mode", "message": "当前非 VPS 直连模式"})
                    return
                cid = (qs.get("cid") or ["0"])[0]
                res = direct115.list_dirs(cid=cid)
                self._send_json(200 if res.get("ok") else 400, res)
                return

            if path == "/api/v1/worker/poll":
                worker_id = (qs.get("workerId") or ["worker_default"])[0]
                label = (qs.get("label") or [""])[0]
                try:
                    timeout_ms = int((qs.get("timeoutMs") or ["20000"])[0])
                except ValueError:
                    timeout_ms = 20000
                if exec_mode == "direct_115":
                    wait_sec = min(20.0, max(0.0, timeout_ms / 1000.0))
                    if direct115 is not None and wait_sec > 0:
                        direct115.stop_event.wait(timeout=wait_sec)
                    self._send_json(200, {
                        "ok": True,
                        "task": None,
                        "syncRequested": False,
                        "ignoredMode": "direct_115",
                        "timestamp": now_ms(),
                    })
                    return
                task, sync_req = store.poll_task(worker_id, label=label, timeout_ms=timeout_ms)
                self._send_json(200, {
                    "ok": True,
                    "task": task,
                    "syncRequested": sync_req,
                    "timestamp": now_ms(),
                })
                return

            if path.startswith("/api/v1/tasks/"):
                task_id = path[len("/api/v1/tasks/"):].strip("/")
                task = store.get_task(task_id)
                if not task:
                    self._send_json(404, {"ok": False, "error": "not_found"})
                    return
                self._send_json(200, {"ok": True, "task": task})
                return

            self._send_json(404, {"ok": False, "error": "not_found"})

        def do_POST(self):
            parsed = urllib.parse.urlparse(self.path)
            path = parsed.path

            if not self._check_auth():
                return

            body = self._read_json_body()
            if body is None or not isinstance(body, dict):
                self._send_json(400, {"ok": False, "error": "invalid_json"})
                return

            if path == "/api/v1/tasks":
                links = body.get("links")
                if isinstance(links, str):
                    links = [links]
                if not isinstance(links, list) or not links:
                    self._send_json(400, {"ok": False, "error": "empty_links", "message": "links must be a non-empty array"})
                    return
                task, worker_online = store.create_task(
                    links=links,
                    source_url=body.get("sourceUrl", ""),
                    source_title=body.get("sourceTitle", ""),
                    wp_path_id=body.get("wpPathId", ""),
                    wait_ms=body.get("waitMs", 8000),
                )
                if not task:
                    self._send_json(400, {"ok": False, "error": "invalid_links"})
                    return
                self._send_json(200, {"ok": True, "workerOnline": worker_online, "task": task})
                return

            if path.startswith("/api/v1/tasks/") and path.endswith("/retry"):
                task_id = path[len("/api/v1/tasks/"):-len("/retry")].strip("/")
                retried = store.retry_task(task_id)
                if not retried:
                    self._send_json(404, {"ok": False, "error": "task_not_found"})
                    return
                self._send_json(200, {"ok": True, "task": retried})
                return

            if path == "/api/v1/worker/result":
                if exec_mode == "direct_115":
                    self._send_json(409, {"ok": False, "error": "direct_115_mode", "message": "服务端处于 direct_115 模式，拒绝外部 Worker 回执"})
                    return
                task_id = str(body.get("taskId") or "").strip()
                worker_id = str(body.get("workerId") or "").strip()
                status = str(body.get("status") or "done").strip()
                result_payload = body.get("result") or {}
                if not task_id:
                    self._send_json(400, {"ok": False, "error": "missing_task_id"})
                    return
                updated = store.submit_result(task_id, worker_id, status, result_payload)
                if not updated:
                    self._send_json(404, {"ok": False, "error": "task_not_found"})
                    return
                self._send_json(200, {"ok": True, "task": updated})
                return

            if path == "/api/v1/worker/sync_cloud":
                if exec_mode == "direct_115":
                    self._send_json(409, {"ok": False, "error": "direct_115_mode", "message": "服务端处于 direct_115 模式，拒绝外部 Worker 同步覆盖"})
                    return
                worker_id = str(body.get("workerId") or "").strip()
                res = store.sync_cloud_tasks(worker_id, body)
                self._send_json(200, res)
                return

            if path == "/api/v1/dashboard/refresh":
                self._send_json(200, store.request_cloud_refresh())
                return

            if path == "/api/v1/115/import_cookies":
                if direct115 is None:
                    self._send_json(400, {"ok": False, "error": "not_direct_mode"})
                    return
                res = direct115.import_cookies(
                    cookies=body.get("cookies"),
                    cookie_string=body.get("cookieString", ""),
                    app_slot=body.get("appSlot", "tv"),
                    uid=body.get("uid", ""),
                )
                self._send_json(200 if res.get("ok") else 400, res)
                return

            if path == "/api/v1/115/logout":
                if direct115 is None:
                    self._send_json(400, {"ok": False, "error": "not_direct_mode"})
                    return
                self._send_json(200, direct115.logout())
                return

            if path == "/api/v1/115/default_dir":
                if direct115 is None:
                    self._send_json(400, {"ok": False, "error": "not_direct_mode"})
                    return
                res = direct115.set_default_dir(body.get("wpPathId", ""), body.get("wpPathName", ""))
                self._send_json(200 if res.get("ok") else 400, res)
                return

            if path == "/api/v1/115/reset_halt":
                if direct115 is None:
                    self._send_json(400, {"ok": False, "error": "not_direct_mode"})
                    return
                self._send_json(200, direct115.reset_halt())
                return

            self._send_json(404, {"ok": False, "error": "not_found"})

    return RelayRequestHandler


def create_server(
    host=DEFAULT_HOST,
    port=DEFAULT_PORT,
    token=DEFAULT_TOKEN,
    queue_path=DEFAULT_QUEUE_PATH,
    lease_seconds=DEFAULT_LEASE_SEC,
    exec_mode=DEFAULT_EXEC_MODE,
    admin_auth=False,
    state_path=None,
    u115_endpoints=None,
    min_write_interval=1.5,
):
    mode = exec_mode if exec_mode in ("worker_relay", "direct_115") else DEFAULT_EXEC_MODE
    direct115 = None
    if mode == "direct_115":
        resolved_state = state_path or (
            os.path.join(os.path.dirname(queue_path), "u115_vps_state.json") if queue_path else DEFAULT_VPS_STATE_PATH
        )
        direct115 = Direct115Engine(
            state_path=resolved_state,
            endpoints=u115_endpoints,
            min_write_interval=min_write_interval,
        )
    store = RelayStore(
        queue_path=queue_path,
        lease_seconds=lease_seconds,
        exec_mode=mode,
        direct115=direct115,
    )
    if direct115 is not None:
        direct115.attach_store(store)
    handler_cls = make_handler(store, token, admin_auth=bool(admin_auth), direct115=direct115, exec_mode=mode)
    server = ThreadingRelayServer((host, int(port)), handler_cls)
    server._direct115_engine = direct115
    return server, store


def write_pid(pid_path):
    if not pid_path:
        return
    try:
        with open(pid_path, "w", encoding="utf-8") as f:
            f.write(str(os.getpid()))
    except Exception:
        pass


def remove_pid(pid_path):
    if not pid_path:
        return
    try:
        if os.path.exists(pid_path):
            os.remove(pid_path)
    except Exception:
        pass


def main():
    parser = argparse.ArgumentParser(description="115 Magnet/ED2K Cross-Browser & VPS Cloud-Direct Relay Server")
    parser.add_argument("--config", default=DEFAULT_CONFIG_PATH, help="Path to relay_config.json")
    parser.add_argument("--queue", default=None, help="Path to queue_state.json")
    parser.add_argument("--state", default=None, help="Path to u115_vps_state.json")
    parser.add_argument("--pid", default=DEFAULT_PID_PATH, help="Path to PID file")
    parser.add_argument("--host", default=None, help="Bind host (default 127.0.0.1)")
    parser.add_argument("--port", type=int, default=None, help="Bind port (default 11580)")
    parser.add_argument("--token", default=None, help="Override X-Relay-Token")
    parser.add_argument("--lease", type=float, default=None, help="Lease timeout in seconds")
    parser.add_argument("--mode", default=None, choices=("worker_relay", "direct_115"), help="Execution mode")
    parser.add_argument("--admin-auth", action="store_true", help="Enable Web UI Token login gate")
    args = parser.parse_args()

    cfg = load_or_create_config(args.config)
    data_dir = os.environ.get("U115_DATA_DIR") or ""
    queue_path = args.queue or (os.path.join(data_dir, "queue_state.json") if data_dir else DEFAULT_QUEUE_PATH)
    state_path = args.state or (os.path.join(data_dir, "u115_vps_state.json") if data_dir else DEFAULT_VPS_STATE_PATH)

    host = args.host or os.environ.get("U115_RELAY_HOST") or cfg.get("host", DEFAULT_HOST)
    port = args.port or int(os.environ.get("U115_RELAY_PORT") or cfg.get("port", DEFAULT_PORT))
    token = args.token or os.environ.get("U115_RELAY_TOKEN") or cfg.get("token", DEFAULT_TOKEN)
    lease = args.lease if args.lease is not None else float(cfg.get("leaseSeconds", DEFAULT_LEASE_SEC))
    exec_mode = args.mode or os.environ.get("U115_EXEC_MODE") or cfg.get("execMode", DEFAULT_EXEC_MODE)
    admin_auth = args.admin_auth or (os.environ.get("U115_ADMIN_AUTH", "0") in ("1", "true", "True", "yes"))
    in_docker = os.environ.get("U115_IN_DOCKER", "0") in ("1", "true", "True", "yes")

    if not in_docker and host not in ("127.0.0.1", "localhost", "::1"):
        print(f"[ERROR] Refusing to bind non-loopback address outside Docker: {host}", file=sys.stderr)
        sys.exit(2)

    if admin_auth and token == DEFAULT_TOKEN:
        print("[WARN] U115_ADMIN_AUTH is enabled with the default weak token; set a strong U115_RELAY_TOKEN.", file=sys.stderr)

    server, _ = create_server(
        host=host,
        port=port,
        token=token,
        queue_path=queue_path,
        lease_seconds=lease,
        exec_mode=exec_mode,
        admin_auth=admin_auth,
        state_path=state_path,
    )
    actual_port = server.server_address[1]
    write_pid(args.pid)
    print(
        f"[u115-relay v{VERSION}] mode={exec_mode} adminAuth={admin_auth} "
        f"Listening on http://{host}:{actual_port} | Web UI: http://{host}:{actual_port}/ui (pid={os.getpid()})",
        flush=True,
    )

    def handle_stop(signum, frame):
        threading.Thread(target=server.shutdown, daemon=True).start()

    try:
        signal.signal(signal.SIGINT, handle_stop)
        signal.signal(signal.SIGTERM, handle_stop)
    except Exception:
        pass

    try:
        server.serve_forever(poll_interval=0.5)
    finally:
        server.server_close()
        remove_pid(args.pid)
        print("[u115-relay] Stopped.", flush=True)


if __name__ == "__main__":
    main()
