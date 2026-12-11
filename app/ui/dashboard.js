(function () {
  'use strict';

  var boot = window.__U115_BOOT__ || {};
  var ADMIN_AUTH = Boolean(boot.adminAuth);
  var EXEC_MODE = String(boot.execMode || 'worker_relay');
  var token = localStorage.getItem('u115_ui_token') || String(boot.token || '');

  var activeTab = 'pushed';
  var activeFilter = 'all';
  var searchQuery = '';
  var currentPage = 1;
  var pageSize = 10;
  var latestData = null;
  var pollTimer = null;
  var qrPollTimer = null;
  var qrBlobUrl = '';
  var currentDirCid = '0';
  var currentDirName = '根目录';
  var lastTriggerEl = null;
  var lastTableSig = '';

  /* 1. 主题切换（遵循 HIG：视觉变化自明，不弹多余 Toast） */
  var rootEl = document.documentElement;
  var themeToggleBtn = document.getElementById('theme-toggle-btn');
  var themeToggleLabel = document.getElementById('theme-toggle-label');
  var savedTheme = localStorage.getItem('u115_ui_theme');
  if (savedTheme === 'dark' || savedTheme === 'light') {
    rootEl.setAttribute('data-theme', savedTheme);
  }

  function syncThemeLabel() {
    var isDark = rootEl.getAttribute('data-theme') === 'dark';
    themeToggleLabel.textContent = isDark ? '切换浅色模式' : '切换深色模式';
  }
  syncThemeLabel();

  themeToggleBtn.addEventListener('click', function () {
    var isDark = rootEl.getAttribute('data-theme') === 'dark';
    var next = isDark ? 'light' : 'dark';
    rootEl.setAttribute('data-theme', next);
    localStorage.setItem('u115_ui_theme', next);
    syncThemeLabel();
  });

  /* 2. 侧边栏折叠与移动端抽屉 */
  var sidebar = document.getElementById('sidebar');
  document.getElementById('collapse-sidebar-btn').addEventListener('click', function () {
    var collapsed = sidebar.getAttribute('data-collapsed') === 'true';
    sidebar.setAttribute('data-collapsed', String(!collapsed));
    hideTooltip();
  });

  document.getElementById('mobile-menu-btn').addEventListener('click', function () {
    var open = sidebar.getAttribute('data-mobile-open') === 'true';
    sidebar.setAttribute('data-mobile-open', String(!open));
  });

  /* 3. 全局单例 Toast 引擎（原地替换 + 脉动刷新，绝不堆叠） */
  var toastRegion = document.getElementById('toast-region');
  var activeToastTimer = null;

  function showToast(message, variant) {
    var tone = variant || 'success';
    if (activeToastTimer) {
      clearTimeout(activeToastTimer);
      activeToastTimer = null;
    }

    var badgeVariant = tone === 'info' ? 'accent' : tone;
    var badgeLabel = tone === 'destructive' ? '警告' : tone === 'warning' ? '提示' : tone === 'info' ? '信息' : '成功';
    var existing = toastRegion.firstElementChild;

    if (existing) {
      existing.setAttribute('data-variant', tone);
      existing.removeAttribute('data-updating');
      void existing.offsetWidth;
      existing.setAttribute('data-updating', 'true');
      var badge = existing.querySelector('.hig-badge');
      var textEl = existing.querySelector('.hig-toast-text');
      badge.setAttribute('data-variant', badgeVariant);
      badge.textContent = badgeLabel;
      textEl.textContent = message;
    } else {
      var toast = document.createElement('div');
      toast.className = 'hig-toast hig-glass';
      toast.setAttribute('data-variant', tone);

      var b = document.createElement('span');
      b.className = 'hig-badge';
      b.setAttribute('data-variant', badgeVariant);
      b.textContent = badgeLabel;

      var t = document.createElement('span');
      t.className = 'hig-toast-text';
      t.style.flex = '1';
      t.textContent = message;

      toast.appendChild(b);
      toast.appendChild(t);
      toastRegion.appendChild(toast);
    }

    activeToastTimer = setTimeout(function () {
      toastRegion.innerHTML = '';
      activeToastTimer = null;
    }, 3000);
  }

  /* 4. Zero-CLS 表单校验辅助 */
  function setFieldError(inputEl, msgEl, message) {
    if (inputEl) inputEl.setAttribute('aria-invalid', 'true');
    if (msgEl) {
      msgEl.setAttribute('data-error', 'true');
      msgEl.textContent = message;
    }
  }

  function clearFieldError(inputEl, msgEl) {
    if (inputEl) inputEl.removeAttribute('aria-invalid');
    if (msgEl) {
      msgEl.removeAttribute('data-error');
      msgEl.textContent = msgEl.getAttribute('data-default-hint') || '';
    }
  }

  /* 5. Modal 焦点陷阱与事件级背景滚动锁（严禁修改 html/body overflow） */
  function getFocusableElements(container) {
    return Array.prototype.slice.call(
      container.querySelectorAll(
        'button:not([disabled]), input:not([disabled]), select:not([disabled]), textarea:not([disabled]), a[href], [tabindex]:not([tabindex="-1"])'
      )
    ).filter(function (el) {
      return el.offsetParent !== null;
    });
  }

  function openDialog(backdropId, triggerEl) {
    var backdrop = document.getElementById(backdropId);
    if (!backdrop) return;
    lastTriggerEl = triggerEl || document.activeElement;
    backdrop.classList.remove('hidden');
    backdrop.setAttribute('data-state', 'open');
    backdrop.setAttribute('aria-hidden', 'false');

    if (backdropId === 'logout-modal') {
      document.getElementById('logout-cancel-btn').focus();
      return;
    }
    var focusables = getFocusableElements(backdrop);
    if (focusables.length > 0) focusables[0].focus();
  }

  function closeDialog(backdropId) {
    var backdrop = document.getElementById(backdropId);
    if (!backdrop) return;
    backdrop.setAttribute('data-state', 'closed');
    backdrop.setAttribute('aria-hidden', 'true');
    backdrop.classList.add('hidden');
    if (backdropId === 'qr-modal') stopQrPolling();
    if (lastTriggerEl && typeof lastTriggerEl.focus === 'function') {
      lastTriggerEl.focus();
    }
  }

  document.addEventListener('keydown', function (e) {
    var openBackdrop = document.querySelector('.hig-backdrop[data-state="open"]');
    if (e.key === 'Escape' && openBackdrop) {
      closeDialog(openBackdrop.id);
      return;
    }
    if (e.key === 'Tab' && openBackdrop) {
      var focusables = getFocusableElements(openBackdrop);
      if (!focusables.length) return;
      var first = focusables[0];
      var last = focusables[focusables.length - 1];
      if (e.shiftKey && document.activeElement === first) {
        e.preventDefault();
        last.focus();
      } else if (!e.shiftKey && document.activeElement === last) {
        e.preventDefault();
        first.focus();
      }
      return;
    }
    if (openBackdrop && ['PageUp', 'PageDown', 'Home', 'End', 'ArrowUp', 'ArrowDown', ' '].indexOf(e.key) !== -1) {
      var tag = e.target && e.target.tagName;
      var editable = tag === 'INPUT' || tag === 'TEXTAREA' || tag === 'SELECT';
      if (!editable && !(e.key === ' ' && tag === 'BUTTON')) {
        e.preventDefault();
      }
    }
  });

  function guardBackgroundScroll(e) {
    var openBackdrop = document.querySelector('.hig-backdrop[data-state="open"]');
    if (!openBackdrop) return;
    var scrollable = e.target && e.target.closest ? e.target.closest('.hig-dialog-body, .u115-dir-list, textarea') : null;
    if (!scrollable || !openBackdrop.contains(scrollable)) {
      e.preventDefault();
      return;
    }
    if (scrollable.scrollHeight <= scrollable.clientHeight) {
      e.preventDefault();
      return;
    }
    if (e.type === 'wheel') {
      var atTop = scrollable.scrollTop <= 0 && e.deltaY < 0;
      var atBottom = scrollable.scrollTop + scrollable.clientHeight >= scrollable.scrollHeight - 1 && e.deltaY > 0;
      if (atTop || atBottom) e.preventDefault();
    }
  }

  window.addEventListener('wheel', guardBackgroundScroll, { passive: false });
  window.addEventListener('touchmove', guardBackgroundScroll, { passive: false });

  /* 6. Tooltip 引擎（侧边栏折叠态与纯图标按钮） */
  var globalTooltip = document.getElementById('global-tooltip');
  var tooltipTimer = null;

  function showTooltipFor(target) {
    var text = target.getAttribute('data-tooltip');
    if (!text) return;
    if (target.classList.contains('hig-nav-item') && sidebar.getAttribute('data-collapsed') !== 'true') {
      return;
    }
    var rect = target.getBoundingClientRect();
    globalTooltip.textContent = text;
    globalTooltip.setAttribute('data-open', 'true');
    globalTooltip.setAttribute('aria-hidden', 'false');

    var tipW = globalTooltip.offsetWidth || 80;
    var tipH = globalTooltip.offsetHeight || 26;
    var top = rect.top - tipH - 8;
    var left = rect.left + rect.width / 2 - tipW / 2;

    if (target.classList.contains('hig-nav-item')) {
      top = rect.top + rect.height / 2 - tipH / 2;
      left = rect.right + 10;
    } else if (top < 8) {
      top = rect.bottom + 8;
    }
    if (left < 8) left = 8;
    if (left + tipW > window.innerWidth - 8) left = window.innerWidth - tipW - 8;

    globalTooltip.style.top = top + 'px';
    globalTooltip.style.left = left + 'px';
  }

  function hideTooltip() {
    if (tooltipTimer) {
      clearTimeout(tooltipTimer);
      tooltipTimer = null;
    }
    globalTooltip.removeAttribute('data-open');
    globalTooltip.setAttribute('aria-hidden', 'true');
  }

  document.addEventListener('mouseover', function (e) {
    var target = e.target && e.target.closest ? e.target.closest('[data-tooltip]') : null;
    if (!target) return;
    hideTooltip();
    tooltipTimer = setTimeout(function () { showTooltipFor(target); }, 150);
  });
  document.addEventListener('mouseout', function (e) {
    if (e.target && e.target.closest && e.target.closest('[data-tooltip]')) hideTooltip();
  });
  document.addEventListener('focusin', function (e) {
    var target = e.target && e.target.closest ? e.target.closest('[data-tooltip]') : null;
    if (target) showTooltipFor(target);
  });
  document.addEventListener('focusout', hideTooltip);

  /* 7. API 与门禁逻辑 */
  function apiFetch(path, opts) {
    opts = opts || {};
    opts.headers = Object.assign({}, opts.headers || {}, { 'X-Relay-Token': token });
    return fetch(path, opts);
  }

  function showGate(msg) {
    if (pollTimer) {
      clearInterval(pollTimer);
      pollTimer = null;
    }
    document.getElementById('main-app').classList.add('hidden');
    document.getElementById('auth-gate').classList.remove('hidden');
    var gateInput = document.getElementById('gate-token-input');
    var gateMsg = document.getElementById('gate-err');
    if (msg) {
      setFieldError(gateInput, gateMsg, msg);
    } else {
      clearFieldError(gateInput, gateMsg);
    }
    if (gateInput) gateInput.focus();
  }

  function hideGate() {
    document.getElementById('auth-gate').classList.add('hidden');
    document.getElementById('main-app').classList.remove('hidden');
    if (!pollTimer) {
      pollTimer = setInterval(fetchDashboard, 2500);
    }
  }

  /* 8. 格式化与表格/Option A 分页渲染 */
  function fmtBytes(n) {
    var v = Number(n || 0);
    if (!v || v <= 0) return '--';
    var units = ['B', 'KB', 'MB', 'GB', 'TB'];
    var idx = 0;
    while (v >= 1024 && idx < units.length - 1) {
      v /= 1024;
      idx += 1;
    }
    return v.toFixed(idx === 0 ? 0 : 2) + ' ' + units[idx];
  }

  function fmtRate(n) {
    var v = Number(n || 0);
    if (!v || v <= 0) return '--';
    return fmtBytes(v) + '/s';
  }

  function fmtTime(ms) {
    if (!ms) return '--';
    var d = new Date(ms);
    var pad = function (x) { return x < 10 ? '0' + x : '' + x; };
    return pad(d.getHours()) + ':' + pad(d.getMinutes()) + ':' + pad(d.getSeconds());
  }

  function esc(s) {
    return String(s || '')
      .replace(/&/g, '&amp;')
      .replace(/</g, '&lt;')
      .replace(/>/g, '&gt;')
      .replace(/"/g, '&quot;');
  }

  function badgeVariantForStage(stage) {
    if (stage === 'done') return 'success';
    if (stage === 'downloading' || stage === 'queued') return 'accent';
    if (stage === 'waiting') return 'warning';
    if (stage === 'failed') return 'destructive';
    return 'neutral';
  }

  function matchesFilter(stage) {
    if (activeFilter === 'all') return true;
    if (activeFilter === 'active') return stage === 'downloading' || stage === 'waiting' || stage === 'queued';
    return stage === activeFilter;
  }

  function buildPageList(current, total) {
    if (total <= 7) {
      var arr = [];
      for (var i = 1; i <= total; i += 1) arr.push(i);
      return arr;
    }
    var pages = [1];
    var left = Math.max(2, current - 1);
    var right = Math.min(total - 1, current + 1);
    if (left > 2) pages.push('ellipsis');
    for (var p = left; p <= right; p += 1) pages.push(p);
    if (right < total - 1) pages.push('ellipsis');
    pages.push(total);
    return pages;
  }

  function renderPagination(totalCount) {
    var totalPages = Math.max(1, Math.ceil(totalCount / pageSize));
    if (currentPage > totalPages) currentPage = totalPages;
    document.getElementById('pagination-total').textContent = '共 ' + totalCount + ' 条记录';

    var pagesEl = document.getElementById('pagination-pages');
    pagesEl.innerHTML = '';

    var prevBtn = document.createElement('button');
    prevBtn.type = 'button';
    prevBtn.className = 'hig-page-btn';
    prevBtn.textContent = '‹';
    prevBtn.disabled = currentPage <= 1;
    prevBtn.setAttribute('aria-label', '上一页');
    prevBtn.addEventListener('click', function () {
      currentPage -= 1;
      render();
    });
    pagesEl.appendChild(prevBtn);

    buildPageList(currentPage, totalPages).forEach(function (item) {
      if (item === 'ellipsis') {
        var span = document.createElement('span');
        span.className = 'hig-page-ellipsis';
        span.textContent = '···';
        span.setAttribute('aria-hidden', 'true');
        pagesEl.appendChild(span);
        return;
      }
      var btn = document.createElement('button');
      btn.type = 'button';
      btn.className = 'hig-page-btn';
      btn.textContent = String(item);
      if (item === currentPage) btn.setAttribute('aria-current', 'page');
      btn.addEventListener('click', function () {
        currentPage = item;
        render();
      });
      pagesEl.appendChild(btn);
    });

    var nextBtn = document.createElement('button');
    nextBtn.type = 'button';
    nextBtn.className = 'hig-page-btn';
    nextBtn.textContent = '›';
    nextBtn.disabled = currentPage >= totalPages;
    nextBtn.setAttribute('aria-label', '下一页');
    nextBtn.addEventListener('click', function () {
      currentPage += 1;
      render();
    });
    pagesEl.appendChild(nextBtn);
  }

  function renderVpsControls(d) {
    var isDirect = (d.execMode || EXEC_MODE) === 'direct_115' || Boolean(d.vps);
    var vps = d.vps || {};
    var btnQr = document.getElementById('btn-qr');
    var btnDir = document.getElementById('btn-dir');
    var btnLogout = document.getElementById('btn-logout');
    var navQr = document.getElementById('nav-qr');
    var navDir = document.getElementById('nav-dir');
    var haltBanner = document.getElementById('halt-banner');

    if (!isDirect) {
      btnQr.classList.add('hidden');
      btnDir.classList.add('hidden');
      btnLogout.classList.add('hidden');
      navQr.classList.add('hidden');
      navDir.classList.add('hidden');
      haltBanner.classList.add('hidden');
      return;
    }

    btnQr.classList.remove('hidden');
    navQr.classList.remove('hidden');
    btnQr.textContent = vps.loggedIn ? ('换绑扫码 (' + (vps.appSlot || 'tv') + ')') : '扫码授权 (tv)';
    if (vps.loggedIn) {
      btnDir.classList.remove('hidden');
      navDir.classList.remove('hidden');
      btnLogout.classList.remove('hidden');
      var dirTitle = vps.defaultWpPathName || (vps.defaultWpPathId ? ('CID:' + vps.defaultWpPathId) : '根目录');
      btnDir.textContent = '默认目录: ' + dirTitle;
    } else {
      btnDir.classList.add('hidden');
      navDir.classList.add('hidden');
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
    var d = latestData;
    if (!d) return;

    var badge = document.getElementById('worker-badge');
    var wtxt = document.getElementById('worker-txt');
    var isDirect = (d.execMode || EXEC_MODE) === 'direct_115' || Boolean(d.vps);
    if (isDirect && d.vps) {
      if (d.vps.haltedReason) {
        badge.setAttribute('data-variant', 'destructive');
        wtxt.textContent = 'VPS 风控熔断 (' + d.vps.haltedReason + ')';
      } else if (d.vps.loggedIn && d.vps.workerAlive === false) {
        badge.setAttribute('data-variant', 'destructive');
        wtxt.textContent = 'VPS 后台工作线程离线';
      } else if (d.vps.loggedIn) {
        badge.setAttribute('data-variant', 'success');
        wtxt.textContent = 'VPS 云端直连在线 (' + (d.vps.appSlot || 'tv') + (d.vps.uid ? ' · ' + d.vps.uid : '') + ')';
      } else {
        badge.setAttribute('data-variant', 'warning');
        wtxt.textContent = 'VPS 待扫码授权';
      }
    } else {
      badge.setAttribute('data-variant', d.workerOnline ? 'success' : 'destructive');
      wtxt.textContent = d.workerOnline ? ('115 浏览器在线 (' + d.workerCount + ')') : '115 浏览器未打开';
    }
    renderVpsControls(d);

    var list = activeTab === 'pushed' ? (d.pushedTasks || []) : (d.cloudTasks || []);
    var cDown = 0;
    var cWait = 0;
    var cDone = 0;
    var cFail = 0;
    list.forEach(function (item) {
      var st = item.stage || 'waiting';
      if (st === 'downloading') cDown += 1;
      else if (st === 'waiting' || st === 'queued') cWait += 1;
      else if (st === 'done') cDone += 1;
      else if (st === 'failed') cFail += 1;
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
        : (isDirect ? '尚未同步 (授权后按需同步)' : '尚未同步 (请确认 115 浏览器已打开 115.com)')
    );

    var kw = searchQuery.trim().toLowerCase();
    var hasFilter = Boolean(kw) || activeFilter !== 'all';
    document.getElementById('btn-clear-filter').disabled = !hasFilter;

    var filtered = list.filter(function (item) {
      if (!matchesFilter(item.stage)) return false;
      if (!kw) return true;
      return String(item.name || '').toLowerCase().indexOf(kw) !== -1 ||
        String(item.infoHash || '').toLowerCase().indexOf(kw) !== -1 ||
        String(item.statusText || '').toLowerCase().indexOf(kw) !== -1 ||
        String(item.failReason || '').toLowerCase().indexOf(kw) !== -1;
    });

    var totalPages = Math.max(1, Math.ceil(filtered.length / pageSize));
    if (currentPage > totalPages) currentPage = totalPages;
    var start = (currentPage - 1) * pageSize;
    var pageItems = filtered.slice(start, start + pageSize);

    var tableSig = JSON.stringify({
      tab: activeTab,
      flt: activeFilter,
      kw: kw,
      page: currentPage,
      size: pageSize,
      totalAll: list.length,
      totalFiltered: filtered.length,
      items: pageItems
    });
    if (tableSig === lastTableSig) {
      return;
    }
    lastTableSig = tableSig;

    renderPagination(filtered.length);
    var tbody = document.getElementById('task-tbody');

    if (!list.length) {
      tbody.innerHTML = '<tr><td colspan="7"><div class="u115-empty-state">暂无任务记录；推送磁力或打开 115 云下载后将自动同步</div></td></tr>';
      return;
    }
    if (!filtered.length) {
      tbody.innerHTML = '<tr><td colspan="7"><div class="u115-empty-state"><span>未找到符合当前筛选条件的任务</span><button type="button" class="hig-btn" data-variant="secondary" data-size="sm" id="empty-clear-btn">清空筛选条件</button></div></td></tr>';
      var emptyClear = document.getElementById('empty-clear-btn');
      if (emptyClear) {
        emptyClear.addEventListener('click', resetFilters);
      }
      return;
    }

    tbody.innerHTML = pageItems.map(function (item) {
      var pct = Math.max(0, Math.min(100, Number(item.percent || 0)));
      var pctText = pct.toFixed(pct === 100 || pct === 0 ? 0 : 1) + '%';
      var subText = item.failReason ? ('原因: ' + item.failReason) : (item.infoHash || item.message || '--');
      var actionsHtml = '<div class="hig-actions">';
      if (item.openDirUrl) {
        actionsHtml += '<a class="hig-btn" data-variant="ghost" data-size="sm" href="' + esc(item.openDirUrl) + '" target="_blank" rel="noreferrer">打开目录</a>';
      }
      if (item.taskId && item.stage === 'failed') {
        actionsHtml += '<button type="button" class="hig-btn" data-variant="secondary" data-size="sm" data-retry="' + esc(item.taskId) + '">重试推送</button>';
      }
      actionsHtml += '</div>';

      return '<tr>' +
        '<td class="hig-col-ellipsis">' +
          '<div class="hig-col-ellipsis"><strong>' + esc(item.name || item.infoHash || '未命名任务') + '</strong></div>' +
          '<div class="u115-row-sub"' + (item.failReason ? ' data-error="true"' : '') + ' title="' + esc(subText) + '">' + esc(subText) + '</div>' +
        '</td>' +
        '<td><span class="hig-badge" data-variant="' + esc(badgeVariantForStage(item.stage)) + '">' + esc(item.statusText || '处理中') + '</span></td>' +
        '<td class="hig-col-num">' +
          '<div class="u115-progress-cell">' +
            '<div class="u115-progress-track"><div class="u115-progress-fill" data-stage="' + esc(item.stage) + '" style="width:' + pct + '%"></div></div>' +
            '<span class="hig-tabular-nums">' + esc(pctText) + '</span>' +
          '</div>' +
        '</td>' +
        '<td class="hig-col-num">' + esc(fmtBytes(item.size)) + '</td>' +
        '<td class="hig-col-num">' + esc(fmtRate(item.rateDownload)) + '</td>' +
        '<td class="hig-col-num">' + esc(fmtTime(item.updatedAt)) + '</td>' +
        '<td>' + actionsHtml + '</td>' +
      '</tr>';
    }).join('');
  }

  function resetFilters() {
    searchQuery = '';
    activeFilter = 'all';
    currentPage = 1;
    document.getElementById('search-input').value = '';
    document.getElementById('status-filter').value = 'all';
    render();
  }

  function switchTab(nextTab) {
    activeTab = nextTab;
    currentPage = 1;
    document.querySelectorAll('.hig-tabs-segmented .tab').forEach(function (btn) {
      var isCur = btn.getAttribute('data-tab') === activeTab;
      btn.setAttribute('aria-selected', String(isCur));
      btn.classList.toggle('active', isCur);
    });
    document.querySelectorAll('[data-nav-tab]').forEach(function (nav) {
      if (nav.getAttribute('data-nav-tab') === activeTab) {
        nav.setAttribute('aria-current', 'page');
      } else {
        nav.removeAttribute('aria-current');
      }
    });
    render();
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
          document.getElementById('worker-badge').setAttribute('data-variant', 'destructive');
          document.getElementById('worker-txt').textContent = 'Token 验证未通过';
        }
        return false;
      }
      var data = await res.json();
      if (data && data.ok) {
        latestData = data;
        hideGate();
        render();
        return true;
      }
    } catch (e) {
      document.getElementById('worker-badge').setAttribute('data-variant', 'destructive');
      document.getElementById('worker-txt').textContent = '中继服务未连接';
    }
    return false;
  }

  /* 9. 登录门禁交互 */
  async function tryGateLogin() {
    var inputEl = document.getElementById('gate-token-input');
    var msgEl = document.getElementById('gate-err');
    var btn = document.getElementById('gate-login-btn');
    var val = (inputEl.value || '').trim();
    if (!val) {
      setFieldError(inputEl, msgEl, '请输入有效的 X-Relay-Token');
      inputEl.focus();
      return;
    }
    btn.setAttribute('aria-busy', 'true');
    token = val;
    localStorage.setItem('u115_ui_token', token);
    var ok = await fetchDashboard();
    btn.removeAttribute('aria-busy');
    if (!ok) {
      localStorage.removeItem('u115_ui_token');
    }
  }

  document.getElementById('gate-login-btn').addEventListener('click', tryGateLogin);
  document.getElementById('gate-token-input').addEventListener('input', function () {
    var gateInput = document.getElementById('gate-token-input');
    if (gateInput.getAttribute('aria-invalid') === 'true') {
      clearFieldError(gateInput, document.getElementById('gate-err'));
    }
  });
  document.getElementById('gate-token-input').addEventListener('keydown', function (ev) {
    if (ev.key === 'Enter') tryGateLogin();
  });

  /* 10. 扫码与 Cookie 导入交互 */
  function stopQrPolling() {
    if (qrPollTimer) {
      clearInterval(qrPollTimer);
      qrPollTimer = null;
    }
  }

  async function startQrFlow() {
    stopQrPolling();
    var slot = document.getElementById('qr-slot').value || 'tv';
    var imgEl = document.getElementById('qr-img');
    var statusEl = document.getElementById('qr-status');
    imgEl.classList.add('hidden');
    statusEl.textContent = '正在向 115 申请独立席位二维码...';
    try {
      var res = await apiFetch('/api/v1/115/qr/start?app=' + encodeURIComponent(slot));
      var data = await res.json();
      if (!data.ok) {
        statusEl.textContent = data.message || '获取二维码失败';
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
      qrPollTimer = setInterval(async function () {
        try {
          var pr = await apiFetch('/api/v1/115/qr/poll?uid=' + encodeURIComponent(data.uid));
          var pd = await pr.json();
          if (!pd.ok) {
            statusEl.textContent = pd.message || '轮询出错';
            stopQrPolling();
            return;
          }
          if (pd.loggedIn || pd.status === 2) {
            stopQrPolling();
            closeDialog('qr-modal');
            showToast('115 独立席位授权成功', 'success');
            fetchDashboard();
          } else if (pd.status === 1) {
            statusEl.textContent = '已扫码，请在手机端点击「确认登录」...';
          } else if (pd.status === -1 || pd.status === -2) {
            stopQrPolling();
            statusEl.textContent = '二维码已过期或已取消，请点击「刷新二维码」';
          }
        } catch (e) {}
      }, 1800);
    } catch (err) {
      statusEl.textContent = '请求失败: ' + err;
    }
  }

  function openQrModal(trigger) {
    clearFieldError(document.getElementById('cookie-import-input'), document.getElementById('cookie-import-status'));
    openDialog('qr-modal', trigger);
    startQrFlow();
  }

  document.getElementById('btn-qr').addEventListener('click', function (e) { openQrModal(e.currentTarget); });
  document.getElementById('nav-qr').addEventListener('click', function (e) {
    sidebar.removeAttribute('data-mobile-open');
    openQrModal(e.currentTarget);
  });
  document.getElementById('btn-halt-qr').addEventListener('click', function (e) { openQrModal(e.currentTarget); });
  document.getElementById('qr-refresh').addEventListener('click', startQrFlow);
  document.getElementById('qr-close').addEventListener('click', function () { closeDialog('qr-modal'); });
  document.getElementById('qr-cancel-btn').addEventListener('click', function () { closeDialog('qr-modal'); });

  document.getElementById('cookie-import-input').addEventListener('input', function () {
    var el = document.getElementById('cookie-import-input');
    if (el.getAttribute('aria-invalid') === 'true') {
      clearFieldError(el, document.getElementById('cookie-import-status'));
    }
  });

  document.getElementById('cookie-import-btn').addEventListener('click', async function () {
    var btn = document.getElementById('cookie-import-btn');
    var inputEl = document.getElementById('cookie-import-input');
    var statusEl = document.getElementById('cookie-import-status');
    var raw = (inputEl.value || '').trim();
    var slot = document.getElementById('qr-slot').value || 'tv';
    if (!raw) {
      setFieldError(inputEl, statusEl, '请先粘贴 Cookie 字符串或 JSON');
      inputEl.focus();
      return;
    }
    btn.setAttribute('aria-busy', 'true');
    try {
      var res = await apiFetch('/api/v1/115/import_cookies', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ cookieString: raw, appSlot: slot })
      });
      var data = await res.json();
      if (!res.ok || !data.ok) {
        setFieldError(inputEl, statusEl, data.message || '导入 Cookie 失败');
        return;
      }
      inputEl.value = '';
      clearFieldError(inputEl, statusEl);
      closeDialog('qr-modal');
      showToast('已导入 ' + ((data.statusInfo && data.statusInfo.appSlot) || slot) + ' 席位 Cookie', 'success');
      fetchDashboard();
    } catch (err) {
      setFieldError(inputEl, statusEl, '请求异常: ' + err);
    } finally {
      btn.removeAttribute('aria-busy');
    }
  });

  /* 11. 默认目录弹窗交互 */
  async function loadDirs(cid, fallbackName) {
    var box = document.getElementById('dir-list');
    box.innerHTML = '<div class="u115-empty-state">正在读取目录...</div>';
    try {
      var res = await apiFetch('/api/v1/115/dirs?cid=' + encodeURIComponent(cid || '0'));
      var data = await res.json();
      if (!data.ok) {
        box.innerHTML = '<div class="u115-empty-state">' + esc(data.message || '加载目录失败，可在下方手动输入 CID') + '</div>';
        return;
      }
      currentDirCid = data.cid || '0';
      var crumbs = Array.isArray(data.path) && data.path.length ? data.path : [{ cid: '0', name: '根目录' }];
      currentDirName = crumbs[crumbs.length - 1].name || fallbackName || '根目录';
      document.getElementById('dir-current-label').textContent = '当前路径: ' + currentDirName + ' (' + currentDirCid + ')';

      var crumbsEl = document.getElementById('dir-crumbs');
      crumbsEl.innerHTML = crumbs.map(function (c, idx) {
        return (idx > 0 ? '<span class="hig-caption">/</span>' : '') +
          '<button type="button" class="hig-btn" data-variant="ghost" data-size="sm" data-cid="' + esc(c.cid) + '" data-name="' + esc(c.name) + '">' + esc(c.name) + '</button>';
      }).join('');

      var dirs = data.dirs || [];
      if (!dirs.length) {
        box.innerHTML = '<div class="u115-empty-state">该目录下无子文件夹</div>';
        return;
      }
      box.innerHTML = dirs.map(function (d) {
        return '<button type="button" class="u115-dir-item" data-cid="' + esc(d.cid) + '" data-name="' + esc(d.name) + '">' +
          '<span class="hig-col-ellipsis">' + esc(d.name) + '</span>' +
          '<span class="hig-caption hig-mono">CID: ' + esc(d.cid) + ' ›</span>' +
        '</button>';
      }).join('');
    } catch (err) {
      box.innerHTML = '<div class="u115-empty-state">请求异常: ' + esc(err) + '</div>';
    }
  }

  function openDirModal(trigger) {
    clearFieldError(document.getElementById('dir-manual-cid'), document.getElementById('dir-manual-status'));
    openDialog('dir-modal', trigger);
    loadDirs('0', '根目录');
  }

  document.getElementById('btn-dir').addEventListener('click', function (e) { openDirModal(e.currentTarget); });
  document.getElementById('nav-dir').addEventListener('click', function (e) {
    sidebar.removeAttribute('data-mobile-open');
    openDirModal(e.currentTarget);
  });
  document.getElementById('dir-close').addEventListener('click', function () { closeDialog('dir-modal'); });
  document.getElementById('dir-cancel-btn').addEventListener('click', function () { closeDialog('dir-modal'); });

  document.getElementById('dir-crumbs').addEventListener('click', function (ev) {
    var btn = ev.target && ev.target.closest('[data-cid]');
    if (btn) loadDirs(btn.getAttribute('data-cid'), btn.getAttribute('data-name'));
  });
  document.getElementById('dir-list').addEventListener('click', function (ev) {
    var item = ev.target && ev.target.closest('[data-cid]');
    if (item) loadDirs(item.getAttribute('data-cid'), item.getAttribute('data-name'));
  });

  document.getElementById('dir-save-btn').addEventListener('click', async function () {
    var btn = document.getElementById('dir-save-btn');
    btn.setAttribute('aria-busy', 'true');
    try {
      await apiFetch('/api/v1/115/default_dir', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ wpPathId: currentDirCid, wpPathName: currentDirName })
      });
      closeDialog('dir-modal');
      showToast('默认保存目录已更新为 ' + currentDirName, 'success');
      fetchDashboard();
    } finally {
      btn.removeAttribute('aria-busy');
    }
  });

  document.getElementById('dir-manual-cid').addEventListener('input', function () {
    var cidInput = document.getElementById('dir-manual-cid');
    if (cidInput.getAttribute('aria-invalid') === 'true') {
      clearFieldError(cidInput, document.getElementById('dir-manual-status'));
    }
  });

  document.getElementById('dir-manual-save-btn').addEventListener('click', async function () {
    var btn = document.getElementById('dir-manual-save-btn');
    var cidInput = document.getElementById('dir-manual-cid');
    var nameInput = document.getElementById('dir-manual-name');
    var msgEl = document.getElementById('dir-manual-status');
    var cid = (cidInput.value || '').trim();
    var name = (nameInput.value || '').trim();
    if (!cid) {
      setFieldError(cidInput, msgEl, '请输入目录 CID（根目录为 0）');
      cidInput.focus();
      return;
    }
    btn.setAttribute('aria-busy', 'true');
    try {
      var res = await apiFetch('/api/v1/115/default_dir', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ wpPathId: cid, wpPathName: name || ('CID:' + cid) })
      });
      var data = await res.json();
      if (!res.ok || !data.ok) {
        setFieldError(cidInput, msgEl, data.message || '保存目录失败');
        return;
      }
      clearFieldError(cidInput, msgEl);
      closeDialog('dir-modal');
      showToast('已保存默认目录 ' + (name || ('CID:' + cid)), 'success');
      fetchDashboard();
    } catch (err) {
      setFieldError(cidInput, msgEl, '请求异常: ' + err);
    } finally {
      btn.removeAttribute('aria-busy');
    }
  });

  /* 12. 退出 115（Plan B 危险确认弹窗）与解除熔断 */
  document.getElementById('btn-logout').addEventListener('click', function (e) {
    openDialog('logout-modal', e.currentTarget);
  });
  document.getElementById('logout-close').addEventListener('click', function () { closeDialog('logout-modal'); });
  document.getElementById('logout-cancel-btn').addEventListener('click', function () { closeDialog('logout-modal'); });
  document.getElementById('logout-confirm-btn').addEventListener('click', async function () {
    var btn = document.getElementById('logout-confirm-btn');
    btn.setAttribute('aria-busy', 'true');
    try {
      await apiFetch('/api/v1/115/logout', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: '{}'
      });
      closeDialog('logout-modal');
      showToast('已退出 115 席位授权', 'info');
      fetchDashboard();
    } finally {
      btn.removeAttribute('aria-busy');
    }
  });

  document.getElementById('btn-reset-halt').addEventListener('click', async function () {
    var btn = document.getElementById('btn-reset-halt');
    btn.setAttribute('aria-busy', 'true');
    try {
      await apiFetch('/api/v1/115/reset_halt', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: '{}'
      });
      showToast('已解除风控熔断锁定', 'info');
      fetchDashboard();
    } finally {
      btn.removeAttribute('aria-busy');
    }
  });

  /* 13. 更新密钥弹窗（替代 window.prompt） */
  document.getElementById('btn-token').addEventListener('click', function (e) {
    var inputEl = document.getElementById('token-modal-input');
    inputEl.value = token || '';
    clearFieldError(inputEl, document.getElementById('token-modal-msg'));
    openDialog('token-modal', e.currentTarget);
  });
  document.getElementById('token-close').addEventListener('click', function () { closeDialog('token-modal'); });
  document.getElementById('token-cancel-btn').addEventListener('click', function () { closeDialog('token-modal'); });
  document.getElementById('token-modal-input').addEventListener('input', function () {
    var el = document.getElementById('token-modal-input');
    if (el.getAttribute('aria-invalid') === 'true') {
      clearFieldError(el, document.getElementById('token-modal-msg'));
    }
  });
  document.getElementById('token-save-btn').addEventListener('click', async function () {
    var inputEl = document.getElementById('token-modal-input');
    var msgEl = document.getElementById('token-modal-msg');
    var val = (inputEl.value || '').trim();
    if (!val) {
      setFieldError(inputEl, msgEl, '请输入有效的 X-Relay-Token');
      inputEl.focus();
      return;
    }
    token = val;
    localStorage.setItem('u115_ui_token', token);
    closeDialog('token-modal');
    var ok = await fetchDashboard();
    if (ok) showToast('访问密钥已更新', 'success');
  });

  /* 14. Tab / Filter / Search / Pagination / Sync / Retry */
  document.querySelectorAll('.hig-tabs-segmented .tab').forEach(function (btn) {
    btn.addEventListener('click', function () {
      switchTab(btn.getAttribute('data-tab'));
    });
  });
  document.querySelectorAll('[data-nav-tab]').forEach(function (btn) {
    btn.addEventListener('click', function () {
      sidebar.removeAttribute('data-mobile-open');
      switchTab(btn.getAttribute('data-nav-tab'));
    });
  });

  document.getElementById('status-filter').addEventListener('change', function (e) {
    activeFilter = e.target.value || 'all';
    currentPage = 1;
    render();
  });
  document.getElementById('search-input').addEventListener('input', function (e) {
    searchQuery = e.target.value || '';
    currentPage = 1;
    render();
  });
  document.getElementById('btn-clear-filter').addEventListener('click', resetFilters);
  document.getElementById('page-size-select').addEventListener('change', function (e) {
    pageSize = Number(e.target.value || 10);
    currentPage = 1;
    render();
  });

  document.getElementById('btn-sync').addEventListener('click', async function () {
    var btn = document.getElementById('btn-sync');
    btn.setAttribute('aria-busy', 'true');
    try {
      await apiFetch('/api/v1/dashboard/refresh', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: '{}'
      });
      setTimeout(fetchDashboard, 900);
      showToast('已向 115 发起云端同步', 'info');
    } finally {
      setTimeout(function () {
        btn.removeAttribute('aria-busy');
      }, 900);
    }
  });

  document.getElementById('task-tbody').addEventListener('click', async function (ev) {
    var target = ev.target;
    var retryId = target && target.getAttribute && target.getAttribute('data-retry');
    if (!retryId) return;
    target.setAttribute('aria-busy', 'true');
    try {
      await apiFetch('/api/v1/tasks/' + encodeURIComponent(retryId) + '/retry', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: '{}'
      });
      showToast('已重新排队提交任务', 'info');
      setTimeout(fetchDashboard, 400);
    } finally {
      target.removeAttribute('aria-busy');
    }
  });

  window.__U115_DASHBOARD__ = {
    refresh: fetchDashboard,
    getData: function () { return latestData; },
    isAdminAuth: function () { return ADMIN_AUTH; }
  };

  fetchDashboard();
  if (!ADMIN_AUTH) {
    pollTimer = setInterval(fetchDashboard, 2500);
  }
})();

