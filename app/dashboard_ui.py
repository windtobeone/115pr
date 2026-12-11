# -*- coding: utf-8 -*-
"""
115 跨浏览器与 VPS 云端直推离线下载独立 Web UI 监控看板 HTML 模板（零外部依赖）
"""

import json


_DASHBOARD_HTML_TEMPLATE = """<!DOCTYPE html>
<html lang="zh-CN">
<head>
  <meta charset="utf-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1" />
  <title>115 云下载实时进度看板</title>
  <style>
    :root {
      --bg: #0b1120;
      --panel: #111827;
      --card: #172033;
      --border: #24324a;
      --text: #e5edf7;
      --muted: #94a3b8;
      --blue: #3b82f6;
      --cyan: #06b6d4;
      --green: #10b981;
      --amber: #f59e0b;
      --red: #ef4444;
    }
    * { box-sizing: border-box; }
    body {
      margin: 0;
      padding: 20px;
      background: radial-gradient(circle at top right, #172554 0%, var(--bg) 42%);
      color: var(--text);
      font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, "Microsoft YaHei", sans-serif;
      min-height: 100vh;
    }
    .hidden { display: none !important; }
    .container { max-width: 1180px; margin: 0 auto; }
    .header {
      display: flex; flex-wrap: wrap; align-items: center; justify-content: space-between;
      gap: 12px; margin-bottom: 18px;
    }
    .brand { display: flex; align-items: center; gap: 10px; flex-wrap: wrap; }
    .brand h1 { margin: 0; font-size: 20px; font-weight: 700; letter-spacing: .3px; }
    .pill {
      display: inline-flex; align-items: center; gap: 6px; padding: 4px 10px;
      border-radius: 999px; font-size: 12px; font-weight: 600; border: 1px solid var(--border);
      background: rgba(255,255,255,.04);
    }
    .dot { width: 8px; height: 8px; border-radius: 50%; display: inline-block; }
    .dot.ok { background: var(--green); box-shadow: 0 0 8px var(--green); }
    .dot.off { background: var(--red); box-shadow: 0 0 8px var(--red); }
    .dot.warn { background: var(--amber); box-shadow: 0 0 8px var(--amber); }
    .actions { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; }
    .btn {
      padding: 7px 13px; border-radius: 8px; border: 1px solid var(--border);
      background: var(--card); color: var(--text); font-size: 12px; font-weight: 600;
      cursor: pointer; transition: all .15s ease; text-decoration: none;
    }
    .btn:hover { border-color: var(--blue); background: #1e2d4a; }
    .btn.primary { background: linear-gradient(135deg, #2563eb, #1d4ed8); border-color: #2563eb; color: #fff; }
    .btn.primary:hover { filter: brightness(1.08); }
    .btn.danger { background: rgba(239,68,68,.18); border-color: rgba(239,68,68,.55); color: #fca5a5; }
    .btn.danger:hover { background: rgba(239,68,68,.3); }
    .btn.mini { padding: 4px 9px; font-size: 11px; }
    .halt-banner {
      display: flex; align-items: center; justify-content: space-between; gap: 12px; flex-wrap: wrap;
      margin-bottom: 16px; padding: 12px 16px; border-radius: 12px;
      background: rgba(239,68,68,.16); border: 1px solid rgba(239,68,68,.55); color: #fecaca;
      font-size: 13px; line-height: 1.5;
    }
    .stats-grid {
      display: grid; grid-template-columns: repeat(auto-fit, minmax(150px, 1fr));
      gap: 12px; margin-bottom: 18px;
    }
    .stat-card {
      background: var(--card); border: 1px solid var(--border); border-radius: 12px;
      padding: 12px 14px;
    }
    .stat-label { font-size: 12px; color: var(--muted); margin-bottom: 6px; }
    .stat-val { font-size: 22px; font-weight: 700; }
    .stat-val.blue { color: #60a5fa; }
    .stat-val.green { color: #34d399; }
    .stat-val.amber { color: #fbbf24; }
    .stat-val.red { color: #f87171; }
    .toolbar {
      display: flex; flex-wrap: wrap; align-items: center; justify-content: space-between;
      gap: 10px; padding: 12px 14px; background: var(--panel); border: 1px solid var(--border);
      border-radius: 12px 12px 0 0;
    }
    .tabs, .filters { display: flex; align-items: center; gap: 6px; flex-wrap: wrap; }
    .tab, .flt {
      padding: 6px 12px; border-radius: 8px; border: 1px solid transparent;
      background: transparent; color: var(--muted); font-size: 13px; font-weight: 600; cursor: pointer;
    }
    .tab.active { background: rgba(59,130,246,.18); color: #93c5fd; border-color: rgba(59,130,246,.45); }
    .flt { font-size: 12px; padding: 5px 10px; }
    .flt.active { background: var(--card); color: var(--text); border-color: var(--border); }
    .search, .input-box, .select-box {
      padding: 6px 11px; border-radius: 8px; border: 1px solid var(--border);
      background: var(--bg); color: var(--text); font-size: 12px; outline: none;
    }
    .search { width: 220px; }
    .search:focus, .input-box:focus, .select-box:focus { border-color: var(--blue); }
    .list-wrap {
      background: var(--panel); border: 1px solid var(--border); border-top: none;
      border-radius: 0 0 12px 12px; overflow: hidden;
    }
    .task-row {
      padding: 13px 16px; border-bottom: 1px solid rgba(36,50,74,.7);
      display: flex; flex-direction: column; gap: 8px;
    }
    .task-row:last-child { border-bottom: none; }
    .task-row:hover { background: rgba(255,255,255,.02); }
    .row-top { display: flex; align-items: flex-start; justify-content: space-between; gap: 12px; }
    .task-name { font-size: 14px; font-weight: 600; word-break: break-all; line-height: 1.4; }
    .badge {
      flex-shrink: 0; padding: 3px 9px; border-radius: 999px; font-size: 11px; font-weight: 700;
    }
    .badge.done { background: rgba(16,185,129,.16); color: #34d399; border: 1px solid rgba(16,185,129,.35); }
    .badge.downloading { background: rgba(59,130,246,.18); color: #60a5fa; border: 1px solid rgba(59,130,246,.4); }
    .badge.waiting { background: rgba(245,158,11,.16); color: #fbbf24; border: 1px solid rgba(245,158,11,.35); }
    .badge.queued { background: rgba(148,163,184,.16); color: #cbd5e1; border: 1px solid rgba(148,163,184,.35); }
    .badge.failed { background: rgba(239,68,68,.16); color: #f87171; border: 1px solid rgba(239,68,68,.38); }
    .progress-track {
      width: 100%; height: 8px; border-radius: 999px; background: #1e293b; overflow: hidden;
    }
    .progress-fill {
      height: 100%; border-radius: 999px; transition: width .35s ease;
    }
    .progress-fill.done { background: linear-gradient(90deg, #059669, #34d399); }
    .progress-fill.downloading { background: linear-gradient(90deg, #2563eb, #06b6d4); }
    .progress-fill.waiting { background: linear-gradient(90deg, #d97706, #fbbf24); }
    .progress-fill.queued { background: #64748b; }
    .progress-fill.failed { background: linear-gradient(90deg, #b91c1c, #ef4444); }
    .row-meta {
      display: flex; flex-wrap: wrap; align-items: center; justify-content: space-between;
      gap: 8px; font-size: 12px; color: var(--muted);
    }
    .reason-box {
      padding: 6px 10px; border-radius: 8px; font-size: 12px; line-height: 1.45;
      background: rgba(239,68,68,.12); border: 1px solid rgba(239,68,68,.32); color: #fca5a5;
      word-break: break-word;
    }
    .meta-left { display: flex; flex-wrap: wrap; gap: 12px; align-items: center; }
    .meta-right { display: flex; gap: 6px; align-items: center; }
    .empty { padding: 48px 16px; text-align: center; color: var(--muted); font-size: 13px; }
    .footer-note { margin-top: 12px; font-size: 12px; color: var(--muted); display: flex; justify-content: space-between; flex-wrap: wrap; gap: 8px; }

    /* Auth Gate & Modals */
    .gate-wrap {
      max-width: 420px; margin: 90px auto; background: var(--panel); border: 1px solid var(--border);
      border-radius: 16px; padding: 28px 24px; box-shadow: 0 24px 60px rgba(0,0,0,.45);
    }
    .gate-wrap h2 { margin: 0 0 8px; font-size: 18px; }
    .gate-desc { font-size: 13px; color: var(--muted); margin: 0 0 18px; line-height: 1.5; }
    .gate-err { color: #fca5a5; font-size: 12px; margin-top: 10px; min-height: 16px; }
    .modal-backdrop {
      position: fixed; inset: 0; background: rgba(2,6,23,.76); backdrop-filter: blur(4px);
      display: flex; align-items: center; justify-content: center; z-index: 1000; padding: 16px;
    }
    .modal-card {
      width: 100%; max-width: 460px; background: var(--panel); border: 1px solid var(--border);
      border-radius: 16px; padding: 20px; box-shadow: 0 20px 60px rgba(0,0,0,.5);
    }
    .modal-head { display: flex; justify-content: space-between; align-items: center; margin-bottom: 14px; }
    .modal-head h3 { margin: 0; font-size: 16px; }
    .qr-box {
      display: flex; flex-direction: column; align-items: center; gap: 12px;
      background: var(--card); border: 1px solid var(--border); border-radius: 12px; padding: 16px;
    }
    .qr-img {
      width: 210px; height: 210px; border-radius: 10px; background: #fff;
      object-fit: contain; padding: 6px;
    }
    .dir-list {
      max-height: 290px; overflow-y: auto; border: 1px solid var(--border);
      border-radius: 10px; background: var(--bg); margin: 10px 0 14px;
    }
    .dir-item {
      display: flex; align-items: center; justify-content: space-between; gap: 10px;
      padding: 9px 12px; border-bottom: 1px solid rgba(36,50,74,.6); font-size: 13px; cursor: pointer;
    }
    .dir-item:last-child { border-bottom: none; }
    .dir-item:hover { background: rgba(59,130,246,.14); }
    .crumbs { display: flex; flex-wrap: wrap; gap: 6px; align-items: center; font-size: 12px; color: var(--muted); }
    .crumb-btn { background: none; border: none; color: #60a5fa; cursor: pointer; padding: 2px 4px; font-size: 12px; }
  </style>
</head>
<body>
  <div id="auth-gate" class="gate-wrap hidden">
    <h2>🔒 115 云端控制台登录门禁</h2>
    <p class="gate-desc">当前服务运行于公网反代安全模式，请输入您的 <code>X-Relay-Token</code> 密钥以访问实时进度看板与扫码授权控制台。</p>
    <div style="display:flex;gap:8px;">
      <input type="password" id="gate-token-input" class="input-box" style="flex:1;padding:9px 12px;font-size:13px;" placeholder="输入 X-Relay-Token..." />
      <button class="btn primary" id="gate-login-btn" style="padding:9px 16px;">解锁进入</button>
    </div>
    <div id="gate-err" class="gate-err"></div>
  </div>

  <div class="container" id="main-app">
    <div class="header">
      <div class="brand">
        <h1>☁️ 115 云下载实时进度看板</h1>
        <span class="pill" id="worker-pill"><span class="dot off" id="worker-dot"></span><span id="worker-txt">检测中...</span></span>
      </div>
      <div class="actions">
        <button class="btn primary hidden" id="btn-qr">📱 扫码授权 (tv)</button>
        <button class="btn hidden" id="btn-dir">📁 默认目录: 根目录</button>
        <button class="btn hidden" id="btn-logout">🚪 退出 115</button>
        <button class="btn primary" id="btn-sync">🔄 立即同步 115</button>
        <a class="btn" href="https://115.com/?tab=offline&mode=wangpan" target="_blank" rel="noreferrer">🌐 打开 115 云下载</a>
        <button class="btn" id="btn-token">🔑 Token</button>
      </div>
    </div>

    <div id="halt-banner" class="halt-banner hidden">
      <div>
        <strong>🚨 115 风控熔断停机保护中</strong>：
        <span id="halt-msg"></span>
      </div>
      <div style="display:flex;gap:8px;">
        <button class="btn" id="btn-halt-qr">📱 重新扫码</button>
        <button class="btn danger" id="btn-reset-halt">🔓 解除熔断锁定</button>
      </div>
    </div>

    <div class="stats-grid">
      <div class="stat-card"><div class="stat-label">正在下载</div><div class="stat-val blue" id="st-downloading">0</div></div>
      <div class="stat-card"><div class="stat-label">等待 / 排队</div><div class="stat-val amber" id="st-waiting">0</div></div>
      <div class="stat-card"><div class="stat-label">已完成</div><div class="stat-val green" id="st-done">0</div></div>
      <div class="stat-card"><div class="stat-label">失败 / 异常</div><div class="stat-val red" id="st-failed">0</div></div>
      <div class="stat-card"><div class="stat-label">剩余配额 / 空间</div><div class="stat-val" id="st-quota" style="font-size:17px;">--</div></div>
    </div>

    <div class="toolbar">
      <div class="tabs">
        <button class="tab active" data-tab="pushed">🚀 本工具推送 (<span id="cnt-pushed">0</span>)</button>
        <button class="tab" data-tab="cloud">☁️ 115 云下载实时列表 (<span id="cnt-cloud">0</span>)</button>
      </div>
      <div class="filters">
        <button class="flt active" data-flt="all">全部</button>
        <button class="flt" data-flt="active">进行中</button>
        <button class="flt" data-flt="done">已完成</button>
        <button class="flt" data-flt="failed">失败</button>
        <input type="text" class="search" id="search-input" placeholder="搜索文件名或哈希..." />
      </div>
    </div>

    <div class="list-wrap" id="task-list">
      <div class="empty">正在加载实时进度数据...</div>
    </div>

    <div class="footer-note">
      <span id="last-sync">上次 115 云端同步: --</span>
      <span>自动刷新: 每 2.5 秒（仅看板打开或活跃下载时按需同步 115，零闲置请求）</span>
    </div>
  </div>

  <!-- 扫码授权弹窗 -->
  <div id="qr-modal" class="modal-backdrop hidden">
    <div class="modal-card">
      <div class="modal-head">
        <h3>📱 115 独立席位扫码授权（零互踢）</h3>
        <button class="btn mini" id="qr-close">✕</button>
      </div>
      <div style="display:flex;gap:8px;align-items:center;margin-bottom:12px;">
        <label style="font-size:12px;color:var(--muted);">登录槽位:</label>
        <select id="qr-slot" class="select-box" style="flex:1;">
          <option value="tv">tv（推荐：电视端独立名额）</option>
          <option value="wechatmini">wechatmini（微信小程序端）</option>
          <option value="android">android（安卓客户端）</option>
          <option value="web">web（网页端，可能与同端互踢）</option>
        </select>
        <button class="btn primary" id="qr-refresh">刷新二维码</button>
      </div>
      <div class="qr-box">
        <img id="qr-img" class="qr-img hidden" alt="115扫码二维码" />
        <div id="qr-status" style="font-size:13px;color:#cbd5e1;text-align:center;">点击「刷新二维码」开始扫码授权</div>
      </div>
      <div style="margin-top:14px;padding-top:12px;border-top:1px solid var(--border);">
        <div style="font-size:12px;font-weight:600;color:#cbd5e1;margin-bottom:6px;">方式二：本地取码 / 手动导入独立席位 Cookie</div>
        <div style="font-size:11px;color:var(--muted);margin-bottom:8px;line-height:1.5;">当 VPS 无法直连 115 扫码接口时，可在本地电脑运行 <code>python3 tools/local_tv_login.py</code> 自动获取 <code>tv</code> 席位推送至此，或粘贴 Cookie / JSON：</div>
        <textarea id="cookie-import-input" class="input-box" rows="3" style="width:100%;font-family:monospace;font-size:12px;resize:vertical;" placeholder="UID=...; CID=...; SEID=...; KID=... 或 JSON"></textarea>
        <div style="display:flex;justify-content:space-between;align-items:center;gap:8px;margin-top:8px;">
          <span id="cookie-import-status" style="font-size:12px;color:var(--muted);"></span>
          <button class="btn primary" id="cookie-import-btn">导入 Cookie 授权</button>
        </div>
      </div>
    </div>
  </div>

  <!-- 默认离线目录选择弹窗 -->
  <div id="dir-modal" class="modal-backdrop hidden">
    <div class="modal-card">
      <div class="modal-head">
        <h3>📁 选择默认云下载保存目录</h3>
        <button class="btn mini" id="dir-close">✕</button>
      </div>
      <div id="dir-crumbs" class="crumbs"></div>
      <div id="dir-list" class="dir-list">
        <div class="empty" style="padding:24px;">正在读取 115 目录...</div>
      </div>
      <div style="display:flex;justify-content:space-between;align-items:center;gap:8px;">
        <span id="dir-current-label" style="font-size:12px;color:var(--muted);">当前路径: 根目录 (0)</span>
        <button class="btn primary" id="dir-save-btn">设当前目录为默认</button>
      </div>
      <div style="margin-top:12px;padding-top:12px;border-top:1px solid var(--border);">
        <div style="font-size:11px;color:var(--muted);margin-bottom:6px;">若在线目录受高防拦截无法加载，可手动输入 115 网页版地址栏的 <code>cid</code>（根目录为 0）：</div>
        <div style="display:flex;gap:8px;align-items:center;flex-wrap:wrap;">
          <input type="text" id="dir-manual-cid" class="input-box" style="width:130px;font-size:12px;" placeholder="目录 CID (如 0)" />
          <input type="text" id="dir-manual-name" class="input-box" style="flex:1;min-width:120px;font-size:12px;" placeholder="显示名称 (可选)" />
          <button class="btn" id="dir-manual-save-btn">保存手动目录</button>
        </div>
        <div id="dir-manual-status" style="font-size:11px;color:var(--muted);margin-top:6px;"></div>
      </div>
    </div>
  </div>

  <script>
    (function() {
      var ADMIN_AUTH = __ADMIN_AUTH_JSON__;
      var EXEC_MODE = __EXEC_MODE_JSON__;
      var token = localStorage.getItem('u115_ui_token') || __TOKEN_JSON__;
      var activeTab = 'pushed';
      var activeFilter = 'all';
      var latestData = null;
      var pollTimer = null;
      var qrPollTimer = null;
      var qrBlobUrl = '';
      var currentDirCid = '0';
      var currentDirName = '根目录';

      function apiFetch(url, opts) {
        opts = opts || {};
        opts.headers = Object.assign({}, opts.headers || {}, { 'X-Relay-Token': token });
        return fetch(url, opts);
      }

      function showGate(errMsg) {
        document.getElementById('main-app').classList.add('hidden');
        document.getElementById('auth-gate').classList.remove('hidden');
        document.getElementById('gate-err').textContent = errMsg || '';
        if (pollTimer) { clearInterval(pollTimer); pollTimer = null; }
      }

      function showApp() {
        document.getElementById('auth-gate').classList.add('hidden');
        document.getElementById('main-app').classList.remove('hidden');
        if (!pollTimer) {
          pollTimer = setInterval(fetchDashboard, 2500);
        }
      }

      function fmtBytes(n) {
        var v = Number(n || 0);
        if (!v || v <= 0) return '--';
        var units = ['B', 'KB', 'MB', 'GB', 'TB'];
        var idx = 0;
        while (v >= 1024 && idx < units.length - 1) { v /= 1024; idx += 1; }
        return v.toFixed(idx === 0 ? 0 : 2) + ' ' + units[idx];
      }

      function fmtRate(n) {
        var v = Number(n || 0);
        if (!v || v <= 0) return '';
        return fmtBytes(v) + '/s';
      }

      function fmtTime(ms) {
        if (!ms) return '--';
        var d = new Date(ms);
        var pad = function(x) { return x < 10 ? '0' + x : '' + x; };
        return pad(d.getHours()) + ':' + pad(d.getMinutes()) + ':' + pad(d.getSeconds());
      }

      function esc(s) {
        return String(s || '')
          .replace(/&/g, '&amp;').replace(/</g, '&lt;')
          .replace(/>/g, '&gt;').replace(/"/g, '&quot;');
      }

      function stageBadge(stage, text) {
        var map = {
          done: '✅ ' + (text || '已完成'),
          downloading: '⬇️ ' + (text || '下载中'),
          waiting: '⏳ ' + (text || '等待中'),
          queued: '📥 ' + (text || '排队待推'),
          failed: '❌ ' + (text || '失败')
        };
        return '<span class="badge ' + esc(stage) + '">' + esc(map[stage] || text || stage) + '</span>';
      }

      function matchesFilter(stage) {
        if (activeFilter === 'all') return true;
        if (activeFilter === 'active') return stage === 'downloading' || stage === 'waiting' || stage === 'queued';
        return stage === activeFilter;
      }

      function renderVpsControls(d) {
        var isDirect = (d.execMode || EXEC_MODE) === 'direct_115' || !!d.vps;
        var vps = d.vps || {};
        var btnQr = document.getElementById('btn-qr');
        var btnDir = document.getElementById('btn-dir');
        var btnLogout = document.getElementById('btn-logout');
        var haltBanner = document.getElementById('halt-banner');

        if (!isDirect) {
          btnQr.classList.add('hidden');
          btnDir.classList.add('hidden');
          btnLogout.classList.add('hidden');
          haltBanner.classList.add('hidden');
          return;
        }

        btnQr.classList.remove('hidden');
        btnQr.textContent = vps.loggedIn ? ('📱 换绑扫码 (' + (vps.appSlot || 'tv') + ')') : '📱 扫码授权 (tv)';
        if (vps.loggedIn) {
          btnDir.classList.remove('hidden');
          btnLogout.classList.remove('hidden');
          var dirTitle = vps.defaultWpPathName || (vps.defaultWpPathId ? ('CID:' + vps.defaultWpPathId) : '根目录');
          btnDir.textContent = '📁 默认目录: ' + dirTitle;
        } else {
          btnDir.classList.add('hidden');
          btnLogout.classList.add('hidden');
        }

        if (vps.haltedReason) {
          haltBanner.classList.remove('hidden');
          document.getElementById('halt-msg').textContent = vps.haltedMessage || vps.haltedReason;
        } else {
          haltBanner.classList.add('hidden');
        }
      }

      function render() {
        if (!latestData) return;
        var d = latestData;

        var dot = document.getElementById('worker-dot');
        var wtxt = document.getElementById('worker-txt');
        var isDirect = (d.execMode || EXEC_MODE) === 'direct_115' || !!d.vps;
        if (isDirect && d.vps) {
          if (d.vps.haltedReason) {
            dot.className = 'dot off';
            wtxt.textContent = 'VPS 风控熔断 (' + d.vps.haltedReason + ')';
          } else if (d.vps.loggedIn && d.vps.workerAlive === false) {
            dot.className = 'dot off';
            wtxt.textContent = 'VPS 后台工作线程离线';
          } else if (d.vps.loggedIn) {
            dot.className = 'dot ok';
            wtxt.textContent = 'VPS 云端直连在线 (' + (d.vps.appSlot || 'tv') + (d.vps.uid ? ' · ' + d.vps.uid : '') + ')';
          } else {
            dot.className = 'dot warn';
            wtxt.textContent = 'VPS 待扫码授权';
          }
        } else {
          dot.className = 'dot ' + (d.workerOnline ? 'ok' : 'off');
          wtxt.textContent = d.workerOnline ? ('115 浏览器在线 (' + d.workerCount + ')') : '115 浏览器未打开';
        }
        renderVpsControls(d);

        var list = activeTab === 'pushed' ? (d.pushedTasks || []) : (d.cloudTasks || []);
        var cDown = 0, cWait = 0, cDone = 0, cFail = 0;
        list.forEach(function(item) {
          var st = item.stage || 'waiting';
          if (st === 'downloading') cDown += 1;
          else if (st === 'done') cDone += 1;
          else if (st === 'failed') cFail += 1;
          else cWait += 1;
        });
        document.getElementById('st-downloading').textContent = String(cDown);
        document.getElementById('st-waiting').textContent = String(cWait);
        document.getElementById('st-done').textContent = String(cDone);
        document.getElementById('st-failed').textContent = String(cFail);

        var quotaStr = (d.cloud && d.cloud.quota !== null && d.cloud.quota !== undefined) ? (d.cloud.quota + ' 次') : '--';
        var spaceStr = (d.cloud && d.cloud.spaceSize) ? d.cloud.spaceSize : '--';
        document.getElementById('st-quota').textContent = quotaStr + ' / ' + spaceStr;
        document.getElementById('cnt-pushed').textContent = String((d.pushedTasks || []).length);
        document.getElementById('cnt-cloud').textContent = String((d.cloudTasks || []).length);
        document.getElementById('last-sync').textContent = '上次 115 云端同步: ' + (
          d.cloud && d.cloud.updatedAt
            ? fmtTime(d.cloud.updatedAt)
            : (isDirect ? '尚未同步 (扫码后按需同步)' : '尚未同步 (请确认 115 浏览器已打开 115.com)')
        );

        var kw = (document.getElementById('search-input').value || '').trim().toLowerCase();
        var filtered = list.filter(function(item) {
          if (!matchesFilter(item.stage)) return false;
          if (!kw) return true;
          return String(item.name || '').toLowerCase().indexOf(kw) !== -1 ||
            String(item.infoHash || '').toLowerCase().indexOf(kw) !== -1 ||
            String(item.statusText || '').toLowerCase().indexOf(kw) !== -1 ||
            String(item.failReason || '').toLowerCase().indexOf(kw) !== -1;
        });

        var box = document.getElementById('task-list');
        if (!filtered.length) {
          box.innerHTML = '<div class="empty">暂无符合条件的任务</div>';
          return;
        }

        box.innerHTML = filtered.map(function(item) {
          var pct = Math.max(0, Math.min(100, Number(item.percent || 0)));
          var pctText = pct.toFixed(pct === 100 || pct === 0 ? 0 : 1) + '%';
          var rate = fmtRate(item.rateDownload);
          var size = fmtBytes(item.size);
          var actionsHtml = '';
          if (item.openDirUrl) {
            actionsHtml += '<a class="btn mini" href="' + esc(item.openDirUrl) + '" target="_blank" rel="noreferrer">📂 打开目录</a>';
          }
          if (item.taskId && item.stage === 'failed') {
            actionsHtml += '<button class="btn mini" data-retry="' + esc(item.taskId) + '">🔁 重试推送</button>';
          }
          var extraMeta = [];
          extraMeta.push('进度 ' + pctText);
          if (size !== '--') extraMeta.push('大小 ' + size);
          if (rate) extraMeta.push('速度 ' + rate);
          if (item.peers > 0) extraMeta.push('节点 ' + item.peers);
          if (item.message && item.message !== item.statusText) extraMeta.push(item.message);
          if (item.updatedAt) extraMeta.push('更新 ' + fmtTime(item.updatedAt));

          var reasonHtml = item.failReason
            ? '<div class="reason-box">⚠️ 原因：' + esc(item.failReason) + '</div>'
            : '';

          return '<div class="task-row" data-stage="' + esc(item.stage) + '">' +
            '<div class="row-top"><div class="task-name">' + esc(item.name || item.infoHash || '未命名任务') + '</div>' +
            stageBadge(item.stage, item.statusText) + '</div>' +
            '<div class="progress-track"><div class="progress-fill ' + esc(item.stage) + '" style="width:' + pct + '%"></div></div>' +
            reasonHtml +
            '<div class="row-meta"><div class="meta-left">' +
            extraMeta.map(function(m) { return '<span>' + esc(m) + '</span>'; }).join('') +
            '</div><div class="meta-right">' + actionsHtml + '</div></div></div>';
        }).join('');
      }

      async function fetchDashboard() {
        if (ADMIN_AUTH && !token) {
          showGate('');
          return false;
        }
        try {
          var res = await apiFetch('/api/v1/dashboard');
          if (res.status === 401) {
            if (ADMIN_AUTH) {
              showGate('Token 验证未通过，请重新输入正确的 X-Relay-Token');
            } else {
              document.getElementById('task-list').innerHTML = '<div class="empty">Token 鉴权失败，请点击右上角 🔑 Token 输入正确密钥。</div>';
            }
            return false;
          }
          latestData = await res.json();
          if (ADMIN_AUTH) showApp();
          render();
          return true;
        } catch (e) {
          document.getElementById('worker-dot').className = 'dot off';
          document.getElementById('worker-txt').textContent = '中继服务未连接';
          return false;
        }
      }

      // 登录门禁事件
      document.getElementById('gate-login-btn').addEventListener('click', async function() {
        var val = (document.getElementById('gate-token-input').value || '').trim();
        if (!val) {
          document.getElementById('gate-err').textContent = '请输入 Token';
          return;
        }
        token = val;
        localStorage.setItem('u115_ui_token', token);
        var ok = await fetchDashboard();
        if (!ok) {
          localStorage.removeItem('u115_ui_token');
        }
      });

      document.getElementById('gate-token-input').addEventListener('keydown', function(ev) {
        if (ev.key === 'Enter') document.getElementById('gate-login-btn').click();
      });

      // 扫码弹窗逻辑
      function stopQrPolling() {
        if (qrPollTimer) { clearInterval(qrPollTimer); qrPollTimer = null; }
      }

      async function startQrFlow() {
        stopQrPolling();
        var slot = document.getElementById('qr-slot').value || 'tv';
        var statusEl = document.getElementById('qr-status');
        var imgEl = document.getElementById('qr-img');
        statusEl.textContent = '正在请求 115 二维码 (' + slot + ')...';
        imgEl.classList.add('hidden');
        try {
          var res = await apiFetch('/api/v1/115/qr/start?app=' + encodeURIComponent(slot));
          var data = await res.json();
          if (!data.ok || !data.uid) {
            statusEl.textContent = '❌ ' + (data.message || '获取二维码失败');
            return;
          }
          var imgRes = await apiFetch(data.qrImageUrl);
          if (imgRes.ok) {
            var blob = await imgRes.blob();
            if (qrBlobUrl) URL.revokeObjectURL(qrBlobUrl);
            qrBlobUrl = URL.createObjectURL(blob);
            imgEl.src = qrBlobUrl;
            imgEl.classList.remove('hidden');
          }
          statusEl.textContent = '请打开手机 115 App 扫一扫 (' + slot + ' 独立席位)';
          qrPollTimer = setInterval(async function() {
            try {
              var pr = await apiFetch('/api/v1/115/qr/poll?uid=' + encodeURIComponent(data.uid));
              var pd = await pr.json();
              if (!pd.ok) {
                statusEl.textContent = '⚠️ ' + (pd.message || '轮询出错');
                stopQrPolling();
                return;
              }
              if (pd.loggedIn || pd.status === 2) {
                stopQrPolling();
                statusEl.textContent = '✅ 授权成功！已持久化至服务端，即将刷新看板...';
                setTimeout(function() {
                  document.getElementById('qr-modal').classList.add('hidden');
                  fetchDashboard();
                }, 700);
              } else if (pd.status === 1) {
                statusEl.textContent = '📲 已扫码，请在手机端点击「确认登录」...';
              } else if (pd.status === -1 || pd.status === -2) {
                stopQrPolling();
                statusEl.textContent = '⌛ 二维码已过期或已取消，请点击「刷新二维码」';
              }
            } catch (e) {}
          }, 1800);
        } catch (err) {
          statusEl.textContent = '❌ 请求失败: ' + err;
        }
      }

      document.getElementById('btn-qr').addEventListener('click', function() {
        document.getElementById('qr-modal').classList.remove('hidden');
        startQrFlow();
      });
      document.getElementById('btn-halt-qr').addEventListener('click', function() {
        document.getElementById('qr-modal').classList.remove('hidden');
        startQrFlow();
      });
      document.getElementById('qr-refresh').addEventListener('click', startQrFlow);
      document.getElementById('qr-close').addEventListener('click', function() {
        stopQrPolling();
        document.getElementById('qr-modal').classList.add('hidden');
      });

      document.getElementById('cookie-import-btn').addEventListener('click', async function() {
        var btn = document.getElementById('cookie-import-btn');
        var raw = (document.getElementById('cookie-import-input').value || '').trim();
        var statusEl = document.getElementById('cookie-import-status');
        var slot = document.getElementById('qr-slot').value || 'tv';
        if (!raw) {
          statusEl.textContent = '⚠️ 请先粘贴 Cookie 或 JSON';
          statusEl.style.color = '#fca5a5';
          return;
        }
        btn.disabled = true;
        statusEl.textContent = '⏳ 正在导入...';
        statusEl.style.color = '#94a3b8';
        try {
          var res = await apiFetch('/api/v1/115/import_cookies', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ cookieString: raw, appSlot: slot })
          });
          var data = await res.json();
          if (!res.ok || !data.ok) {
            statusEl.textContent = '❌ ' + (data.message || '导入失败');
            statusEl.style.color = '#fca5a5';
            return;
          }
          stopQrPolling();
          statusEl.textContent = '✅ 导入成功 (' + ((data.statusInfo && data.statusInfo.appSlot) || slot) + ')';
          statusEl.style.color = '#4ade80';
          document.getElementById('cookie-import-input').value = '';
          setTimeout(function() {
            document.getElementById('qr-modal').classList.add('hidden');
            fetchDashboard();
          }, 500);
        } catch (err) {
          statusEl.textContent = '❌ 请求异常: ' + err;
          statusEl.style.color = '#fca5a5';
        } finally {
          btn.disabled = false;
        }
      });

      // 115 目录选择逻辑
      async function loadDirs(cid, fallbackName) {
        var box = document.getElementById('dir-list');
        box.innerHTML = '<div class="empty" style="padding:24px;">正在读取目录...</div>';
        try {
          var res = await apiFetch('/api/v1/115/dirs?cid=' + encodeURIComponent(cid || '0'));
          var data = await res.json();
          if (!data.ok) {
            box.innerHTML = '<div class="empty" style="padding:24px;color:#fca5a5;">' + esc(data.message || '加载目录失败') + '</div>';
            return;
          }
          currentDirCid = data.cid || '0';
          var crumbs = Array.isArray(data.path) && data.path.length
            ? data.path
            : [{ cid: '0', name: '根目录' }];
          currentDirName = crumbs[crumbs.length - 1].name || fallbackName || '根目录';
          document.getElementById('dir-current-label').textContent = '当前路径: ' + currentDirName + ' (' + currentDirCid + ')';

          var crumbsEl = document.getElementById('dir-crumbs');
          crumbsEl.innerHTML = crumbs.map(function(c, idx) {
            return (idx > 0 ? '<span>/</span>' : '') +
              '<button class="crumb-btn" data-cid="' + esc(c.cid) + '" data-name="' + esc(c.name) + '">' + esc(c.name) + '</button>';
          }).join('');

          var dirs = data.dirs || [];
          if (!dirs.length) {
            box.innerHTML = '<div class="empty" style="padding:24px;">该目录下无子文件夹</div>';
            return;
          }
          box.innerHTML = dirs.map(function(d) {
            return '<div class="dir-item" data-cid="' + esc(d.cid) + '" data-name="' + esc(d.name) + '">' +
              '<span>📁 ' + esc(d.name) + '</span>' +
              '<span style="font-size:11px;color:var(--muted);">CID: ' + esc(d.cid) + ' ›</span>' +
              '</div>';
          }).join('');
        } catch (err) {
          box.innerHTML = '<div class="empty" style="padding:24px;color:#fca5a5;">请求异常: ' + esc(err) + '</div>';
        }
      }

      document.getElementById('btn-dir').addEventListener('click', function() {
        document.getElementById('dir-modal').classList.remove('hidden');
        loadDirs('0', '根目录');
      });
      document.getElementById('dir-close').addEventListener('click', function() {
        document.getElementById('dir-modal').classList.add('hidden');
      });
      document.getElementById('dir-crumbs').addEventListener('click', function(ev) {
        var btn = ev.target && ev.target.closest('[data-cid]');
        if (!btn) return;
        loadDirs(btn.getAttribute('data-cid'), btn.getAttribute('data-name'));
      });
      document.getElementById('dir-list').addEventListener('click', function(ev) {
        var item = ev.target && ev.target.closest('[data-cid]');
        if (!item) return;
        loadDirs(item.getAttribute('data-cid'), item.getAttribute('data-name'));
      });
      document.getElementById('dir-save-btn').addEventListener('click', async function() {
        var btn = document.getElementById('dir-save-btn');
        btn.disabled = true;
        try {
          await apiFetch('/api/v1/115/default_dir', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ wpPathId: currentDirCid, wpPathName: currentDirName })
          });
          document.getElementById('dir-modal').classList.add('hidden');
          fetchDashboard();
        } finally {
          btn.disabled = false;
        }
      });

      document.getElementById('dir-manual-save-btn').addEventListener('click', async function() {
        var btn = document.getElementById('dir-manual-save-btn');
        var cid = (document.getElementById('dir-manual-cid').value || '').trim();
        var name = (document.getElementById('dir-manual-name').value || '').trim();
        var st = document.getElementById('dir-manual-status');
        if (!cid) {
          st.textContent = '⚠️ 请输入目录 CID（如 0 或数字 ID）';
          st.style.color = '#fca5a5';
          return;
        }
        btn.disabled = true;
        try {
          var res = await apiFetch('/api/v1/115/default_dir', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ wpPathId: cid, wpPathName: name || ('CID:' + cid) })
          });
          var data = await res.json();
          if (!res.ok || !data.ok) {
            st.textContent = '❌ ' + (data.message || '保存失败');
            st.style.color = '#fca5a5';
            return;
          }
          st.textContent = '✅ 已保存默认目录';
          st.style.color = '#4ade80';
          document.getElementById('dir-modal').classList.add('hidden');
          fetchDashboard();
        } catch (err) {
          st.textContent = '❌ 请求异常: ' + err;
          st.style.color = '#fca5a5';
        } finally {
          btn.disabled = false;
        }
      });

      document.getElementById('btn-logout').addEventListener('click', async function() {
        await apiFetch('/api/v1/115/logout', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: '{}'
        });
        fetchDashboard();
      });

      document.getElementById('btn-reset-halt').addEventListener('click', async function() {
        await apiFetch('/api/v1/115/reset_halt', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: '{}'
        });
        fetchDashboard();
      });

      // 原有 Tab / Filter / Refresh / Token / Retry 交互
      document.querySelectorAll('.tab').forEach(function(btn) {
        btn.addEventListener('click', function() {
          document.querySelectorAll('.tab').forEach(function(b) { b.classList.remove('active'); });
          btn.classList.add('active');
          activeTab = btn.getAttribute('data-tab');
          render();
        });
      });

      document.querySelectorAll('.flt').forEach(function(btn) {
        btn.addEventListener('click', function() {
          document.querySelectorAll('.flt').forEach(function(b) { b.classList.remove('active'); });
          btn.classList.add('active');
          activeFilter = btn.getAttribute('data-flt');
          render();
        });
      });

      document.getElementById('search-input').addEventListener('input', render);

      document.getElementById('btn-sync').addEventListener('click', async function() {
        var btn = document.getElementById('btn-sync');
        btn.textContent = '⏳ 正在通知 115...';
        try {
          await apiFetch('/api/v1/dashboard/refresh', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: '{}'
          });
          setTimeout(fetchDashboard, 900);
        } finally {
          setTimeout(function() { btn.textContent = '🔄 立即同步 115'; }, 1000);
        }
      });

      document.getElementById('btn-token').addEventListener('click', function() {
        var next = prompt('请输入中继 X-Relay-Token:', token);
        if (next !== null && next.trim()) {
          token = next.trim();
          localStorage.setItem('u115_ui_token', token);
          fetchDashboard();
        }
      });

      document.getElementById('task-list').addEventListener('click', async function(ev) {
        var target = ev.target;
        var retryId = target && target.getAttribute && target.getAttribute('data-retry');
        if (!retryId) return;
        target.disabled = true;
        target.textContent = '⏳ 重试中...';
        await apiFetch('/api/v1/tasks/' + encodeURIComponent(retryId) + '/retry', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: '{}'
        });
        setTimeout(fetchDashboard, 400);
      });

      window.__U115_DASHBOARD__ = {
        refresh: fetchDashboard,
        getData: function() { return latestData; },
        isAdminAuth: function() { return ADMIN_AUTH; }
      };

      fetchDashboard();
      if (!ADMIN_AUTH) {
        pollTimer = setInterval(fetchDashboard, 2500);
      }
    })();
  </script>
</body>
</html>
"""


def render_dashboard_html(default_token, admin_auth=False, exec_mode="worker_relay"):
    safe_token = "" if admin_auth else str(default_token or "")
    return (
        _DASHBOARD_HTML_TEMPLATE
        .replace("__TOKEN_JSON__", json.dumps(safe_token))
        .replace("__ADMIN_AUTH_JSON__", "true" if admin_auth else "false")
        .replace("__EXEC_MODE_JSON__", json.dumps(str(exec_mode or "worker_relay")))
    )
