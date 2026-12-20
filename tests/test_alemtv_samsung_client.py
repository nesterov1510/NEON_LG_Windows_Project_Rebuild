"""Regression tests for the separate Samsung Alem TV client (AlemTV0002).

Covers: new package/app identity, config.xml version/name, and the -32002
recovery path in submitSubscriberLogin (a rejected stored MAC is never resent).
"""
import re
import shutil
import subprocess
import zipfile
import io

import pytest

from alemtv_app import (
    ALEMTV_SAMSUNG_APP_ID,
    ALEMTV_SAMSUNG_APP_NAME,
    ALEMTV_SAMSUNG_DISPLAY_NAME,
    ALEMTV_SAMSUNG_PKG_ID,
    ALEMTV_SAMSUNG_VERSION,
    build_alemtv_html,
    build_alemtv_js,
    build_alemtv_wgt,
)


def test_samsung_client_identity_is_separate_from_0001():
    assert ALEMTV_SAMSUNG_PKG_ID == 'AlemTV0002'
    assert ALEMTV_SAMSUNG_APP_ID == 'AlemTV0002.AlemTVClient'
    assert ALEMTV_SAMSUNG_APP_ID == f'{ALEMTV_SAMSUNG_PKG_ID}.{ALEMTV_SAMSUNG_APP_NAME}'


def test_samsung_wgt_config_uses_new_package_and_version():
    wgt = build_alemtv_wgt(
        pkg_id=ALEMTV_SAMSUNG_PKG_ID,
        app_name=ALEMTV_SAMSUNG_APP_NAME,
        version=ALEMTV_SAMSUNG_VERSION,
        display_name=ALEMTV_SAMSUNG_DISPLAY_NAME,
    )
    with zipfile.ZipFile(io.BytesIO(wgt)) as zf:
        cfg = zf.read('config.xml').decode('utf-8')
    assert f'package="{ALEMTV_SAMSUNG_PKG_ID}"' in cfg
    assert f'id="{ALEMTV_SAMSUNG_APP_ID}"' in cfg
    assert f'version="{ALEMTV_SAMSUNG_VERSION}"' in cfg
    assert f'<name>{ALEMTV_SAMSUNG_DISPLAY_NAME}</name>' in cfg


def test_login_never_resends_rejected_mac_and_retries_with_server_assigned_mac():
    js = build_alemtv_js()
    # Retry path: on -32002 with a stored MAC, drop it and register with null.
    assert 'function sendRegister(macToUse, allowRetry)' in js
    assert 'isTerminalNotFound(err)' in js
    assert 'sendRegister(null, false);' in js
    assert 'macaddr: macToUse || null' in js
    assert 'create_macaddr: !macToUse' in js
    assert 'localStorage.removeItem("alem_mac");' in js
    assert 'sendRegister(storedMac, true);' in js
    # The old buggy call that always passed the stored MAC must be gone.
    assert 'macaddr: storedMac,\n      create_macaddr: !storedMac' not in js


@pytest.mark.skipif(shutil.which('node') is None, reason='node not installed')
def test_generated_alemtv_page_script_is_valid_js():
    html = build_alemtv_html()
    scripts = re.findall(r'<script(?![^>]*\bsrc=)[^>]*>(.*?)</script>', html, re.S)
    assert scripts, 'no inline script found'
    for i, code in enumerate(scripts):
        r = subprocess.run(['node', '--check', '-'], input=code, text=True, capture_output=True)
        assert r.returncode == 0, f'inline script {i} syntax error: {r.stderr}'


