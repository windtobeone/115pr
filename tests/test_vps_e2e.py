# -*- coding: utf-8 -*-
"""
115 VPS 云端直推离线下载服务 — 独立端到端自动化验证套件

覆盖 docs/architecture.md 中的 8 项核心用例 (VR-01 ~ VR-08)：
- VR-01: /health 与 X-Relay-Token 401 安全防线
- VR-02: 离线排队持久化与服务重启恢复 (queue_state.json)
- VR-03: worker_relay 兼容模式租约超时防丢单验证
- VR-04: VPS direct_115 完整闭环（tv 独立席位扫码 -> 代理二维码 -> Cookie 持久化 -> 目录浏览与默认目录 -> 云端直推与 task_lists 融合 -> 911 零重试熔断与手动解除）
- VR-05: U115_ADMIN_AUTH=1 公网门禁零密钥泄露与真实 Headless Chrome CDP 解锁交互
- VR-06: app/watch_tasks.py --once 环境变量/配置终端进度输出验证
- VR-07: 防爆破限流 (429 rate_limited)、状态文件 0600 权限与目录浏览 30s 缓存验证
- VR-08: 本地 tv 取码导入闭环（import_cookies 校验 + tools/local_tv_login.py 推送后直推成功）
- VR-09: Direct115Worker 瞬时网络异常防崩与 direct_115 模式外部 worker/poll 抢单隔离验证
- VR-10: 云端状态与时间戳归一化验证（finished 归入 done、中间态不误显下载成功、updatedAt 取 max(add_time, last_update)）
"""

import base64
import http.server
import json
import os
import shutil
import socket
import socketserver
import stat
import struct
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
APP_DIR = os.path.join(PROJECT_ROOT, "app")
sys.path.insert(0, APP_DIR)

import u115_relay_server as relay_mod  # noqa: E402

TEST_TOKEN = "u115-vps-strong-secret-2026"


def find_browser():
    env_path = os.environ.get("CHROME_PATH")
    if env_path and os.path.exists(env_path):
        return env_path
    candidates = [
        "/usr/bin/chromium-browser",
        "/usr/bin/chromium",
        "/snap/bin/chromium",
        "/usr/bin/google-chrome",
        "/usr/bin/google-chrome-stable",
        r"C:\Program Files\Google\Chrome\Application\chrome.exe",
        r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
        r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
        r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
    ]
    for path in candidates:
        if os.path.exists(path):
            return path
    for cmd in ("chromium-browser", "chromium", "google-chrome", "msedge"):
        found = shutil.which(cmd)
        if found:
            return found
    return None


