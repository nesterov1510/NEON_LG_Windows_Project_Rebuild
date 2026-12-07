/* Smoke test for belet_lg_client/webos-shim.js on a fake webOS DOM. */
'use strict';

const assert = require('assert');
const fs = require('fs');
const path = require('path');
const vm = require('vm');

const SHIM = path.join(__dirname, '..', 'belet_lg_client', 'webos-shim.js');

function makeNode(className) {
  const node = {
    className: className || '',
    classList: {
      contains(name) { return String(this.owner.className || '').split(' ').indexOf(name) >= 0; }
    },
    focused: 0,
    focus() { node.focused += 1; sandbox.document.activeElement = node; }
  };
  node.classList.owner = node;
  return node;
}

const listeners = {};
const bodyChildren = [];
const document = {
  activeElement: null,
  body: {
    appendChild(node) { bodyChildren.push(node); },
    removeChild(node) {
      const index = bodyChildren.indexOf(node);
      if (index >= 0) bodyChildren.splice(index, 1);
    }
  },
  createElement(tag) { return { tagName: String(tag).toUpperCase(), style: {}, textContent: '' }; },
  addEventListener(type, handler) { (listeners[type] = listeners[type] || []).push(handler); }
};
const calls = { platformBack: 0 };

const sandbox = {
  document,
  navigator: { userAgent: 'Mozilla/5.0 (Web0S; Linux/SmartTV) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/68.0.3440.106 Safari/537.36 WebAppManager' },
  setTimeout(fn) { fn(); return 0; },
  PalmSystem: {
    deviceInfo: JSON.stringify({ modelName: 'OLED55C9PUA', version: '4.9.0', platform: 'webOS' }),
    platformBack() { calls.platformBack += 1; }
  },
  close() { calls.platformBack += 100; }
};
sandbox.window = sandbox;
sandbox.global = sandbox;
sandbox.self = sandbox;

vm.runInNewContext(fs.readFileSync(SHIM, 'utf8'), sandbox, { filename: 'webos-shim.js' });

/* device identity is exposed through the Tizen surfaces api.js already reads */
assert.strictEqual(sandbox.webapis.productinfo.getModel(), 'OLED55C9PUA', 'model comes from PalmSystem.deviceInfo');
assert.strictEqual(sandbox.tizen.systeminfo.getCapability('http://tizen.org/feature/platform.version'), '6.0',
  'the registration body needs a Tizen-shaped os_version');
assert.strictEqual(sandbox.tizen.systeminfo.getCapability('http://tizen.org/system/model_name'), 'OLED55C9PUA');
assert.strictEqual(sandbox.__NEON_TV_PLATFORM__, 'webos');
assert.strictEqual(sandbox.tizen.tvinputdevice.registerKey('MediaPlay'), true,
  'app.js registers media keys at start-up');
sandbox.tizen.application.getCurrentApplication().exit();
assert.strictEqual(calls.platformBack, 1, 'tizen.application exit leaves the app on webOS');
calls.platformBack = 0;

/* the shim must not fake Tizen-only player APIs */
assert.strictEqual(sandbox.webapis.avplay, undefined, 'no avplay on webOS: the hls.js/<video> chain is used');

/* The only key hook is the poster diagnostics panel: Back must stay with app.js. */
const keydownListeners = listeners.keydown || [];
assert.strictEqual(keydownListeners.length, 1, 'the shim adds a single key listener');
keydownListeners[0]({ keyCode: 461 });
assert.strictEqual(calls.platformBack, 0, 'only the shared client handles Back');

keydownListeners[0]({ keyCode: 48 });
assert.strictEqual(bodyChildren.length, 1, 'key 0 opens the poster diagnostics panel');
const panel = bodyChildren[0];
assert.ok(panel.textContent.indexOf('NEON diag') === 0, 'the panel starts with a title');
assert.ok(panel.textContent.indexOf('proxy ping=') !== -1, 'the panel reports the media proxy state');
assert.ok(panel.textContent.indexOf('imgs=0') !== -1, 'the panel counts the images it can see');
keydownListeners[0]({ keyCode: 457 });
assert.strictEqual(bodyChildren.length, 0, 'Info closes the panel again');

/* Magic Remote hover moves the DOM focus to the nearest focusable element */
const card = makeNode('card focusable');
const label = makeNode('name');
label.parentNode = card;
const mouseover = listeners.mouseover || [];
assert.strictEqual(mouseover.length, 1, 'pointer support is installed');
mouseover[0]({ target: label });
assert.strictEqual(card.focused, 1, 'hovering a card focuses it');
assert.strictEqual(document.activeElement, card);

console.log('belet_lg_shim_mock: ok');