@pytest.mark.skipif(shutil.which('node') is None, reason='node not installed')
def test_stale_stored_mac_recovers_to_server_assigned_terminal(tmp_path):
    """Regression for the Samsung -32002 loop.

    Stored MAC is unknown to the server: login and register_terminal(stale MAC)
    both answer -32002. The app must drop the MAC, register with
    macaddr:null + create_macaddr:true, store the new MAC and load channels.
    """
    js = build_alemtv_js()
    js_path = tmp_path / 'alemtv.js'
    js_path.write_text(js, encoding='utf-8')
    runner = tmp_path / 'stale.js'
    runner.write_text(r'''
const fs = require('fs'); const vm = require('vm');
const JS = fs.readFileSync(process.argv[2], 'utf8');
const ARES_KEY = new Uint8Array(16).fill(128);
const STALE = '00:1A:79:AA:AA:AA';
const NEW = '00:1A:79:00:00:09';
const calls = [];
function server(method, p) {
  calls.push([method, p]);
  if (method === 'get_domain_config') return { name: 'AlemTV' };
  if (method === 'register_terminal') {
    if (p.username !== '123456' || p.password !== 'secret') return { error: { code: -32002, message: 'not found' } };
    if (p.macaddr) return { error: { code: -32002, message: 'not found' } };
    return { session_id: 'SID-NEW', user_id: 1, macaddr: NEW };
  }
  if (method === 'login') return p.macaddr === NEW ? { session_id: 'S2', user_id: 1 } : { error: { code: -32002, message: 'not found' } };
  if (method === 'authorize_terminal') return { session_id: 'SA', macaddr: NEW, medialist: [['id','index','name','category'],['1','1','Первый канал','Общие']] };
  return { error: { code: -32601, message: 'method not found' } };
}
function mkEl(id){return {id:id||'',children:[],style:{},dataset:{},className:'',textContent:'',value:'',innerHTML:'',onclick:null,offsetParent:{},
  appendChild(c){this.children.push(c);return c},removeChild(){return null},querySelector(){return null},querySelectorAll(){return []},
  click(){},focus(){},setAttribute(){},getAttribute(){return null}}}
const store = new Map([['alem_mac', STALE], ['alem_portal', 'http://iptv.tmalem.tv']]);
const localStorage = {getItem:k=>store.has(k)?store.get(k):null,setItem:(k,v)=>store.set(k,String(v)),removeItem:k=>store.delete(k),clear:()=>store.clear()};
const elements={}; const getEl=id=>(elements[id]||(elements[id]=mkEl(id)));
const timers=[];
const doc={getElementById:getEl,createElement:t=>{const e=mkEl('');e.tagName=t;return e},body:mkEl('body'),addEventListener(){}};
const ctx={console,setTimeout:fn=>{timers.push(fn);return timers.length},clearTimeout(){},setInterval:()=>0,clearInterval(){},
  Math:Object.create(Math),Date,JSON,Uint8Array,BigInt,Array,Object,String,Number,Boolean,Error,Promise,isNaN,parseInt,parseFloat,btoa,atob,unescape,escape,
  document:doc,localStorage,location:{reload(){},href:''},navigator:{userAgent:'h'},addEventListener(){},removeEventListener(){},alert(){},requestAnimationFrame:f=>timers.push(f)};
ctx.Math.random=()=>0.5; ctx.window=ctx; ctx.globalThis=ctx;
ctx.XMLHttpRequest=class{constructor(){this.headers={};this.status=0;this.responseText='';}
  open(m,u){this.url=u} setRequestHeader(k,v){this.headers[k]=v}
  send(body){const parts=this.url.split('/jsonrpc/');const method=parts[parts.length-1];const enc=!!this.headers['Ares-Cipher'];
    const req=JSON.parse(enc?ctx.window.aresDecrypt(body,ARES_KEY):body);
    const res=server(method,req.params||{});
    this.status=200;let text=res&&res.error?JSON.stringify({jsonrpc:'2.0',id:req.id,error:res.error}):JSON.stringify({jsonrpc:'2.0',id:req.id,result:res||null});
    if(enc)text=ctx.window.aresEncrypt(text,ARES_KEY);this.responseText=text;if(this.onload)this.onload();}};
vm.createContext(ctx); vm.runInContext(JS,ctx,{filename:'alemtv.js'});
const flush=()=>{let n=0;while(timers.length&&n<500){timers.shift()();n++}};
ctx.bootAlemTV(); flush();
getEl('loginUsername').value='123456'; getEl('loginPassword').value='secret'; getEl('loginMac').value='';
ctx.submitSubscriberLogin(); flush();
const out = {
  mac: store.get('alem_mac') || null,
  sid: store.get('alem_sid') || null,
  registers: calls.filter(c => c[0] === 'register_terminal').map(c => c[1].macaddr),
  authorized: calls.some(c => c[0] === 'authorize_terminal'),
};
console.log(JSON.stringify(out));
''', encoding='utf-8')
    p = subprocess.run(['node', str(runner), str(js_path)], capture_output=True, text=True, timeout=30)
    assert p.returncode == 0, p.stderr
    import json
    out = json.loads(p.stdout.strip().splitlines()[-1])
    assert out['mac'] == '00:1A:79:00:00:09'
    assert out['sid'] == 'SA'
    assert out['registers'] == [STALE_MAC_FOR_TEST, None]
    assert out['authorized'] is True


STALE_MAC_FOR_TEST = '00:1A:79:AA:AA:AA'
