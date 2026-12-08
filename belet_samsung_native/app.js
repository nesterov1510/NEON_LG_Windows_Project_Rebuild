/*
 * Belet Samsung client — interface and player.
 *
 * Features: SMS/QR sign-in, home rows (header, continue watching, tops), category catalogue
 * with paging, search, title details with seasons and episodes, favourites, profile,
 * network diagnostics, and an HLS player with resume/progress reporting.
 *
 * The UI is keyboard/remote driven: every interactive element carries `.focusable` and the
 * spatial navigation below moves focus. No mouse is required anywhere.
 *
 * ES5 only (older Tizen engines). See api.js for the network contract and its sources.
 */
(function () {
  'use strict';

  var Belet = window.Belet;
  var doc = document;

  var KEYS = {
    OK: 13,
    LEFT: 37,
    UP: 38,
    RIGHT: 39,
    DOWN: 40,
    PLAY: 415,
    PAUSE: 19,
    PLAY_PAUSE: 179,
    STOP: 413,
    REWIND: 412,
    FORWARD: 417,
    BACK: 10009,
    ESC: 27,
    BACK_ALT: 461,
    RED: 403,
    GREEN: 404,
    YELLOW: 405,
    BLUE: 406
  };

  var SCREENS = ['boot', 'login', 'home', 'browse', 'search', 'detail', 'player', 'profile', 'about'];

  var state = {
    screen: 'boot',
    previous: 'home',
    bootDone: false,
    bootTimer: null,
    bootSession: null,
    clockSynced: true,
    clockSyncTimer: null,
    bypassFallbackReady: false,
    homeLoaded: false,
    homeGen: 0,
    homeRetryTimer: null,
    home: { groups: [], hero: null, items: [] },
    categories: [],
    categoriesLoaded: false,
    browse: { mode: 'category', id: null, title: '', items: [], offset: 0, loading: false, done: false },
    search: { text: '', items: [], page: 1, loading: false, done: false, gen: 0 },
    kbLang: 'ru',
    detail: { movie: null, seasons: [], seasonId: null, episodes: [], loadingEpisodes: false },
    player: {
      movie: null, movieId: null, seasonId: null, episodeId: null, title: '', subtitle: '',
      sources: [], sourceIndex: 0, startAt: 0, reported: 0, timer: null, osdTimer: null,
      active: false, ending: false, duration: 0, audioPreferenceApplied: false, subtitlePreferenceApplied: false,
      subtitleCues: {}, embeddedCaptionTracks: [], embeddedCaptionTrack: '',
      webOSFrameRecoveryTimer: null, webOSFrameRecoveryAttempted: false
    },
    login: {
      phone: '', code: '', tempToken: '', methods: [], methodIndex: 0,
      busy: false, generation: 0, loggingOut: false, otpTimer: null, otpFallback: false
    },
    qr: { generation: 0, timer: null, code: null },
    profileRetryTimer: null,
    toastTimer: null,
    backArmed: false,
    playbackInfo: 'плеер ещё не запускался',
    input: null,
    dialogActions: [],
    mainFocus: null
  };

  /* ── tiny DOM helpers ─────────────────────────────────────────────── */

  function $(id) { return doc.getElementById(id); }

  function el(tag, className, text) {
    var node = doc.createElement(tag);
    if (className) node.className = className;
    if (text !== undefined && text !== null) node.textContent = String(text);
    return node;
  }

  function clear(node) {
    var imgs, i;
    if (node && node.querySelectorAll) {
      try {
        imgs = node.querySelectorAll('img');
        for (i = 0; i < imgs.length; i += 1) {
          imgs[i]._beletImgGen = (imgs[i]._beletImgGen || 0) + 1;
          if (imgs[i]._beletRetryTimer) {
            clearTimeout(imgs[i]._beletRetryTimer);
            imgs[i]._beletRetryTimer = null;
          }
        }
      } catch (e) {}
    }
    while (node && node.firstChild) node.removeChild(node.firstChild);
  }

  function on(node, event, handler) {
    if (node && node.addEventListener) node.addEventListener(event, handler, false);
  }

  function hasClass(node, name) { return !!(node && node.classList && node.classList.contains(name)); }

  function setHidden(node, hidden) {
    if (!node) return;
    if (hidden) node.classList.add('hidden');
    else node.classList.remove('hidden');
  }

  function closest(node, selector) {
    while (node && node !== doc.body) {
      if (node.matches && node.matches(selector)) return node;
      node = node.parentNode;
    }
    return null;
  }

  function isVisible(node) {
    return !!(node && (node.offsetWidth || node.offsetHeight || node.getClientRects().length));
  }

  function pad2(n) { return (n < 10 ? '0' : '') + n; }

  function formatTime(seconds) {
    seconds = Math.max(0, Math.floor(seconds || 0));
    var h = Math.floor(seconds / 3600);
    var m = Math.floor((seconds % 3600) / 60);
    var s = seconds % 60;
    return h ? h + ':' + pad2(m) + ':' + pad2(s) : pad2(m) + ':' + pad2(s);
  }

  function parseDuration(value) {
    var parts;
    if (typeof value === 'number') return value;
    if (typeof value !== 'string' || !value) return 0;
    if (/^\d+(\.\d+)?$/.test(value)) return Math.round(parseFloat(value));
    parts = value.split(':');
    if (parts.length === 2) return (parseInt(parts[0], 10) || 0) * 60 + (parseInt(parts[1], 10) || 0);
    if (parts.length === 3) {
      return (parseInt(parts[0], 10) || 0) * 3600 + (parseInt(parts[1], 10) || 0) * 60 + (parseInt(parts[2], 10) || 0);
    }
    return 0;
  }

  /* Duration arrives either as seconds (number) or as an already formatted string. */
  function durationText(value) {
    var seconds;
    if (typeof value === 'string' && value.indexOf(':') >= 0) return value;
    seconds = parseDuration(value);
    if (!seconds) return '';
    if (seconds >= 3600) {
      var hours = Math.floor(seconds / 3600);
      var minutes = Math.round((seconds % 3600) / 60);
      return hours + ' ч' + (minutes ? ' ' + minutes + ' мин' : '');
    }
    return Math.max(1, Math.round(seconds / 60)) + ' мин';
  }

  /* Genres come back as [{id, name}], but plain strings show up in some payloads. */
  function genreNames(list) {
    if (!Array.isArray(list)) return '';
    return list.map(function (genre) {
      if (!genre) return '';
      return typeof genre === 'string' ? genre : (genre.name || '');
    }).filter(function (name) { return !!name; }).join(' · ');
  }

  function maskPhone(phone) {
    var digits = String(phone || '').replace(/\D/g, '');
    if (digits.length < 6) return 'Аккаунт Belet';
    return '+' + digits.slice(0, 3) + ' ••• ' + digits.slice(-4);
  }

  /* ── toasts, dialogs, overlays ────────────────────────────────────── */

  function toast(text, ms) {
    var node = $('toast');
    node.textContent = text;
    setHidden(node, false);
    if (state.toastTimer) clearTimeout(state.toastTimer);
    state.toastTimer = setTimeout(function () {
      setHidden(node, true);
      state.toastTimer = null;
    }, ms || 3200);
  }

  function dialog(title, text, actions, selectedIndex) {
    var actionsHost = $('dialogActions');
    var buttons;
    var target;
    clear(actionsHost);
    state.dialogActions = actions || [];
    $('dialogTitle').textContent = title || '';
    $('dialogText').textContent = text || '';
    state.dialogActions.forEach(function (action, index) {
      var button = el('button', 'focusable ' + (action.primary ? 'primary' : 'ghost'), action.label);
      button.onclick = function () { chooseDialog(index); };
      actionsHost.appendChild(button);
    });
    setHidden($('dialog'), false);
    if (typeof selectedIndex === 'number' && selectedIndex >= 0) {
      buttons = focusables($('dialog'));
      target = buttons[selectedIndex];
      if (target) {
        target.focus();
        reveal(target);
      } else focusFirst($('dialog'));
    } else focusFirst($('dialog'));
  }

  function closeDialog() {
    setHidden($('dialog'), true);
    var previous = document.activeElement;
    var returnTo = state.mainFocus;
    if (returnTo && isVisible(returnTo)) returnTo.focus();
    else if (previous) previous.blur();
  }

  function chooseDialog(index) {
    var action = state.dialogActions[index];
    closeDialog();
    if (action && action.onSelect) action.onSelect();
  }

  function activateDialogSelection() {
    var buttons = $('dialogActions').querySelectorAll('.focusable');
    var active = doc.activeElement;
    var index = -1;
    var i;
    for (i = 0; i < buttons.length; i += 1) {
      if (buttons[i] === active) { index = i; break; }
    }
    if (index < 0 && buttons.length) {
      index = 0;
      buttons[index].focus();
    }
    if (index >= 0) chooseDialog(index);
    else closeDialog();
    return true;
  }

  function openDialogRoot() {
    return hasClass($('dialog'), 'hidden') ? null : $('dialog');
  }

  /* Generic input overlay: numeric pad or full keyboard. */
  var NUM_KEYS = ['1', '2', '3', '4', '5', '6', '7', '8', '9', 'delete', '0', 'ok'];
  var NUM_IP_KEYS = ['1', '2', '3', '4', '5', '6', '7', '8', '9', '.', '0', 'ok'];
  var KB_ROWS_RU = ['йцукенгшщзхъ', 'фывапролджэ', 'ячсмитьбю', '1234567890-'];
  var KB_ROWS_EN = ['qwertyuiop', 'asdfghjkl', 'zxcvbnm', '1234567890-'];

  function renderKeyboardRows(keysHost, focusLangAfter) {
    var rows = state.kbLang === 'en' ? KB_ROWS_EN : KB_ROWS_RU;
    clear(keysHost);
    rows.forEach(function (row, idx) {
      var rowNode = el('div', 'kb-row');
      row.split('').forEach(function (char) {
        var button;
        if (char === ' ') return;
        button = el('button', 'key focusable', char.toUpperCase());
        button.onclick = (function (value) {
          return function () { inputAppend(value); };
        }(char));
        rowNode.appendChild(button);
      });
      if (idx === 2) {
        var space = el('button', 'key space focusable', 'пробел');
        space.onclick = function () { inputAppend(' '); };
        rowNode.appendChild(space);
        var lang = el('button', 'key lang focusable', state.kbLang === 'en' ? 'АБВ' : 'ABC');
        lang.setAttribute('data-kb-lang', '1');
        lang.onclick = function () {
          state.kbLang = state.kbLang === 'en' ? 'ru' : 'en';
          renderKeyboardRows(keysHost, true);
        };
        rowNode.appendChild(lang);
      }
      keysHost.appendChild(rowNode);
    });
    if (focusLangAfter) {
      var langBtn = keysHost.querySelector('[data-kb-lang="1"]');
      if (langBtn) langBtn.focus();
    }
  }

  function inputOverlay(kind, options) {
    var isNum = kind === 'num';
    var host = isNum ? $('numpad') : $('keyboard');
    var keysHost = isNum ? $('numpadKeys') : $('keyboardKeys');
    var padKeys = options.allowDot ? NUM_IP_KEYS : NUM_KEYS;
    state.input = {
      kind: kind,
      value: options.value || '',
      maxLength: options.maxLength || (isNum ? 15 : 40),
      onDone: options.onDone,
      onCancel: options.onCancel
    };
    $(isNum ? 'numpadTitle' : 'keyboardTitle').textContent = options.title || '';
    clear(keysHost);
    if (isNum) {
      padKeys.forEach(function (key) {
        var button;
        if (key === 'delete') button = el('button', 'key focusable', '⌫');
        else if (key === 'ok') button = el('button', 'key focusable', 'OK');
        else button = el('button', 'key focusable', key);
        button.onclick = function () {
          if (key === 'delete') inputDelete();
          else if (key === 'ok') inputDone();
          else inputAppend(key);
        };
        keysHost.appendChild(button);
      });
    } else {
      renderKeyboardRows(keysHost, false);
    }
    setHidden(host, false);
    inputRender();
    var firstEnabled = keysHost.querySelector('.focusable');
    if (firstEnabled) firstEnabled.focus();
  }

  function inputRender() {
    var input = state.input;
    var node = $(input.kind === 'num' ? 'numpadValue' : 'keyboardValue');
    node.textContent = input.value || (input.kind === 'num' ? '—' : 'Введите запрос');
    node.className = 'pad-value' + (input.value ? '' : ' muted');
  }

  function inputAppend(char) {
    var input = state.input;
    if (!input) return;
    if (input.value.length >= input.maxLength) return;
    input.value += char;
    inputRender();
  }

  function inputDelete() {
    if (!state.input) return;
    state.input.value = state.input.value.slice(0, -1);
    inputRender();
  }

  function inputClear() {
    if (!state.input) return;
    state.input.value = '';
    inputRender();
  }

  function inputDone() {
    var input = state.input;
    if (!input) return;
    if (!input.value) {
      toast(input.kind === 'num' ? 'Введите данные' : 'Введите запрос');
      return;
    }
    var value = input.value;
    var done = input.onDone;
    state.input = null;
    setHidden($('numpad'), true);
    setHidden($('keyboard'), true);
    if (done) done(value);
  }

  function closeInput() {
    var input = state.input;
    if (!input) return;
    state.input = null;
    setHidden($('numpad'), true);
    setHidden($('keyboard'), true);
    if (input.onCancel) input.onCancel();
    else if (state.mainFocus && isVisible(state.mainFocus)) state.mainFocus.focus();
  }

  function activeOverlay() {
    if (!hasClass($('dialog'), 'hidden')) return $('dialog');
    if (!hasClass($('numpad'), 'hidden')) return $('numpad');
    if (!hasClass($('keyboard'), 'hidden')) return $('keyboard');
    return null;
  }

  /* ── focus and spatial navigation ─────────────────────────────────── */

  function focusFirst(root) {
    var list = focusables(root);
    if (list.length) {
      list[0].focus();
      reveal(list[0]);
      return list[0];
    }
    return null;
  }

  function focusables(root) {
    var nodes = (root || doc).querySelectorAll('.focusable');
    var out = [];
    var i;
    for (i = 0; i < nodes.length; i += 1) {
      if (!nodes[i].disabled && isVisible(nodes[i])) out.push(nodes[i]);
    }
    return out;
  }

  function navigationRoot() {
    var overlay = activeOverlay();
    if (overlay) return overlay;
    return doc;
  }

  function currentScreen() {
    return doc.querySelector('.screen:not(.hidden)') || doc;
  }

  function focusScreen() {
    return focusFirst(currentScreen());
  }

  function reveal(node) {
    var track = closest(node, '.row-track');
    var scroller = closest(node, '#home, #browse, #search, .detail-scroll, #profile, #about, .pad-card');
    var rect, host, margin;
    if (track) {
      rect = node.getBoundingClientRect();
      host = track.getBoundingClientRect();
      if (rect.left < host.left + 56) track.scrollLeft -= (host.left + 56 - rect.left);
      else if (rect.right > host.right - 56) track.scrollLeft += (rect.right - (host.right - 56));
    }
    if (scroller) {
      rect = node.getBoundingClientRect();
      host = scroller.getBoundingClientRect();
      margin = 150;
      if (rect.top < host.top + margin) scroller.scrollTop -= (host.top + margin - rect.top);
      else if (rect.bottom > host.bottom - 70) scroller.scrollTop += (rect.bottom - (host.bottom - 70));
    }
    try {
      if (!track && node.scrollIntoView) node.scrollIntoView(false);
    } catch (e) {}
  }

  function move(direction) {
    var root = navigationRoot();
    var items = focusables(root);
    var current = doc.activeElement;
    var rect, i, best, bestScore, candidate, r, dx, dy, primary, secondary, score;
    if (!items.length) return false;
    if (!current || items.indexOf(current) === -1) {
      current = items[0];
      current.focus();
      reveal(current);
      return true;
    }
    rect = current.getBoundingClientRect();
    best = null;
    bestScore = Infinity;
    for (i = 0; i < items.length; i += 1) {
      candidate = items[i];
      if (candidate === current) continue;
      r = candidate.getBoundingClientRect();
      dx = (r.left + r.width / 2) - (rect.left + rect.width / 2);
      dy = (r.top + r.height / 2) - (rect.top + rect.height / 2);
      if (direction === 'left' && dx > -4) continue;
      if (direction === 'right' && dx < 4) continue;
      if (direction === 'up' && dy > -4) continue;
      if (direction === 'down' && dy < 4) continue;
      primary = (direction === 'left' || direction === 'right') ? Math.abs(dx) : Math.abs(dy);
      secondary = (direction === 'left' || direction === 'right') ? Math.abs(dy) : Math.abs(dx);
      score = primary + secondary * 2.6;
      if (score < bestScore) { bestScore = score; best = candidate; }
    }
    if (!best) return false;
    best.focus();
    reveal(best);
    return true;
  }

  /* ── screens ──────────────────────────────────────────────────────── */

  function screen(name) {
    var i;
    for (i = 0; i < SCREENS.length; i += 1) setHidden($(SCREENS[i]), SCREENS[i] !== name);
    state.screen = name;
    setHidden($('topbar'), name === 'boot' || name === 'login' || name === 'player');
    $('nav').querySelectorAll('.nav-item').forEach(function (item) {
      item.classList.toggle('active', item.getAttribute('data-nav') === name);
    });
    if (name === 'home' || name === 'browse' || name === 'search' || name === 'profile') {
      state.previous = name;
    }
  }

  function readTizenClock() {
    try {
      if (window.tizen && window.tizen.time && window.tizen.time.getCurrentDateTime) {
        return window.tizen.time.getCurrentDateTime();
      }
    } catch (e) {}
    return null;
  }

  function formatDateObj(d) {
    if (!d) return '';
    return pad2(d.getDate()) + '.' + pad2(d.getMonth() + 1) + '.' + d.getFullYear() + ' ' +
      pad2(d.getHours()) + ':' + pad2(d.getMinutes());
  }

  function readBypassMode() {
    var metas, i, name, content;
    try {
      metas = doc && doc.querySelectorAll ? doc.querySelectorAll('meta') : [];
      for (i = 0; i < metas.length; i += 1) {
        name = metas[i] && metas[i].getAttribute ? metas[i].getAttribute('name') : '';
        if (name === 'neon-bypass-mode') {
          content = String(metas[i].getAttribute('content') || '').replace(/^\s+|\s+$/g, '').toLowerCase();
          if (content === 'always' || content === 'off') return content;
        }
      }
    } catch (e) {}
    return 'auto';
  }

  function isBypassModeForced() {
    return readBypassMode() === 'always';
  }

  function isBypassModeDisabled() {
    return readBypassMode() === 'off';
  }

  function isClockInvalid() {
    return new Date().getFullYear() < 2026;
  }

  function shouldUseBypass() {
    if (isBypassModeDisabled()) return false;
    return isClockInvalid() || isBypassModeForced() || !!clockProxyState.keepForMedia;
  }

  function isClockBypassed() {
    return !!(window.Belet && Belet.clockProxy && Belet.clockProxy());
  }

  function isClockBlockingHttps() {
    if (isBypassModeDisabled()) return false;
    if (isClockBypassed()) return false;
    if (isClockInvalid()) return true;
    if (isBypassModeForced()) return !state.bypassFallbackReady;
    return false;
  }

  function clockDateText() {
    return formatDateObj(new Date());
  }

  var CLOCK_PROXY_PORT = 18767;
  var CLOCK_PROXY_SVC = 'BeletFilm1.ClockProxy';
  var WRT_INLINE_CODE = "import { Service } from 'wrt:service'; window.__neonWrtService = Service; window.dispatchEvent(new Event('neon-wrt-ready'));";
  var clockProxyState = {
    launched: false,
    probing: false,
    wrtTried: false,
    tvIp: '',
    base: '',
    diag: 'не требуется',
    launchDiag: '',
    serverOffsetMs: 0,
    serverSynced: false,
    watchTicks: 0,
    keepForMedia: false,
    lastMediaProbe: 0
  };
  // Media-only bridge state: images may go through the TV-local proxy while the API
  // keeps using direct HTTPS (the "no bypass" install on TVs with a sane clock).
  var mediaProxyState = {
    probing: false,
    base: '',
    diag: 'не требуется',
    lastProbe: 0
  };

  function canProbeAnyClockBridge() {
    return hasTizenServiceApi();
  }

  function hasTizenServiceApi() {
    return !!(window.tizen && (window.tizen.application || window.tizen.ApplicationControl));
  }

  function tizenPlatformMajor() {
    try {
      if (window.tizen && window.tizen.systeminfo && window.tizen.systeminfo.getCapability) {
        return parseInt(window.tizen.systeminfo.getCapability('http://tizen.org/feature/platform.version'), 10) || 0;
      }
    } catch (e) {}
    return 0;
  }

  function probeTvIp() {
    var props, i;
    try {
      if (window.webapis && window.webapis.network && window.webapis.network.getIp) {
        var wip = window.webapis.network.getIp();
        if (wip && typeof wip === 'string' && wip !== '0.0.0.0' && wip.indexOf('127.') !== 0) {
          clockProxyState.tvIp = wip.replace(/^\s+|\s+$/g, '');
        }
      }
    } catch (e) {}
    try {
      if (window.tizen && window.tizen.systeminfo && window.tizen.systeminfo.getPropertyValue) {
        props = ['ETHERNET_NETWORK', 'WIFI_NETWORK', 'NETWORK'];
        for (i = 0; i < props.length; i += 1) {
          try {
            window.tizen.systeminfo.getPropertyValue(props[i], function (val) {
              var ip = val && (val.ipAddress || val.ip);
              if (ip && ip !== '0.0.0.0' && String(ip).indexOf('127.') !== 0) {
                clockProxyState.tvIp = String(ip).replace(/^\s+|\s+$/g, '');
              }
            }, function () {});
          } catch (e) {}
        }
      }
    } catch (e) {}
  }

  function getClockProxyCandidates(opts) {
    var raw = [];
    var out = [];
    var i;
    if (hasTizenServiceApi()) {
      raw.push('http://127.0.0.1:' + CLOCK_PROXY_PORT);
      raw.push('http://localhost:' + CLOCK_PROXY_PORT);
      if (clockProxyState.tvIp && (!opts || opts.includeTvIp !== false)) {
        raw.push('http://' + clockProxyState.tvIp + ':' + CLOCK_PROXY_PORT);
      }
    }
    for (i = 0; i < raw.length; i += 1) {
      if (out.indexOf(raw[i]) < 0) out.push(raw[i]);
    }
    return out;
  }

  function withWrtService(cb) {
    var done = false;
    var s;
    var sFile;
    function finish() {
      if (done) return;
      done = true;
      cb();
    }
    if (tizenPlatformMajor() < 9 || window.__neonWrtService || clockProxyState.wrtTried) {
      cb();
      return;
    }
    clockProxyState.wrtTried = true;
    try {
      on(window, 'neon-wrt-ready', function () {
        if (!done) {
          finish();
          return;
        }
        if (shouldUseBypass() && !isClockBypassed() && typeof window.__neonWrtService === 'function') {
          try {
            var lateP = new window.__neonWrtService(CLOCK_PROXY_SVC).start();
            if (lateP && typeof lateP.then === 'function') {
              lateP.then(
                function () { clockProxyState.launchDiag = 'wrt_late_ok'; },
                function () {}
              );
            }
          } catch (e) {}
        }
      });
    } catch (e) {}
    setTimeout(function () {
      if (done || window.__neonWrtService) return;
      try {
        if (doc && doc.createElement && (doc.head || doc.body)) {
          sFile = doc.createElement('script');
          sFile.type = 'module';
          sFile.src = 'wrt-service.js';
          sFile.onerror = function () {};
          (doc.head || doc.body).appendChild(sFile);
        }
      } catch (e) {}
    }, 150);
    setTimeout(finish, 450);
    try {
      if (doc && doc.createElement && (doc.head || doc.body)) {
        s = doc.createElement('script');
        s.type = 'module';
        s.text = WRT_INLINE_CODE;
        s.onerror = function () {};
        (doc.head || doc.body).appendChild(s);
        return;
      }
    } catch (e) {}
    finish();
  }

  function launchClockProxyLegacy() {
    var AppCtrl;
    if (!hasTizenServiceApi()) {
      clockProxyState.launchDiag = 'no_tizen_app';
      return;
    }
    AppCtrl = window.tizen.ApplicationControl || (window.tizen.application && window.tizen.application.ApplicationControl);
    if (AppCtrl && window.tizen.application && window.tizen.application.launchAppControl) {
      try {
        window.tizen.application.launchAppControl(
          new AppCtrl('http://tizen.org/appcontrol/operation/service'),
          CLOCK_PROXY_SVC,
          function () { clockProxyState.launchDiag = 'appctl_ok'; },
          function (err) {
            clockProxyState.launchDiag = 'appctl_err_' + ((err && (err.name || err.message)) || 'fail');
            try {
              if (window.tizen.application.launch) {
                window.tizen.application.launch(
                  CLOCK_PROXY_SVC,
                  function () { clockProxyState.launchDiag = 'launch_ok'; },
                  function (e2) { clockProxyState.launchDiag = 'launch_err_' + ((e2 && (e2.name || e2.message)) || 'fail'); }
                );
              }
            } catch (e) {}
          }
        );
        return;
      } catch (e) { clockProxyState.launchDiag = 'appctl_exc'; }
    }
    try {
      if (window.tizen.application && window.tizen.application.launch) {
        window.tizen.application.launch(
          CLOCK_PROXY_SVC,
          function () { clockProxyState.launchDiag = 'launch_ok'; },
          function (e3) { clockProxyState.launchDiag = 'launch_err_' + ((e3 && (e3.name || e3.message)) || 'fail'); }
        );
      }
    } catch (e) { clockProxyState.launchDiag = 'launch_exc'; }
  }

  function launchClockProxyService(forceRetry, mediaOnly) {
    if (!hasTizenServiceApi()) return;
    if (!mediaOnly && !shouldUseBypass()) return;
    if (clockProxyState.launched && !forceRetry) return;
    clockProxyState.launched = true;
    if (!mediaOnly) clockProxyState.diag = 'запуск локального прокси…';
    probeTvIp();
    withWrtService(function () {
      var WrtSvc = window.__neonWrtService;
      if (typeof WrtSvc === 'function') {
        try {
          var p = new WrtSvc(CLOCK_PROXY_SVC).start();
          if (p && typeof p.then === 'function') {
            p.then(
              function () {
                clockProxyState.launchDiag = 'wrt_ok';
                if (forceRetry && !isClockBypassed()) launchClockProxyLegacy();
              },
              function (e) {
                clockProxyState.launchDiag = 'wrt_err_' + ((e && (e.message || e.name)) || 'fail');
                launchClockProxyLegacy();
              }
            );
          } else {
            clockProxyState.launchDiag = 'wrt_sync';
            if (forceRetry && !isClockBypassed()) launchClockProxyLegacy();
          }
          return;
        } catch (e) {
          clockProxyState.launchDiag = 'wrt_exc';
        }
      }
      launchClockProxyLegacy();
    });
  }

  function pingClockProxyCandidate(baseUrl, cb) {
    var xhr = new XMLHttpRequest();
    var done = false;
    var isLoopback = baseUrl.indexOf('127.0.0.1') >= 0 || baseUrl.indexOf('localhost') >= 0;
    function finish(ok, data) {
      if (done) return;
      done = true;
      cb(ok, data || null);
    }
    try {
      xhr.open('GET', baseUrl + '/__ping', true);
      xhr.timeout = isLoopback ? 350 : 600;
      xhr.onreadystatechange = function () {
        var parsed;
        if (xhr.readyState !== 4) return;
        if (xhr.status === 200) {
          try { parsed = JSON.parse(xhr.responseText); } catch (e) { parsed = null; }
          if (parsed && parsed.ok) return finish(true, parsed);
        }
        finish(false, null);
      };
      xhr.onerror = function () { finish(false, null); };
      xhr.ontimeout = function () { finish(false, null); };
      xhr.send();
    } catch (e) {
      finish(false, null);
    }
  }

  function probeClockProxy(callback, options) {
    var doneCb = typeof callback === 'function' ? callback : function () {};
    var opts = options || {};
    var candidates;
    var index = 0;
    if (!shouldUseBypass()) {
      if (window.Belet && Belet.setClockProxy) Belet.setClockProxy('');
      clockProxyState.base = '';
      clockProxyState.diag = isBypassModeDisabled()
        ? 'отключён (режим без обхода)'
        : 'не требуется (часы ТВ в норме)';
      doneCb(false);
      return;
    }
    if (!canProbeAnyClockBridge()) {
      clockProxyState.diag = 'локальный сервис недоступен';
      doneCb(false);
      return;
    }
    if (clockProxyState.probing) {
      doneCb(isClockBypassed());
      return;
    }
    if (hasTizenServiceApi()) {
      launchClockProxyService(!!opts.forceLaunch);
      probeTvIp();
    }
    clockProxyState.probing = true;
    candidates = getClockProxyCandidates(opts);
    function tryNext() {
      var candidate;
      if (index >= candidates.length) {
        clockProxyState.probing = false;
        clockProxyState.diag = 'не отвечает' +
          (clockProxyState.launchDiag ? ' (' + clockProxyState.launchDiag + ')' : '');
        doneCb(false);
        return;
      }
      candidate = candidates[index];
      index += 1;
      pingClockProxyCandidate(candidate, function (ok, data) {
        var wasBypassed = isClockBypassed();
        if (!ok) return tryNext();
        clockProxyState.probing = false;
        clockProxyState.base = candidate;
        clockProxyState.diag = 'активен (' + candidate + ')';
        if (window.Belet && Belet.setClockProxy) Belet.setClockProxy(candidate);
        if (data && data.serverTimeMs && data.serverTimeMs >= 1704067200000) {
          clockProxyState.serverOffsetMs = data.serverTimeMs - Date.now();
          clockProxyState.serverSynced = true;
        }
        tickClock();
        doneCb(true, !wasBypassed);
      });
    }
    tryNext();
  }

  function isBeletMediaUrl(rawUrl) {
    return /^https?:\/\/(?:[^\/]+\.)?(?:belet\.me|belet\.tm|beletapis\.com)(?:\/|:|$)/i.test(String(rawUrl || ''));
  }

  // Images are plain <img> requests: they cannot carry the headers a CDN may demand and
  // they cannot fall back to another scheme on their own. Launch the TV-local proxy for
  // media only, so posters survive a rejected image-host certificate even in the
  // "no clock bypass" install where every API call stays direct.
  function ensureMediaProxy() {
    var now = Date.now();
    var candidates;
    var index = 0;
    if (!window.Belet || !Belet.setMediaProxy) return;
    if (Belet.mediaProxy && Belet.mediaProxy()) return;
    if (mediaProxyState.probing) return;
    if (mediaProxyState.lastProbe && now - mediaProxyState.lastProbe < 6000) return;
    mediaProxyState.lastProbe = now;
    if (!hasTizenServiceApi()) return;
    mediaProxyState.probing = true;
    mediaProxyState.diag = 'подключение…';
    launchClockProxyService(true, true);
    candidates = getClockProxyCandidates({});
    function next() {
      var candidate;
      if (index >= candidates.length) {
        mediaProxyState.probing = false;
        mediaProxyState.diag = 'локальный прокси не отвечает';
        return;
      }
      candidate = candidates[index];
      index += 1;
      pingClockProxyCandidate(candidate, function (ok) {
        if (!ok) return next();
        mediaProxyState.probing = false;
        mediaProxyState.base = candidate;
        mediaProxyState.diag = 'только картинки (' + candidate + ')';
        Belet.setMediaProxy(candidate);
        refreshVisibleImages();
      });
    }
    next();
  }

  function triggerImageProxyFallback(failedUrl) {
    var now;
    if (failedUrl && !isBeletMediaUrl(failedUrl)) return;
    if (isBypassModeDisabled()) {
      ensureMediaProxy();
      return;
    }
    if (isClockBypassed() || !canProbeAnyClockBridge()) return;
    now = Date.now();
    clockProxyState.keepForMedia = true;
    if (clockProxyState.probing || (clockProxyState.lastMediaProbe && now - clockProxyState.lastMediaProbe < 4000)) {
      return;
    }
    clockProxyState.lastMediaProbe = now;
    probeClockProxy(function (ok) {
      if (ok) {
        clockProxyState.keepForMedia = true;
        refreshVisibleImages();
      } else {
        scheduleClockWatch();
      }
    }, { forceLaunch: hasTizenServiceApi(), includeTvIp: true });
  }

  function clockHelpText() {
    var tz = readTizenClock();
    var tzValid = !!(tz && tz.getFullYear && tz.getFullYear() >= 2026);
    if (!isClockInvalid() && isBypassModeForced()) {
      return 'Выполняется подключение к серверам Belet…';
    }
    if (tzValid) {
      return 'В настройках ТВ время задано (' + formatDateObj(tz) + '), но системное время браузера осталось ' +
        clockDateText() + ' — из-за этого прямые HTTPS-запросы заблокированы. ' +
        'Для системной синхронизации: Настройки ТВ → Общие → Диспетчер системы → Время → Часы → «Авто».';
    }
    return 'Время на ТВ не настроено (' + clockDateText() + '). Проверьте настройку часов в меню ТВ или подождите подключения.';
  }

  var deviceRegistration = { state: 'не отправлена', model: '' };

  function registerDevice() {
    if (isClockBlockingHttps()) {
      deviceRegistration.state = 'ожидает обхода SSL (без прямых HTTPS)';
      scheduleClockWatch();
      return;
    }
    deviceRegistration.state = 'отправляется…';
    Belet.registerDevice(function (err) {
      deviceRegistration.model = Belet.model();
      if (err) {
        if (err.kind === 'network' && isClockBlockingHttps()) {
          deviceRegistration.state = 'ожидает синхронизации времени (HTTP 0)';
        } else if (err.kind === 'network') {
          deviceRegistration.state = 'нет ответа от сервера (HTTP 0)';
        } else {
          deviceRegistration.state = 'ошибка: ' + describeError(err);
        }
        return;
      }
      deviceRegistration.state = 'сервер принял регистрацию телевизора';
    });
  }

  function describeError(err) {
    if (!err) return 'Неизвестная ошибка.';
    if (err.kind === 'network') {
      if (isClockBlockingHttps()) return clockHelpText();
      return 'Нет ответа от серверов Belet (HTTP 0). Проверьте подключение к сети и время на телевизоре. ' +
        'Если сеть работает, встроенный браузер ТВ мог заблокировать запрос политикой CORS.';
    }
    if (err.kind === 'auth') return 'Сессия истекла. Войдите в аккаунт снова.';
    if (err.kind === 'payment') return 'Belet сообщает, что для этого фильма нужна подписка или оплата (HTTP 402). Проверьте условия в аккаунте.';
    if (err.kind === 'blocked') return 'Belet отклонил запрос (HTTP 403). Возможно, ограничение аккаунта или региона.';
    if (err.kind === 'missing') return 'Сервис не нашёл запрошенные данные (HTTP 404).';
    if (err.kind === 'format') return 'Сервис вернул неожиданный ответ. Возможно, изменилась версия API.';
    if (err.kind === 'empty') return 'Сервис не предоставил видеопоток для этого фильма.';
    return 'Сервис Belet ответил ошибкой' + (err.http ? ' HTTP ' + err.http : '') + (err.message ? ': ' + err.message : '.');
  }

  function networkConnectionType() {
    try {
      if (window.webapis && window.webapis.network && window.webapis.network.getActiveConnectionType) {
        return window.webapis.network.getActiveConnectionType();
      }
    } catch (e) {}
    return null;
  }

  function isNetworkReady() {
    var connType = networkConnectionType();
    if (connType === 0) return false;
    if (typeof window.navigator !== 'undefined' && window.navigator.onLine === false) return false;
    return true;
  }

  function networkLabel() {
    var connType = networkConnectionType();
    if (connType === 0) return 'нет подключения (Tizen)';
    if (connType === 1) return 'Wi-Fi';
    if (connType === 2) return 'мобильная сеть';
    if (connType === 3) return 'Ethernet';
    if (typeof window.navigator !== 'undefined' && window.navigator.onLine === false) return 'офлайн';
    return 'подключена';
  }

  function clearClockSyncTimer() {
    if (state.clockSyncTimer) {
      clearTimeout(state.clockSyncTimer);
      state.clockSyncTimer = null;
    }
  }

  function scheduleClockWatch() {
    clearClockSyncTimer();
    if (!shouldUseBypass() || isClockBypassed()) {
      state.clockSynced = true;
      return;
    }
    state.clockSynced = false;
    state.clockSyncTimer = setTimeout(function () {
      state.clockSyncTimer = null;
      tickClock();
      if (!isClockBypassed() && shouldUseBypass()) {
        clockProxyState.watchTicks += 1;
        probeClockProxy(function (ok, newlyActivated) {
          if (ok && newlyActivated) {
            state.clockSynced = true;
            if (state.screen !== 'boot' && (!state.homeLoaded || state.screen === 'login')) {
              toast('Подключение к Belet установлено', 2200);
            }
            recoverNetworkScreens(true);
            return;
          }
          if (!isClockBypassed() && shouldUseBypass()) scheduleClockWatch();
        }, {
          forceLaunch: hasTizenServiceApi() && (clockProxyState.watchTicks % 2 === 0)
        });
      }
    }, 2000);
  }

  function clearBootTimer() {
    if (state.bootTimer) {
      clearTimeout(state.bootTimer);
      state.bootTimer = null;
    }
  }

  function clearHomeTimer() {
    if (state.homeRetryTimer) {
      clearTimeout(state.homeRetryTimer);
      state.homeRetryTimer = null;
    }
  }

  function clearProfileTimer() {
    if (state.profileRetryTimer) {
      clearTimeout(state.profileRetryTimer);
      state.profileRetryTimer = null;
    }
  }

  function clearOtpTimer() {
    if (state.login.otpTimer) {
      clearTimeout(state.login.otpTimer);
      state.login.otpTimer = null;
    }
  }

  function resetCatalogueState() {
    state.homeGen += 1;
    clearHomeTimer();
    clearProfileTimer();
    state.homeLoaded = false;
    state.home = { groups: [], hero: null, items: [] };
    state.categories = [];
    state.categoriesLoaded = false;
    state.browse = { mode: 'category', id: null, title: '', items: [], offset: 0, loading: false, done: false };
    state.search = { text: '', items: [], page: 1, loading: false, done: false, gen: (state.search.gen || 0) + 1 };
    state.detail = { movie: null, seasons: [], seasonId: null, episodes: [], loadingEpisodes: false };
    clear($('rows'));
    clear($('browseGrid'));
    clear($('searchGrid'));
  }

  function handleAuthError(err) {
    if (!err || err.kind !== 'auth') return false;
    if (state.login.loggingOut || state.screen === 'login') return true;
    resetCatalogueState();
    showLogin();
    toast('Сессия истекла — войдите снова', 4200);
    return true;
  }

  /* ── login ────────────────────────────────────────────────────────── */

  function focusLoginStep() {
    var target = $('phoneDisplay');
    if (!hasClass($('loginQr'), 'hidden')) target = $('qrRefresh');
    else if (!hasClass($('loginCode'), 'hidden')) target = $('codeDisplay');
    state.mainFocus = target;
    setTimeout(function () {
      if (state.screen === 'login' && !activeOverlay() && target && isVisible(target)) target.focus();
    }, 40);
  }

  function showLogin() {
    stopQr();
    clearOtpTimer();
    clearHomeTimer();
    clearProfileTimer();
    cancelPlayback(true);
    state.input = null;
    state.dialogActions = [];
    setHidden($('dialog'), true);
    setHidden($('numpad'), true);
    setHidden($('keyboard'), true);
    state.login.phone = '';
    state.login.code = '';
    state.login.tempToken = '';
    state.login.methods = [];
    state.login.methodIndex = 0;
    state.login.busy = false;
    state.login.otpFallback = false;
    state.login.generation += 1;
    screen('login');
    state.previous = 'login';
    state.mainFocus = $('phoneDisplay');
    $('loginPhone').classList.remove('hidden');
    $('loginCode').classList.add('hidden');
    $('loginQr').classList.add('hidden');
    $('loginTitle').textContent = 'Вход в Belet';
    $('loginHint').textContent = 'Введите номер телефона, привязанный к аккаунту Belet.';
    renderCodeValue();
    updatePhoneDisplay();
    loadOtpMethods(0);
    setTimeout(function () {
      if (state.screen === 'login' && !activeOverlay() && !hasClass($('loginPhone'), 'hidden')) {
        $('phoneDisplay').focus();
      }
    }, 40);
  }

  function updatePhoneDisplay() {
    var value = state.login.phone;
    var node = $('phoneValue');
    if (value) {
      node.textContent = '+' + value;
      node.classList.remove('placeholder');
    } else {
      node.textContent = 'Нажмите OK, чтобы ввести номер';
      node.classList.add('placeholder');
    }
    $('sendCode').disabled = !(value.length >= 8 && state.login.methods.length && !state.login.busy);
  }

  function fallbackOtpMethods() {
    return [{ name: 'SMS (резерв)', type: 2 }, { name: 'Звонок (резерв)', type: 1 }];
  }

  function loadOtpMethods(attempt) {
    var retryAttempt = typeof attempt === 'number' ? attempt : 0;
    var gen = state.login.generation;
    var select = $('methodValue');
    clearOtpTimer();
    state.login.otpFallback = false;
    if (isClockBlockingHttps()) {
      state.login.methods = fallbackOtpMethods();
      state.login.otpFallback = true;
      state.login.methodIndex = 0;
      select.textContent = state.login.methods[0].name;
      updatePhoneDisplay();
      scheduleClockWatch();
      return;
    }
    if (!state.login.methods.length) {
      select.textContent = retryAttempt ? 'Повторяем запрос…' : 'Загружаем способы…';
    }
    Belet.otpMethods(function (err, methods) {
      var isNetwork, maxRetries, delays, delay;
      if (gen !== state.login.generation || state.screen !== 'login') return;
      state.login.methods = [];
      if (err) {
        isNetwork = err.kind === 'network';
        maxRetries = isNetwork ? 3 : 1;
        delays = [1200, 2500, 5000];
        if (isClockBlockingHttps()) scheduleClockWatch();
        if (retryAttempt === 0 && !Belet.hasSession() && Belet.resetDevice) Belet.resetDevice();
        state.login.methods = fallbackOtpMethods();
        state.login.otpFallback = true;
        state.login.methodIndex = 0;
        select.textContent = state.login.methods[0].name;
        updatePhoneDisplay();
        if (retryAttempt < maxRetries) {
          delay = isNetwork ? delays[retryAttempt] : 900;
          state.login.otpTimer = setTimeout(function () {
            state.login.otpTimer = null;
            if (gen === state.login.generation && state.screen === 'login') loadOtpMethods(retryAttempt + 1);
          }, delay);
        }
        return;
      }
      methods.forEach(function (item) {
        if (item && typeof item.type === 'number') state.login.methods.push({ name: item.name || ('Способ ' + item.type), type: item.type });
      });
      if (!state.login.methods.length) state.login.methods = [{ name: 'SMS', type: 1 }];
      state.login.methodIndex = Math.min(state.login.methodIndex, state.login.methods.length - 1);
      select.textContent = state.login.methods[state.login.methodIndex].name;
      updatePhoneDisplay();
    });
  }

  function cycleMethod(step) {
    var methods = state.login.methods;
    if (!methods.length) return;
    state.login.methodIndex = (state.login.methodIndex + step + methods.length) % methods.length;
    $('methodValue').textContent = methods[state.login.methodIndex].name;
  }

  function editPhone() {
    inputOverlay('num', {
      title: 'Номер телефона',
      value: state.login.phone,
      maxLength: 15,
      onDone: function (value) {
        state.login.phone = value.replace(/\D/g, '');
        updatePhoneDisplay();
        if (state.login.phone.length < 8) toast('Введите номер с кодом страны, например 99312345678');
      }
    });
  }

  function editCode() {
    inputOverlay('num', {
      title: 'Код подтверждения',
      value: state.login.code,
      maxLength: 10,
      onDone: function (value) {
        state.login.code = value.replace(/\D/g, '');
        renderCodeValue();
        verifyCode();
      }
    });
  }

  function renderCodeValue() {
    var node = $('codeValue');
    if (state.login.code) {
      node.textContent = state.login.code;
      node.classList.remove('placeholder');
    } else {
      node.textContent = 'Нажмите OK, чтобы ввести код';
      node.classList.add('placeholder');
    }
  }

  function sendCode(silent) {
    var phone = state.login.phone;
    var method = state.login.methods[state.login.methodIndex];
    if (state.login.busy) return;
    if (!(phone.length >= 8 && phone.length <= 15)) {
      toast('Введите номер телефона с кодом страны');
      return;
    }
    if (!method) {
      toast('Способ получения кода недоступен. Проверьте сеть.');
      return;
    }
    if (isClockBlockingHttps()) {
      toast('Подключение к Belet — попробуйте через пару секунд.', 2500);
      scheduleClockWatch();
      if (canProbeAnyClockBridge()) {
        probeClockProxy(function (ok) {
          if (ok) {
            state.clockSynced = true;
            recoverNetworkScreens(true);
          }
        });
      }
      return;
    }
    state.login.busy = true;
    $('sendCode').disabled = true;
    if (!silent) toast('Запрашиваем код…', 1600);
    Belet.signIn(phone, method.type, function (err, data) {
      state.login.busy = false;
      updatePhoneDisplay();
      if (err) {
        if (err.http === 402) {
          dialog('Нужна подписка', describeError(err), [{ label: 'Понятно', primary: true }]);
        } else {
          dialog('Не удалось отправить код', describeError(err) + '\n\nПроверьте номер и способ получения кода.', [
            { label: 'Повторить', primary: true, onSelect: function () { sendCode(); } },
            { label: 'Закрыть' }
          ]);
        }
        return;
      }
      state.login.tempToken = data.token;
      state.login.code = '';
      renderCodeValue();
      $('loginTitle').textContent = 'Введите код';
      $('loginHint').textContent = 'Код отправлен на номер +' + phone + '. Введите его на телевизоре.';
      $('loginPhone').classList.add('hidden');
      $('loginCode').classList.remove('hidden');
      state.mainFocus = $('codeDisplay');
      $('codeDisplay').focus();
      toast('Код отправлен. Введите его на телевизоре.', 4000);
    });
  }

  function verifyCode() {
    if (state.login.busy) return;
    if (!state.login.tempToken) {
      toast('Сначала получите код');
      return;
    }
    if (state.login.code.length < 4) {
      toast('Введите код из сообщения');
      return;
    }
    state.login.busy = true;
    var code = state.login.code;
    Belet.checkCode(code, state.login.tempToken, function (err) {
      state.login.busy = false;
      if (err) {
        dialog('Код не принят', describeError(err), [
          { label: 'Ввести заново', primary: true, onSelect: function () { state.login.code = ''; renderCodeValue(); editCode(); } },
          { label: 'Закрыть' }
        ]);
        return;
      }
      state.login.tempToken = '';
      state.login.code = '';
      state.login.phone = '';
      registerDevice();
      $('loginTitle').textContent = 'Вход в Belet';
      $('loginHint').textContent = 'Введите номер телефона, привязанный к аккаунту Belet.';
      $('loginCode').classList.add('hidden');
      $('loginPhone').classList.remove('hidden');
      state.mainFocus = $('phoneDisplay');
      loadHome(true);
    });
  }

  function stopQr() {
    state.qr.generation += 1;
    if (state.qr.timer) {
      clearTimeout(state.qr.timer);
      state.qr.timer = null;
    }
    state.qr.code = null;
  }

  function startQr(attempt) {
    var retryAttempt = typeof attempt === 'number' ? attempt : 0;
    stopQr();
    clearOtpTimer();
    var generation = state.qr.generation;
    var started = Date.now();
    $('loginPhone').classList.add('hidden');
    $('loginCode').classList.add('hidden');
    $('loginQr').classList.remove('hidden');
    $('loginTitle').textContent = 'Вход по QR-коду';
    $('loginHint').textContent = 'Отсканируйте код телефоном — телевизор войдёт автоматически.';
    if (retryAttempt === 0) $('qrImage').removeAttribute('src');
    if (isClockBlockingHttps()) {
      $('qrStatus').textContent = canProbeAnyClockBridge()
        ? 'Подключение к серверам Belet…'
        : clockHelpText();
      state.mainFocus = $('qrRefresh');
      setTimeout(function () {
        if (state.screen === 'login' && !activeOverlay() && !hasClass($('loginQr'), 'hidden')) {
          $('qrRefresh').focus();
        }
      }, 30);
      scheduleClockWatch();
      return;
    }
    $('qrStatus').textContent = retryAttempt ? 'Повторяем запрос QR-кода…' : 'Получаем QR-код…';
    state.mainFocus = $('qrRefresh');
    setTimeout(function () {
      if (state.screen === 'login' && !activeOverlay() && !hasClass($('loginQr'), 'hidden')) {
        $('qrRefresh').focus();
      }
    }, 30);

    Belet.qrCode(function (err, data) {
      var code, isNetwork, maxRetries, delays, delay;
      if (generation !== state.qr.generation || state.screen !== 'login') return;
      if (err || !data) {
        isNetwork = !!(err && err.kind === 'network');
        maxRetries = isNetwork ? 3 : 1;
        delays = [1200, 2500, 5000];
        if (retryAttempt === 0 && !Belet.hasSession() && Belet.resetDevice) Belet.resetDevice();
        if (isClockBlockingHttps()) scheduleClockWatch();
        if (retryAttempt < maxRetries) {
          delay = isNetwork ? delays[retryAttempt] : 900;
          $('qrStatus').textContent = isNetwork
            ? (isClockBlockingHttps()
              ? 'Время ТВ сброшено (' + clockDateText() + ') — HTTPS блокируется. Повторяем запрос…'
              : 'Нет связи с сервером (HTTP 0). Повторяем запрос QR-кода…')
            : 'Повторяем запрос QR-кода…';
          state.qr.timer = setTimeout(function () {
            state.qr.timer = null;
            if (generation === state.qr.generation && state.screen === 'login') startQr(retryAttempt + 1);
          }, delay);
          return;
        }
        $('qrStatus').textContent = (isNetwork && isClockBlockingHttps())
          ? clockHelpText()
          : ('Не удалось получить QR-код' +
            (err && err.http ? ' (HTTP ' + err.http + ')' : (isNetwork ? ' (HTTP 0)' : '')) +
            '. Проверьте сеть и обновите.');
        return;
      }
      code = data.code;
      state.qr.code = code;
      $('qrImage').src = data.image;
      $('qrStatus').textContent = 'Ожидаем подтверждение на телефоне…';

      function poll() {
        if (generation !== state.qr.generation) return;
        if (Date.now() - started > 180000) {
          stopQr();
          $('qrStatus').textContent = 'Время ожидания истекло. Обновите QR-код.';
          return;
        }
        Belet.qrCheck(code, function (checkErr, checkData) {
          if (generation !== state.qr.generation) return;
          if (!checkErr && checkData && checkData.token) {
            Belet.acceptQrSession(checkData);
            stopQr();
            $('qrStatus').textContent = 'Вход выполнен.';
            registerDevice();
            loadHome(true);
            return;
          }
          if (checkErr && (checkErr.kind === 'pending' || checkErr.http === 400)) {
            state.qr.timer = setTimeout(poll, 3000);
            return;
          }
          var status = checkErr ? checkErr.http : 0;
          if (!status || status === 408 || status === 429 || status >= 500) {
            $('qrStatus').textContent = 'Проверка QR: HTTP ' + status + '. Повторяем запрос…';
            state.qr.timer = setTimeout(poll, 5000);
            return;
          }
          $('qrStatus').textContent = 'Не удалось проверить QR-код (HTTP ' + status + '). Обновите его или войдите по SMS.';
        });
      }
      state.qr.timer = setTimeout(poll, 2500);
    });
  }

  /* ── catalogue rendering ──────────────────────────────────────────── */

  var IMAGE_BASE = 'https://img.belet.me/';
  var BRAND_IMAGE = 'belet-logo.png';

  function extractImageValue(node, depth) {
    var keys;
    var i;
    var found;
    if (!node || depth > 4) return null;
    if (typeof node === 'string') return node;
    if (Array.isArray(node)) {
      for (i = 0; i < node.length; i += 1) {
        found = extractImageValue(node[i], depth + 1);
        if (found) return found;
      }
      return null;
    }
    if (typeof node !== 'object') return null;
    keys = [
      'url', 'src', 'link', 'path', 'file', 'filename', 'image', 'webp', 'png', 'jpg', 'jpeg',
      'high', 'large', 'original', 'full', 'default', 'standard', 'medium', 'small', 'low', 'thumb', 'thumbnail', 'preview', '2x', '1x'
    ];
    for (i = 0; i < keys.length; i += 1) {
      if (node[keys[i]] !== undefined && node[keys[i]] !== null) {
        found = extractImageValue(node[keys[i]], depth + 1);
        if (found) return found;
      }
    }
    keys = Object.keys(node);
    for (i = 0; i < keys.length; i += 1) {
      found = extractImageValue(node[keys[i]], depth + 1);
      if (found) return found;
    }
    return null;
  }

  function normalizeRawImageUrl(value) {
    var raw = (value && typeof value === 'object') ? extractImageValue(value, 0) : value;
    var url;
    if (typeof raw !== 'string') return null;
    url = raw.replace(/^\s+|\s+$/g, '').replace(/ /g, '%20');
    if (!url) return null;
    if (/^(https?:|data:|file:)/i.test(url)) return url;
    if (url.indexOf('//') === 0) return 'https:' + url;
    if (/^[a-z0-9.-]*belet\.[a-z]+\//i.test(url)) return 'https://' + url;
    return IMAGE_BASE + (url.charAt(0) === '/' ? url.slice(1) : url);
  }

  function imageUrl(value) {
    var resolved = normalizeRawImageUrl(value);
    if (!resolved) return null;
    if (window.Belet && /^https?:/i.test(resolved)) {
      if (Belet.mediaUrl) return Belet.mediaUrl(resolved);
      if (Belet.proxyUrl) return Belet.proxyUrl(resolved);
    }
    return resolved;
  }

  var MEDIA_HOST_RE = /(?:^|\.)(belet\.me|belet\.tm|beletapis\.com)$/i;
  var IMAGE_PROBE_URL = 'https://img.belet.me/avatars/belet_avatars.jpg';
  var posterStats = { loaded: 0, failed: 0, recovered: 0, lastHost: '' };

  function pageProtocol() {
    try {
      return String((doc && doc.location && doc.location.protocol) || '').toLowerCase();
    } catch (e) { return ''; }
  }

  /* Same picture over the opposite scheme. An https poster whose certificate the TV
   * rejects (or whose host demands a browser-only header we cannot send from <img>)
   * usually still loads over plain http, and the app itself is not an https origin. */
  function alternateSchemeUrl(url) {
    var m;
    var host;
    var s = typeof url === 'string' ? url : '';
    if (!s) return '';
    if (pageProtocol() === 'https:') return '';
    m = /^(https?):\/\/([^\/:?#]+)(:\d+)?(\/.*)?$/i.exec(s);
    if (!m) return '';
    host = m[2].toLowerCase();
    if (!MEDIA_HOST_RE.test(host)) return '';
    return (m[1].toLowerCase() === 'https' ? 'http' : 'https') + '://' + host + (m[3] || '') + (m[4] || '/');
  }

  /* Ordered list of URLs tried for one poster: every API candidate first, each with a
   * scheme-flipped twin, so a single broken transport does not hide the picture. */
  function buildAttemptList(rawCandidates) {
    var out = [];
    var seen = {};
    var i;
    var base;
    var alt;
    for (i = 0; i < rawCandidates.length; i += 1) {
      base = imageUrl(rawCandidates[i]);
      if (!base) continue;
      if (!seen[base]) {
        seen[base] = true;
        out.push(base);
      }
      alt = alternateSchemeUrl(base);
      if (alt && !seen[alt]) {
        seen[alt] = true;
        out.push(alt);
      }
    }
    return out;
  }

  function hostOfUrl(url) {
    var m = /^https?:\/\/([^\/:?#]+)/i.exec(String(url || ''));
    return m ? m[1].toLowerCase() : '';
  }

  function probeImageUrl(url, callback) {
    var img;
    var done = false;
    var timer = null;
    function finish(ok) {
      if (done) return;
      done = true;
      if (timer) clearTimeout(timer);
      if (img) {
        img.onload = null;
        img.onerror = null;
      }
      callback(ok);
    }
    try {
      img = doc.createElement('img');
      img.onload = function () { finish(true); };
      img.onerror = function () { finish(false); };
      timer = setTimeout(function () { finish(false); }, 5000);
      img.src = url;
    } catch (e) {
      finish(false);
    }
  }

  /* About screen: does this TV load posters straight from the image host, only over
   * plain http, or not at all (in that case only the local/LAN proxy can help)? */
  function probeImageHost(callback) {
    var httpUrl;
    probeImageUrl(IMAGE_PROBE_URL, function (httpsOk) {
      if (httpsOk) {
        callback({ text: 'доступны напрямую', cls: 'ok' });
        return;
      }
      httpUrl = alternateSchemeUrl(IMAGE_PROBE_URL);
      if (!httpUrl) {
        callback({ text: 'недоступны', cls: 'bad' });
        return;
      }
      probeImageUrl(httpUrl, function (httpOk) {
        callback(httpOk
          ? { text: 'только по http', cls: 'ok' }
          : { text: 'недоступны (https и http)', cls: 'bad' });
      });
    });
  }

  function pushRawCandidate(out, seen, value) {
    var raw = normalizeRawImageUrl(value);
    if (!raw || seen[raw]) return;
    seen[raw] = true;
    out.push(raw);
  }

  function buildRawCandidateList(rawOrList) {
    var out = [];
    var seen = {};
    var i;
    if (Array.isArray(rawOrList)) {
      for (i = 0; i < rawOrList.length; i += 1) pushRawCandidate(out, seen, rawOrList[i]);
    } else if (rawOrList !== undefined && rawOrList !== null) {
      pushRawCandidate(out, seen, rawOrList);
    }
    return out;
  }

  function sameRawCandidateList(a, b) {
    var i;
    if (!a || !b || a.length !== b.length) return false;
    for (i = 0; i < a.length; i += 1) {
      if (a[i] !== b[i]) return false;
    }
    return true;
  }

  function setContentImage(img, rawSource) {
    var candidates = buildRawCandidateList(rawSource);
    var primaryRaw = candidates.length ? candidates[0] : '';
    var attempts = buildAttemptList(candidates);
    var source = attempts.length ? attempts[0] : null;
    var gen;
    var attemptIndex = 0;
    var retryCount = 0;
    if (!img) return;
    if (source && img._beletResolved === source &&
        sameRawCandidateList(img._beletRawCandidates, candidates) &&
        !img._beletBrandFallback && img.src === source && !(img.complete && img.naturalWidth === 0)) {
      return;
    }
    gen = (img._beletImgGen || 0) + 1;
    img._beletImgGen = gen;
    img._beletRawCandidates = candidates;
    img._beletRawSource = primaryRaw;
    img._beletResolved = source || '';
    if (img._beletRetryTimer) {
      clearTimeout(img._beletRetryTimer);
      img._beletRetryTimer = null;
    }

    function showBrandFallback() {
      if (img._beletImgGen !== gen) return;
      if (img._beletBrandFallback) {
        img.style.visibility = 'hidden';
        return;
      }
      img._beletBrandFallback = true;
      img.classList.add('brand-fallback');
      img.alt = 'Belet';
      img.src = BRAND_IMAGE;
    }

    function applyAttempt(index, delay) {
      img._beletRetryTimer = setTimeout(function () {
        img._beletRetryTimer = null;
        if (img._beletImgGen !== gen || img._beletBrandFallback) return;
        img._beletResolved = attempts[index] || '';
        if (img.removeAttribute) img.removeAttribute('src');
        img.src = img._beletResolved;
      }, delay);
    }

    function handleImageError() {
      var delay;
      if (img._beletImgGen !== gen) return;
      posterStats.failed += 1;
      posterStats.lastHost = hostOfUrl(attempts[attemptIndex] || source || '');
      triggerImageProxyFallback(primaryRaw);
      if (img._beletImgGen !== gen) return;
      if (img._beletBrandFallback) return;
      if (attemptIndex + 1 < attempts.length) {
        attemptIndex += 1;
        retryCount += 1;
        applyAttempt(attemptIndex, 250);
        return;
      }
      if (attempts.length === 1 && retryCount < 2) {
        delay = retryCount === 0 ? 350 : 900;
        retryCount += 1;
        applyAttempt(attemptIndex, delay);
        return;
      }
      showBrandFallback();
    }

    img._beletBrandFallback = false;
    img.classList.remove('brand-fallback');
    img.alt = '';
    img.style.visibility = '';
    try {
      img.referrerPolicy = 'no-referrer';
      if (img.setAttribute) img.setAttribute('referrerpolicy', 'no-referrer');
    } catch (e) {}
    img.onload = function () {
      if (img._beletImgGen !== gen) return;
      posterStats.loaded += 1;
      if (attemptIndex > 0) posterStats.recovered += 1;
      if (img._beletRetryTimer) {
        clearTimeout(img._beletRetryTimer);
        img._beletRetryTimer = null;
      }
    };
    img.onerror = handleImageError;
    if (source) img.src = source;
    else showBrandFallback();
  }

  function refreshVisibleImages() {
    var imgs;
    var i;
    var img;
    var rawSrc;
    var nextUrl;
    if (!doc || !doc.querySelectorAll) return;
    imgs = doc.querySelectorAll('img');
    for (i = 0; i < imgs.length; i += 1) {
      img = imgs[i];
      if (!img || (!img._beletRawSource && !(img._beletRawCandidates && img._beletRawCandidates.length))) continue;
      rawSrc = (img._beletRawCandidates && img._beletRawCandidates.length) ? img._beletRawCandidates[0] : img._beletRawSource;
      nextUrl = imageUrl(rawSrc);
      if (!nextUrl) continue;
      if (img._beletBrandFallback || img._beletResolved !== nextUrl ||
          (img.complete && img.naturalWidth === 0)) {
        setContentImage(img, (img._beletRawCandidates && img._beletRawCandidates.length) ? img._beletRawCandidates : img._beletRawSource);
      }
    }
  }

  function collectImageFromEntry(entry, sizes, out, seen) {
    var j;
    var val;
    var fallbackKeys = ['original', 'large', 'high', 'full', 'default', 'standard', 'medium', 'small', 'low', 'thumb', 'thumbnail', 'preview', 'webp', 'url', 'src', 'link', 'path'];
    if (!entry) return;
    if (typeof entry === 'string') { pushRawCandidate(out, seen, entry); return; }
    if (typeof entry !== 'object') return;
    for (j = 0; j < sizes.length; j += 1) {
      val = entry[sizes[j]];
      if (val !== undefined && val !== null) pushRawCandidate(out, seen, val);
    }
    for (j = 0; j < fallbackKeys.length; j += 1) {
      val = entry[fallbackKeys[j]];
      if (val !== undefined && val !== null) pushRawCandidate(out, seen, val);
    }
    pushRawCandidate(out, seen, extractImageValue(entry, 0));
  }

  function collectImageCandidates(images, kind, size, out, seen) {
    var entry;
    var sizes = size || ['medium', 'standard', 'default', 'high'];
    var order = kind === 'horizontal'
      ? [
        'horizontal_with_name', 'horizontal-with-name', 'horizontal_without_name', 'horizontal-without-name', 'horizontal',
        'banner', 'backdrop', 'header', 'landscape', 'wide', 'cover',
        'vertical', 'vertical_without_name', 'vertical-without-name', 'vertical_with_name', 'vertical-with-name', 'poster', 'portrait', 'name'
      ]
      : [
        'vertical', 'vertical_without_name', 'vertical-without-name', 'vertical_with_name', 'vertical-with-name', 'poster', 'portrait', 'cover',
        'horizontal_without_name', 'horizontal-without-name', 'horizontal_with_name', 'horizontal-with-name', 'horizontal', 'banner', 'backdrop', 'name'
      ];
    var i;
    if (!images) return;
    if (typeof images === 'string') { pushRawCandidate(out, seen, images); return; }
    if (Array.isArray(images)) {
      for (i = 0; i < images.length; i += 1) {
        entry = images[i];
        if (entry && typeof entry === 'object' && entry.type &&
            ((kind === 'horizontal' && /horiz|banner|back|land|wide/i.test(String(entry.type))) ||
             (kind !== 'horizontal' && /vert|poster|port|cover/i.test(String(entry.type))))) {
          collectImageFromEntry(entry, sizes, out, seen);
        }
      }
      for (i = 0; i < images.length; i += 1) {
        collectImageFromEntry(images[i], sizes, out, seen);
      }
      return;
    }
    if (typeof images !== 'object') return;
    for (i = 0; i < order.length; i += 1) {
      entry = images[order[i]];
      if (!entry) continue;
      collectImageFromEntry(entry, sizes, out, seen);
    }
    pushRawCandidate(out, seen, extractImageValue(images, 0));
  }

  function pickImage(images, kind, size) {
    var out = [];
    var seen = {};
    collectImageCandidates(images, kind, size, out, seen);
    return out.length ? imageUrl(out[0]) : null;
  }

  function unwrapItem(item) {
    if (item && item.movie && typeof item.movie === 'object') return item.movie;
    if (item && item.item && typeof item.item === 'object') return item.item;
    return item;
  }

  function posterCandidates(item) {
    var inner = unwrapItem(item);
    var fields = [
      'poster', 'poster_url', 'posterUrl', 'vertical_image', 'verticalImage',
      'cover', 'cover_url', 'coverUrl', 'image_url', 'imageUrl', 'image',
      'thumb', 'thumbnail', 'img', 'photo', 'picture', 'backdrop', 'backdrop_url', 'banner', 'banner_url'
    ];
    var list = [inner];
    var out = [];
    var seen = {};
    var i, j, src;
    if (item && inner !== item) list.push(item);
    for (i = 0; i < list.length; i += 1) {
      src = list[i];
      if (!src || typeof src !== 'object') continue;
      collectImageCandidates(src.images, 'vertical', ['medium', 'standard', 'default', 'high'], out, seen);
      for (j = 0; j < fields.length; j += 1) {
        if (src[fields[j]] !== undefined && src[fields[j]] !== null) {
          pushRawCandidate(out, seen, src[fields[j]]);
        }
      }
    }
    return out;
  }

  function backdropCandidates(item) {
    var inner = unwrapItem(item);
    var fields = [
      'banner', 'banner_url', 'bannerUrl', 'backdrop', 'backdrop_url', 'backdropUrl',
      'horizontal_image', 'horizontalImage', 'header_image', 'headerImage',
      'cover', 'cover_url', 'image_url', 'imageUrl', 'image', 'poster', 'poster_url'
    ];
    var list = [inner];
    var out = [];
    var seen = {};
    var i, j, src;
    if (item && inner !== item) list.push(item);
    for (i = 0; i < list.length; i += 1) {
      src = list[i];
      if (!src || typeof src !== 'object') continue;
      collectImageCandidates(src.images, 'horizontal', ['high', 'large', 'original', 'default', 'medium', 'standard'], out, seen);
      for (j = 0; j < fields.length; j += 1) {
        if (src[fields[j]] !== undefined && src[fields[j]] !== null) {
          pushRawCandidate(out, seen, src[fields[j]]);
        }
      }
    }
    return out;
  }

  function posterOf(item) {
    var list = posterCandidates(item);
    return list.length ? imageUrl(list[0]) : null;
  }

  function backdropOf(item) {
    var list = backdropCandidates(item);
    return list.length ? imageUrl(list[0]) : null;
  }

  function itemsOf(group) {
    if (!group) return [];
    if (Array.isArray(group.items)) return group.items;
    if (Array.isArray(group.movies)) return group.movies;
    if (Array.isArray(group.banners)) return group.banners;
    if (Array.isArray(group.promotions)) return group.promotions;
    if (Array.isArray(group.data)) return group.data;
    if (Array.isArray(group.list)) return group.list;
    return [];
  }

  function isPlayable(item) {
    var inner = unwrapItem(item);
    var idNum;
    var typeNum;
    if (!inner || typeof inner !== 'object') return false;
    idNum = Number(inner.id);
    if (!idNum || isNaN(idNum) || idNum <= 0) return false;
    if (inner.type_id === undefined || inner.type_id === null || inner.type_id === '') {
      return !!(inner.title || inner.name || inner.title_ru || inner.title_tk || inner.images || inner.image || inner.poster);
    }
    typeNum = Number(inner.type_id);
    return !isNaN(typeNum) && typeNum > 0 && typeNum < 6;
  }

  function isHeroGroup(group) {
    var src = group && group.source ? String(group.source).toLowerCase() : '';
    return src === 'header' || src === 'banner' || src === 'banners' || src === 'slider';
  }

  function movieTitle(item) {
    var inner = unwrapItem(item);
    return (inner && (inner.title || inner.name || inner.title_ru || inner.title_tk)) ||
      (item && (item.title || item.name || item.title_ru || item.title_tk)) || 'Без названия';
  }

  function cardNode(item, options) {
    options = options || {};
    var movie = unwrapItem(item);
    var card = doc.createElement('button');
    var poster = el('div', 'poster');
    var candidates = posterCandidates(item);
    var name = el('span', 'name', movieTitle(movie));
    var badge;
    var progress;
    var progressValue;
    var duration;
    card.className = 'card focusable' + (options.continueWatching ? ' continue' : '');
    card.setAttribute('type', 'button');
    var img = doc.createElement('img');
    setContentImage(img, candidates);
    poster.appendChild(img);
    if (movie && movie.age) {
      badge = el('span', 'badge', movie.age + '+');
      poster.appendChild(badge);
    }
    if (options.continueWatching) {
      duration = parseDuration(movie.duration) || parseDuration(movie.episode_info && movie.episode_info.duration);
      progressValue = duration ? Math.min(100, Math.round((Number(movie.watch_time || 0) / duration) * 100)) : 0;
      progress = el('div', 'progress-mini');
      var fill = el('i');
      fill.style.width = Math.max(2, progressValue) + '%';
      progress.appendChild(fill);
      poster.appendChild(progress);
    }
    card.appendChild(poster);
    card.appendChild(name);
    card.onclick = function () { openDetail(movie); };
    return card;
  }

  function buildRowBlock(group) {
    var rawItems = itemsOf(group);
    var items = [];
    var i;
    var title;
    var row;
    var block;
    for (i = 0; i < rawItems.length; i += 1) {
      if (isPlayable(rawItems[i])) items.push(unwrapItem(rawItems[i]));
    }
    if (!items.length) return null;
    title = el('h2', 'row-title', group.title || group.title_ru || group.title_tk || 'Подборка');
    row = el('div', 'row-track');
    for (i = 0; i < items.length; i += 1) {
      row.appendChild(cardNode(items[i], { continueWatching: group.source === 'continue_watching' }));
    }
    block = el('div', 'row-block');
    block.appendChild(title);
    block.appendChild(row);
    return block;
  }

  function renderRows(groups) {
    var rows = $('rows');
    var heroGroup = null;
    var heroItem = null;
    var firstFallback = null;
    clear(rows);
    groups.forEach(function (group) {
      var rawItems = itemsOf(group);
      var items = rawItems.filter(isPlayable).map(unwrapItem);
      var block;
      if (!heroGroup && isHeroGroup(group)) {
        heroGroup = group;
        heroItem = items[0] || (rawItems[0] ? unwrapItem(rawItems[0]) : null);
        return;
      }
      if (!items.length) return;
      if (!firstFallback) firstFallback = items[0];
      block = buildRowBlock(group);
      if (block) rows.appendChild(block);
    });
    renderHero(heroItem || firstFallback);
    $('homeEmpty').classList.toggle('hidden', !!rows.children.length || !hasClass($('hero'), 'hidden'));
  }

  function renderHero(item) {
    var hero = $('hero');
    var movie = unwrapItem(item);
    if (!movie) {
      setHidden(hero, true);
      return;
    }
    var candidates = backdropCandidates(item);
    var fallbackPosters = posterCandidates(item);
    var merged = buildRawCandidateList(candidates.concat(fallbackPosters));
    var meta = [];
    state.home.hero = movie;
    setContentImage($('heroImage'), merged);
    var duration = durationText(movie.duration);
    var genres = genreNames(movie.genres);
    if (movie.age) meta.push(movie.age + '+');
    if (movie.rating_kp) meta.push('КП ' + movie.rating_kp);
    if (duration) meta.push(duration);
    if (movie.year) meta.push(movie.year);
    if (genres) meta.push(genres);
    $('heroTitle').textContent = movieTitle(movie);
    $('heroMeta').textContent = meta.join('  ·  ');
    $('heroText').textContent = movie.description || '';
    setHidden(hero, false);
  }

  function loadHome(showSpinner, attempt, holdBoot) {
    var retryAttempt = typeof attempt === 'number' ? attempt : 0;
    var holdBootScreen = !!holdBoot;
    var collected = [];
    var gen;
    var heroClaimed = false;
    var fallbackHero = null;
    var focusAssigned = false;
    stopQr();
    clearOtpTimer();
    clearHomeTimer();
    state.homeLoaded = false;
    state.homeGen += 1;
    gen = state.homeGen;
    if (!holdBootScreen) screen('home');
    setHidden($('hero'), true);
    setHidden($('homeEmpty'), true);
    setHidden($('homeLoading'), true);
    clear($('rows'));
    state.home.hero = null;
    state.mainFocus = null;

    function revealHomeScreen() {
      if (state.screen === 'boot') screen('home');
    }

    function focusReload() {
      revealHomeScreen();
      setHidden($('homeLoading'), true);
      state.mainFocus = $('homeReload');
      if (state.screen === 'home' && !activeOverlay() && $('homeReload')) {
        $('homeReload').focus();
      }
    }

    function ensureInitialFocus() {
      var first;
      if (focusAssigned) return;
      first = $('rows').querySelector('.card') || ($('hero') && !hasClass($('hero'), 'hidden') ? $('heroPlay') : null);
      if (first) {
        focusAssigned = true;
        state.mainFocus = first;
        if (state.screen === 'home' && !activeOverlay()) {
          first.focus();
          reveal(first);
        }
      }
    }

    if (isClockBlockingHttps()) {
      revealHomeScreen();
      $('homeEmpty').classList.remove('hidden');
      if (canProbeAnyClockBridge()) {
        $('homeEmpty').querySelector('h2').textContent = 'Загрузка каталога…';
        $('homeEmpty').querySelector('p').textContent = 'Подключение к серверам Belet… Подождите пару секунд.';
      } else {
        $('homeEmpty').querySelector('h2').textContent = 'Сбиты дата и время на телевизоре';
        $('homeEmpty').querySelector('p').textContent = clockHelpText();
      }
      focusReload();
      scheduleClockWatch();
      return;
    }
    if (holdBootScreen) {
      $('bootStatus').textContent = 'Вход в систему…';
    } else {
      setHidden($('homeLoading'), false);
    }

    function appendGroups(newGroups) {
      var rows = $('rows');
      var i, group, rawItems, items, block, heroCandidate;
      for (i = 0; i < newGroups.length; i += 1) {
        group = newGroups[i];
        rawItems = itemsOf(group);
        items = rawItems.filter(isPlayable).map(unwrapItem);
        if (!heroClaimed && isHeroGroup(group)) {
          heroCandidate = items[0] || (rawItems[0] ? unwrapItem(rawItems[0]) : null);
          if (heroCandidate) {
            heroClaimed = true;
            renderHero(heroCandidate);
          }
          continue;
        }
        if (!items.length) continue;
        if (!fallbackHero) fallbackHero = items[0];
        block = buildRowBlock(group);
        if (block) rows.appendChild(block);
      }
      if (!heroClaimed && fallbackHero && rows.children.length) {
        heroClaimed = true;
        renderHero(fallbackHero);
      }
      if (rows.children.length || !hasClass($('hero'), 'hidden')) {
        revealHomeScreen();
        setHidden($('homeLoading'), true);
        setHidden($('homeEmpty'), true);
        ensureInitialFocus();
      }
    }

    function fetchPage(offset, pagesLeft) {
      Belet.home(offset, 3, function (err, groups) {
        var delays, delay;
        if (gen !== state.homeGen) return;
        if (state.screen !== 'home' && !(holdBootScreen && state.screen === 'boot')) return;
        if (err) {
          if (handleAuthError(err)) return;
          if (!collected.length) {
            revealHomeScreen();
            setHidden($('homeLoading'), true);
            delays = [1500, 3000, 5000, 7000];
            $('homeEmpty').classList.remove('hidden');
            if (isClockBlockingHttps()) scheduleClockWatch();
            if (err.kind === 'network' && retryAttempt < delays.length) {
              delay = delays[retryAttempt];
              $('homeEmpty').querySelector('h2').textContent = (!canProbeAnyClockBridge() && isClockBlockingHttps())
                ? 'Сбиты дата и время на телевизоре'
                : 'Подключение к серверам Belet…';
              $('homeEmpty').querySelector('p').textContent = describeError(err) +
                '\nАвтоматический повтор через ' + Math.round(delay / 1000) + ' с…';
              focusReload();
              state.homeRetryTimer = setTimeout(function () {
                state.homeRetryTimer = null;
                if (gen === state.homeGen && state.screen === 'home' && !state.homeLoaded && Belet.hasSession()) {
                  loadHome(false, retryAttempt + 1, false);
                }
              }, delay);
              return;
            }
            $('homeEmpty').querySelector('h2').textContent = (!canProbeAnyClockBridge() && isClockBlockingHttps())
              ? 'Сбиты дата и время на телевизоре'
              : 'Каталог не загрузился';
            $('homeEmpty').querySelector('p').textContent = describeError(err);
            focusReload();
            return;
          }
          finish();
          return;
        }
        collected = collected.concat(groups);
        if (groups.length) {
          state.home.groups = collected;
          appendGroups(groups);
        }
        if (groups.length && pagesLeft > 1) return fetchPage(offset + 3, pagesLeft - 1);
        finish();
      });
    }

    function finish() {
      var rows = $('rows');
      var hasContent;
      clearHomeTimer();
      revealHomeScreen();
      setHidden($('homeLoading'), true);
      state.home.groups = collected;
      state.homeLoaded = true;
      if (!heroClaimed && fallbackHero) {
        heroClaimed = true;
        renderHero(fallbackHero);
      }
      hasContent = !!rows.children.length || !hasClass($('hero'), 'hidden');
      $('homeEmpty').querySelector('h2').textContent = 'Каталог пуст';
      $('homeEmpty').querySelector('p').textContent = 'Сервис ответил, но не вернул ни одного раздела. Проверьте подписку и повторите.';
      setHidden($('homeEmpty'), hasContent);
      if (deviceRegistration.state !== 'сервер принял регистрацию телевизора' &&
          deviceRegistration.state !== 'отправляется…') {
        registerDevice();
      }
      ensureInitialFocus();
      if (!focusAssigned) {
        state.mainFocus = $('homeReload');
        if ($('homeReload')) $('homeReload').focus();
      }
    }

    fetchPage(0, 3);
  }

  /* ── browse (categories / favourites) ─────────────────────────────── */

  function openBrowse() {
    screen('browse');
    $('browseTitle').textContent = 'Каталог';
    renderCategories();
    if (state.browse.mode !== 'category' || !state.browse.id) {
      state.browse.mode = 'category';
      state.browse.id = state.categories.length ? state.categories[0].id : 1;
      state.browse.title = state.categories.length ? state.categories[0].name : 'Фильмы';
      state.browse.items = [];
      state.browse.done = false;
    }
    loadCategory(state.browse.id, true);
  }

  function renderCategories() {
    var host = $('browseChips');
    clear(host);
    state.categories.forEach(function (category) {
      var chip = el('button', 'chip focusable', category.name || 'Раздел');
      chip.onclick = function () { loadCategory(category.id, true); };
      chip.setAttribute('data-category', category.id);
      host.appendChild(chip);
    });
  }

  function markChips() {
    var chips = $('browseChips').querySelectorAll('.chip');
    var i;
    for (i = 0; i < chips.length; i += 1) {
      chips[i].classList.toggle('active', Number(chips[i].getAttribute('data-category')) === Number(state.browse.id));
    }
  }

  function loadCategories(callback) {
    if (state.categoriesLoaded && state.categories.length) {
      if (callback) callback();
      return;
    }
    Belet.categories(function (err, list) {
      if (err) {
        if (!handleAuthError(err)) toast('Разделы каталога недоступны: ' + describeError(err), 4000);
        if (callback) callback();
        return;
      }
      state.categories = [];
      (list || []).forEach(function (category) {
        if (category && typeof category.id === 'number' && category.name) state.categories.push(category);
      });
      state.categoriesLoaded = true;
      renderCategories();
      if (callback) callback();
    });
  }

  function loadCategory(id, reset) {
    var browse = state.browse;
    if (reset) {
      browse.mode = 'category';
      browse.id = id;
      browse.title = '';
      browse.items = [];
      browse.offset = 0;
      browse.done = false;
      $('browseGrid').innerHTML = '';
      $('browseEmpty').classList.add('hidden');
      $('browseMore').classList.add('hidden');
      state.categories.forEach(function (category) {
        if (category.id === id) browse.title = category.name;
      });
      $('browseTitle').textContent = browse.title || 'Каталог';
      markChips();
    }
    if (browse.loading || browse.done) return;
    browse.loading = true;
    Belet.category(id, 6, browse.offset, function (err, page) {
      browse.loading = false;
      if (err) {
        if (handleAuthError(err)) return;
        $('browseEmpty').classList.remove('hidden');
        $('browseEmpty').querySelector('h2').textContent = 'Не удалось загрузить раздел';
        $('browseEmpty').querySelector('p').textContent = describeError(err);
        return;
      }
      var items = ((page && page.items) || []).filter(isPlayable);
      browse.offset += (page && page.rows) || 0;
      if (!items.length || !(page && page.rows)) browse.done = true;
      renderGrid($('browseGrid'), items, { append: true });
      browse.items = browse.items.concat(items);
      $('browseEmpty').classList.toggle('hidden', !!browse.items.length);
      setHidden($('browseMore'), browse.done || !browse.items.length);
      if (!browse.items.length) return;
      if (!doc.activeElement || doc.activeElement === doc.body) {
        focusFirst($('browseGrid'));
      }
    });
  }

  function renderGrid(host, items, options) {
    options = options || {};
    if (!options.append) clear(host);
    items.forEach(function (item) {
      host.appendChild(cardNode(item, {}));
    });
  }

  function openFavorites() {
    screen('browse');
    state.browse.mode = 'favorites';
    state.browse.title = 'Избранное';
    state.browse.items = [];
    state.browse.offset = 0;
    state.browse.done = true;
    $('browseTitle').textContent = 'Избранное';
    $('browseChips').innerHTML = '';
    $('browseGrid').innerHTML = '';
    $('browseMore').classList.add('hidden');
    $('browseEmpty').classList.add('hidden');
    toast('Загружаем избранное…', 1600);
    Belet.favorites(function (err, list) {
      if (err) {
        if (handleAuthError(err)) return;
        $('browseEmpty').classList.remove('hidden');
        $('browseEmpty').querySelector('h2').textContent = 'Избранное недоступно';
        $('browseEmpty').querySelector('p').textContent = describeError(err);
        return;
      }
      var items = (list || []).filter(isPlayable);
      state.browse.items = items;
      renderGrid($('browseGrid'), items, {});
      $('browseEmpty').classList.toggle('hidden', !!items.length);
      if (!items.length) {
        $('browseEmpty').classList.remove('hidden');
        $('browseEmpty').querySelector('h2').textContent = 'Избранное пусто';
        $('browseEmpty').querySelector('p').textContent = 'Добавляйте фильмы кнопкой «В избранное» на странице фильма.';
      }
      focusFirst($('browseGrid'));
    });
  }

  /* ── search ───────────────────────────────────────────────────────── */

  function openSearch() {
    screen('search');
    state.mainFocus = $('searchField');
    setTimeout(function () { $('searchField').focus(); }, 30);
    renderSearchResults(state.search.items);
  }

  function editSearch() {
    inputOverlay('text', {
      title: 'Поиск по каталогу Belet',
      value: state.search.text,
      maxLength: 40,
      onDone: function (value) {
        var clean = String(value || '').replace(/^\s+|\s+$/g, '');
        state.search.text = clean;
        if (clean) {
          $('searchValue').textContent = clean;
          $('searchValue').classList.remove('placeholder');
          runSearch();
        } else {
          $('searchValue').textContent = 'Нажмите OK и введите название';
          $('searchValue').classList.add('placeholder');
          toast('Введите название для поиска');
        }
      }
    });
  }

  function runSearch() {
    var text = String(state.search.text || '').replace(/^\s+|\s+$/g, '');
    if (!text) return;
    state.search.text = text;
    state.search.gen += 1;
    state.search.loading = false;
    state.search.page = 1;
    state.search.items = [];
    state.search.done = false;
    $('searchGrid').innerHTML = '';
    $('searchEmpty').classList.add('hidden');
    searchPage();
  }

  function searchPage() {
    var search = state.search;
    var gen;
    if (search.loading || search.done) return;
    search.loading = true;
    gen = search.gen;
    toast('Ищем «' + search.text + '»…', 1500);
    Belet.search(search.text, search.page, function (err, list) {
      var items;
      var target;
      var active;
      if (gen !== state.search.gen) return;
      search.loading = false;
      if (err) {
        if (handleAuthError(err)) return;
        $('searchEmpty').classList.remove('hidden');
        $('searchEmpty').querySelector('h2').textContent = 'Поиск не сработал';
        $('searchEmpty').querySelector('p').textContent = describeError(err);
        return;
      }
      items = flattenList(list).filter(isPlayable);
      if (!items.length) search.done = true;
      else search.page += 1;
      search.items = search.items.concat(items);
      renderSearchResults(items, true);
      if (!search.items.length) {
        $('searchEmpty').classList.remove('hidden');
        $('searchEmpty').querySelector('h2').textContent = 'Ничего не найдено';
        $('searchEmpty').querySelector('p').textContent = 'Попробуйте другое название (на русском или латинице).';
      }
      if (search.items.length) {
        target = $('searchGrid').querySelector('.card');
        state.mainFocus = target;
        active = doc.activeElement;
        if (!active || active === doc.body || active === $('searchField') || closest(active, '#keyboard')) {
          target.focus();
          reveal(target);
        }
      }
    });
  }

  function flattenList(list) {
    var out = [];
    var hasTypedSections = false;
    var typedSearch = [];
    var other = [];
    (list || []).forEach(function (item) {
      var arr;
      var t;
      if (!item || typeof item !== 'object') return;
      arr = item.result || item.movies || item.items || item.data || item.films;
      if (Array.isArray(arr)) {
        hasTypedSections = true;
        t = typeof item.type === 'string' ? item.type.toLowerCase() : '';
        if (t === 'search' || t === 'top_search') {
          arr.forEach(function (movie) { if (movie) typedSearch.push(movie); });
        } else if (t !== 'history') {
          arr.forEach(function (movie) { if (movie) other.push(movie); });
        }
      } else if (item.id || item.movie || item.item) {
        out.push(item);
      }
    });
    if (hasTypedSections) return typedSearch.length ? typedSearch : other;
    return out;
  }

  function renderSearchResults(items, append) {
    renderGrid($('searchGrid'), items || [], { append: !!append });
  }

  /* ── detail ───────────────────────────────────────────────────────── */

  function openDetail(item) {
    var movie = unwrapItem(item);
    var detail = { movie: movie, seasons: [], seasonId: null, episodes: [], loadingEpisodes: false };
    state.detail = detail;
    screen('detail');
    $('episodesSection').classList.add('hidden');
    $('detailTitle').textContent = movieTitle(movie);
    $('detailMeta').textContent = '';
    $('detailGenres').textContent = '';
    $('detailText').textContent = 'Загружаем описание…';
    setContentImage($('detailPoster'), posterCandidates(item));
    setContentImage($('detailBackdropImg'), buildRawCandidateList(backdropCandidates(item).concat(posterCandidates(item))));
    setHidden($('detailTrailer'), true);
    state.mainFocus = $('detailPlay');
    $('detailPlay').textContent = 'Смотреть';
    setTimeout(function () { $('detailPlay').focus(); }, 30);

    Belet.movie(movie.id, function (err, fullMovie) {
      if (state.detail !== detail) return;
      if (err) {
        if (handleAuthError(err)) return;
        $('detailText').textContent = describeError(err);
        return;
      }
      renderDetail(fullMovie);
    });
  }

  function renderDetail(movie) {
    var detail = state.detail;
    var prevMovie = detail && detail.movie;
    var meta = [];
    var contentTypeId = movie && movie.type_id;
    var isSeries;
    var posterList = buildRawCandidateList(posterCandidates(movie).concat(posterCandidates(prevMovie)));
    var backdropList = buildRawCandidateList(
      backdropCandidates(movie).concat(posterCandidates(movie)).concat(backdropCandidates(prevMovie)).concat(posterCandidates(prevMovie))
    );
    var watch = Number(movie.watch_time || 0);
    if ((contentTypeId === null || typeof contentTypeId === 'undefined' || contentTypeId === '') && prevMovie) {
      contentTypeId = prevMovie.type_id;
    }
    isSeries = Number(contentTypeId) === 2;
    detail.movie = movie;

    setContentImage($('detailPoster'), posterList);
    setContentImage($('detailBackdropImg'), backdropList);
    $('detailTitle').textContent = movieTitle(movie);
    var year = movie.year || (movie.release_date ? String(movie.release_date).slice(0, 4) : '');
    var duration = durationText(movie.duration);
    if (year) meta.push(year);
    if (movie.age) meta.push(movie.age + '+');
    if (duration) meta.push(duration);
    if (movie.rating_kp) meta.push('КП ' + movie.rating_kp);
    if (movie.rating_imdb) meta.push('IMDb ' + movie.rating_imdb);
    if (Array.isArray(movie.countries) && movie.countries.length) {
      meta.push(movie.countries.map(function (c) { return c && c.name ? c.name : ''; }).join(', '));
    }
    $('detailMeta').textContent = meta.join('  ·  ');
    $('detailGenres').textContent = genreNames(movie.genres);
    $('detailText').textContent = movie.description || 'Описание отсутствует.';
    $('detailFav').textContent = movie.favorites ? '✓ В избранном' : 'В избранное';
    $('detailFav').setAttribute('data-favorite', movie.favorites ? '1' : '0');
    if (watch > 30) $('detailPlay').textContent = 'Продолжить с ' + formatTime(watch);
    else $('detailPlay').textContent = 'Смотреть';

    var trailer = Array.isArray(movie.trailers) ? movie.trailers[0] : null;
    if (trailer && (trailer.hls || trailer.sourceURL)) {
      $('detailTrailer').classList.remove('hidden');
      $('detailTrailer').onclick = function () {
        playSources([{ url: trailer.hls || trailer.sourceURL, quality: '' }], {
          title: movieTitle(movie),
          subtitle: 'Трейлер',
          movieId: movie.id,
          trackProgress: false
        });
      };
    } else {
      $('detailTrailer').classList.add('hidden');
    }

    var seasons = isSeries && Array.isArray(movie.seasons) ? movie.seasons : [];
    detail.seasons = seasons;
    if (isSeries) {
      loadSeasons(movie, seasons);
    } else {
      detail.seasonId = null;
      detail.episodes = [];
      detail.loadingEpisodes = false;
      $('episodesSection').classList.add('hidden');
      clear($('seasonChips'));
      clear($('episodeList'));
    }
    state.mainFocus = $('detailPlay');
  }

  function loadSeasons(movie, seasons) {
    var detail = state.detail;
    var normalized = normalizeSeasons(seasons);
    $('episodesSection').classList.remove('hidden');
    if (normalized.length) {
      detail.seasons = normalized;
      renderSeasonChips(movie, normalized);
      var lastEpisode = lastEpisodeInfo(movie);
      var preferred = lastEpisode && (lastEpisode.season_id || lastEpisode.seasonId);
      selectSeason(preferred || normalized[0].id);
      return;
    }
    $('episodeList').innerHTML = '<p class="search-state">Загружаем сезоны…</p>';
    Belet.seasons(movie.id, function (err, list) {
      var fetched;
      if (state.detail !== detail) return;
      fetched = normalizeSeasons(list);
      if (err || !fetched.length) {
        $('episodeList').innerHTML = '<p class="search-state">' +
          (err ? describeError(err) : 'Список сезонов пуст.') + '</p>';
        return;
      }
      detail.seasons = fetched;
      renderSeasonChips(movie, fetched);
      var lastEpisode = lastEpisodeInfo(movie);
      var preferred = lastEpisode && (lastEpisode.season_id || lastEpisode.seasonId);
      selectSeason(preferred || fetched[0].id);
    });
  }

  function lastEpisodeInfo(movie) {
    return movie && (movie.last_episode_info || movie.episode_info || movie.lastEpisodeInfo) || null;
  }

  function normalizeSeasons(seasons) {
    if (!Array.isArray(seasons)) seasons = Belet.listFrom(seasons);
    return (seasons || []).map(function (season, index) {
      if (!season || typeof season !== 'object') return null;
      var id = season.id || season.season_id || season.seasonId || season.id_season;
      if (id === null || typeof id === 'undefined' || id === '') return null;
      return {
        id: id,
        name: season.name || season.title || season.season_name || ('Сезон ' + (index + 1)),
        raw: season
      };
    }).filter(function (season) { return !!season; });
  }

  function renderSeasonChips(movie, seasons) {
    var host = $('seasonChips');
    clear(host);
    seasons.forEach(function (season, index) {
      var chip = el('button', 'chip focusable', season.name || ('Сезон ' + (index + 1)));
      chip.onclick = function () { selectSeason(season.id); };
      chip.setAttribute('data-season', season.id);
      host.appendChild(chip);
    });
  }

  function markSeasonChips() {
    var chips = $('seasonChips').querySelectorAll('.chip');
    var i;
    for (i = 0; i < chips.length; i += 1) {
      chips[i].classList.toggle('active', Number(chips[i].getAttribute('data-season')) === Number(state.detail.seasonId));
    }
  }

  function selectSeason(seasonId) {
    var detail = state.detail;
    var requestedId = String(seasonId || '');
    if (!seasonId) return;
    detail.seasonId = seasonId;
    detail.episodes = [];
    detail.loadingEpisodes = true;
    markSeasonChips();
    $('episodeList').innerHTML = '<p class="search-state">Загружаем серии…</p>';
    Belet.episodes(seasonId, { limit: 100 }, function (err, list) {
      if (state.detail !== detail || String(detail.seasonId) !== requestedId) return;
      detail.loadingEpisodes = false;
      if (err) {
        if (handleAuthError(err)) return;
        $('episodeList').innerHTML = '<p class="search-state">' + describeError(err) + '</p>';
        return;
      }
      detail.episodes = (list || []).map(function (episode, index) {
        return {
          raw: episode,
          id: episode.id || episode.episode_id || episode.episodeId || episode.content_id,
          name: episode.name || episode.title || ('Серия ' + (index + 1)),
          position: episode.episode_position || episode.position || episode.episode_number || (index + 1),
          duration: episode.duration || ''
        };
      }).filter(function (episode) { return episode.id !== null && typeof episode.id !== 'undefined'; });
      renderEpisodes();
    });
  }

  function renderEpisodes() {
    var host = $('episodeList');
    var detail = state.detail;
    clear(host);
    if (!detail.episodes.length) {
      host.innerHTML = '<p class="search-state">' +
        (detail.seasonId ? 'В этом сезоне пока нет серий.' : 'Список серий недоступен для этого фильма.') + '</p>';
      return;
    }
    detail.episodes.forEach(function (episode) {
      var button = el('button', 'episode focusable');
      var num = el('span', 'num', episode.position);
      var body = el('span', 'ep-body');
      var name = el('span', 'ep-name', episode.name);
      var meta = el('span', 'ep-meta', episode.duration ? formatTime(parseDuration(episode.duration)) : '');
      body.appendChild(name);
      body.appendChild(meta);
      button.appendChild(num);
      button.appendChild(body);
      button.onclick = function () { playEpisode(episode); };
      host.appendChild(button);
    });
  }

  function playEpisode(episode) {
    var detail = state.detail;
    var movie = detail.movie;
    var typeId = episode.raw && (episode.raw.file_type_id || episode.raw.fileTypeId) || 4;
    var resumeAt = 0;
    var last = lastEpisodeInfo(movie);
    if (last && Number(last.episode_id) === Number(episode.id)) resumeAt = Number(last.episode_watch_time || 0);
    if (episode.raw && Number(episode.raw.watch_time || 0) > resumeAt) resumeAt = Number(episode.raw.watch_time);
    if (episode.raw && Array.isArray(episode.raw.sources) && episode.raw.sources.length) {
      playById(episode.id, typeId, {
        title: movieTitle(movie),
        subtitle: episode.name,
        movieId: movie.id,
        seasonId: detail.seasonId,
        episodeId: episode.id,
        startAt: resumeAt,
        trackProgress: true,
        typeId: typeId,
        fallbackSources: Belet.sourcesFrom(episode.raw)
      });
      return;
    }
    playById(episode.id, typeId, {
      title: movieTitle(movie),
      subtitle: episode.name,
      movieId: movie.id,
      seasonId: detail.seasonId,
      episodeId: episode.id
    });
  }

  function playMovieOrResume() {
    var movie = state.detail.movie;
    var lastEpisode;
    if (!movie) return;
    lastEpisode = lastEpisodeInfo(movie);
    if (Number(movie.type_id) === 2 && !(lastEpisode && (lastEpisode.episode_id || lastEpisode.episodeId)) &&
        state.detail.episodes.length) {
      playEpisode(state.detail.episodes[0]);
      return;
    }
    if (Number(movie.type_id) === 2 && lastEpisode && (lastEpisode.episode_id || lastEpisode.episodeId)) {
      var info = lastEpisode;
      var episode = {
        id: info.episode_id || info.episodeId,
        name: info.episode_name || 'Серия',
        position: info.episode_position,
        duration: info.episode_duration,
        raw: null
      };
      if (state.detail.seasonId && info.season_id && Number(state.detail.seasonId) !== Number(info.season_id)) {
        selectSeason(info.season_id);
      }
      playEpisode(episode);
      return;
    }
    playById(movie.id, movie.type_id || 1, {
      title: movieTitle(movie),
      subtitle: movie.year ? String(movie.year) : '',
      movieId: movie.id,
      startAt: Number(movie.watch_time || 0),
      seasonId: state.detail.seasonId,
      trackProgress: true
    });
  }

  function playById(id, typeId, options) {
    options = options || {};
    options.title = options.title || '';
    openPlayer(options);
    Belet.files(id, typeId, function (err, sources, meta) {
      if (err) {
        if (handleAuthError(err)) return;
        if (options.fallbackSources && options.fallbackSources.length) {
          startSources(options.fallbackSources, options);
          return;
        }
        playerError(describeError(err));
        return;
      }
      startSources(sources, options, meta);
    });
  }

  function playSources(sources, options) {
    options = options || {};
    openPlayer(options);
    startSources(sources || [], options);
  }

  /* ── player ───────────────────────────────────────────────────────── */

  /* Follow belet.tm's HLS.js/MSE path first, with AVPlay and native video as fallbacks. */
  function avplayApi() {
    try {
      if (window.webapis && window.webapis.avplay) return window.webapis.avplay;
    } catch (e) {}
    return null;
  }

  function avplayAvailable() {
    return !!avplayApi() && !state.player.noAvplay;
  }

  function avplaySurface(show) {
    var node = $('avPlayer');
    if (!node) return;
    setHidden(node, !show);
  }

  function isHlsSource(source) {
    if (!source) return false;
    if (/\.m3u8(?:[?#]|$)/i.test(source.url || '')) return true;
    return /(?:^|[\s/+_.-])(?:hls|m3u8|mpegurl|x-mpegurl)(?:$|[\s;,+_.-])/i.test(source.type || '');
  }

  function engineLabel(engine) {
    if (engine === 'hls') return 'MSE';
    if (engine === 'avplay') return 'AVPlay';
    return 'Video';
  }

  function openPlayer(options) {
    var player = state.player;
    cancelPlayback(true);
    screen('player');
    player.active = true;
    player.movie = null;
    player.engine = null;
    player.avPlaying = false;
    player.avError = false;
    player.avOpened = false;
    player.started = false;
    player.reauthorized = false;
    player.attempts = [];
    player.beletSessionId = window.Belet && window.Belet.newPlayerSession ?
      String(window.Belet.newPlayerSession()) : '';
    player.chunkLengths = {};
    player.movieId = options.movieId || null;
    player.seasonId = options.seasonId || null;
    player.episodeId = options.episodeId || null;
    player.title = options.title || '';
    player.subtitle = options.subtitle || '';
    player.startAt = Number(options.startAt || 0);
    player.trackProgress = options.trackProgress !== false;
    player.typeId = options.typeId || null;
    player.reported = 0;
    player.ending = false;
    player.audioPreferenceApplied = false;
    player.subtitlePreferenceApplied = false;
    player.subtitleCues = {};
    player.embeddedCaptionTracks = [];
    player.embeddedCaptionTrack = '';
    player.webOSFrameRecoveryAttempted = false;
    try { if (doc.activeElement && doc.activeElement.blur) doc.activeElement.blur(); } catch (e) {}
    $('playerTitle').textContent = player.title;
    $('playerSubtitle').textContent = player.subtitle;
    $('playerBadge').textContent = '';
    $('playerCaptions').textContent = '';
    setHidden($('playerCaptions'), true);
    setHidden($('playerStatus'), true);
    setHidden($('playerSpinner'), false);
    avplaySurface(false);
    showOsd(true);
    try { $('video').pause(); } catch (e) {}
    try { $('video').removeAttribute('src'); $('video').load(); } catch (e) {}
  }

  function playerTracks(kind) {
    var player = state.player;
    var video = $('video');
    var source = 'native';
    var list = null;
    var out = [];
    var i;
    if (player.engine === 'hls' && player.hls) {
      list = kind === 'audio' ? player.hls.audioTracks : player.hls.subtitleTracks;
      if (list && list.length) source = 'hls';
      else list = kind === 'audio' ? video.audioTracks : video.textTracks;
    } else if (player.engine === 'native') {
      list = kind === 'audio' ? video.audioTracks : video.textTracks;
    }
    if (list) {
      for (i = 0; i < list.length; i += 1) {
        var track = list[i];
        var language = String(track.lang || track.language ||
          (track.attrs && track.attrs.LANGUAGE) || '').replace(/^\s+|\s+$/g, '');
        var name = String(track.name || track.label || '').replace(/^\s+|\s+$/g, '');
        var key = String(language || name || track.id || i).toLowerCase();
        var label = name && language && name.toLowerCase() !== language.toLowerCase()
          ? name + ' · ' + language : (name || language || ('Дорожка ' + (i + 1)));
        out.push({ index: out.length, engineIndex: i, key: key, label: label, source: source, track: track });
      }
    }
    if (kind === 'subtitle') {
      for (i = 0; i < player.embeddedCaptionTracks.length; i += 1) {
        track = player.embeddedCaptionTracks[i];
        out.push({
          index: out.length,
          engineIndex: -1,
          key: 'caption:' + track.id,
          label: track.label || track.id,
          source: 'embedded-captions',
          track: track
        });
      }
    }
    return out;
  }

  function selectedPlayerTrack(kind, tracks) {
    var player = state.player;
    var video = $('video');
    var i;
    if (kind === 'subtitle' && player.embeddedCaptionTrack) {
      for (i = 0; i < tracks.length; i += 1) {
        if (tracks[i].source === 'embedded-captions' && tracks[i].key === player.embeddedCaptionTrack) return i;
      }
    }
    if (player.engine === 'hls' && player.hls && tracks.length && tracks[0].source === 'hls') {
      i = Number(kind === 'audio' ? player.hls.audioTrack : player.hls.subtitleTrack);
      if (isFinite(i) && i >= 0) {
        for (var selectedIndex = 0; selectedIndex < tracks.length; selectedIndex += 1) {
          if (tracks[selectedIndex].source === 'hls' && tracks[selectedIndex].engineIndex === i) return selectedIndex;
        }
      }
      if (kind === 'audio' && i < 0) return -1;
      if (kind === 'subtitle' && i < 0) return -1;
    }
    for (i = 0; i < tracks.length; i += 1) {
      if (kind === 'audio' && tracks[i].track.enabled) return i;
      if (kind === 'subtitle' && tracks[i].track.mode === 'showing') return i;
    }
    return -1;
  }

  function playerTrackPreference(kind) {
    var key = kind === 'subtitle' ? 'belet.player.subtitle.v2' : 'belet.player.' + kind;
    try { return localStorage.getItem(key) || ''; }
    catch (e) { return ''; }
  }

  function savePlayerTrackPreference(kind, value) {
    var key = kind === 'subtitle' ? 'belet.player.subtitle.v2' : 'belet.player.' + kind;
    try {
      if (value) localStorage.setItem(key, value);
      else localStorage.removeItem(key);
    } catch (e) {}
  }

  function preferredSubtitleTrackIndex(tracks) {
    var i;
    var track;
    var label;
    for (i = 0; i < tracks.length; i += 1) {
      track = tracks[i];
      label = String(track.key || '') + ' ' + String(track.label || '');
      if (/(^|[^a-z])ru(?:ssian|s)?([^a-z]|$)|рус/i.test(label)) return i;
    }
    for (i = 0; i < tracks.length; i += 1) {
      if (tracks[i].track && tracks[i].track.default) return i;
    }
    return tracks.length ? 0 : -1;
  }

  function applyPlayerTrack(kind, index, key, source) {
    var player = state.player;
    var tracks = playerTracks(kind);
    var i;
    if (kind === 'audio') {
      if (source === 'hls' && player.hls) player.hls.audioTrack = index < 0 ? -1 : tracks[index].engineIndex;
      else if (index >= 0 && tracks[index]) {
        for (i = 0; i < tracks.length; i += 1) tracks[i].track.enabled = (i === index);
      }
      savePlayerTrackPreference('audio', index < 0 ? '' : key);
    } else if (index < 0) {
      player.embeddedCaptionTrack = '';
      if (player.hls) {
        player.hls.subtitleTrack = -1;
        player.hls.subtitleDisplay = false;
      }
      for (i = 0; i < tracks.length; i += 1) {
        if (tracks[i].source === 'native' && tracks[i].track) tracks[i].track.mode = 'disabled';
      }
      savePlayerTrackPreference('subtitle', 'none');
    } else if (source === 'hls' && player.hls) {
      player.embeddedCaptionTrack = '';
      player.hls.subtitleTrack = tracks[index].engineIndex;
      player.hls.subtitleDisplay = true;
      savePlayerTrackPreference('subtitle', key);
    } else if (source === 'embedded-captions') {
      player.embeddedCaptionTrack = key;
      if (player.hls) {
        player.hls.subtitleTrack = -1;
        player.hls.subtitleDisplay = false;
      }
      savePlayerTrackPreference('subtitle', key);
    } else {
      player.embeddedCaptionTrack = '';
      for (i = 0; i < tracks.length; i += 1) tracks[i].track.mode = (i === index) ? 'showing' : 'disabled';
      savePlayerTrackPreference('subtitle', key);
    }
    updatePlayerTrackButtons();
    showOsd(true);
  }

  function applyStoredPlayerTrackPreference(kind) {
    var player = state.player;
    var tracks = playerTracks(kind);
    var pref = playerTrackPreference(kind);
    var appliedKey = kind === 'audio' ? 'audioPreferenceApplied' : 'subtitlePreferenceApplied';
    var i;
    if (player[appliedKey] || !tracks.length) return;
    player[appliedKey] = true;
    if (kind === 'subtitle' && pref === 'none') {
      applyPlayerTrack('subtitle', -1, '', tracks[0].source);
      return;
    }
    if (pref) {
      for (i = 0; i < tracks.length; i += 1) {
        if (tracks[i].key === pref) {
          applyPlayerTrack(kind, i, tracks[i].key, tracks[i].source);
          return;
        }
      }
    }
    if (kind === 'subtitle') {
      i = preferredSubtitleTrackIndex(tracks);
      if (i >= 0) applyPlayerTrack('subtitle', i, tracks[i].key, tracks[i].source);
    }
  }

  function updatePlayerTrackButtons() {
    var audioButton = $('playerAudioTracks');
    var subtitleButton = $('playerSubtitleTracks');
    var audioValue = $('playerAudioTrackValue');
    var subtitleValue = $('playerSubtitleTrackValue');
    var audioTracks = playerTracks('audio');
    var subtitleTracks = playerTracks('subtitle');
    var audioIndex = selectedPlayerTrack('audio', audioTracks);
    var subtitleIndex = selectedPlayerTrack('subtitle', subtitleTracks);
    var audioLabel = audioTracks.length ? (audioIndex < 0 ? 'Авто' : audioTracks[audioIndex].label) : 'Нет дорожек';
    var subtitleLabel = subtitleIndex < 0
      ? (subtitleTracks.length ? 'Выкл.' : 'Нет в видео')
      : subtitleTracks[subtitleIndex].label;
    var audioLabelText = audioTracks.length ? audioLabel : 'Нет дорожек';
    audioButton.disabled = !audioTracks.length;
    subtitleButton.disabled = !subtitleTracks.length;
    audioValue.textContent = audioLabelText;
    subtitleValue.textContent = subtitleLabel;
    audioButton.setAttribute('aria-label', 'Озвучка: ' + audioLabelText);
    subtitleButton.setAttribute('aria-label', 'Субтитры: ' + subtitleLabel);
    syncPlayerCaptions();
  }

  function syncPlayerCaptions() {
    var node = $('playerCaptions');
    var video = $('video');
    var player = state.player;
    var tracks = video && video.textTracks;
    var lines = [];
    var trackCount = tracks ? tracks.length : 0;
    var cues;
    var i, j, text;
    if (!node) return;
    if (player.engine !== 'hls' || !player.hls ||
        (player.hls.subtitleTrack < 0 && !player.embeddedCaptionTrack)) {
      node.textContent = '';
      setHidden(node, true);
      return;
    }
    var selectedCueKey = player.embeddedCaptionTrack
      ? 'captions:' + player.embeddedCaptionTrack.substring(8)
      : 'subtitles' + player.hls.subtitleTrack;
    var selectedCues = player.subtitleCues[selectedCueKey] || [];
    var currentTime = Number(video.currentTime) || 0;
    for (i = 0; i < selectedCues.length; i += 1) {
      if (selectedCues[i].startTime <= currentTime && selectedCues[i].endTime >= currentTime) {
        text = String(selectedCues[i].text || selectedCues[i].textContent || '')
          .replace(/<[^>]*>/g, '').replace(/&nbsp;/gi, ' ');
        if (text) lines.push(text);
      }
    }
    for (i = 0; i < trackCount; i += 1) {
      if (tracks[i].mode === 'disabled') continue;
      cues = tracks[i].activeCues;
      if (!lines.length && cues) {
        for (j = 0; j < cues.length; j += 1) {
          text = String(cues[j].text || cues[j].textContent || '').replace(/<[^>]*>/g, '').replace(/&nbsp;/gi, ' ');
          if (text) lines.push(text);
        }
      }
      if (tracks[i].mode === 'showing') tracks[i].mode = 'hidden';
    }
    node.textContent = lines.join('\n');
    setHidden(node, !lines.length);
  }

  function storeSubtitleCues(cueKey, incomingCues) {
    var player = state.player;
    var currentTime = Number($('video').currentTime) || 0;
    var oldestTime = Math.max(0, currentTime - 60);
    var newestTime = currentTime + 300;
    var candidates = (player.subtitleCues[cueKey] || []).concat(incomingCues || []);
    var merged = [];
    var seen = {};
    var i, cue, startTime, endTime, text, signature;
    for (i = 0; i < candidates.length; i += 1) {
      cue = candidates[i];
      if (!cue) continue;
      startTime = Number(cue.startTime);
      endTime = Number(cue.endTime);
      if (!isFinite(startTime) || !isFinite(endTime) || endTime < oldestTime || startTime > newestTime) continue;
      text = String(cue.text || cue.textContent || '');
      signature = JSON.stringify([startTime, endTime, text]);
      if (seen[signature]) continue;
      seen[signature] = true;
      merged.push(cue);
    }
    merged.sort(function (left, right) { return left.startTime - right.startTime; });
    if (merged.length > 1000) merged = merged.slice(merged.length - 1000);
    player.subtitleCues[cueKey] = merged;
  }

  function openPlayerTrackSelector(kind) {
    var tracks = playerTracks(kind);
    var selected = selectedPlayerTrack(kind, tracks);
    var actions = [];
    var focusIndex = -1;
    var i;
    if (!tracks.length) {
      toast(kind === 'audio' ? 'В потоке нет отдельных аудиодорожек' : 'В этом видео нет субтитров', 2600);
      return;
    }
    state.mainFocus = null;
    if (kind === 'audio' && tracks[0].source === 'hls') {
      actions.push({
        label: (selected < 0 ? '✓ ' : '') + 'Авто',
        onSelect: function () { applyPlayerTrack('audio', -1, '', 'hls'); }
      });
      if (selected < 0) focusIndex = 0;
    }
    if (kind === 'subtitle') {
      actions.push({
        label: (selected < 0 ? '✓ ' : '') + 'Выкл.',
        onSelect: function () { applyPlayerTrack('subtitle', -1, '', tracks[0].source); }
      });
      if (selected < 0) focusIndex = 0;
    }
    for (i = 0; i < tracks.length; i += 1) {
      (function (track, index) {
        actions.push({
          label: (selected === index ? '✓ ' : '') + track.label,
          onSelect: function () { applyPlayerTrack(kind, index, track.key, track.source); }
        });
        if (selected === index) focusIndex = actions.length - 1;
      }(tracks[i], i));
    }
    dialog(kind === 'audio' ? 'Озвучка' : 'Субтитры',
      kind === 'subtitle' ? 'Русские субтитры включаются автоматически, если они есть.' : 'Выберите нужную дорожку.',
      actions, focusIndex);
  }

  function focusPlayerTrack(kind) {
    var button = $(kind === 'audio' ? 'playerAudioTracks' : 'playerSubtitleTracks');
    showOsd(true);
    if (button && !button.disabled) button.focus();
    else toast(kind === 'audio' ? 'В потоке нет отдельных аудиодорожек' : 'В этом видео нет субтитров', 2600);
  }

  function startSources(sources, options, meta) {
    var player = state.player;
    sources = (sources || []).filter(function (source) { return source && source.url; }).map(function (source) {
      var proxied = (window.Belet && window.Belet.proxyUrl) ? window.Belet.proxyUrl(source.url) : source.url;
      if (proxied === source.url) return source;
      return { url: proxied, filename: source.filename, quality: source.quality, type: source.type };
    });
    if (!sources.length) {
      playerError('Сервис не предоставил видеопоток для этого фильма.');
      return;
    }
    sources.sort(function (a, b) {
      var aHls = isHlsSource(a) ? 0 : 1;
      var bHls = isHlsSource(b) ? 0 : 1;
      if (aHls !== bHls) return aHls - bHls;
      return (parseInt(b.quality, 10) || 0) - (parseInt(a.quality, 10) || 0);
    });
    player.sources = sources;
    if (meta && meta.sessionId) player.beletSessionId = String(meta.sessionId);
    if (window.Belet && window.Belet.newPlayerSession && meta && meta.sessionId) {
      window.Belet.newPlayerSession(player.beletSessionId);
    }
    player.chunkLengths = {};
    player.audioPreferenceApplied = false;
    player.subtitlePreferenceApplied = false;
    player.subtitleCues = {};
    player.sourceIndex = 0;
    player.strategyIndex = 0;
    player.failed = false;
    player.movie = options || {};
    state.playbackInfo = 'источников: ' + sources.length + ' · ' + hostOf(sources[0].url);
    beginAttempt();
  }

  function hostOf(url) {
    var proxied = String(url || '').match(/^https?:\/\/[^\/]+\/__proxy\/([^\/?#]+)/i);
    if (proxied) return proxied[1];
    var match = String(url || '').match(/^https?:\/\/([^\/]+)/i);
    return match ? match[1] : '—';
  }

  function strategiesFor(source) {
    var list = [];
    var hlsWorks = false;
    try { hlsWorks = !!(window.Hls && window.Hls.isSupported()); } catch (e) {}
    if (isHlsSource(source) && hlsWorks) list.push('hls');
    if (avplayAvailable()) list.push('avplay');
    list.push('native');
    return list;
  }

  function beginAttempt() {
    var player = state.player;
    var source = player.sources[player.sourceIndex];
    var strategies;
    if (!source) { attemptFailed('нет источников'); return; }
    strategies = strategiesFor(source);
    player.strategies = strategies;
    if (player.strategyIndex >= strategies.length) { attemptFailed('движки исчерпаны'); return; }
    player.engine = strategies[player.strategyIndex];
    player.started = false;
    $('playerBadge').textContent = (source.quality || 'HLS') + ' · ' + engineLabel(player.engine);
    updatePlayerTrackButtons();
    setHidden($('playerSpinner'), false);
    setHidden($('playerStatus'), true);
    armWatchdog();
    if (player.engine === 'hls') startHls(source);
    else if (player.engine === 'avplay') startAvplaySource(source);
    else startNativeVideo(source);
  }

  function attemptFailed(reason) {
    var player = state.player;
    var detail;
    player.attempts.push(engineLabel(player.engine) + ': ' + reason);
    disarmWatchdog();
    teardownEngine();
    if (player.strategyIndex + 1 < (player.strategies || []).length) {
      player.strategyIndex += 1;
      beginAttempt();
      return;
    }
    if (player.sourceIndex + 1 < player.sources.length) {
      player.sourceIndex += 1;
      player.strategyIndex = 0;
      beginAttempt();
      return;
    }
    detail = player.attempts.slice(-3).join('; ');
    player.failed = true;
    state.playbackInfo = 'ошибка · ' + detail;
    playerError('Не удалось воспроизвести поток (' + detail + '). Проверьте подписку и соединение.');
  }

  function armWatchdog() {
    disarmWatchdog();
    state.player.watchdog = setTimeout(function () {
      if (state.player.active && !state.player.started) attemptFailed('нет старта за 15 с');
    }, 15000);
  }

  function disarmWatchdog() {
    if (state.player.watchdog) {
      clearTimeout(state.player.watchdog);
      state.player.watchdog = null;
    }
  }

  function onPlaybackStarted() {
    var player = state.player;
    player.started = true;
    state.playbackInfo = 'ok · ' + engineLabel(player.engine) + ' · ' + hostOf((player.sources[player.sourceIndex] || {}).url);
    disarmWatchdog();
    setHidden($('playerSpinner'), true);
    setHidden($('playerStatus'), true);
    hideOsdSoon();
    scheduleWebOSFrameRecovery();
  }

  function hlsHasVideoTrack(hls) {
    var levels = hls && hls.levels ? hls.levels : [];
    var i;
    var codecs;
    for (i = 0; i < levels.length; i += 1) {
      if (levels[i].videoCodec) return true;
      codecs = String((levels[i].attrs && levels[i].attrs.CODECS) || levels[i].codecs || '');
      if (/(?:avc1|avc3|hvc1|hev1|vp09|vp9|av01|mp4v|theora)/i.test(codecs)) return true;
    }
    return false;
  }

  function scheduleWebOSFrameRecovery() {
    var player = state.player;
    var video = $('video');
    var startTime = Number(video.currentTime) || 0;
    if (!window.__beletWebOS || player.engine !== 'hls' || player.webOSFrameRecoveryAttempted ||
        !hlsHasVideoTrack(player.hls)) return;
    if (player.webOSFrameRecoveryTimer) clearTimeout(player.webOSFrameRecoveryTimer);
    player.webOSFrameRecoveryTimer = setTimeout(function () {
      var currentTime;
      var targetTime;
      var duration;
      player.webOSFrameRecoveryTimer = null;
      if (!player.active || player.engine !== 'hls' || !player.hls || video.paused) return;
      currentTime = Number(video.currentTime);
      if (!isFinite(currentTime) || currentTime < startTime + 0.15) return;
      targetTime = currentTime + 0.1;
      duration = Number(video.duration);
      if (isFinite(duration) && duration > 0 && targetTime >= duration) targetTime = currentTime - 0.1;
      if (targetTime <= currentTime || targetTime < 0) return;
      player.webOSFrameRecoveryAttempted = true;
      try { video.currentTime = targetTime; }
      catch (e) { player.webOSFrameRecoveryAttempted = false; }
    }, 1800);
  }

  function attachVideoEvents() {
    var video = $('video');
    video.onloadedmetadata = function () {
      var startAt = state.player.startAt;
      applyStoredPlayerTrackPreference('audio');
      applyStoredPlayerTrackPreference('subtitle');
      updatePlayerTrackButtons();
      if (startAt > 5 && isFinite(video.duration) && startAt < video.duration - 20) {
        try { video.currentTime = startAt; } catch (e) {}
        toast('Продолжаем с ' + formatTime(startAt), 2600);
      }
      setHidden($('playerSpinner'), true);
      updateProgress();
    };
    video.oncanplay = function () { setHidden($('playerSpinner'), true); };
    video.onwaiting = function () { setHidden($('playerSpinner'), false); };
    video.onplaying = function () { onPlaybackStarted(); };
    video.onerror = function () {
      if (state.player.engine === 'avplay') return;
      var code = video.error ? video.error.code : 0;
      attemptFailed('video' + (code ? ' ' + code : ''));
    };
    video.onended = function () {
      state.player.ending = true;
      reportProgress();
      exitPlayer();
    };
  }

  function detachVideoEvents() {
    var video = $('video');
    try {
      video.onloadedmetadata = null;
      video.oncanplay = null;
      video.onwaiting = null;
      video.onplaying = null;
      video.onerror = null;
      video.onended = null;
    } catch (e) {}
  }

  function mediaRequestSetup(xhr, url) {
    var target;
    if (!xhr || !window.Belet || !window.Belet.mediaHeaders) return;
    target = window.Belet.proxyUrl ? window.Belet.proxyUrl(url) : url;
    try { if (xhr.readyState === 0) xhr.open('GET', target, true); } catch (e) {}
    var headers = window.Belet.mediaHeaders(state.player.beletSessionId, false, null);
    for (var key in headers) {
      if (!Object.prototype.hasOwnProperty.call(headers, key)) continue;
      try { xhr.setRequestHeader(key, headers[key]); } catch (e) {}
    }
  }

  function beletHlsLoaderClass(hls, isFragment) {
    var BaseLoader = window.Hls && window.Hls.DefaultConfig && window.Hls.DefaultConfig.loader;
    if (!BaseLoader || !window.Belet || !window.Belet.mediaHeaders) return null;
    function BeletLoader(config) {
      this.loader = new BaseLoader(config);
      this.stats = this.loader.stats;
      this.cancelled = false;
    }
    BeletLoader.prototype.load = function (context, config, callbacks) {
      var self = this;
      function send() {
        var level = context && context.frag ? Number(context.frag.level) : -1;
        var chunkLength = isFragment && state.player.chunkLengths ? state.player.chunkLengths[level] : null;
        var headers;
        if (self.cancelled || !state.player.active || (hls && state.player.hls !== hls)) return;
        if (window.Belet && window.Belet.proxyUrl && context && context.url) {
          context.url = window.Belet.proxyUrl(context.url);
        }
        context.headers = context.headers || {};
        headers = window.Belet.mediaHeaders(state.player.beletSessionId, isFragment, chunkLength);
        Object.keys(headers).forEach(function (key) { context.headers[key] = headers[key]; });
        self.loader.load(context, config, callbacks);
        self.stats = self.loader.stats;
      }
      send();
    };
    BeletLoader.prototype.abort = function () {
      this.cancelled = true;
      if (this.loader && this.loader.abort) this.loader.abort();
    };
    BeletLoader.prototype.destroy = function () {
      this.cancelled = true;
      if (this.loader && this.loader.destroy) this.loader.destroy();
      this.loader = null;
    };
    BeletLoader.prototype.getCacheAge = function () {
      return this.loader && this.loader.getCacheAge ? this.loader.getCacheAge() : null;
    };
    BeletLoader.prototype.getResponseHeader = function (name) {
      return this.loader && this.loader.getResponseHeader ? this.loader.getResponseHeader(name) : null;
    };
    return BeletLoader;
  }

  function startHls(source) {
    var player = state.player;
    var video = $('video');
    var hls;
    var requestLoader;
    var fragmentLoader;
    avplaySurface(false);
    try { video.classList.remove('hidden'); } catch (e) {}
    try {
      requestLoader = beletHlsLoaderClass(null, false);
      fragmentLoader = beletHlsLoaderClass(null, true);
      hls = new window.Hls({
        enableWorker: false,
        renderTextTracksNatively: false,
        lowLatencyMode: false,
        backBufferLength: 10,
        maxBufferLength: 30,
        manifestLoadingTimeOut: 15000,
        fragLoadingTimeOut: 15000,
        manifestLoadingMaxRetry: 3,
        manifestLoadingRetryDelay: 500,
        levelLoadingMaxRetry: 2,
        fragLoadingMaxRetry: 3,
        fragLoadingRetryDelay: 500,
        loader: requestLoader || undefined,
        fLoader: fragmentLoader || undefined,
        xhrSetup: requestLoader ? undefined : mediaRequestSetup
      });
    } catch (e) {
      attemptFailed('hls init');
      return;
    }
    player.hls = hls;
    attachVideoEvents();
    if (window.Hls.Events.AUDIO_TRACKS_UPDATED) {
      hls.on(window.Hls.Events.AUDIO_TRACKS_UPDATED, function () {
        applyStoredPlayerTrackPreference('audio');
        updatePlayerTrackButtons();
      });
    }
    if (window.Hls.Events.SUBTITLE_TRACKS_UPDATED) {
      hls.on(window.Hls.Events.SUBTITLE_TRACKS_UPDATED, function () {
        applyStoredPlayerTrackPreference('subtitle');
        updatePlayerTrackButtons();
      });
    }
    ['SUBTITLE_TRACKS_CLEARED', 'SUBTITLE_TRACK_LOADED']
      .forEach(function (eventName) {
        if (!window.Hls.Events[eventName]) return;
        hls.on(window.Hls.Events[eventName], function () {
          applyStoredPlayerTrackPreference('subtitle');
          updatePlayerTrackButtons();
          syncPlayerCaptions();
        });
      });
    if (window.Hls.Events.NON_NATIVE_TEXT_TRACKS_FOUND) {
      hls.on(window.Hls.Events.NON_NATIVE_TEXT_TRACKS_FOUND, function (event, data) {
        var found = data && data.tracks ? data.tracks : [];
        var added = false;
        var i, track, id, exists;
        for (i = 0; i < found.length; i += 1) {
          track = found[i];
          if (!track || track.kind !== 'captions') continue;
          id = String(track._id || track.id || track.label || '');
          if (!id) continue;
          exists = player.embeddedCaptionTracks.some(function (item) { return item.id === id; });
          if (!exists) {
            player.embeddedCaptionTracks.push({ id: id, label: String(track.label || id) });
            added = true;
          }
        }
        if (added && player.hls.subtitleTrack < 0 && !player.embeddedCaptionTrack) {
          player.subtitlePreferenceApplied = false;
          applyStoredPlayerTrackPreference('subtitle');
        }
        updatePlayerTrackButtons();
      });
    }
    if (window.Hls.Events.AUDIO_TRACK_SWITCHED) {
      hls.on(window.Hls.Events.AUDIO_TRACK_SWITCHED, updatePlayerTrackButtons);
    }
    if (window.Hls.Events.SUBTITLE_TRACK_SWITCH) {
      hls.on(window.Hls.Events.SUBTITLE_TRACK_SWITCH, updatePlayerTrackButtons);
    }
    if (window.Hls.Events.CUES_PARSED) {
      hls.on(window.Hls.Events.CUES_PARSED, function (event, data) {
        if (data && data.track && (data.type === 'subtitles' || data.type === 'captions')) {
          var cueKey = String(data.track);
          var tracks = player.hls && player.hls.subtitleTracks ? player.hls.subtitleTracks : [];
          var cueIndex;
          if (data.type === 'captions') {
            cueKey = 'captions:' + cueKey;
          } else if (cueKey === 'default') {
            for (cueIndex = 0; cueIndex < tracks.length; cueIndex += 1) {
              if (tracks[cueIndex].default) { cueKey = 'subtitles' + cueIndex; break; }
            }
            if (cueKey === 'default' && player.hls.subtitleTrack >= 0) {
              cueKey = 'subtitles' + player.hls.subtitleTrack;
            }
          } else if (cueKey.indexOf('subtitles') !== 0) {
            cueKey = 'subtitles' + cueKey;
          }
          storeSubtitleCues(cueKey, data.cues || []);
        }
        syncPlayerCaptions();
      });
    }
    hls.on(window.Hls.Events.ERROR, function (event, data) {
      if (!data || !data.fatal) return;
      var status = data.response && data.response.code ? data.response.code : 0;
      if (status === 401) {
        /* Match belet.tm: refresh the access token before retrying the raw-token request. */
        if (!player.reauthorized && window.Belet && window.Belet.refresh) {
          player.reauthorized = true;
          teardownEngine();
          disarmWatchdog();
          window.Belet.refresh(function (refreshErr) {
            if (!state.player.active) return;
            if (refreshErr) { attemptFailed('hls http 401'); return; }
            window.Belet.newPlayerSession(player.beletSessionId || undefined);
            state.player.strategyIndex = 0;
            beginAttempt();
          });
          return;
        }
        /* Some regional CDN paths still require the HTTP Bearer authorization scheme. */
        if (window.Belet && window.Belet.nextMediaScheme && window.Belet.nextMediaScheme()) {
          teardownEngine();
          disarmWatchdog();
          player.strategyIndex = 0;
          beginAttempt();
          return;
        }
      }
      var code = status ? ' HTTP ' + status : '';
      var failedUrl = data.context && data.context.url ? hostOf(data.context.url) : '';
      attemptFailed('hls ' + (data.details || data.type || 'error') + code + (failedUrl ? ' @ ' + failedUrl : ''));
    });
    hls.on(window.Hls.Events.LEVEL_LOADED, function (event, data) {
      var details = data && data.details;
      var fragments = details && details.fragments;
      if (details && fragments && fragments.length && isFinite(details.totalduration)) {
        player.chunkLengths[data.level] = String(Math.floor(details.totalduration / fragments.length * 1000));
      }
    });
    hls.on(window.Hls.Events.MEDIA_ATTACHED, function () {
      if (!player.active || player.hls !== hls) return;
      /* ExoPlayer consumes Belet's exact source URL and headers. Keep the original
       * manifest intact so HLS.js resolves its relative playlist/segment paths. */
      hls.loadSource(source.url);
    });
    hls.on(window.Hls.Events.MANIFEST_PARSED, function () {
      applyStoredPlayerTrackPreference('audio');
      applyStoredPlayerTrackPreference('subtitle');
      updatePlayerTrackButtons();
      playVideoElement();
    });
    try {
      hls.attachMedia(video);
    } catch (e) {
      attemptFailed('hls attach');
    }
  }

  function startNativeVideo(source) {
    var video = $('video');
    avplaySurface(false);
    try { video.classList.remove('hidden'); } catch (e) {}
    attachVideoEvents();
    try {
      video.src = source.url;
      video.load();
    } catch (e) {
      attemptFailed('video src');
      return;
    }
    playVideoElement();
  }

  function playVideoElement() {
    var player = state.player;
    var video = $('video');
    var startAt = player.startAt;
    var promise;
    if (player.engine === 'avplay') return;
    if (startAt > 5 && isFinite(video.duration) && startAt < video.duration - 20) {
      try { video.currentTime = startAt; } catch (e) {}
    }
    try {
      promise = video.play();
    } catch (e) {
      attemptFailed('play');
      return;
    }
    if (promise && promise['catch']) {
      promise['catch'](function () {
        if (!player.active) return;
        // Most often this is the TV's autoplay policy: the stream is fine, it just waits
        // for a key press. Do not degrade the engine in that case.
        disarmWatchdog();
        showOsd(true);
        playerMessage('Нажмите OK, чтобы начать воспроизведение');
      });
    }
  }

  function startAvplaySource(source) {
    var player = state.player;
    var api = avplayApi();
    var failed = false;
    if (!api) { player.noAvplay = true; attemptFailed('avplay недоступен'); return; }
    player.avPlaying = false;
    player.avOpened = false;
    avplaySurface(true);
    try { $('video').classList.add('hidden'); } catch (e) {}
    function fail(reason) {
      if (failed || !player.active) return;
      failed = true;
      attemptFailed(reason || 'avplay error');
    }
    try {
      api.open(source.url);
      player.avOpened = true;
      try { if (api.setStreamingProperty) api.setStreamingProperty('USER_AGENT', 'belet_films_android'); } catch (e) {}
      api.setDisplayRect(0, 0, window.innerWidth || 1920, window.innerHeight || 1080);
      api.setListener({
        onbufferingstart: function () { setHidden($('playerSpinner'), false); },
        onbufferingprogress: function () {},
        onbufferingcomplete: function () { setHidden($('playerSpinner'), true); },
        oncurrentplaytime: function (ms) {
          player.avTime = (Number(ms) || 0) / 1000;
          if (!player.avPlaying) {
            player.avPlaying = true;
            onPlaybackStarted();
          }
        },
        onstreamcompleted: function () {
          player.ending = true;
          reportProgress();
          exitPlayer();
        },
        onerror: function (error) {
          var code = error && (error.code || error.name || error.message);
          fail('avplay error' + (code ? ' ' + code : ''));
        }
      });
      api.prepareAsync(function () {
        if (!player.active || player.engine !== 'avplay') return;
        try {
          if (player.startAt > 5) api.seekTo(Math.round(player.startAt * 1000));
          api.play();
          player.avPlaying = true;
          setHidden($('playerSpinner'), true);
          hideOsdSoon();
          startAvplayTicker();
        } catch (e) {
          fail('avplay play');
        }
      }, function (error) {
        var code = error && (error.code || error.name || error.message);
        fail('avplay prepare' + (code ? ' ' + code : ''));
      });
    } catch (e) {
      fail('avplay open');
    }
  }

  function stopAvplay() {
    var api = avplayApi();
    var player = state.player;
    stopAvplayTicker();
    player.avPlaying = false;
    if (!api || !player.avOpened) return;
    player.avOpened = false;
    try { api.stop(); } catch (e) {}
    try { api.close(); } catch (e) {}
  }

  function startAvplayTicker() {
    stopAvplayTicker();
    state.player.ticker = setInterval(function () {
      if (!state.player.active || state.player.engine !== 'avplay') return;
      var api = avplayApi();
      if (!api) return;
      try {
        state.player.avDuration = (Number(api.getDuration()) || 0) / 1000;
        state.player.avTime = (Number(api.getCurrentTime()) || 0) / 1000;
      } catch (e) {}
      updateProgress();
    }, 500);
  }

  function stopAvplayTicker() {
    if (state.player.ticker) {
      clearInterval(state.player.ticker);
      state.player.ticker = null;
    }
  }

  function teardownEngine() {
    var player = state.player;
    var video = $('video');
    if (player.webOSFrameRecoveryTimer) {
      clearTimeout(player.webOSFrameRecoveryTimer);
      player.webOSFrameRecoveryTimer = null;
    }
    stopAvplayTicker();
    if (player.hls) {
      try { player.hls.destroy(); } catch (e) {}
      player.hls = null;
    }
    stopAvplay();
    avplaySurface(false);
    detachVideoEvents();
    try { video.pause(); } catch (e) {}
    try {
      video.removeAttribute('src');
      video.load();
    } catch (e) {}
    try { video.classList.remove('hidden'); } catch (e) {}
  }

  function playbackNow() {
    var player = state.player;
    if (player.engine === 'avplay') {
      var api = avplayApi();
      var current = Number(player.avTime) || 0;
      var duration = Number(player.avDuration) || 0;
      if (api) {
        try { current = (Number(api.getCurrentTime()) || 0) / 1000 || current; } catch (e) {}
        try { duration = (Number(api.getDuration()) || 0) / 1000 || duration; } catch (e) {}
      }
      return { current: current, duration: duration, paused: !player.avPlaying, buffered: 0 };
    }
    var video = $('video');
    var buffered = 0;
    if (video.buffered && video.buffered.length) {
      try { buffered = video.buffered.end(video.buffered.length - 1) / (video.duration || 1); } catch (e) {}
    }
    return { current: video.currentTime || 0, duration: video.duration || 0, paused: !!video.paused, buffered: buffered };
  }

  function playerMessage(text) {
    var node = $('playerStatus');
    node.textContent = text;
    setHidden(node, false);
  }

  function playerError(text) {
    setHidden($('playerSpinner'), true);
    playerMessage(text);
    showOsd(true);
  }

  function togglePlayback() {
    var player = state.player;
    if (player.engine === 'avplay') {
      var api = avplayApi();
      if (!api) return;
      try {
        if (player.avPlaying) {
          api.pause();
          player.avPlaying = false;
          reportProgress();
        } else {
          api.play();
          player.avPlaying = true;
          hideOsdSoon();
        }
      } catch (e) {
        playerMessage('Не удалось управлять воспроизведением');
      }
      showOsd(true);
      return;
    }
    var video = $('video');
    var promise;
    if (!video.src && !player.hls) return;
    if (video.paused) {
      promise = video.play();
      if (promise && promise['catch']) {
        promise['catch'](function () { playerMessage('Не удалось начать воспроизведение'); });
      }
    } else {
      video.pause();
      reportProgress();
    }
    showOsd(true);
  }

  function seek(delta) {
    var player = state.player;
    var info = playbackNow();
    var target;
    if (!info.duration) return;
    target = Math.max(0, Math.min(info.duration - 1, info.current + delta));
    if (player.engine === 'avplay') {
      var api = avplayApi();
      if (api) {
        try { api.seekTo(Math.round(target * 1000)); } catch (e) {}
      }
      player.avTime = target;
    } else {
      try { $('video').currentTime = target; } catch (e) {}
    }
    toast((delta > 0 ? '▶▶ +' : '◀◀ -') + Math.abs(delta) + ' сек', 1200);
    showOsd(true);
    reportProgress();
  }

  function updateProgress() {
    var info = playbackNow();
    var duration = info.duration || 0;
    var current = info.current || 0;
    var percent = duration ? (current / duration) * 100 : 0;
    var buffered = (info.buffered || 0) * 100;
    $('progressFill').style.width = percent + '%';
    $('progressKnob').style.left = percent + '%';
    $('progressBuffer').style.width = Math.min(100, buffered) + '%';
    $('timeNow').textContent = formatTime(current);
    $('timeTotal').textContent = formatTime(duration);
    state.player.duration = duration;
    if (state.player.trackProgress && duration && current - state.player.reported > 20 && !info.paused) {
      state.player.reported = current;
      reportProgress();
    }
  }

  function reportProgress() {
    var player = state.player;
    var info = playbackNow();
    if (!player.active || !player.trackProgress || !player.movieId) return;
    if (!isFinite(info.current) || info.current < 3) return;
    Belet.lastWatchTime(player.movieId, player.seasonId, info.current, info.duration, function (err) {
      if (err && err.kind === 'auth') handleAuthError(err);
    });
  }

  function hideOsdSoon() {
    if (state.player.osdTimer) clearTimeout(state.player.osdTimer);
    state.player.osdTimer = setTimeout(function () {
      if (state.player.active && !playbackNow().paused) showOsd(false);
    }, 4200);
  }

  function showOsd(on) {
    $('player').classList.toggle('osd-on', on !== false);
    if (on !== false) hideOsdSoon();
  }

  function exitPlayer() {
    var detailMovie = state.detail.movie;
    reportProgress();
    cancelPlayback(true);
    if (detailMovie) {
      screen('detail');
      state.mainFocus = $('detailPlay');
      setTimeout(function () { $('detailPlay').focus(); }, 40);
    } else {
      screen(state.previous || 'home');
      state.mainFocus = null;
      setTimeout(function () { focusScreen(); }, 40);
    }
  }

  function cancelPlayback(silent) {
    var player = state.player;
    if (player.active && !silent) reportProgress();
    player.active = false;
    player.ending = false;
    if (player.osdTimer) {
      clearTimeout(player.osdTimer);
      player.osdTimer = null;
    }
    disarmWatchdog();
    teardownEngine();
    showOsd(false);
    syncPlayerCaptions();
  }

  /* ── profile & diagnostics ────────────────────────────────────────── */

  function openProfile() {
    screen('profile');
    state.mainFocus = $('profileRefresh');
    setTimeout(function () { $('profileRefresh').focus(); }, 30);
    loadProfile();
  }

  function loadProfile(attempt) {
    var retryAttempt = typeof attempt === 'number' ? attempt : 0;
    clearProfileTimer();
    $('profilePlan').textContent = retryAttempt ? 'Повторяем загрузку профиля…' : 'Загрузка данных…';
    Belet.profile(function (err, data) {
      if (state.screen !== 'profile') return;
      if (err) {
        if (handleAuthError(err)) return;
        $('profilePlan').textContent = describeError(err);
        if (err.kind === 'network' && retryAttempt < 2) {
          state.profileRetryTimer = setTimeout(function () {
            state.profileRetryTimer = null;
            if (state.screen === 'profile' && Belet.hasSession()) loadProfile(retryAttempt + 1);
          }, 2000);
        }
        return;
      }
      var view = data && data.profile_page_view;
      var info = view && view.user_info_view;
      var subscription = view && view.individual_subscription_view;
      var phone = info && info.phone;
      if (phone) $('profilePhone').textContent = maskPhone(phone);
      if (subscription && subscription.subscription_name) {
        var status = subscription.status_message && subscription.status_message.text;
        $('profilePlan').textContent = subscription.subscription_name + (status ? ' · ' + status : '');
      } else {
        $('profilePlan').textContent = 'Активная подписка не найдена. Проверьте тариф в приложении Belet.';
      }
    });
  }

  function openAbout() {
    if (!Belet.hasSession()) state.previous = 'login';
    screen('about');
    state.mainFocus = $('aboutRetest');
    setTimeout(function () { $('aboutRetest').focus(); }, 30);
    runHealthCheck();
  }

  function runHealthCheck() {
    var host = $('aboutStatus');
    var alertBox = $('aboutClockAlert');
    host.innerHTML = '<div class="about-row"><span>Проверка…</span><span></span></div>';
    if (isClockBlockingHttps()) {
      scheduleClockWatch();
      if (alertBox) {
        alertBox.textContent = clockHelpText();
        setHidden(alertBox, false);
      }
    } else if (alertBox) {
      setHidden(alertBox, true);
    }
    function runProbeAndCheck() {
      function renderDiag(results) {
        var labels = {
          auth: 'Авторизация (beletapis.com)',
          home: 'Каталог (homepage.belet.me)',
          film: 'Видеосервис (film.beletapis.com)'
        };
        var order = ['auth', 'home', 'film'];
        var now = new Date();
        var year = now.getFullYear();
        var timeValid = year >= 2026;
        var bypassed = isClockBypassed();
        var tz = readTizenClock();
        var tzYear = (tz && tz.getFullYear) ? tz.getFullYear() : 0;
        var tzValid = tzYear >= 2026;
        var timeText = formatDateObj(now) +
          (timeValid ? '' : (bypassed ? ' (обход через локальный прокси ТВ)' : ' (не синхронизировано — HTTPS пропущен)'));
        var netOk = isNetworkReady();
        if (alertBox) {
          if (!timeValid && !bypassed) {
            alertBox.textContent = clockHelpText();
            setHidden(alertBox, false);
          } else {
            setHidden(alertBox, true);
          }
        }
        host.innerHTML = '';
        order.forEach(function (key) {
          var value = results[key] || 'нет ответа';
          var row = el('div', 'about-row');
          var name = el('span', '', labels[key]);
          var status = el('span', value === 'ok' ? 'ok' : 'bad', value === 'ok' ? 'доступен' : value);
          row.appendChild(name);
          row.appendChild(status);
          host.appendChild(row);
        });
        var netRow = el('div', 'about-row');
        netRow.appendChild(el('span', '', 'Сеть телевизора'));
        netRow.appendChild(el('span', netOk ? 'ok' : 'bad', networkLabel()));
        host.appendChild(netRow);
        var timeRow = el('div', 'about-row');
        timeRow.appendChild(el('span', '', 'Время браузера (SSL)'));
        timeRow.appendChild(el('span', (timeValid || bypassed) ? 'ok' : 'bad', timeText));
        host.appendChild(timeRow);
        if (tz && tzYear !== year) {
          var tzRow = el('div', 'about-row');
          tzRow.appendChild(el('span', '', 'Время Tizen (настройки ТВ)'));
          tzRow.appendChild(el('span', tzValid ? 'ok' : 'bad',
            formatDateObj(tz) + (tzValid && !timeValid ? ' (задано вручную — браузер ещё на ' + year + ')' : '')));
          host.appendChild(tzRow);
        }
        if (!timeValid && clockProxyState.serverSynced) {
          var srvTimeRow = el('div', 'about-row');
          srvTimeRow.appendChild(el('span', '', 'Время с сервера Belet'));
          srvTimeRow.appendChild(el('span', 'ok', formatDateObj(new Date(Date.now() + clockProxyState.serverOffsetMs))));
          host.appendChild(srvTimeRow);
        }
        if (!timeValid || bypassed || isBypassModeForced()) {
          var proxyRow = el('div', 'about-row');
          proxyRow.appendChild(el('span', '', 'Обход часов ТВ (SSL)'));
          proxyRow.appendChild(el('span', bypassed ? 'ok' : 'bad', clockProxyState.diag));
          host.appendChild(proxyRow);
        }
        var imgRow = el('div', 'about-row');
        var imgValue = el('span', '', 'проверка…');
        imgRow.appendChild(el('span', '', 'Картинки (img.belet.me)'));
        imgRow.appendChild(imgValue);
        host.appendChild(imgRow);
        probeImageHost(function (res) {
          var suffix = '';
          if (mediaProxyState.base) suffix = ' · через прокси ТВ';
          else if (posterStats.recovered > 0) suffix = ' · резерв по http';
          imgValue.className = res.cls;
          imgValue.textContent = res.text + suffix;
        });
        var modelRow = el('div', 'about-row');
        modelRow.appendChild(el('span', '', 'Модель телевизора'));
        modelRow.appendChild(el('span', '', Belet.model()));
        host.appendChild(modelRow);
        var deviceRow = el('div', 'about-row');
        deviceRow.appendChild(el('span', '', 'Идентификатор устройства'));
        deviceRow.appendChild(el('span', '', Belet.device() || '—'));
        host.appendChild(deviceRow);
        var listRow = el('div', 'about-row');
        listRow.appendChild(el('span', '', 'Список устройств Belet'));
        listRow.appendChild(el('span', '', deviceRegistration.state));
        host.appendChild(listRow);
        var playRow = el('div', 'about-row');
        playRow.appendChild(el('span', '', 'Последнее воспроизведение'));
        playRow.appendChild(el('span', '', state.playbackInfo));
        host.appendChild(playRow);
        var sessionRow = el('div', 'about-row');
        sessionRow.appendChild(el('span', '', 'Сессия'));
        sessionRow.appendChild(el('span', '', Belet.hasSession() ? 'активна' : 'не выполнен вход'));
        host.appendChild(sessionRow);
      }
      if (isClockBlockingHttps()) {
        scheduleClockWatch();
        renderDiag({
          auth: 'ожидает обхода SSL (HTTPS пропущен)',
          home: 'ожидает обхода SSL (HTTPS пропущен)',
          film: 'ожидает обхода SSL (HTTPS пропущен)'
        });
        return;
      }
      Belet.healthCheck(renderDiag);
    }
    if (isClockBlockingHttps() && canProbeAnyClockBridge()) {
      probeClockProxy(function () { runProbeAndCheck(); });
      return;
    }
    runProbeAndCheck();
  }

  function logout() {
    if (state.login.loggingOut) return;
    dialog('Выйти из Belet?', 'Локальная сессия будет удалена с телевизора.', [
      {
        label: 'Выйти',
        primary: true,
        onSelect: function () {
          if (state.login.loggingOut) return;
          state.login.loggingOut = true;
          deviceRegistration.state = 'не отправлена';
          resetCatalogueState();
          $('profilePhone').textContent = '';
          $('profilePlan').textContent = '';
          Belet.logout(function (err) {
            state.login.loggingOut = false;
            if (err) toast('Локальная сессия удалена; сервер не подтвердил выход', 4000);
            showLogin();
          });
        }
      },
      { label: 'Отмена' }
    ]);
  }

  /* ── key handling ─────────────────────────────────────────────────── */

  function isBack(key) {
    return key === KEYS.BACK || key === KEYS.ESC || key === KEYS.BACK_ALT;
  }

  function handleBack() {
    var overlay = activeOverlay();
    if (overlay === $('dialog')) {
      closeDialog();
      return true;
    }
    if (overlay === $('numpad') || overlay === $('keyboard')) {
      closeInput();
      return true;
    }
    if (state.screen === 'player') {
      exitPlayer();
      return true;
    }
    if (state.screen === 'detail') {
      screen(state.previous || 'home');
      setTimeout(function () { focusScreen(); }, 40);
      return true;
    }
    if (state.screen === 'about') {
      if (!Belet.hasSession()) {
        screen('login');
        focusLoginStep();
        return true;
      }
      if (state.previous && state.previous !== 'about' && state.previous !== 'login') screen(state.previous);
      else screen('home');
      setTimeout(function () { focusScreen(); }, 40);
      return true;
    }
    if (state.screen === 'browse' || state.screen === 'search' || state.screen === 'profile') {
      if (state.screen === 'browse' && state.browse.mode === 'favorites') {
        screen('profile');
        setTimeout(function () { state.mainFocus = $('profileFavorites'); $('profileFavorites').focus(); }, 40);
        return true;
      }
      screen('home');
      setTimeout(function () { focusScreen(); }, 40);
      return true;
    }
    if (state.screen === 'home') {
      if (!state.backArmed) {
        state.backArmed = true;
        toast('Нажмите RETURN ещё раз, чтобы выйти из Belet', 2600);
        setTimeout(function () { state.backArmed = false; }, 2800);
        return true;
      }
      exitApplication();
      return true;
    }
    if (state.screen === 'login' || state.screen === 'boot') {
      exitApplication();
      return true;
    }
    return true;
  }

  function exitApplication() {
    try {
      if (window.tizen && window.tizen.application) {
        window.tizen.application.getCurrentApplication().exit();
        return;
      }
    } catch (e) {}
    try { window.close(); } catch (e) {}
  }

  function handlePlayerKey(key) {
    var player = state.player;
    var paused = playbackNow().paused;
    var active = doc.activeElement;
    var audioButton = $('playerAudioTracks');
    var subtitleButton = $('playerSubtitleTracks');
    if (key === KEYS.OK) {
      if (active === audioButton) { openPlayerTrackSelector('audio'); return true; }
      if (active === subtitleButton) { openPlayerTrackSelector('subtitle'); return true; }
      // After a failed start, OK retries every engine/source combination once more.
      if (player.failed) {
        player.failed = false;
        player.attempts = [];
        player.sourceIndex = 0;
        player.strategyIndex = 0;
        setHidden($('playerStatus'), true);
        beginAttempt();
        return true;
      }
      togglePlayback();
      return true;
    }
    if (key === KEYS.UP) { focusPlayerTrack('audio'); return true; }
    if (key === KEYS.DOWN) { focusPlayerTrack('subtitle'); return true; }
    if (key === KEYS.LEFT || key === KEYS.REWIND) { seek(-10); return true; }
    if (key === KEYS.RIGHT || key === KEYS.FORWARD) { seek(10); return true; }
    if (key === KEYS.PLAY) {
      if (paused) togglePlayback();
      return true;
    }
    if (key === KEYS.PAUSE) {
      if (!paused) togglePlayback();
      showOsd(true);
      return true;
    }
    if (key === KEYS.PLAY_PAUSE) { togglePlayback(); return true; }
    if (key === KEYS.STOP) { exitPlayer(); return true; }
    return false;
  }

  on(doc, 'keydown', function (event) {
    var key = event.keyCode;
    var handled = false;

    if (!hasClass($('dialog'), 'hidden')) {
      if (isBack(key)) { closeDialog(); handled = true; }
      else if (key === KEYS.OK || event.key === 'Enter') handled = activateDialogSelection();
      else if (key === KEYS.LEFT || key === KEYS.RIGHT || key === KEYS.UP || key === KEYS.DOWN) handled = move({
        37: 'left', 38: 'up', 39: 'right', 40: 'down'
      }[key]);
      if (handled) event.preventDefault();
      return;
    }

    if (!hasClass($('numpad'), 'hidden') || !hasClass($('keyboard'), 'hidden')) {
      if (isBack(key)) { closeInput(); handled = true; }
      else if (!hasClass($('numpad'), 'hidden') && key >= 48 && key <= 57) { inputAppend(String(key - 48)); handled = true; }
      else if (!hasClass($('numpad'), 'hidden') && key >= 96 && key <= 105) { inputAppend(String(key - 96)); handled = true; }
      else if (key === 8 || (!hasClass($('keyboard'), 'hidden') && key === 46)) { inputDelete(); handled = true; }
      else if (key === KEYS.LEFT || key === KEYS.RIGHT || key === KEYS.UP || key === KEYS.DOWN) handled = move({
        37: 'left', 38: 'up', 39: 'right', 40: 'down'
      }[key]);
      else if (!hasClass($('keyboard'), 'hidden') && key !== KEYS.OK &&
               !event.ctrlKey && !event.metaKey && !event.altKey &&
               typeof event.key === 'string' && event.key.length === 1) {
        inputAppend(event.key);
        handled = true;
      }
      if (handled) event.preventDefault();
      return;
    }

    if (state.screen === 'player') {
      handled = handlePlayerKey(key);
      if (!handled && event.key === 'Enter') handled = handlePlayerKey(KEYS.OK);
      if (isBack(key)) handled = handleBack();
      if (handled) event.preventDefault();
      return;
    }

    if (isBack(key)) {
      handled = handleBack();
      if (handled) event.preventDefault();
      return;
    }

    if (key === KEYS.LEFT || key === KEYS.RIGHT || key === KEYS.UP || key === KEYS.DOWN) {
      handled = move({ 37: 'left', 38: 'up', 39: 'right', 40: 'down' }[key]);
      if (handled) event.preventDefault();
      return;
    }

    if (key === KEYS.OK) {
      // Chromium on Tizen turns OK/Enter into a click on the focused element.
      return;
    }
  });

  /* ── wiring ───────────────────────────────────────────────────────── */

  function wire() {
    $('nav').querySelectorAll('.nav-item').forEach(function (item) {
      item.onclick = function () {
        var target = item.getAttribute('data-nav');
        if (target === 'home') { if (!state.homeLoaded) loadHome(true); else { screen('home'); focusFirst($('home')); } }
        else if (target === 'browse') { loadCategories(function () { openBrowse(); }); }
        else if (target === 'search') openSearch();
        else if (target === 'profile') openProfile();
      };
    });

    $('phoneDisplay').onclick = editPhone;
    $('methodPrev').onclick = function () { cycleMethod(-1); };
    $('methodDisplay').onclick = function () {
      if (state.login.otpFallback || !state.login.methods.length) loadOtpMethods(0);
      else cycleMethod(1);
    };
    $('methodNext').onclick = function () { cycleMethod(1); };
    $('sendCode').onclick = function () { sendCode(); };
    $('toQr').onclick = function () { startQr(0); };
    $('codeDisplay').onclick = editCode;
    $('verifyCode').onclick = verifyCode;
    $('resendCode').onclick = function () { sendCode(true); };
    $('backToPhone').onclick = function () {
      state.login.code = '';
      state.login.tempToken = '';
      $('loginCode').classList.add('hidden');
      $('loginPhone').classList.remove('hidden');
      $('loginTitle').textContent = 'Вход в Belet';
      $('loginHint').textContent = 'Введите номер телефона, привязанный к аккаунту Belet.';
      state.mainFocus = $('phoneDisplay');
      renderCodeValue();
      updatePhoneDisplay();
      if (!state.login.methods.length || state.login.otpFallback) loadOtpMethods(0);
      $('phoneDisplay').focus();
    };
    $('qrRefresh').onclick = function () { startQr(0); };
    $('toPhone').onclick = function () {
      stopQr();
      $('loginQr').classList.add('hidden');
      $('loginPhone').classList.remove('hidden');
      $('loginTitle').textContent = 'Вход в Belet';
      $('loginHint').textContent = 'Введите номер телефона, привязанный к аккаунту Belet.';
      state.mainFocus = $('phoneDisplay');
      updatePhoneDisplay();
      if (!state.login.methods.length || state.login.otpFallback) loadOtpMethods(0);
      $('phoneDisplay').focus();
    };
    $('loginHelp').onclick = openAbout;

    $('numpadDelete').onclick = inputDelete;
    $('numpadClear').onclick = inputClear;
    $('numpadDone').onclick = inputDone;
    $('kbDelete').onclick = inputDelete;
    $('kbClear').onclick = inputClear;
    $('kbDone').onclick = inputDone;

    $('heroPlay').onclick = function () {
      if (!state.home.hero) return;
      openDetail(state.home.hero);
      setTimeout(function () { $('detailPlay').click(); }, 60);
    };
    $('heroInfo').onclick = function () { if (state.home.hero) openDetail(state.home.hero); };
    $('homeReload').onclick = function () { state.homeLoaded = false; loadHome(true); };
    $('homeHelp').onclick = openAbout;

    $('browseMoreBtn').onclick = function () { loadCategory(state.browse.id, false); };
    $('searchField').onclick = editSearch;

    $('detailPlay').onclick = playMovieOrResume;
    $('detailFav').onclick = toggleFavorite;
    $('playerAudioTracks').onclick = function () { openPlayerTrackSelector('audio'); };
    $('playerSubtitleTracks').onclick = function () { openPlayerTrackSelector('subtitle'); };

    $('profileRefresh').onclick = function () { loadProfile(0); };
    $('profileFavorites').onclick = openFavorites;
    $('profileHelp').onclick = openAbout;
    $('profileLogout').onclick = logout;

    $('aboutRetest').onclick = runHealthCheck;
    $('aboutBack').onclick = function () {
      if (!Belet.hasSession()) {
        screen('login');
        focusLoginStep();
        return;
      }
      if (state.previous && state.previous !== 'about' && state.previous !== 'login') screen(state.previous);
      else screen('home');
      setTimeout(function () { focusScreen(); }, 40);
    };

    on($('video'), 'timeupdate', updateProgress);
    on($('video'), 'timeupdate', syncPlayerCaptions);
    on($('video'), 'progress', updateProgress);
    on($('video'), 'pause', function () {
      if (state.player.engine !== 'avplay') { showOsd(true); reportProgress(); }
    });
    on($('video'), 'play', function () { hideOsdSoon(); });

    on(window, 'beforeunload', function () { reportProgress(); });
    on(window, 'online', recoverNetworkScreens);
    on(doc, 'visibilitychange', function () {
      if (doc.hidden) reportProgress();
      else {
        tickClock();
        recoverNetworkScreens();
      }
    });
  }

  function recoverNetworkScreens(fromClockSync) {
    if (!isNetworkReady()) return;
    if (state.screen === 'boot' && !state.bootDone) {
      startBootSession();
      return;
    }
    if (state.screen === 'boot' && state.bootDone && !state.homeLoaded && Belet.hasSession() && fromClockSync) {
      if (deviceRegistration.state !== 'сервер принял регистрацию телевизора' &&
          deviceRegistration.state !== 'отправляется…') {
        registerDevice();
      }
      loadHome(false, 0, true);
      return;
    }
    if (state.screen === 'home' && Belet.hasSession()) {
      if (!state.homeLoaded) {
        if (fromClockSync && deviceRegistration.state !== 'сервер принял регистрацию телевизора' &&
            deviceRegistration.state !== 'отправляется…') {
          registerDevice();
        }
        loadHome(false, 0, false);
        return;
      }
      if (fromClockSync) {
        if ($('rows').children.length || !hasClass($('hero'), 'hidden')) {
          refreshVisibleImages();
          return;
        }
        if (state.home.groups && state.home.groups.length) {
          renderRows(state.home.groups);
          return;
        }
      }
    }
    if (state.screen === 'detail' && fromClockSync && state.detail && state.detail.movie) {
      renderDetail(state.detail.movie);
      return;
    }
    if (fromClockSync) refreshVisibleImages();
    if (state.screen === 'login' && !state.login.busy) {
      if (!hasClass($('loginQr'), 'hidden') && (!state.qr.code || fromClockSync)) startQr(0);
      else if (!hasClass($('loginPhone'), 'hidden') && (!state.login.methods.length || state.login.otpFallback || fromClockSync)) loadOtpMethods(0);
      return;
    }
    if (state.screen === 'browse' && !state.browse.loading && !state.browse.items.length && Belet.hasSession()) {
      if (state.browse.mode === 'favorites') openFavorites();
      else loadCategories(function () { loadCategory(state.browse.id || 1, true); });
      return;
    }
    if (state.screen === 'profile' && Belet.hasSession()) {
      loadProfile(0);
      return;
    }
    if (state.screen === 'about') {
      if (fromClockSync && Belet.hasSession() &&
          deviceRegistration.state !== 'сервер принял регистрацию телевизора' &&
          deviceRegistration.state !== 'отправляется…') {
        registerDevice();
      }
      runHealthCheck();
    }
  }

  function toggleFavorite() {
    var movie = state.detail.movie;
    var button = $('detailFav');
    var isFavorite;
    if (!movie) return;
    isFavorite = button.getAttribute('data-favorite') === '1';
    button.disabled = true;
    Belet.setFavorite(movie.id, !isFavorite, function (err) {
      button.disabled = false;
      if (err) {
        if (handleAuthError(err)) return;
        toast(describeError(err), 3600);
        return;
      }
      movie.favorites = !isFavorite;
      button.setAttribute('data-favorite', movie.favorites ? '1' : '0');
      button.textContent = movie.favorites ? '✓ В избранном' : 'В избранное';
      toast(movie.favorites ? 'Добавлено в избранное' : 'Удалено из избранного', 2200);
    });
  }

  function registerTvKeys() {
    try {
      if (window.tizen && window.tizen.tvinputdevice) {
        ['MediaPlay', 'MediaPause', 'MediaPlayPause', 'MediaStop', 'MediaRewind', 'MediaFastForward', 'MediaTrackPrevious', 'MediaTrackNext'].forEach(function (name) {
          try { window.tizen.tvinputdevice.registerKey(name); } catch (e) {}
        });
      }
    } catch (e) {}
  }

  function tickClock() {
    var node = $('clock');
    var date = new Date();
    var nowSynced = date.getFullYear() >= 2026;
    var displayDate = date;
    var tz;
    if (nowSynced && isClockBypassed() && !isBypassModeForced() && !clockProxyState.keepForMedia) {
      if (window.Belet && Belet.setClockProxy) Belet.setClockProxy('');
      clockProxyState.base = '';
      clockProxyState.diag = 'не требуется (часы ТВ синхронизировались)';
    }
    if (!nowSynced) {
      tz = readTizenClock();
      if (tz && tz.getFullYear && tz.getFullYear() >= 2026) displayDate = tz;
      else if (clockProxyState.serverSynced) displayDate = new Date(Date.now() + clockProxyState.serverOffsetMs);
    }
    if (node) node.textContent = pad2(displayDate.getHours()) + ':' + pad2(displayDate.getMinutes());
    if (!state.clockSynced && nowSynced && (!isBypassModeForced() || isClockBypassed())) {
      state.clockSynced = true;
      clearClockSyncTimer();
      toast('Время синхронизировано — подключаемся к Belet…', 3000);
      recoverNetworkScreens(true);
    }
  }

  function startBootSession() {
    var session;
    if (state.bootDone) return;
    state.bootDone = true;
    clearBootTimer();
    if (shouldUseBypass() && !isClockBypassed()) scheduleClockWatch();
    session = state.bootSession;
    if (session) {
      $('bootStatus').textContent = 'Вход в систему…';
      registerDevice();
      loadHome(false, 0, true);
    } else {
      $('bootStatus').textContent = 'Подготовка входа…';
      setTimeout(function () { showLogin(); }, 350);
    }
  }

  function waitForNetworkAtBoot(waited) {
    var netOk = isNetworkReady();
    var clockOk = !isClockBlockingHttps();
    var hasSvc = hasTizenServiceApi();
    var pollMs = (hasSvc && !clockOk) ? 350 : 500;
    var clockBudget = hasSvc
      ? (isClockInvalid() ? 18000 : 8000)
      : (isClockInvalid() ? 4000 : 0);
    var shouldRetryLaunch = hasSvc && waited > 0 && (waited % 2800 < pollMs);
    if (state.bootDone) return;
    if ((netOk && clockOk) || (!netOk && waited >= 8000) || (netOk && !clockOk && waited >= clockBudget)) {
      if (!isClockInvalid() && isBypassModeForced() && !isClockBypassed()) {
        state.bypassFallbackReady = true;
      }
      startBootSession();
      return;
    }
    if (!clockOk) {
      $('bootStatus').textContent = canProbeAnyClockBridge()
        ? (hasSvc && waited >= 1000
          ? 'Подключение к Belet (' + Math.ceil(waited / 1000) + ' с)…'
          : 'Подключение к Belet…')
        : 'Ожидаем синхронизацию времени телевизора…';
      if (canProbeAnyClockBridge() && waited > 0) {
        probeClockProxy(function (ok) {
          if (ok && isNetworkReady() && !state.bootDone) startBootSession();
        }, {
          includeTvIp: waited >= 4200 && (waited % 2100 < pollMs),
          forceLaunch: shouldRetryLaunch
        });
      }
    }
    state.bootTimer = setTimeout(function () {
      state.bootTimer = null;
      waitForNetworkAtBoot(waited + pollMs);
    }, pollMs);
  }

  function boot() {
    registerTvKeys();
    wire();
    try {
      if (window.tizen && window.tizen.time && window.tizen.time.setDateTimeChangeListener) {
        window.tizen.time.setDateTimeChangeListener(function () { tickClock(); });
      }
    } catch (e) {}
    state.clockSynced = !shouldUseBypass();
    tickClock();
    setInterval(tickClock, 30000);
    state.bootSession = Belet.init();
    if (isNetworkReady() && !shouldUseBypass()) {
      startBootSession();
      return;
    }
    if (shouldUseBypass() && canProbeAnyClockBridge()) {
      $('bootStatus').textContent = 'Загрузка Belet…';
      probeClockProxy(function (ok) {
        if (ok && isNetworkReady() && !state.bootDone) startBootSession();
      }, {
        includeTvIp: false
      });
    } else {
      $('bootStatus').textContent = isNetworkReady()
        ? 'Ожидаем синхронизацию времени телевизора…'
        : 'Ожидаем подключение телевизора к сети…';
    }
    waitForNetworkAtBoot(0);
  }

  if (doc.readyState === 'loading') on(doc, 'DOMContentLoaded', boot);
  else boot();
}());
