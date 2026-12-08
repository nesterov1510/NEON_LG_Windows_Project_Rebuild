/*
 * LG webOS overlay for the shared Belet TV client (tm.belet.neonclient).
 *
 * index.html / api.js / app.js / style.css are the byte-identical files that
 * ship in the Samsung WGT — nothing in them is rewritten for LG. This script
 * only fills the platform seams webOS does not have:
 *
 *   • the Tizen surfaces the client touches (webapis.productinfo,
 *     tizen.systeminfo, tizen.tvinputdevice, tizen.application) are emulated so
 *     the shared UI runs on LG; post-login registration uses the LG identity;
 *   • the Magic Remote pointer moves the DOM focus, because the client keeps a
 *     keyboard focus model instead of mouse hover;
 *   • explicit client exit requests are forwarded to the webOS launcher.
 *
 * The client already understands webOS key codes (arrows 37-40, OK 13, Back 461,
 * Play 415, Pause 19, FF 417, RW 412, Stop 413), so no key translation is needed.
 * Every call is wrapped: a missing webOS API must never break the client.
 */
(function (global) {
  var doc = global.document;
  var modelName = '';
  var realOsVersion = '';
  global.__beletWebOS = true;

  /* wire() and screen() iterate querySelectorAll results. Older webOS DOMs
   * lack NodeList.forEach even though Array.forEach is available. Install it
   * before app.js boots, otherwise the login buttons never get handlers. */
  if (global.NodeList && !global.NodeList.prototype.forEach) {
    global.NodeList.prototype.forEach = Array.prototype.forEach;
  }

  /* Compatibility value for consumers of the emulated Tizen API. */
  var TIZEN_VERSION = '6.0';

  function userAgent() {
    try { return String(global.navigator.userAgent || ''); } catch (e) { return ''; }
  }

  function guessFromUserAgent() {
    var ua = userAgent();
    var webos = /Web0S|webOS/i.test(ua);
    var chromium = ua.match(/Chrome\/([0-9]+)/);
    if (!realOsVersion) realOsVersion = webos ? 'webOS' : 'LG';
    if (!modelName) {
      modelName = webos ? 'LG webOS TV' : 'LG Smart TV';
      if (chromium) modelName = modelName + ' ' + chromium[1];
    }
  }

  function applySystemInfo(info) {
    if (!info || typeof info !== 'object') return;
    if (info.modelName) modelName = String(info.modelName);
    if (info.version) realOsVersion = String(info.version);
    if (info.platform) realOsVersion = String(info.platform) + (info.version ? ' ' + info.version : '');
  }

  /* PalmSystem.deviceInfo exists on every webOS TV and needs no permission. */
  try {
    if (global.PalmSystem && global.PalmSystem.deviceInfo) {
      var raw = global.PalmSystem.deviceInfo;
      applySystemInfo(typeof raw === 'string' ? JSON.parse(raw) : raw);
    }
  } catch (e) {}

  /* Newer builds also answer a Luna query; failure is fine, the UA guess stays. */
  try {
    if (global.webOS && global.webOS.service && global.webOS.service.request) {
      global.webOS.service.request('luna://com.webos.service.tv.systeminfo', {
        method: 'getSystemInfo',
        parameters: { keys: ['modelName', 'version'] },
        onSuccess: function (response) { applySystemInfo(response); },
        onFailure: function () {}
      });
    }
  } catch (e) {}

  guessFromUserAgent();

  function modelValue() {
    return modelName || 'LG webOS TV';
  }

  function capability(name) {
    switch (name) {
      case 'http://tizen.org/feature/platform.version': return TIZEN_VERSION;
      case 'http://tizen.org/feature/platform.name': return 'Tizen';
      case 'http://tizen.org/feature/platform.core.cpu.arch': return 'arm';
      case 'http://tizen.org/system/model_name': return modelValue();
      case 'http://tizen.org/feature/screen.size.all': return '1920x1080';
      default: return '';
    }
  }

  function noop() {}

  function exitApp() {
    try {
      if (global.PalmSystem && global.PalmSystem.platformBack) { global.PalmSystem.platformBack(); return; }
    } catch (e) {}
    try {
      if (global.webOS && global.webOS.platformBack) { global.webOS.platformBack(); return; }
    } catch (e) {}
    try { global.close(); } catch (e) {}
  }

  /* ── webapis (Tizen web API namespace) ─────────────────────────────── */
  try {
    global.webapis = global.webapis || {};
    if (!global.webapis.productinfo) {
      global.webapis.productinfo = {
        getModel: function () { return modelValue(); },
        getVersion: function () { return realOsVersion || TIZEN_VERSION; },
        getDuid: function () { return ''; },
        isSamsungTV: function () { return false; }
      };
    }
    /* No avplay on webOS: app.js then uses the hls.js → <video> chain. */
  } catch (e) {}

  /* ── tizen (systeminfo / tvinputdevice / application) ──────────────── */
  try {
    global.tizen = global.tizen || {};
    if (!global.tizen.systeminfo) {
      global.tizen.systeminfo = {
        getCapability: function (name) { return capability(name); },
        getPropertyValue: function (name, onSuccess, onError) {
          var values = {
            MODEL_NAME: modelValue(),
            VENDOR: 'LG',
            PLATFORM_VERSION: TIZEN_VERSION,
            FIRMWARE_VERSION: realOsVersion
          };
          if (Object.prototype.hasOwnProperty.call(values, name)) {
            try { if (onSuccess) onSuccess({ value: values[name] }); } catch (e) {}
          } else {
            try { if (onError) onError(new Error('Not supported on webOS')); } catch (e) {}
          }
        }
      };
    }
    if (!global.tizen.tvinputdevice) {
      global.tizen.tvinputdevice = {
        registerKey: function () { return true; },
        registerKeyBatch: function () { return true; },
        unregisterKey: function () { return true; },
        getSupportedKeys: function (onSuccess) {
          try { if (onSuccess) onSuccess([]); } catch (e) {}
        }
      };
    }
    if (!global.tizen.application) {
      var currentApp = { exit: function () { exitApp(); }, hide: noop };
      global.tizen.application = {
        getCurrentApplication: function () { return currentApp; },
        exit: function () { exitApp(); }
      };
    }
  } catch (e) {}

  /* ── Magic Remote: hovering an item focuses it ─────────────────────── */
  function focusableOf(node) {
    var limit = 0;
    while (node && limit < 6) {
      if (node.classList && node.classList.contains('focusable') && !node.disabled) return node;
      node = node.parentNode;
      limit += 1;
    }
    return null;
  }

  try {
    doc.addEventListener('mouseover', function (event) {
      var target = focusableOf(event.target);
      if (target && target !== doc.activeElement && target.focus) {
        try { target.focus(); } catch (e) {}
      }
    }, false);
  } catch (e) {}

  /* A packaged app can display get-qrcode while Chromium blocks the cross-origin
   * JSON POST. Use the local service for pairing and registration; keep the XHR path
   * available if the LS2 bridge/service is unavailable on this firmware. */
  global.beletWebosIdentity = function () {
    var name = modelValue();
    return { model: /^LG\b/i.test(name) ? name : 'LG ' + name,
      osVersion: /webos/i.test(realOsVersion) ? realOsVersion : 'webOS ' + realOsVersion };
  };
  var Bridge = global.WebOSServiceBridge || global.PalmServiceBridge;
  if (Bridge) {
    function callService(method, payload, callback) {
      var bridge, timer, done = false;
      function finish(status, data) {
        if (done) return;
        done = true;
        global.clearTimeout(timer);
        callback(status, data);
      }
      try {
        bridge = new Bridge();
        bridge.onservicecallback = function (raw) {
          var response;
          try { response = JSON.parse(raw); } catch (e) {}
          finish(response && response.returnValue && Number(response.status) || 0, response && response.data);
        };
        timer = global.setTimeout(function () {
          try { bridge.cancel(); } catch (e) {}
          finish(0);
        }, 16000);
        bridge.call('luna://tm.belet.neonclient.qr/' + method, JSON.stringify(payload));
      } catch (e) { finish(0); }
    }
    global.beletCheckQrNative = function (code, fingerprint, web, callback) {
      callService('check', { code: code, fingerprint: fingerprint, web: web }, callback);
    };
    global.beletRegisterDeviceNative = function (body, token, callback) {
      callService('registerDevice', { body: body, token: token }, callback);
    };
  }

  /* ── poster diagnostics (key 0 or Info) ──────────────────────────────── *
   * Some sets show posters on the detail page but not in the rows. This panel
   * lists what the client really holds for every <img> — raw candidate, resolved
   * URL, brand fallback, natural size — and posts the same text to the NEON
   * service (POST /__diag → /media/developer/temp/neon_diag.log on the TV).
   * One photo of the panel, or that log, explains the failure without guessing. */
  var DIAG_BUILD = '0.6.15';
  var diagPanel = null;

  function diagShort(value, limit) {
    var s = String(value || '');
    var max = limit || 78;
    if (s.length <= max) return s;
    return s.slice(0, max - 20) + '…' + s.slice(s.length - 19);
  }

  function diagText() {
    var lines = [];
    var imgs = [];
    var i, img, raw, src, flags;
    var fallback = 0;
    var withRaw = 0;
    var proxied = '';
    try { imgs = doc && doc.getElementsByTagName ? doc.getElementsByTagName('img') : []; } catch (e) { imgs = []; }
    for (i = 0; i < imgs.length; i += 1) {
      img = imgs[i];
      if (img && img._beletBrandFallback) fallback += 1;
      if (img && img._beletRawSource) withRaw += 1;
    }
    try { proxied = (global.Belet && global.Belet.mediaProxy && global.Belet.mediaProxy()) || ''; } catch (e) {}
    lines.push('NEON diag · client ' + DIAG_BUILD + ' · ' + modelValue());
    lines.push('proxy ping=' + (mediaProxyState.pinged ? 1 : 0) +
      ' ok=' + (mediaProxyState.available ? 1 : 0) +
      ' verified=' + (mediaProxyState.verified ? 1 : 0) +
      ' media=' + (proxied || '—'));
    lines.push('imgs=' + imgs.length + ' withRaw=' + withRaw + ' brandFallback=' + fallback);
    for (i = 0; i < imgs.length && i < 10; i += 1) {
      img = imgs[i];
      if (!img) continue;
      raw = img._beletRawSource || (img._beletRawCandidates && img._beletRawCandidates[0]) || '';
      src = img.getAttribute ? img.getAttribute('src') : img.src;
      flags = (img._beletBrandFallback ? 'FB ' : '') +
        (img._neonProxyTries ? 'px' + img._neonProxyTries + ' ' : '') +
        'nw=' + (img.naturalWidth || 0);
      lines.push((i + 1) + '. ' + flags + ' src=' + diagShort(src, 60));
      if (raw && raw !== src) lines.push('    raw=' + diagShort(raw, 70));
    }
    return lines.join(String.fromCharCode(10));
  }

  function diagPost(text) {
    var xhr;
    if (typeof global.XMLHttpRequest !== 'function') return;
    try {
      xhr = new global.XMLHttpRequest();
      xhr.open('POST', MEDIA_PROXY + '/__diag', true);
      xhr.send(text);
    } catch (e) {}
  }

  function diagToggle() {
    var text;
    if (!doc || !doc.createElement || !doc.body) return;
    if (diagPanel) {
      try { doc.body.removeChild(diagPanel); } catch (e) {}
      diagPanel = null;
      return;
    }
    text = diagText();
    diagPost(text);
    try {
      diagPanel = doc.createElement('div');
      diagPanel.style.cssText = 'position:fixed;left:30px;right:30px;top:30px;bottom:30px;' +
        'z-index:2147483647;background:rgba(4,10,8,0.96);color:#9cffc0;padding:24px;' +
        'font:20px/1.35 monospace;white-space:pre-wrap;overflow:auto;border:2px solid #2b7a55;' +
        'border-radius:12px';
      diagPanel.textContent = text;
      doc.body.appendChild(diagPanel);
    } catch (e) { diagPanel = null; }
  }

  try {
    if (doc && doc.addEventListener) {
      doc.addEventListener('keydown', function (event) {
        var active = doc.activeElement;
        var tag = active && active.tagName ? String(active.tagName).toUpperCase() : '';
        if (tag === 'INPUT' || tag === 'TEXTAREA') return;
        if (event && (event.keyCode === 48 || event.keyCode === 457)) diagToggle();
      }, false);
    }
  } catch (e) {}

  /* ── media proxy (com.neon.clockfix service on the TV) ───────────────── *
   * Posters are plain <img> requests: they cannot relax a TLS check the way a
   * Node client can, and they cannot drop the Referer a hotlink rule dislikes.
   * The NEON clock service also runs a loopback proxy on 127.0.0.1:8899; when it
   * answers and a real poster loads through it, every Belet picture goes that
   * way. Without the service nothing changes: images keep loading directly. */
  var MEDIA_PROXY = 'http://127.0.0.1:8899';
  var MEDIA_PROXY_HOSTS = /(?:^|\.)(belet\.me|belet\.tm|beletapis\.com)$/i;
  var MEDIA_PROXY_PROBE = 'https://img.belet.me/avatars/belet_avatars.jpg';
  var mediaProxyState = { pinged: false, available: false, verified: false, attached: false, attempts: 0 };

  function mediaProxyUrl(url) {
    var raw = String(url || '').replace(/^\s+|\s+$/g, '');
    var m = /^https?:\/\/([^\/?#:]+)(?::\d+)?([^\s]*)$/i.exec(raw);
    var host, path;
    if (!m) return '';
    host = m[1].toLowerCase();
    if (!MEDIA_PROXY_HOSTS.test(host)) return '';
    path = m[2] || '/';
    if (path.charAt(0) !== '/') path = '/' + path;
    if (raw.indexOf(MEDIA_PROXY) === 0) return raw;
    return MEDIA_PROXY + '/__proxy/' + host + path;
  }

  function pingMediaProxy(cb) {
    var xhr, done = false, timer;
    function finish(ok) {
      if (done) return;
      done = true;
      if (timer) global.clearTimeout(timer);
      cb(!!ok);
    }
    if (typeof global.XMLHttpRequest !== 'function') { finish(false); return; }
    try {
      xhr = new global.XMLHttpRequest();
      xhr.open('GET', MEDIA_PROXY + '/__ping', true);
      timer = global.setTimeout(function () { finish(false); }, 5000);
      xhr.onreadystatechange = function () {
        if (xhr.readyState !== 4) return;
        finish(xhr.status === 200 && String(xhr.responseText || '').indexOf('"ok":true') !== -1);
      };
      xhr.onerror = function () { finish(false); };
      xhr.send(null);
    } catch (e) { finish(false); }
  }

  /* Only switch the whole client over once one real poster arrives through the
   * proxy; a service that answers but cannot reach the image host must not make
   * pictures worse than they already are. */
  function verifyMediaProxy(cb) {
    var img, done = false, timer;
    function finish(ok) {
      if (done) return;
      done = true;
      if (timer) global.clearTimeout(timer);
      cb(!!ok);
    }
    if (typeof global.Image !== 'function') { finish(false); return; }
    try {
      img = new global.Image();
      img.onload = function () { finish(img.width > 0 || img.height > 0 || true); };
      img.onerror = function () { finish(false); };
      timer = global.setTimeout(function () { finish(false); }, 7000);
      img.src = mediaProxyUrl(MEDIA_PROXY_PROBE);
    } catch (e) { finish(false); }
  }

  function proxyImagesNow() {
    var imgs, i, src, proxied;
    if (!doc || !doc.getElementsByTagName) return;
    try { imgs = doc.getElementsByTagName('img'); } catch (e) { return; }
    for (i = 0; i < imgs.length; i += 1) {
      src = imgs[i].getAttribute ? imgs[i].getAttribute('src') : imgs[i].src;
      if (!src || String(src).indexOf(MEDIA_PROXY) === 0) continue;
      proxied = mediaProxyUrl(src);
      if (proxied) {
        try { imgs[i].src = proxied; } catch (e2) {}
      }
    }
  }

  function attachMediaProxy() {
    var Belet = global.Belet;
    mediaProxyState.attached = true;
    if (Belet && typeof Belet.setMediaProxy === 'function') {
      try { Belet.setMediaProxy(MEDIA_PROXY); } catch (e) {}
    }
    proxyImagesNow();
    global.setTimeout(proxyImagesNow, 3000);
    global.setTimeout(proxyImagesNow, 10000);
  }

  function retryAttachMediaProxy() {
    if (!mediaProxyState.available || !mediaProxyState.verified) return;
    mediaProxyState.attempts += 1;
    if (global.Belet && typeof global.Belet.setMediaProxy === 'function') {
      attachMediaProxy();
      return;
    }
    if (mediaProxyState.attempts < 40) global.setTimeout(retryAttachMediaProxy, 250);
  }

  function startMediaProxy() {
    pingMediaProxy(function (ok) {
      mediaProxyState.pinged = true;
      mediaProxyState.available = ok;
      if (!ok) return;
      verifyMediaProxy(function (verified) {
        mediaProxyState.verified = verified;
        if (verified) retryAttachMediaProxy();
      });
    });
  }

  /* A picture that failed on its own still gets one more chance through the proxy
   * (it was broken anyway), so posters recover even before the probe finishes.
   * The listener runs in the bubble phase, i.e. after app.js has booked its own
   * retry: that timer is cancelled here so the two ladders do not fight. */
  try {
    if (doc && doc.addEventListener) {
      doc.addEventListener('error', function (event) {
        var img = event && event.target;
        var src, proxied, tries;
        if (!img || img.tagName !== 'IMG' || !mediaProxyState.available) return;
        src = img.getAttribute ? img.getAttribute('src') : img.src;
        if (!src || String(src).indexOf(MEDIA_PROXY) === 0) return;
        proxied = mediaProxyUrl(src);
        if (!proxied) return;
        tries = (img._neonProxyTries || 0) + 1;
        if (tries > 2) return;
        img._neonProxyTries = tries;
        if (img._beletRetryTimer) {
          try { global.clearTimeout(img._beletRetryTimer); } catch (e1) {}
          img._beletRetryTimer = null;
        }
        try { img.src = proxied; } catch (e2) {}
      }, false);
    }
  } catch (e) {}

  try { startMediaProxy(); } catch (e) {}

  global.__NEON_TV_PLATFORM__ = 'webos';
}(this));
