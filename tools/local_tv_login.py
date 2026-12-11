#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
115 独立席位本地扫码并推送 Cookie 至 VPS 服务端工具（零第三方依赖）

适用场景：
- 当 VPS 机房 IP 被 115 高防（qrcodeapi.115.com）TCP 丢包拦截时，在本地家宽电脑运行本脚本：
  1. 向 qrcodeapi.115.com 申请独立席位（默认 tv）二维码并保存/打开；
  2. 手机 115 App 扫码确认后，向 passportapi.115.com 兑换 Cookie；
  3. 自动通过 HTTPS POST /api/v1/115/import_cookies 将 tv 席位 Cookie 推送至 VPS。
"""

import argparse
import getpass
import http.cookies
import json
import os
import platform
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request

DEFAULT_SERVER = "https://115.kimwingo.kdns.fr"
DEFAULT_QRCODE_BASE = "https://qrcodeapi.115.com"
DEFAULT_PASSPORT_BASE = "https://passportapi.115.com"
ALLOWED_SLOTS = ("tv", "wechatmini", "alipaymini", "android", "linux", "web")
DEFAULT_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36 115Browser/27.0.0.0"
)


def _http_request(method, url, form_data=None, json_body=None, headers=None, timeout=15):
    req_headers = {"User-Agent": DEFAULT_UA, "Accept": "application/json, */*"}
    if headers:
        req_headers.update(headers)
    data_bytes = None
    if json_body is not None:
        data_bytes = json.dumps(json_body).encode("utf-8")
        req_headers.setdefault("Content-Type", "application/json")
    elif form_data is not None:
        data_bytes = urllib.parse.urlencode(form_data).encode("utf-8")
        req_headers.setdefault("Content-Type", "application/x-www-form-urlencoded; charset=UTF-8")

    req = urllib.request.Request(url, data=data_bytes, headers=req_headers, method=method.upper())
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        raw = resp.read()
        set_cookies = resp.headers.get_all("Set-Cookie") or []
        return resp.status, raw, set_cookies


def _http_json(method, url, **kwargs):
    status, raw, set_cookies = _http_request(method, url, **kwargs)
    return status, json.loads(raw.decode("utf-8")), set_cookies


def _open_file(path):
    sys_name = platform.system()
    try:
        if sys_name == "Windows":
            os.startfile(path)  # type: ignore[attr-defined]
            return True
        if sys_name == "Darwin":
            subprocess.Popen(["open", path], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            return True
        subprocess.Popen(["xdg-open", path], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        return True
    except Exception:
        return False


def _extract_cookies(set_cookies, login_res):
    merged = {}
    for header_val in set_cookies:
        sc = http.cookies.SimpleCookie()
        try:
            sc.load(header_val)
            for k, morsel in sc.items():
                if morsel.value:
                    merged[k] = morsel.value
        except Exception:
            part = header_val.split(";", 1)[0].strip()
            if "=" in part:
                ck, cv = part.split("=", 1)
                merged[ck.strip()] = cv.strip()
    login_data = login_res.get("data") if isinstance(login_res, dict) else None
    if isinstance(login_data, dict) and isinstance(login_data.get("cookie"), dict):
        for k, v in login_data["cookie"].items():
            if k and v is not None:
                merged[str(k)] = str(v)
    return merged, login_data


def run_local_tv_login(
    server_url,
    relay_token,
    slot="tv",
    qrcode_base=DEFAULT_QRCODE_BASE,
    passport_base=DEFAULT_PASSPORT_BASE,
    qr_out=None,
    auto_open=True,
    poll_interval=1.5,
    timeout_sec=180,
):
    qr_base = qrcode_base.rstrip("/")
    pp_base = passport_base.rstrip("/")
    srv_base = server_url.rstrip("/")

    _, token_res, _ = _http_json("GET", f"{qr_base}/api/1.0/web/1.0/token/", timeout=15)
    inner = token_res.get("data") if isinstance(token_res, dict) else None
    if not isinstance(inner, dict) or not inner.get("uid"):
        raise RuntimeError(f"115 未返回有效的扫码凭证: {token_res}")

    uid = str(inner["uid"])
    qr_time = str(inner.get("time") or "")
    qr_sign = str(inner.get("sign") or "")

    _, img_bytes, _ = _http_request("GET", f"{qr_base}/api/1.0/web/1.0/qrcode?uid={urllib.parse.quote(uid)}", timeout=15)
    qr_path = qr_out or os.path.join(tempfile.gettempdir(), f"u115_{slot}_qr_{os.getpid()}.png")
    with open(qr_path, "wb") as f:
        f.write(img_bytes)

    opened = _open_file(qr_path) if auto_open else False
    print(f"[1/4] 二维码已保存: {qr_path}" + ("（已自动打开）" if opened else "（请手动打开图片并用手机 115 App 扫码）"), flush=True)

    deadline = time.monotonic() + float(timeout_sec)
    last_state = None
    try:
        while time.monotonic() < deadline:
            poll_url = (
                f"{qr_base}/get/status/?uid={urllib.parse.quote(uid)}"
                f"&time={urllib.parse.quote(qr_time)}&sign={urllib.parse.quote(qr_sign)}&_={int(time.time() * 1000)}"
            )
            _, poll_res, _ = _http_json("GET", poll_url, timeout=15)
            pdata = poll_res.get("data") if isinstance(poll_res, dict) and isinstance(poll_res.get("data"), dict) else {}
            status = int(pdata.get("status", poll_res.get("status", 0)) or 0)
            if status != last_state:
                if status == 0:
                    print(f"[2/4] 等待手机 115 App 扫码 ({slot} 独立席位)...", flush=True)
                elif status == 1:
                    print("[2/4] 已扫码，请在手机端点击「确认登录」...", flush=True)
                last_state = status

            if status == 2:
                break
            if status in (-1, -2):
                raise RuntimeError("二维码已过期或被取消，请重新运行脚本")
            time.sleep(poll_interval)
        else:
            raise TimeoutError("等待扫码超时")
    finally:
        if not qr_out and os.path.exists(qr_path):
            try:
                os.remove(qr_path)
            except OSError:
                pass

    print(f"[3/4] 正在兑换 {slot} 独立席位 Cookie...", flush=True)
    _, login_res, set_cookies = _http_json(
        "POST",
        f"{pp_base}/app/1.0/{urllib.parse.quote(slot)}/1.0/login/qrcode/",
        form_data={"account": uid, "app": slot},
        timeout=15,
    )
    cookies, login_data = _extract_cookies(set_cookies, login_res)
    if not cookies.get("UID") or not (cookies.get("CID") or cookies.get("SEID")):
        raise RuntimeError(f"未获取到有效 Cookie: {login_res}")

    uid_val = str((login_data or {}).get("user_id") or "").strip() or str(cookies["UID"]).split("_", 1)[0]
    print(f"[4/4] 正在推送 Cookie 至 {srv_base} ...", flush=True)
    _, push_res, _ = _http_json(
        "POST",
        f"{srv_base}/api/v1/115/import_cookies",
        headers={"X-Relay-Token": relay_token},
        json_body={"cookies": cookies, "appSlot": slot, "uid": uid_val},
        timeout=15,
    )
    if not push_res.get("ok"):
        raise RuntimeError(f"VPS 导入 Cookie 失败: {push_res}")
    return push_res


def main():
    parser = argparse.ArgumentParser(description="115 独立席位本地扫码并推送 Cookie 至 VPS")
    parser.add_argument("--server", default=os.environ.get("U115_RELAY_URL") or DEFAULT_SERVER, help="VPS 服务地址")
    parser.add_argument("--token", default=os.environ.get("U115_RELAY_TOKEN") or "", help="X-Relay-Token")
    parser.add_argument("--slot", default="tv", choices=ALLOWED_SLOTS, help="115 独立登录槽位 (默认 tv)")
    parser.add_argument("--qrcode-base", default=DEFAULT_QRCODE_BASE)
    parser.add_argument("--passport-base", default=DEFAULT_PASSPORT_BASE)
    parser.add_argument("--qr-out", default=None, help="指定二维码图片保存路径")
    parser.add_argument("--no-open", action="store_true", help="不自动打开二维码图片")
    parser.add_argument("--poll-interval", type=float, default=1.5)
    args = parser.parse_args()

    token = args.token.strip() or getpass.getpass("请输入 VPS X-Relay-Token: ").strip()
    if not token:
        print("[ERROR] X-Relay-Token 不能为空", file=sys.stderr)
        return 2

    res = run_local_tv_login(
        server_url=args.server,
        relay_token=token,
        slot=args.slot,
        qrcode_base=args.qrcode_base,
        passport_base=args.passport_base,
        qr_out=args.qr_out,
        auto_open=not args.no_open,
        poll_interval=args.poll_interval,
    )
    info = res.get("statusInfo") or {}
    print(f"[完成] 已成功授权并同步至 VPS！席位={info.get('appSlot')} uid={info.get('uid')}", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())

