/* Checks the media-proxy wiring of belet_lg_client/webos-shim.js on a fake DOM.
 *
 * On a TV with the NEON package installed the shim must send every Belet picture
 * through http://127.0.0.1:8899/__proxy/<host><path>, because <img> cannot relax a
 * TLS check or drop a Referer. Without the service nothing may change.
 */
'use strict';

const assert = require('assert');
const fs = require('fs');
const path = require('path');
const vm = require('vm');

const SHIM = path.join(__dirname, '..', 'belet_lg_client', 'webos-shim.js');

function makeImage(src) {
  const node = {
    tagName: 'IMG',
    src: src || '',
    width: 0,
    height: 0,
    getAttribute(name) { return name === 'src' ? this.src : null; }
  };
  return node;
}

function buildSandbox(options) {
  const opts = options || {};
  const listeners = {};
  const images = opts.images || [];
  const state = { mediaProxy: '', pinged: 0, requested: [], cleared: [] };

  const document = {
    activeElement: null,
    addEventListener(type, handler) { (listeners[type] = listeners[type] || []).push(handler); },
    getElementsByTagName(name) { return name === 'img' ? images : []; }
  };

  function FakeXhr() {
    this.readyState = 0;
    this.status = 0;
    this.responseText = '';
  }
  FakeXhr.prototype.open = function (method, url) {
    this.url = url;
    state.requested.push(url);
  };
  FakeXhr.prototype.send = function () {
    state.pinged += 1;
    this.readyState = 4;
    this.status = opts.pingStatus === undefined ? 200 : opts.pingStatus;
    this.responseText = opts.pingBody === undefined
      ? '{"ok":true,"service":"com.neon.clockfix","proxy":"http://127.0.0.1:8899"}'
      : opts.pingBody;
    if (this.onreadystatechange) this.onreadystatechange();
  };

  function FakeImage() {
    const img = { width: 0, height: 0, onload: null, onerror: null, _src: '' };
    Object.defineProperty(img, 'src', {
      get() { return img._src; },
      set(value) {
        img._src = value;
        state.imageProbe = value;
        if (opts.imageFails) {
          if (img.onerror) img.onerror();
        } else {
          img.width = 2;
          img.height = 2;
          if (img.onload) img.onload();
        }
      }
    });
    return img;
  }

  const sandbox = {
    document,
    navigator: { userAgent: 'Mozilla/5.0 (Web0S; Linux/SmartTV) Chrome/68.0.3440.106 Safari/537.36' },
    /* Short delays (the attach retry) run at once; long ones are the proxy's own
     * timeouts, which must not fire before the fake transport answers. */
    setTimeout(fn, ms) { if ((ms || 0) >= 1000) return 0; fn(); return 0; },
    clearTimeout(id) { state.cleared.push(id); },
    XMLHttpRequest: FakeXhr,
    Image: FakeImage,
    PalmSystem: { deviceInfo: JSON.stringify({ modelName: 'OLED55C9PUA', version: '4.9.0', platform: 'webOS' }) }
  };
  sandbox.window = sandbox;
  sandbox.global = sandbox;
  sandbox.self = sandbox;
  sandbox.Belet = {
    setMediaProxy(base) { state.mediaProxy = base; },
    mediaProxy() { return state.mediaProxy; }
  };

  vm.runInNewContext(fs.readFileSync(SHIM, 'utf8'), sandbox, { filename: 'webos-shim.js' });
  return { sandbox, document, listeners, images, state };
}

/* 1. service present: posters move to the loopback proxy */
{
  const poster = makeImage('https://img.belet.me/posters/film.jpg');
  const local = makeImage('belet-logo.png');
  const { listeners, state } = buildSandbox({ images: [poster, local] });

  assert.strictEqual(state.mediaProxy, 'http://127.0.0.1:8899',
    'the client is told to load media through the local proxy');
  assert.strictEqual(poster.src,
    'http://127.0.0.1:8899/__proxy/img.belet.me/posters/film.jpg',
    'an existing poster is rewritten at start-up');
  assert.strictEqual(local.src, 'belet-logo.png', 'packaged assets stay local');
  assert.ok(state.imageProbe.indexOf('http://127.0.0.1:8899/__proxy/img.belet.me/') === 0,
    'the proxy is verified with a real poster first');

  /* a picture that failed on its own is retried through the proxy */
  const broken = makeImage('https://img.belet.me/posters/broken.jpg');
  broken._beletRetryTimer = 4242;  /* app.js retry booked by its own onerror */
  state.mediaProxy = 'http://127.0.0.1:8899';
  (listeners.error || []).forEach(function (handler) {
    handler({ target: broken });
  });
  assert.strictEqual(broken.src,
    'http://127.0.0.1:8899/__proxy/img.belet.me/posters/broken.jpg',
    'a failed poster is retried through the proxy');
  assert.strictEqual(broken._neonProxyTries, 1);
  assert.ok(state.cleared.indexOf(4242) !== -1,
    "the client's own retry timer is cancelled so the two ladders do not fight");
  assert.strictEqual(broken._beletRetryTimer, null);

  /* non-Belet hosts never go through the client's proxy */
  const foreign = makeImage('https://cdn.example.com/a.jpg');
  (listeners.error || []).forEach(function (handler) { handler({ target: foreign }); });
  assert.strictEqual(foreign.src, 'https://cdn.example.com/a.jpg');
}

/* 2. no service on the TV: nothing is redirected */
{
  const poster = makeImage('https://img.belet.me/posters/film.jpg');
  const { state, listeners } = buildSandbox({ images: [poster], pingStatus: 0, pingBody: '' });
  assert.strictEqual(state.mediaProxy, '', 'without the service images load directly');
  assert.strictEqual(poster.src, 'https://img.belet.me/posters/film.jpg');
  (listeners.error || []).forEach(function (handler) { handler({ target: poster }); });
  assert.strictEqual(poster.src, 'https://img.belet.me/posters/film.jpg');
}

/* 3. service answers but cannot fetch posters: keep the direct path */
{
  const poster = makeImage('https://img.belet.me/posters/film.jpg');
  const { state } = buildSandbox({ images: [poster], imageFails: true });
  assert.strictEqual(state.mediaProxy, '',
    'an unusable proxy must not take over working images');
  assert.strictEqual(poster.src, 'https://img.belet.me/posters/film.jpg');
}

console.log('belet_lg_media_proxy_mock: ok');