def http_json(url, method="GET", body=None, headers=None, timeout=10):
    data = json.dumps(body).encode("utf-8") if body is not None else None
    req_headers = dict(headers or {})
    if data is not None:
        req_headers["Content-Type"] = "application/json"
    req = urllib.request.Request(url, data=data, headers=req_headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return resp.status, json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        raw = e.read().decode("utf-8", errors="replace")
        try:
            return e.code, json.loads(raw)
        except Exception:
            return e.code, {"raw": raw}


def _cdp_eval_on_target(ws_url, expressions, timeout=15):
    parsed = urllib.parse.urlparse(ws_url)
    host = parsed.hostname or "127.0.0.1"
    port = parsed.port
    path = parsed.path or "/"
    if parsed.query:
        path += "?" + parsed.query

    sock = socket.create_connection((host, port), timeout=timeout)
    try:
        key = base64.b64encode(os.urandom(16)).decode("ascii")
        req = (
            f"GET {path} HTTP/1.1\r\n"
            f"Host: {host}:{port}\r\n"
            f"Upgrade: websocket\r\n"
            f"Connection: Upgrade\r\n"
            f"Sec-WebSocket-Key: {key}\r\n"
            f"Sec-WebSocket-Version: 13\r\n\r\n"
        ).encode("ascii")
        sock.sendall(req)
        buf = b""
        while b"\r\n\r\n" not in buf:
            chunk = sock.recv(4096)
            if not chunk:
                raise RuntimeError("CDP handshake closed")
            buf += chunk

        def send_text(msg):
            payload = msg.encode("utf-8")
            mask_key = os.urandom(4)
            header = bytearray([0x81])
            n = len(payload)
            if n < 126:
                header.append(0x80 | n)
            elif n < 65536:
                header.append(0x80 | 126)
                header.extend(struct.pack("!H", n))
            else:
                header.append(0x80 | 127)
                header.extend(struct.pack("!Q", n))
            header.extend(mask_key)
            masked = bytes(b ^ mask_key[i % 4] for i, b in enumerate(payload))
            sock.sendall(bytes(header) + masked)

        def recv_exact(n):
            out = bytearray()
            while len(out) < n:
                chunk = sock.recv(n - len(out))
                if not chunk:
                    raise RuntimeError("CDP socket EOF")
                out.extend(chunk)
            return bytes(out)

        def recv_text():
            while True:
                b1, b2 = recv_exact(2)
                opcode = b1 & 0x0F
                length = b2 & 0x7F
                if length == 126:
                    length = struct.unpack("!H", recv_exact(2))[0]
                elif length == 127:
                    length = struct.unpack("!Q", recv_exact(8))[0]
                if b2 & 0x80:
                    mask = recv_exact(4)
                    data = bytes(b ^ mask[i % 4] for i, b in enumerate(recv_exact(length)))
                else:
                    data = recv_exact(length)
                if opcode == 0x8:
                    raise RuntimeError("CDP websocket closed")
                if opcode == 0x9:
                    continue
                if opcode == 0x1:
                    return data.decode("utf-8")

        results = []
        for idx, expr in enumerate(expressions, 1):
            send_text(json.dumps({
                "id": idx,
                "method": "Runtime.evaluate",
                "params": {
                    "expression": expr,
                    "awaitPromise": True,
                    "returnByValue": True,
                },
            }))
            while True:
                msg = json.loads(recv_text())
                if msg.get("id") == idx:
                    if "error" in msg:
                        raise RuntimeError(f"CDP error: {msg['error']}")
                    res_obj = msg.get("result", {})
                    if "exceptionDetails" in res_obj:
                        raise RuntimeError(f"JS exception: {res_obj['exceptionDetails']}")
                    results.append(res_obj.get("result", {}).get("value"))
                    break
        return results
    finally:
        sock.close()


def run_compat_unit_tests():
    results = []
    tmp_dir = tempfile.mkdtemp(prefix="u115_vps_compat_")
    queue_file = os.path.join(tmp_dir, "queue_state.json")

    def run_case(cid, name, fn):
        t0 = time.time()
        try:
            fn()
            results.append({"id": cid, "name": name, "passed": True, "durationMs": int((time.time() - t0) * 1000)})
        except Exception as exc:
            results.append({"id": cid, "name": name, "passed": False, "durationMs": int((time.time() - t0) * 1000), "error": str(exc)})

    srv, _ = relay_mod.create_server(
        host="127.0.0.1",
        port=0,
        token=TEST_TOKEN,
        queue_path=queue_file,
        lease_seconds=0.6,
        exec_mode="worker_relay",
    )
    base = f"http://127.0.0.1:{srv.server_address[1]}"
    threading.Thread(target=srv.serve_forever, daemon=True).start()

    try:
        def tc_vr01():
            c_h, h = http_json(f"{base}/health")
            assert c_h == 200 and h["ok"] is True and h["workerOnline"] is False
            c_no, _ = http_json(f"{base}/api/v1/stats")
            assert c_no == 401
            c_bad, _ = http_json(f"{base}/api/v1/stats", headers={"X-Relay-Token": "bad"})
            assert c_bad == 401
            c_ok, stats = http_json(f"{base}/api/v1/stats", headers={"X-Relay-Token": TEST_TOKEN})
            assert c_ok == 200 and stats["ok"] is True

        run_case("VR-01", "服务健康检查与 X-Relay-Token 401 安全防线", tc_vr01)

        task_holder = {"id": None}

        def tc_vr02():
            c_p, res = http_json(
                f"{base}/api/v1/tasks",
                method="POST",
                headers={"X-Relay-Token": TEST_TOKEN},
                body={"links": ["magnet:?xt=urn:btih:aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"], "waitMs": 2000},
            )
            assert c_p == 200 and res["task"]["status"] == "queued"
            task_holder["id"] = res["task"]["id"]
            assert os.path.exists(queue_file)

            srv.shutdown()
            srv.server_close()

            srv2, _ = relay_mod.create_server(
                host="127.0.0.1",
                port=0,
                token=TEST_TOKEN,
                queue_path=queue_file,
                lease_seconds=0.6,
                exec_mode="worker_relay",
            )
            base2 = f"http://127.0.0.1:{srv2.server_address[1]}"
            threading.Thread(target=srv2.serve_forever, daemon=True).start()
            try:
                c_g, g = http_json(f"{base2}/api/v1/tasks/{task_holder['id']}", headers={"X-Relay-Token": TEST_TOKEN})
                assert c_g == 200 and g["task"]["status"] == "queued"

                def tc_vr03():
                    c1, p1 = http_json(f"{base2}/api/v1/worker/poll?workerId=w_dead&timeoutMs=500", headers={"X-Relay-Token": TEST_TOKEN})
                    assert c1 == 200 and p1["task"]["id"] == task_holder["id"]
                    time.sleep(0.85)
                    c2, p2 = http_json(f"{base2}/api/v1/worker/poll?workerId=w_ok&timeoutMs=500", headers={"X-Relay-Token": TEST_TOKEN})
                    assert c2 == 200 and p2["task"]["id"] == task_holder["id"] and p2["task"]["retries"] >= 1
                    c_r, r = http_json(
                        f"{base2}/api/v1/worker/result",
                        method="POST",
                        headers={"X-Relay-Token": TEST_TOKEN},
                        body={"taskId": task_holder["id"], "workerId": "w_ok", "status": "done", "result": {"code": "ok"}},
                    )
                    assert c_r == 200 and r["task"]["status"] == "done"

                run_case("VR-03", "worker_relay 兼容模式租约超时自动重入队防丢单", tc_vr03)
            finally:
                srv2.shutdown()
                srv2.server_close()

        run_case("VR-02", "离线队列持久化写入 queue_state.json 及重启恢复", tc_vr02)
    finally:
        try:
            srv.shutdown()
            srv.server_close()
        except Exception:
            pass
        shutil.rmtree(tmp_dir, ignore_errors=True)

    return results


def run_vps_direct_e2e():
    results = []
    tmp_dir = tempfile.mkdtemp(prefix="u115_vps_direct_")
    queue_file = os.path.join(tmp_dir, "queue_state.json")
    state_file = os.path.join(tmp_dir, "u115_vps_state.json")

    png_1x1 = base64.b64decode(
        "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII="
    )

    mock_state = {
        "qr_poll_calls": 0,
        "add_task_url_hits": 0,
        "last_add_form": None,
        "last_cookie": "",
        "task_lists_hits": 0,
        "files_hits": 0,
        "space_drop_once": False,
    }

    class MockVps115Handler(http.server.BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, fmt, *args):
            pass

        def _send(self, code, body, ctype="application/json; charset=utf-8", extra_headers=None):
            raw = body if isinstance(body, bytes) else body.encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(raw)))
            self.send_header("Connection", "close")
            if extra_headers:
                for k, v in extra_headers:
                    self.send_header(k, v)
            self.end_headers()
            self.wfile.write(raw)

        def do_GET(self):
            parsed = urllib.parse.urlparse(self.path)
            qs = urllib.parse.parse_qs(parsed.query)

            if parsed.path == "/api/1.0/web/1.0/token/":
                self._send(200, json.dumps({
                    "state": 1,
                    "data": {"uid": "qr_uid_tv_01", "time": 1796900000, "sign": "qrsign_ok", "qrcode": "https://115.com/qr_mock"},
                }))
                return

            if parsed.path == "/api/1.0/web/1.0/qrcode":
                self._send(200, png_1x1, ctype="image/png")
                return

            if parsed.path == "/get/status/":
                mock_state["qr_poll_calls"] += 1
                st = 1 if mock_state["qr_poll_calls"] == 1 else 2
                self._send(200, json.dumps({"state": 1, "data": {"status": st, "msg": "ok"}}))
                return

            if parsed.path == "/" and (qs.get("ct") or [""])[0] == "offline" and (qs.get("ac") or [""])[0] == "space":
                if mock_state.get("space_drop_once"):
                    mock_state["space_drop_once"] = False
                    self.connection.close()
                    return
                cookie = self.headers.get("Cookie", "")
                if "UID=987654_A1_1" not in cookie:
                    self._send(200, json.dumps({"state": False, "errcode": 99, "error_msg": "请登录"}))
                    return
                self._send(200, json.dumps({
                    "state": True,
                    "uid": "987654",
                    "sign": "vps_sign_abc",
                    "time": "1796900123",
                    "size_text": "39.80TB",
                }))
                return

            if parsed.path == "/files":
                mock_state["files_hits"] += 1
                cid = (qs.get("cid") or ["0"])[0]
                if cid == "0":
                    self._send(200, json.dumps({
                        "state": True,
                        "path": [{"cid": "0", "name": "根目录"}],
                        "data": [
                            {"cid": "778899", "n": "VPS离线专属", "pid": "0"},
                            {"cid": "112233", "n": "待整理电影", "pid": "0"},
                            {"fid": "99999", "n": "root_sample.mp4", "sha1": "ABC", "pid": "0"},
                        ],
                    }))
                else:
                    self._send(200, json.dumps({
                        "state": True,
                        "path": [{"cid": "0", "name": "根目录"}, {"cid": cid, "name": "VPS离线专属"}],
                        "data": [],
                    }))
                return

            self._send(404, '{"error":"not_found"}')

        def do_POST(self):
            parsed = urllib.parse.urlparse(self.path)
            qs = urllib.parse.parse_qs(parsed.query)
            length = int(self.headers.get("Content-Length", "0"))
            raw = self.rfile.read(length).decode("utf-8", errors="replace")
            form = {k: v[0] for k, v in urllib.parse.parse_qs(raw, keep_blank_values=True).items()}

            if parsed.path == "/app/1.0/tv/1.0/login/qrcode/":
                self._send(
                    200,
                    json.dumps({"state": 1, "data": {"user_id": 987654}}),
                    extra_headers=[
                        ("Set-Cookie", "UID=987654_A1_1; Path=/; HttpOnly"),
                        ("Set-Cookie", "CID=cid_vps_01; Path=/"),
                        ("Set-Cookie", "SEID=seid_vps_01; Path=/"),
                        ("Set-Cookie", "KID=kid_vps_01; Path=/"),
                    ],
                )
                return

            if parsed.path == "/web/lixian/":
                ac = (qs.get("ac") or [""])[0]
                if ac == "add_task_url":
                    mock_state["add_task_url_hits"] += 1
                    mock_state["last_add_form"] = form
                    mock_state["last_cookie"] = self.headers.get("Cookie", "")
                    if "911911911" in form.get("url", ""):
                        self._send(200, json.dumps({"state": False, "errcode": 911, "error_msg": "需要滑动验证"}))
                    else:
                        self._send(200, json.dumps({
                            "state": True,
                            "name": "VPSDirectMovie.mkv",
                            "info_hash": "2222222222333333333344444444445555555555",
                        }))
                    return

                if ac == "add_task_urls":
                    items = []
                    idx = 0
                    while f"url[{idx}]" in form:
                        u = form[f"url[{idx}]"]
                        if "10008" in u:
                            items.append({"state": False, "errcode": 10008, "error_msg": "任务已存在"})
                        else:
                            items.append({"state": True, "name": f"Batch_{idx}", "info_hash": f"{idx:040x}"})
                        idx += 1
                    self._send(200, json.dumps({"state": True, "result": items}))
                    return

                if ac == "task_lists":
                    mock_state["task_lists_hits"] += 1
                    self._send(200, json.dumps({
                        "state": True,
                        "count": 1,
                        "quota": 1588,
                        "total": 1,
                        "tasks": [{
                            "info_hash": "2222222222333333333344444444445555555555",
                            "name": "VPSDirectMovie.mkv",
                            "size": 3221225472,
                            "percentDone": 100,
                            "display_percent": 100,
                            "status": 2,
                            "display_status": "done",
                            "status_text": "已完成",
                            "file_id": "55660011",
                            "wp_path_id": "778899",
                            "last_update": int(time.time()),
                        }],
                    }))
                    return

            self._send(404, '{"error":"not_found"}')

    class ThreadingMockVps(socketserver.ThreadingMixIn, http.server.HTTPServer):
        daemon_threads = True
        allow_reuse_address = True

    mock_srv = ThreadingMockVps(("127.0.0.1", 0), MockVps115Handler)
    mock_base = f"http://127.0.0.1:{mock_srv.server_address[1]}"
    threading.Thread(target=mock_srv.serve_forever, daemon=True).start()

    vps_srv, _ = relay_mod.create_server(
        host="127.0.0.1",
        port=0,
        token=TEST_TOKEN,
        queue_path=queue_file,
        state_path=state_file,
        lease_seconds=5.0,
        exec_mode="direct_115",
        admin_auth=True,
        u115_endpoints={
            "site_base": mock_base,
            "webapi_base": mock_base,
            "qrcode_base": mock_base,
            "passport_base": mock_base,
        },
        min_write_interval=0.05,
    )
    vps_port = vps_srv.server_address[1]
    vps_url = f"http://127.0.0.1:{vps_port}"
    threading.Thread(target=vps_srv.serve_forever, daemon=True).start()

    def run_case(cid, name, fn):
        t0 = time.time()
        try:
            fn()
            results.append({"id": cid, "name": name, "passed": True, "durationMs": int((time.time() - t0) * 1000)})
        except Exception as exc:
            results.append({"id": cid, "name": name, "passed": False, "durationMs": int((time.time() - t0) * 1000), "error": str(exc)})

    try:
        def tc_vr04():
            c_h, health = http_json(f"{vps_url}/health")
            assert c_h == 200 and health["execMode"] == "direct_115" and health["workerOnline"] is False

            c_qr, qr_data = http_json(f"{vps_url}/api/v1/115/qr/start?app=tv", headers={"X-Relay-Token": TEST_TOKEN})
            assert c_qr == 200 and qr_data["ok"] is True

            img_req = urllib.request.Request(f"{vps_url}{qr_data['qrImageUrl']}", headers={"X-Relay-Token": TEST_TOKEN})
            with urllib.request.urlopen(img_req, timeout=5) as ir:
                assert ir.status == 200 and ir.read() == png_1x1

            c_p1, p1 = http_json(f"{vps_url}/api/v1/115/qr/poll?uid=qr_uid_tv_01", headers={"X-Relay-Token": TEST_TOKEN})
            assert c_p1 == 200 and p1["status"] == 1 and p1["loggedIn"] is False
            c_p2, p2 = http_json(f"{vps_url}/api/v1/115/qr/poll?uid=qr_uid_tv_01", headers={"X-Relay-Token": TEST_TOKEN})
            assert c_p2 == 200 and p2["status"] == 2 and p2["loggedIn"] is True
            assert os.path.exists(state_file)

            c_dirs, dirs_res = http_json(f"{vps_url}/api/v1/115/dirs?cid=0", headers={"X-Relay-Token": TEST_TOKEN})
            assert c_dirs == 200 and len(dirs_res["dirs"]) == 2 and dirs_res["dirs"][0]["cid"] == "778899"

            c_dd, dd_res = http_json(
                f"{vps_url}/api/v1/115/default_dir",
                method="POST",
                headers={"X-Relay-Token": TEST_TOKEN},
                body={"wpPathId": "778899", "wpPathName": "VPS离线专属"},
            )
            assert c_dd == 200 and dd_res["status"]["defaultWpPathId"] == "778899"

            c_t1, t1 = http_json(
                f"{vps_url}/api/v1/tasks",
                method="POST",
                headers={"X-Relay-Token": TEST_TOKEN},
                body={"links": ["magnet:?xt=urn:btih:2222222222333333333344444444445555555555"], "waitMs": 6000},
            )
            assert c_t1 == 200 and t1["task"]["status"] == "done"
            assert t1["task"]["result"]["code"] == "success"
            assert t1["task"]["result"]["successCount"] == 1 and t1["task"]["result"]["failedCount"] == 0
            assert t1["task"]["result"]["items"][0]["status"] == "success"
            assert mock_state["last_add_form"]["wp_path_id"] == "778899"
            assert "UID=987654_A1_1" in mock_state["last_cookie"]

            hits_before_911 = mock_state["add_task_url_hits"]
            c_t911, t911 = http_json(
                f"{vps_url}/api/v1/tasks",
                method="POST",
                headers={"X-Relay-Token": TEST_TOKEN},
                body={"links": ["magnet:?xt=urn:btih:9119119119119119119119119119119119119119"], "waitMs": 6000},
            )
            assert c_t911 == 200 and t911["task"]["status"] == "failed" and t911["task"]["result"]["code"] == "need_verify_911"
            assert mock_state["add_task_url_hits"] == hits_before_911 + 1

            c_blk, t_blk = http_json(
                f"{vps_url}/api/v1/tasks",
                method="POST",
                headers={"X-Relay-Token": TEST_TOKEN},
                body={"links": ["magnet:?xt=urn:btih:3333333333444444444455555555556666666666"], "waitMs": 6000},
            )
            assert c_blk == 200 and t_blk["task"]["status"] == "failed" and t_blk["task"]["result"]["code"] == "need_verify_911"
            assert mock_state["add_task_url_hits"] == hits_before_911 + 1

            c_rst, rst = http_json(f"{vps_url}/api/v1/115/reset_halt", method="POST", headers={"X-Relay-Token": TEST_TOKEN}, body={})
            assert c_rst == 200 and rst["status"]["haltedReason"] == ""

            c_ok2, ok2 = http_json(
                f"{vps_url}/api/v1/tasks",
                method="POST",
                headers={"X-Relay-Token": TEST_TOKEN},
                body={"links": ["magnet:?xt=urn:btih:4444444444555555555566666666667777777777"], "waitMs": 6000},
            )
            assert c_ok2 == 200 and ok2["task"]["status"] == "done"

        run_case("VR-04", "VPS direct_115 独立席位扫码+目录持久+直推+911零重试熔断解锁全闭环", tc_vr04)

        def tc_vr05():
            with urllib.request.urlopen(f"{vps_url}/ui", timeout=5) as r:
                ui_html = r.read().decode("utf-8")
            assert TEST_TOKEN not in ui_html
            assert 'id="auth-gate"' in ui_html

            browser_path = find_browser()
            assert browser_path, "Chrome/Edge not found"
            chrome_profile = os.path.join(tmp_dir, "chrome_vr05")
            os.makedirs(chrome_profile, exist_ok=True)
            chrome_cmd = [
                browser_path,
                "--headless=new",
                "--disable-gpu",
                "--no-first-run",
                "--no-default-browser-check",
                "--disable-extensions",
                "--remote-debugging-port=0",
                f"--user-data-dir={chrome_profile}",
            ]
            if os.name != "nt" and hasattr(os, "geteuid") and os.geteuid() == 0:
                chrome_cmd.append("--no-sandbox")
            chrome_cmd.append(f"{vps_url}/ui")
            proc = subprocess.Popen(
                chrome_cmd,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.PIPE,
                text=True,
                encoding="utf-8",
                errors="replace",
            )
            try:
                debug_port = None
                deadline = time.time() + 10
                while time.time() < deadline:
                    line = proc.stderr.readline()
                    if "DevTools listening on ws://" in line:
                        m = line.strip().split("DevTools listening on ")[-1]
                        debug_port = urllib.parse.urlparse(m).port
                        break
                    if proc.poll() is not None:
                        break
                assert debug_port

                page_ws = None
                for _ in range(30):
                    try:
                        with urllib.request.urlopen(f"http://127.0.0.1:{debug_port}/json/list", timeout=2) as tr:
                            targets = json.loads(tr.read().decode("utf-8"))
                        for t in targets:
                            if t.get("type") == "page" and "/ui" in t.get("url", ""):
                                page_ws = t.get("webSocketDebuggerUrl")
                                break
                        if page_ws:
                            break
                    except Exception:
                        pass
                    time.sleep(0.15)
                assert page_ws

                time.sleep(0.35)
                state1 = None
                for _ in range(10):
                    try:
                        state1 = _cdp_eval_on_target(page_ws, [
                            """(async () => {
                                for (let i = 0; i < 40; i++) {
                                    const g = document.getElementById('auth-gate');
                                    const m = document.getElementById('main-app');
                                    if (g && !g.classList.contains('hidden') && m.classList.contains('hidden')) return 'GATE_LOCKED';
                                    await new Promise(r => setTimeout(r, 100));
                                }
                                return 'TIMEOUT';
                            })()"""
                        ])[0]
                        break
                    except RuntimeError as cdp_err:
                        if "Execution context was destroyed" in str(cdp_err):
                            time.sleep(0.25)
                            continue
                        raise
                assert state1 == "GATE_LOCKED", f"got {state1}"

                err_msg = _cdp_eval_on_target(page_ws, [
                    """(async () => {
                        document.getElementById('gate-token-input').value = 'wrong-secret';
                        document.getElementById('gate-login-btn').click();
                        for (let i = 0; i < 30; i++) {
                            const err = (document.getElementById('gate-err').textContent || '').trim();
                            if (err) return err;
                            await new Promise(r => setTimeout(r, 100));
                        }
                        return '';
                    })()"""
                ])[0]
                assert "Token" in err_msg

                unlocked = _cdp_eval_on_target(page_ws, [
                    f"""(async () => {{
                        document.getElementById('gate-token-input').value = {json.dumps(TEST_TOKEN)};
                        document.getElementById('gate-login-btn').click();
                        for (let i = 0; i < 40; i++) {{
                            const m = document.getElementById('main-app');
                            const d = document.getElementById('btn-dir');
                            if (m && !m.classList.contains('hidden') && d && !d.classList.contains('hidden')) {{
                                return document.getElementById('worker-txt').textContent + ' | ' + d.textContent;
                            }}
                            await new Promise(r => setTimeout(r, 100));
                        }}
                        return 'UNLOCK_TIMEOUT';
                    }})()"""
                ])[0]
                assert "VPS 云端直连在线" in unlocked and "VPS离线专属" in unlocked
            finally:
                proc.terminate()
                try:
                    proc.wait(timeout=4)
                except Exception:
                    proc.kill()

        run_case("VR-05", "U115_ADMIN_AUTH=1 公网门禁零泄露校验与 Chrome CDP 真实解锁交互", tc_vr05)

        def tc_vr06():
            watch_script = os.path.join(APP_DIR, "watch_tasks.py")
            env = dict(os.environ)
            env["U115_RELAY_PORT"] = str(vps_port)
            env["U115_RELAY_TOKEN"] = TEST_TOKEN
            cp = subprocess.run(
                [sys.executable, watch_script, "--tab", "cloud", "--once"],
                env=env,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=10,
            )
            out = cp.stdout or ""
            assert cp.returncode == 0, f"exit={cp.returncode}, out={out}, err={cp.stderr}"
            assert "VPSDirectMovie.mkv" in out and "1588" in out, f"unexpected watch_tasks output:\n{out}"

        run_case("VR-06", "app/watch_tasks.py 读取环境变量自动输出 VPS 云端进度终端", tc_vr06)

        def tc_vr07():
            # 1. 状态文件与队列文件权限应收敛至 0600
            if os.name == "posix":
                assert stat.S_IMODE(os.stat(state_file).st_mode) == 0o600
                assert stat.S_IMODE(os.stat(queue_file).st_mode) == 0o600

            # 2. 目录浏览 30s 短期缓存验证
            hits_before = mock_state["files_hits"]
            c_d1, d1 = http_json(f"{vps_url}/api/v1/115/dirs?cid=0", headers={"X-Relay-Token": TEST_TOKEN})
            c_d2, d2 = http_json(f"{vps_url}/api/v1/115/dirs?cid=0", headers={"X-Relay-Token": TEST_TOKEN})
            assert c_d1 == 200 and c_d2 == 200 and d1 == d2
            assert mock_state["files_hits"] == hits_before + 1

            # 3. 连续鉴权失败 10 次触发 429 锁定且不误伤其他 IP
            bad_headers = {"X-Relay-Token": "wrong-brute-token", "X-Real-IP": "203.0.113.77"}
            for idx in range(9):
                c_bad, _ = http_json(f"{vps_url}/api/v1/stats", headers=bad_headers)
                assert c_bad == 401, f"expected 401 on attempt {idx + 1}, got {c_bad}"
            c_10, res_10 = http_json(f"{vps_url}/api/v1/stats", headers=bad_headers)
            assert c_10 == 429 and res_10.get("error") == "rate_limited", f"got {c_10} {res_10}"

            # 被锁定 IP 即便立刻携带正确 Token 仍拦截为 429
            c_locked_ok, _ = http_json(
                f"{vps_url}/api/v1/stats",
                headers={"X-Relay-Token": TEST_TOKEN, "X-Real-IP": "203.0.113.77"},
            )
            assert c_locked_ok == 429

            # 其他独立 IP 正常通行
            c_other, _ = http_json(
                f"{vps_url}/api/v1/stats",
                headers={"X-Relay-Token": TEST_TOKEN, "X-Real-IP": "203.0.113.88"},
            )
            assert c_other == 200

            # 成功后清零失败计数
            for _ in range(2):
                c_b2, _ = http_json(
                    f"{vps_url}/api/v1/stats",
                    headers={"X-Relay-Token": "bad", "X-Real-IP": "203.0.113.99"},
                )
                assert c_b2 == 401
            c_ok_reset, _ = http_json(
                f"{vps_url}/api/v1/stats",
                headers={"X-Relay-Token": TEST_TOKEN, "X-Real-IP": "203.0.113.99"},
            )
            assert c_ok_reset == 200
            for _ in range(9):
                c_b3, _ = http_json(
                    f"{vps_url}/api/v1/stats",
                    headers={"X-Relay-Token": "bad", "X-Real-IP": "203.0.113.99"},
                )
                assert c_b3 == 401

        run_case("VR-07", "防爆破限流 (429 rate_limited)、状态文件 0600 权限与目录浏览 30s 缓存验证", tc_vr07)

        def tc_vr08():
            # 1. 空或无效 Cookie 导入应返回 400
            c_bad, res_bad = http_json(
                f"{vps_url}/api/v1/115/import_cookies",
                method="POST",
                headers={"X-Relay-Token": TEST_TOKEN},
                body={"cookieString": "FOO=bar", "appSlot": "tv"},
            )
            assert c_bad == 400 and res_bad.get("error") == "invalid_cookies"

            # 2. 登出后通过 cookieString 导入 tv 席位 Cookie 并直推任务成功
            c_lo, _ = http_json(f"{vps_url}/api/v1/115/logout", method="POST", headers={"X-Relay-Token": TEST_TOKEN}, body={})
            assert c_lo == 200
            c_imp, res_imp = http_json(
                f"{vps_url}/api/v1/115/import_cookies",
                method="POST",
                headers={"X-Relay-Token": TEST_TOKEN},
                body={
                    "cookieString": "Cookie: UID=987654_A1_1; CID=cid_imp; SEID=seid_imp; KID=kid_imp",
                    "appSlot": "tv",
                },
            )
            assert c_imp == 200 and res_imp["ok"] is True and res_imp["statusInfo"]["appSlot"] == "tv"

            c_tk1, tk1 = http_json(
                f"{vps_url}/api/v1/tasks",
                method="POST",
                headers={"X-Relay-Token": TEST_TOKEN},
                body={"links": ["magnet:?xt=urn:btih:5555555555666666666677777777778888888888"], "waitMs": 6000},
            )
            assert c_tk1 == 200 and tk1["task"]["status"] == "done"

            # 3. 再次登出并运行 tools/local_tv_login.py 走完整本地扫码 -> import_cookies -> 直推闭环
            c_lo2, _ = http_json(f"{vps_url}/api/v1/115/logout", method="POST", headers={"X-Relay-Token": TEST_TOKEN}, body={})
            assert c_lo2 == 200
            tool_script = os.path.join(PROJECT_ROOT, "tools", "local_tv_login.py")
            cp = subprocess.run(
                [
                    sys.executable,
                    tool_script,
                    "--server",
                    vps_url,
                    "--token",
                    TEST_TOKEN,
                    "--slot",
                    "tv",
                    "--qrcode-base",
                    mock_base,
                    "--passport-base",
                    mock_base,
                    "--no-open",
                    "--poll-interval",
                    "0.05",
                ],
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=15,
            )
            assert cp.returncode == 0, f"local_tv_login failed: rc={cp.returncode}, out={cp.stdout}, err={cp.stderr}"
            assert "已成功授权并同步至 VPS" in cp.stdout and "席位=tv" in cp.stdout

            c_st, st = http_json(f"{vps_url}/api/v1/115/status", headers={"X-Relay-Token": TEST_TOKEN})
            assert c_st == 200 and st["loggedIn"] is True and st["appSlot"] == "tv"

            c_tk2, tk2 = http_json(
                f"{vps_url}/api/v1/tasks",
                method="POST",
                headers={"X-Relay-Token": TEST_TOKEN},
                body={"links": ["magnet:?xt=urn:btih:6666666666777777777788888888889999999999"], "waitMs": 6000},
            )
            assert c_tk2 == 200 and tk2["task"]["status"] == "done"

        run_case("VR-08", "本地 tv 取码导入闭环 (import_cookies + tools/local_tv_login.py)", tc_vr08)

        def tc_vr09():
            # 1. direct_115 模式下，外部浏览器 worker/poll 不可抢单，worker/result 返回 409
            c_wp, wp = http_json(
                f"{vps_url}/api/v1/worker/poll?workerId=w115_rogue&timeoutMs=50",
                headers={"X-Relay-Token": TEST_TOKEN},
            )
            assert c_wp == 200 and wp["task"] is None and wp["syncRequested"] is False, f"unexpected wp: {c_wp} {wp}"
            assert wp.get("ignoredMode") == "direct_115", f"missing ignoredMode: {wp}"

            c_wr, wr = http_json(
                f"{vps_url}/api/v1/worker/result",
                method="POST",
                headers={"X-Relay-Token": TEST_TOKEN},
                body={"taskId": "tsk_1", "workerId": "w115_rogue", "status": "failed", "result": {}},
            )
            assert c_wr == 409 and wr.get("error") == "direct_115_mode", f"unexpected wr: {c_wr} {wr}"

            # 2. 模拟 115.com/?ct=offline&ac=space 瞬时断连异常，验证 Direct115Worker 线程不退出
            with vps_srv._direct115_engine.lock:
                vps_srv._direct115_engine._cached_space["fetchedAt"] = 0
            with vps_srv._direct115_engine.store.lock:
                vps_srv._direct115_engine.store.cloud_snapshot["updatedAt"] = 0
            mock_state["space_drop_once"] = True
            c_ref, _ = http_json(
                f"{vps_url}/api/v1/dashboard/refresh",
                method="POST",
                headers={"X-Relay-Token": TEST_TOKEN},
                body={},
            )
            assert c_ref == 200, f"refresh failed: {c_ref}"
            for _ in range(25):
                if not mock_state["space_drop_once"]:
                    break
                time.sleep(0.05)
            assert mock_state["space_drop_once"] is False, "sync_cloud_once did not hit space_drop_once"

            c_st, st = http_json(f"{vps_url}/api/v1/115/status", headers={"X-Relay-Token": TEST_TOKEN})
            assert c_st == 200 and st.get("workerAlive") is True and st.get("haltedReason") == "", f"bad status: {st}"

            # 3. 异常恢复后单条与批量直推任务均正常成功并对齐油猴脚本枚举 code
            c_tk3, tk3 = http_json(
                f"{vps_url}/api/v1/tasks",
                method="POST",
                headers={"X-Relay-Token": TEST_TOKEN},
                body={"links": ["magnet:?xt=urn:btih:7777777777888888888899999999990000000000"], "waitMs": 6000},
            )
            assert c_tk3 == 200 and tk3["task"]["status"] == "done", f"task failed: {tk3}"
            assert tk3["task"]["result"]["code"] == "success" and tk3["task"]["result"]["successCount"] == 1

            c_tkb, tkb = http_json(
                f"{vps_url}/api/v1/tasks",
                method="POST",
                headers={"X-Relay-Token": TEST_TOKEN},
                body={
                    "links": [
                        "magnet:?xt=urn:btih:8888888888999999999900000000001111111111",
                        "magnet:?xt=urn:btih:1000810008100081000810008100081000810008",
                    ],
                    "waitMs": 6000,
                },
            )
            assert c_tkb == 200 and tkb["task"]["status"] == "done", f"batch failed: {tkb}"
            assert tkb["task"]["result"]["code"] == "success"
            assert tkb["task"]["result"]["successCount"] == 1 and tkb["task"]["result"]["existsCount"] == 1 and tkb["task"]["result"]["failedCount"] == 0

        run_case("VR-09", "Direct115Worker 异常防崩与 direct_115 模式外部 Worker 隔离验证", tc_vr09)

        def tc_vr10():
            # 1. display_status="finished" 即便在 percentDone=0 的瞬态下也归入 done (100%)
            n_fin = relay_mod.normalize_cloud_task({
                "info_hash": "a" * 40,
                "name": "FinishedTransient",
                "status": 1,
                "display_status": "finished",
                "status_text": "下载成功",
                "percentDone": 0,
                "add_time": 1796950200,
                "last_update": 1752431991,
            })
            assert n_fin["stage"] == "done" and n_fin["percent"] == 100.0
            assert n_fin["updatedAt"] == 1796950200 * 1000

            # 2. 分配资源中间态 (status=0, percent=0) 即使 115 带了误导性文案也不应出现 waiting+下载成功
            n_wait = relay_mod.normalize_cloud_task({
                "info_hash": "b" * 40,
                "name": "AllocatingTask",
                "status": 0,
                "display_status": "waiting",
                "status_text": "下载成功",
                "percentDone": 0,
                "add_time": 1796950200,
                "last_update": 0,
            })
            assert n_wait["stage"] == "waiting" and n_wait["statusText"] == "分配资源中"

        run_case("VR-10", "云端状态与时间戳归一化 (finished/中间态/add_time)", tc_vr10)
    finally:
        vps_srv.shutdown()
        vps_srv.server_close()
        mock_srv.shutdown()
        mock_srv.server_close()
        shutil.rmtree(tmp_dir, ignore_errors=True)

    return results


def main():
    all_results = run_compat_unit_tests() + run_vps_direct_e2e()
    passed = sum(1 for r in all_results if r["passed"])
    failed = len(all_results) - passed

    print(f"=== 115 VPS Direct Relay E2E Report ({passed}/{len(all_results)} passed) ===")
    for item in all_results:
        status = "PASS" if item["passed"] else "FAIL"
        print(f"[{status}] {item['id']} {item['name']} ({item['durationMs']}ms)")
        if not item["passed"]:
            print("       " + str(item.get("error", "")))

    return 0 if failed == 0 and len(all_results) > 0 else 1


if __name__ == "__main__":
    sys.exit(main())
