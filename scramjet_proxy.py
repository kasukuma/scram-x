from __future__ import annotations

import asyncio
import base64
import ipaddress
import json
import os
import re
import socket
import struct
import time
from urllib.parse import parse_qs, quote, unquote, urlparse, urlunparse

for _np_var in ("NO_PROXY", "no_proxy", "GLOBAL_AGENT_NO_PROXY"):
    _np_val = os.environ.get(_np_var, "")
    if _np_val:
        os.environ[_np_var] = ",".join(
            p.strip()
            for p in _np_val.split(",")
            if p.strip() and not ("::" in p or "[" in p or "]" in p)
        )

import httpx
from fastapi import APIRouter, FastAPI, Request, WebSocket, WebSocketDisconnect
from fastapi.responses import HTMLResponse, RedirectResponse, Response, StreamingResponse

try:
    from curl_cffi.const import CurlOpt
    from curl_cffi.requests import AsyncSession as CurlAsyncSession
except Exception:
    CurlOpt = None
    CurlAsyncSession = None


def _scrub_curl_cookies(curl) -> None:
    if curl is None or CurlOpt is None:
        return
    try:
        curl.setopt(CurlOpt.COOKIELIST, "ALL")
        curl.setopt(CurlOpt.COOKIELIST, "SESS")
        if not (os.getenv("HTTPS_PROXY") or os.getenv("HTTP_PROXY")):
            ipresolve = getattr(CurlOpt, "IPRESOLVE", None)
            if ipresolve is not None:
                curl.setopt(ipresolve, 1)
    except Exception:
        pass


if CurlAsyncSession is not None:

    class StatelessCurlSession(CurlAsyncSession):
        async def pop_curl(self):
            curl = await super().pop_curl()
            _scrub_curl_cookies(curl)
            return curl

        def push_curl(self, curl) -> None:
            _scrub_curl_cookies(curl)
            super().push_curl(curl)

        async def request(self, method: str, url: str, *args, **kwargs):
            kwargs["discard_cookies"] = True
            try:
                self._cookies.clear()
            except Exception:
                pass
            try:
                return await super().request(method, url, *args, **kwargs)
            finally:
                try:
                    self._cookies.clear()
                except Exception:
                    pass

else:
    StatelessCurlSession = None


SERVICE_NAME = "X"
SERVICE_ICON = "𝕏"
SERVICE_PATH = "/x/"

SCRAMJET_VERSION = "3.0.0-alpha.1"
CONTROLLER_VERSION = "0.2.0-alpha.1"
UTILS_VERSION = "0.2.0-alpha.1"
LIBCURL_VERSION = "2.0.6"
EPOXY_VERSION = "3.0.1"
RUNTIME_REV = "591048737d2ea5f368de11d7acb886e1c61ac4af"

SCRAMJET_WISP_URL = os.getenv("SCRAMJET_WISP_URL", "").strip()

X_HOME = "https://x.com/"
X_LOGIN = "https://x.com/i/flow/login"
GOOGLE_LOGIN = "https://accounts.google.com/ServiceLogin?hl=ja"

X_HOSTS = {
    "x.com",
    "www.x.com",
    "mobile.x.com",
    "m.x.com",
    "pro.x.com",
    "twitter.com",
    "www.twitter.com",
    "mobile.twitter.com",
    "m.twitter.com",
    "pro.twitter.com",
    "t.co",
}

X_API_HOSTS = {
    "api.x.com",
    "api.twitter.com",
    "upload.x.com",
    "upload.twitter.com",
    "caps.x.com",
    "grok.com",
}

X_PURE_IMAGE_SUFFIXES = (
    "pbs.twimg.com",
    "ton.twimg.com",
    "si0.twimg.com",
    "emoji.twimg.com",
    "cdn.syndication.twimg.com",
    "googleusercontent.com",
    "lh3.googleusercontent.com",
    "media.tenor.com",
    "c.tenor.com",
    "media.riffsy.com",
    "giphy.com",
)

X_MIXED_STATIC_SUFFIXES = (
    "abs.twimg.com",
    "abs-0.twimg.com",
    "twimg.com",
    "fonts.gstatic.com",
    "www.gstatic.com",
    "gstatic.com",
    "fonts.googleapis.com",
    "cdn-apple.com",
)

X_IMAGE_SUFFIXES = X_PURE_IMAGE_SUFFIXES + X_MIXED_STATIC_SUFFIXES

X_VIDEO_MEDIA_SUFFIXES = (
    "video.twimg.com",
    "pscp.tv",
    "video.pscp.tv",
    "watch.x.com",
)

AUTH_HOSTS = {
    "accounts.google.com",
    "accounts.youtube.com",
    "myaccount.google.com",
    "appleid.apple.com",
}

HANDLE_RE = re.compile(r"^@[A-Za-z0-9_]{1,30}$")

router = APIRouter()

ASSET_URLS = {
    "scramjet.js": [
        f"https://cdn.jsdelivr.net/npm/@mercuryworkshop/scramjet@{SCRAMJET_VERSION}/dist/scramjet.js",
        f"https://unpkg.com/@mercuryworkshop/scramjet@{SCRAMJET_VERSION}/dist/scramjet.js",
    ],
    "scramjet.wasm": [
        f"https://cdn.jsdelivr.net/npm/@mercuryworkshop/scramjet@{SCRAMJET_VERSION}/dist/scramjet.wasm",
        f"https://unpkg.com/@mercuryworkshop/scramjet@{SCRAMJET_VERSION}/dist/scramjet.wasm",
    ],
    "scramjet-utils.js": [
        f"https://cdn.jsdelivr.net/npm/@mercuryworkshop/scramjet-utils@{UTILS_VERSION}/dist/scramjet-utils.js",
        f"https://unpkg.com/@mercuryworkshop/scramjet-utils@{UTILS_VERSION}/dist/scramjet-utils.js",
    ],
    "controller.api.js": [
        f"https://cdn.jsdelivr.net/npm/@mercuryworkshop/scramjet-controller@{CONTROLLER_VERSION}/dist/controller.api.js",
        f"https://unpkg.com/@mercuryworkshop/scramjet-controller@{CONTROLLER_VERSION}/dist/controller.api.js",
    ],
    "controller.inject.js": [
        f"https://cdn.jsdelivr.net/npm/@mercuryworkshop/scramjet-controller@{CONTROLLER_VERSION}/dist/controller.inject.js",
        f"https://unpkg.com/@mercuryworkshop/scramjet-controller@{CONTROLLER_VERSION}/dist/controller.inject.js",
    ],
    "controller.sw.js": [
        f"https://cdn.jsdelivr.net/npm/@mercuryworkshop/scramjet-controller@{CONTROLLER_VERSION}/dist/controller.sw.js",
        f"https://unpkg.com/@mercuryworkshop/scramjet-controller@{CONTROLLER_VERSION}/dist/controller.sw.js",
    ],
    "epoxy-client.js": [
        f"https://cdn.jsdelivr.net/npm/@mercuryworkshop/epoxy-transport@{EPOXY_VERSION}/dist/index.js",
        f"https://unpkg.com/@mercuryworkshop/epoxy-transport@{EPOXY_VERSION}/dist/index.js",
    ],
}

TRANSPORT_ASSET_URLS = {
    "libcurl": f"https://cdn.jsdelivr.net/npm/@mercuryworkshop/libcurl-transport@{LIBCURL_VERSION}/dist/",
    "epoxy": f"https://cdn.jsdelivr.net/npm/@mercuryworkshop/epoxy-transport@{EPOXY_VERSION}/dist/",
}

_ASSET_CACHE: dict[str, tuple[bytes, str]] = {}
_ASSET_LOCKS = {name: asyncio.Lock() for name in ASSET_URLS}
_TRANSPORT_CACHE: dict[str, tuple[bytes, str]] = {}
_TRANSPORT_LOCKS: dict[str, asyncio.Lock] = {}


def _transport_media(name: str) -> str:
    lower = name.lower()
    if lower.endswith(".mjs") or lower.endswith(".js"):
        return "application/javascript"
    if lower.endswith(".wasm"):
        return "application/wasm"
    if lower.endswith(".map"):
        return "application/json"
    return "application/octet-stream"


async def _fetch_scramjet_asset(asset_name: str) -> Response:
    if asset_name not in ASSET_URLS:
        return Response(status_code=404)
    if asset_name in _ASSET_CACHE:
        body, media = _ASSET_CACHE[asset_name]
        return Response(
            body,
            media_type=media,
            headers={"Cache-Control": "public, max-age=86400, immutable"},
        )
    async with _ASSET_LOCKS[asset_name]:
        if asset_name in _ASSET_CACHE:
            body, media = _ASSET_CACHE[asset_name]
            return Response(
                body,
                media_type=media,
                headers={"Cache-Control": "public, max-age=86400, immutable"},
            )
        media = (
            "application/wasm"
            if asset_name.endswith(".wasm")
            else "application/javascript"
        )
        client = await _get_media_http_client()
        for source in ASSET_URLS[asset_name]:
            try:
                response = await client.get(
                    source, headers={"User-Agent": "Mozilla/5.0"}
                )
                response.raise_for_status()
                body = response.content
                if not body:
                    continue
                if asset_name.endswith(".js") and b"<!doctype html" in body[:1024].lower():
                    continue
                _ASSET_CACHE[asset_name] = (body, media)
                return Response(
                    body,
                    media_type=media,
                    headers={"Cache-Control": "public, max-age=86400, immutable"},
                )
            except Exception:
                continue
        return Response(status_code=502, content=f"asset unavailable: {asset_name}")


@router.get("/scramjet/{asset_name}", include_in_schema=False)
async def scramjet_asset(asset_name: str):
    return await _fetch_scramjet_asset(asset_name)


@router.get("/scramjet/{transport}/{asset_path:path}", include_in_schema=False)
async def scramjet_transport_asset(transport: str, asset_path: str):
    base = TRANSPORT_ASSET_URLS.get(transport)
    if (
        not base
        or not asset_path
        or asset_path.startswith(".")
        or ".." in asset_path.split("/")
    ):
        return Response(status_code=404)
    cache_key = f"{transport}/{asset_path}"
    if cache_key in _TRANSPORT_CACHE:
        body, media = _TRANSPORT_CACHE[cache_key]
        return Response(
            body,
            media_type=media,
            headers={"Cache-Control": "public, max-age=86400, immutable"},
        )
    lock = _TRANSPORT_LOCKS.setdefault(cache_key, asyncio.Lock())
    async with lock:
        if cache_key in _TRANSPORT_CACHE:
            body, media = _TRANSPORT_CACHE[cache_key]
            return Response(
                body,
                media_type=media,
                headers={"Cache-Control": "public, max-age=86400, immutable"},
            )
        try:
            client = await _get_media_http_client()
            upstream = await client.get(
                base + quote(asset_path, safe="/._-"),
                headers={"User-Agent": "Mozilla/5.0"},
            )
            upstream.raise_for_status()
            body = upstream.content
            if not body:
                raise RuntimeError("empty transport asset")
            media = _transport_media(asset_path)
            _TRANSPORT_CACHE[cache_key] = (body, media)
            return Response(
                body,
                media_type=media,
                headers={"Cache-Control": "public, max-age=86400, immutable"},
            )
        except Exception:
            return Response(
                status_code=502, content=f"transport asset unavailable: {cache_key}"
            )


def _patch_controller_api(source: bytes) -> bytes:
    text = source.decode("utf-8")
    if "__x_buffered_body" in text:
        return source

    old_idb = (
        'function g(){return p||(p=new Promise((e,t)=>{let r=indexedDB.open("__scramjet_controller",1);'
        "r.onupgradeneeded=()=>{let e=r.result;e.objectStoreNames.contains(h)||e.createObjectStore(h)},"
        'r.onsuccess=()=>e(r.result),r.onerror=()=>t(r.error??Error("Failed to open cookie database"))}))}'
        'async function w(){try{let e=(await g()).transaction(h,"readonly"),t=e.objectStore(h),r=await y(t.get(f));'
        'return await m(e),u(r)}catch(e){return console.error("Failed to read persisted controller cookies:",e),null}}'
        'async function k(e,t){try{let r=(await g()).transaction(h,"readwrite"),o=r.objectStore(h),'
        "s=u(await y(o.get(f))),i=Math.max(Date.now(),t+1,(s?.updatedAt??0)+1);"
        'return o.put({updatedAt:i,cookies:e},f),await m(r),i}catch(e){return console.error("Failed to persist controller cookies:",e),t}}'
    )
    new_idb = (
        'try{indexedDB.deleteDatabase("__scramjet_controller")}catch(_){}'
        'const _xVaultKey="__x_cookie_vault";'
        "function g(){return Promise.resolve(null)}"
        "function _readVaultRaw(){let a=null,b=null;try{let s=localStorage.getItem(_xVaultKey);if(s)a=u(JSON.parse(s))}catch(_){}try{let s=sessionStorage.getItem(_xVaultKey);if(s)b=u(JSON.parse(s))}catch(_){}if(a&&b){try{let ca=JSON.parse(a.cookies||'{}'),cb=JSON.parse(b.cookies||'{}'),m=a.updatedAt>=b.updatedAt?{...cb,...ca}:{...ca,...cb};return{updatedAt:Math.max(a.updatedAt||0,b.updatedAt||0),cookies:JSON.stringify(m)}}catch(_){return a.updatedAt>=b.updatedAt?a:b}}return a||b||null}"
        "async function w(){return _readVaultRaw()}"
        "async function k(e,t){try{let s=_readVaultRaw(),i=Math.max(Date.now(),t+1,(s?.updatedAt??0)+1),merged=e;try{let prev=JSON.parse(s?.cookies||'{}'),curr=JSON.parse(e||'{}');if(Object.keys(curr).length===0&&Object.keys(prev).length>0){merged=s.cookies}else{merged=JSON.stringify({...prev,...curr})}}catch(_){}let payload=JSON.stringify({updatedAt:i,cookies:merged});try{localStorage.setItem(_xVaultKey,payload)}catch(_){}try{sessionStorage.setItem(_xVaultKey,payload)}catch(_){}return i}catch(e){return t}}"
    )
    text = text.replace(old_idb, new_idb, 1)
    text = text.replace(
        'new BroadcastChannel("__scramjet_controller_channel")',
        "({postMessage(){},addEventListener(){},close(){}})",
        1,
    )
    text = text.replace(
        "let t=e.data.$controller$setCookie;t.options?.clear&&this.cookieJar.clear(),this.applyCookieSyncEntries(t.cookies),",
        'let t=e.data.$controller$setCookie;if(t.cid&&t.cid!==this.id){"string"==typeof t.id&&(navigator.serviceWorker.controller||this.serviceWorkerController)?.postMessage({$sw$setCookieDone:{id:t.id}});return}t.options?.clear&&this.cookieJar.clear(),this.applyCookieSyncEntries(t.cookies),this.persistCookies().catch(()=>{}),',
        1,
    )
    text = text.replace(
        "async sendSetCookie(t,r){await e.persistCookies(),await e.propagateCookieSync(t.map(({url:e,cookie:t})=>({url:e.href,cookie:t})),r)}",
        "async sendSetCookie(t,r){let n=t.map(({url:e,cookie:t})=>({url:e.href,cookie:t}));e.applyCookieSyncEntries(n),await e.persistCookies(),await e.propagateCookieSync(n,r)}",
        1,
    )

    text = text.replace("guardServiceWorkerRevive=!0;", "guardServiceWorkerRevive=!1;")
    text = text.replace(
        "setTimeout(()=>{this.guardServiceWorkerRevive=!1},5e3)",
        "this.guardServiceWorkerRevive=!1",
    )
    text = text.replace(
        "this.serviceWorkerController.postMessage",
        "(navigator.serviceWorker.controller||this.serviceWorkerController).postMessage",
    )
    text = text.replace(
        "sendSetCookie:async({cookies:e,options:t})=>{await this.loadSavedCookies(!0),",
        "sendSetCookie:async({cookies:e,options:t})=>{",
        1,
    )
    text = text.replace(
        "await this.loadSavedCookies(!0);",
        "await Promise.race([this.loadSavedCookies(!0),new Promise(r=>setTimeout(r,1200))]).catch(()=>{});",
    )

    old_remote = (
        "let s=await this.transport.request(new URL(e),t,r,o,void 0);return[s,[s.body]]"
    )
    new_remote = (
        "let s=await this.transport.request(new URL(e),t,r,o,void 0);"
        "if(s.body instanceof ReadableStream){s.body=await new Response(s.body).arrayBuffer()}"
        "return[s,s.body instanceof ArrayBuffer?[s.body]:[]]"
    )
    text = text.replace(old_remote, new_remote)

    transfer_re = re.compile(
        r"(?P<var>[A-Za-z_$][\w$]*)\.body\s*instanceof\s*ReadableStream\s*"
        r"\|\|\s*(?P=var)\.body\s*instanceof\s*ArrayBuffer\s*"
        r"\?\s*\[\s*(?P=var)\.body\s*\]\s*:\s*\[\s*\]"
    )
    m = transfer_re.search(text)
    if not m:
        return text.encode("utf-8")
    var_name = m.group("var")
    returns = list(re.finditer(r"return\s*\[", text[: m.start()]))
    if not returns:
        return text.encode("utf-8")
    return_pos = returns[-1].start()
    body_match = re.search(
        rf"body\s*:\s*{re.escape(var_name)}\.body", text[return_pos : m.start()]
    )
    if not body_match:
        return text.encode("utf-8")
    body_start = return_pos + body_match.start()
    body_end = return_pos + body_match.end()
    body_name = "__x_buffered_body"

    inject = (
        f"const {body_name} = {var_name}.body instanceof ReadableStream ? "
        f"await new Response({var_name}.body).arrayBuffer() : {var_name}.body;\n"
    )
    s2 = text[:return_pos] + inject + text[return_pos:]
    shift = len(inject)
    s2 = s2[: body_start + shift] + "body: " + body_name + s2[body_end + shift :]
    tm = re.compile(
        rf"{re.escape(var_name)}\.body\s*instanceof\s*ReadableStream\s*"
        rf"\|\|\s*{re.escape(var_name)}\.body\s*instanceof\s*ArrayBuffer\s*"
        rf"\?\s*\[\s*{re.escape(var_name)}\.body\s*\]\s*:\s*\[\s*\]"
    ).search(s2, body_start + shift)
    if not tm:
        return text.encode("utf-8")
    replacement = f"{body_name} instanceof ArrayBuffer ? [{body_name}] : []"
    s2 = s2[: tm.start()] + replacement + s2[tm.end() :]
    return s2.encode("utf-8")


def _patch_controller_sw(source: bytes) -> bytes:
    text = source.decode("utf-8")
    if "_xBodyVal" in text:
        return source

    text = text.replace(
        "a.postMessage({$controller$setCookie:{cookies:e,options:r,id:o}})",
        "a.postMessage({$controller$setCookie:{cookies:e,options:r,id:o,cid:this.id,pfx:this.prefix}})",
        1,
    )

    old_init_rt = (
        'if(e.data.$sw$initRemoteTransport&&"object"==typeof e.data.$sw$initRemoteTransport)'
        "{let{port:t,prefix:r}=e.data.$sw$initRemoteTransport,"
        "o=i.find(e=>new URL(r).pathname.startsWith(e.prefix));"
        'if(!o)return void console.error("No relevant controller found for transport init");'
        'o.rpc.call("initRemoteTransport",t,[t])}'
    )
    new_init_rt = (
        'if(e.data.$sw$initRemoteTransport&&"object"==typeof e.data.$sw$initRemoteTransport)'
        "{let{port:t,prefix:r}=e.data.$sw$initRemoteTransport;"
        "_waitCtrl(new URL(r).pathname).then(o=>{"
        'if(!o)return void console.error("No relevant controller found for transport init");'
        'o.rpc.call("initRemoteTransport",t,[t])});return}'
    )
    text = text.replace(old_init_rt, new_init_rt, 1)

    old_route = (
        "let i=[];"
        "function n(e){let t=new URL(e.request.url);return void 0!==i.find(e=>t.pathname.startsWith(e.prefix))}"
        "async function a(e){try{let t=new URL(e.request.url),r=i.find(e=>t.pathname.startsWith(e.prefix)),"
    )
    new_route = (
        "let i=[];"
        "async function _waitCtrl(p){"
        "let c=i.find(e=>p.startsWith(e.prefix));if(c)return c;"
        "try{for(let e of await self.clients.matchAll())e.postMessage({$controller$swrevive:{}})}catch(_){}"
        "for(let k=0;k<80;k++){await new Promise(r=>setTimeout(r,50));"
        "c=i.find(e=>p.startsWith(e.prefix));if(c)return c;"
        "if(k===20||k===40){try{for(let e of await self.clients.matchAll())e.postMessage({$controller$swrevive:{}})}catch(_){}}}"
        "return i[0]}"
        "function n(e){let t=new URL(e.request.url);return t.pathname.includes('/~/sj/')||void 0!==i.find(e=>t.pathname.startsWith(e.prefix))}"
        "async function a(e){try{let t=new URL(e.request.url),r=await _waitCtrl(t.pathname);if(!r)throw Error('Controller unavailable');"
        "let "
    )
    text = text.replace(old_route, new_route, 1)

    old_call = "s=[...e.request.headers],n=await r.rpc.call("
    new_call = (
        "s=[...e.request.headers],"
        '_xBody=(e.request.method!=="GET"&&e.request.method!=="HEAD")'
        "?await e.request.arrayBuffer().catch(()=>null):null,"
        "_xBodyVal=(_xBody&&_xBody.byteLength>0)?_xBody:null,"
        "n=await r.rpc.call("
    )
    if old_call in text:
        text = text.replace(old_call, new_call, 1)
        text = text.replace("body:e.request.body,", "body:_xBodyVal,", 1)
        text = text.replace(
            "e.request.body instanceof ReadableStream||e.request.body instanceof ArrayBuffer?[e.request.body]:void 0",
            "_xBodyVal instanceof ArrayBuffer?[_xBodyVal]:void 0",
            1,
        )

    old_timer = (
        'setTimeout(async()=>{for(let e of(console.log("service worker activated, notifying clients to revive"),'
        "await clients.matchAll()))e.postMessage({$controller$swrevive:{}})},100)"
    )
    new_timer = (
        "setTimeout(async()=>{if(i.length===0){for(let e of await clients.matchAll())"
        "e.postMessage({$controller$swrevive:{}})}},100)"
    )
    text = text.replace(old_timer, new_timer, 1)
    return text.encode("utf-8")


def _patch_controller_inject(source: bytes) -> bytes:
    text = source.decode("utf-8")
    if "__x_controller" in text:
        return source
    text = text.replace(
        "let c=navigator.serviceWorker.controller;",
        (
            "let c=navigator.serviceWorker?.controller;"
            "const _getShellCtrl=()=>{try{if(window.top?.__x_controller)return window.top.__x_controller}catch(_){}"
            "try{if(window.opener?.top?.__x_controller)return window.opener.top.__x_controller}catch(_){}"
            "try{if(window.opener?.__x_controller)return window.opener.__x_controller}catch(_){}"
            "return null};"
        ),
        1,
    )
    text = text.replace(
        "if(i.pX in globalThis)return void globalThis[i.pX].syncDocumentInit({initHeaders:e.initHeaders,history:e.history,cookies:e.cookies});",
        "if(i.pX in globalThis)return void globalThis[i.pX].syncDocumentInit({initHeaders:e.initHeaders,history:e.history,cookies:(()=>{try{return _getShellCtrl()?.cookieJar?void 0:e.cookies}catch(_){return e.cookies}})()});",
        1,
    )
    text = text.replace(
        "this.cookieJar=new i.cP,this.cookieJar.load(this.init.cookies),",
        "this.cookieJar=(()=>{try{return _getShellCtrl()?.cookieJar}catch(_){return null}})()||(new i.cP),(()=>{try{if(this.cookieJar!==_getShellCtrl()?.cookieJar){this.cookieJar.load(this.init.cookies)}else if(\"string\"==typeof this.init.cookies&&this.init.cookies.length>2&&(!this.cookieJar.cookies||0===Object.keys(this.cookieJar.cookies).length)){this.cookieJar.load(this.init.cookies)}}catch(_){this.cookieJar.load(this.init.cookies)}})(),",
        1,
    )
    text = text.replace(
        "let t=e.data.$controller$setCookie;if(t.options?.clear&&this.cookieJar.clear(),",
        'let t=e.data.$controller$setCookie;if(t.pfx&&!this.init.prefix?.pathname?.startsWith(t.pfx)){if("string"==typeof t.id){let e=navigator.serviceWorker?.controller??c;e?.postMessage({$sw$setCookieDone:{id:t.id}})}return}if(t.options?.clear&&this.cookieJar.clear(),',
        1,
    )
    text = text.replace(
        "sendSetCookie:async(e,t)=>{await this.transport.sendSetCookie(e,t)}",
        "sendSetCookie:async(e,t)=>{try{await _getShellCtrl()?.persistCookies?.()}catch(_){}await this.transport.sendSetCookie(e,t)}",
        1,
    )
    old_req = 'async request(e,t,o,r,i){return await this.rpc.call("request",{remote:e.href,method:t,body:o,headers:r})}'
    new_req = (
        "async request(e,t,o,r,i){"
        "if(o instanceof ReadableStream||o instanceof Blob){o=await new Response(o).arrayBuffer()}"
        'else if("undefined"!=typeof URLSearchParams&&o instanceof URLSearchParams){o=o.toString()}'
        'return await this.rpc.call("request",{remote:e.href,method:t,body:o,headers:r})}'
    )
    text = text.replace(old_req, new_req, 1)
    old_post = "c?.postMessage({$sw$initRemoteTransport:{port:o.port2,prefix:this.init.prefix.href}},[o.port2])"
    new_post = (
        "(()=>{try{const _sc=_getShellCtrl();if(_sc?.methods?.initRemoteTransport)"
        "{_sc.methods.initRemoteTransport(o.port2);return}}catch(_){}"
        "(navigator.serviceWorker?.controller||c)?.postMessage({$sw$initRemoteTransport:{port:o.port2,prefix:this.init.prefix.href}},[o.port2])})()"
    )
    text = text.replace(old_post, new_post, 1)
    return text.encode("utf-8")


def _patch_scramjet_js(source: bytes) -> bytes:
    text = source.decode("utf-8")
    if "__x_smaps" in text:
        return source

    text = text.replace("(?i:url)", "(?:[uU][rR][lL])")

    old_code = "let r=e.box.histories.get(t.this),s=(0,n.Qf)(t.args[2]);"
    new_code = "let r=e.box.histories.get(t.this),s=null!=t.args[2]?(0,n.Qf)(t.args[2]):null;"
    if old_code in text:
        text = text.replace(old_code, new_code, 1)

    old_storage_mod = (
        'function n(e,t){let r={get(t,r){switch(r){'
        'case"getItem":return r=>t.getItem(e.url.host+"@"+r);'
        'case"setItem":return(r,i)=>t.setItem(e.url.host+"@"+r,i);'
        'case"removeItem":return r=>t.removeItem(e.url.host+"@"+r);'
        'case"clear":return()=>{for(let r in(0,i.BR)(t))r.startsWith(e.url.host)&&t.removeItem(r)};'
        'case"key":return r=>{let n=(0,i.BR)(t).filter(t=>t.startsWith(e.url.host));return t.getItem(n[r])};'
        'case"length":return(0,i.BR)(t).filter(t=>t.startsWith(e.url.host)).length;'
        'default:if(r in Object.prototype||"symbol"==typeof r)return(0,i.rF)(t,r);return t.getItem(e.url.host+"@"+r)}},'
        'set:(t,r,i)=>(t.setItem(e.url.host+"@"+r,i),!0),'
        'has:(t,r)=>null!==t.getItem(e.url.host+"@"+r),'
        'ownKeys:t=>(0,i.lK)(t).filter(t=>"string"==typeof t&&t.startsWith(e.url.host)).map(t=>"string"==typeof t?t.substring(e.url.host.length+1):t),'
        'getOwnPropertyDescriptor(t,r){if(null!==t.getItem(e.url.host+"@"+r))return{value:t.getItem(e.url.host+"@"+r),enumerable:!0,configurable:!0,writable:!0}},'
        'defineProperty:(t,r,i)=>(t.setItem(e.url.host+"@"+r,i.value),!0)},'
        "n=new Proxy(t.localStorage,r),s=new Proxy(t.sessionStorage,r);"
        "delete t.localStorage,delete t.sessionStorage,t.localStorage=n,t.sessionStorage=s}"
    )
    new_storage_mod = (
        'function n(e,t){const _pfx=()=>"x:"+e.url.host+"@";let r={get(t,r){switch(r){'
        'case"getItem":return r=>t.getItem(_pfx()+r);'
        'case"setItem":return(r,i)=>t.setItem(_pfx()+r,i);'
        'case"removeItem":return r=>t.removeItem(_pfx()+r);'
        'case"clear":return()=>{for(let r in(0,i.BR)(t))r.startsWith(_pfx())&&t.removeItem(r)};'
        'case"key":return r=>{let n=(0,i.BR)(t).filter(t=>t.startsWith(_pfx()));return n[r]?n[r].substring(_pfx().length):null};'
        'case"length":return(0,i.BR)(t).filter(t=>t.startsWith(_pfx())).length;'
        'default:if(r in Object.prototype||"symbol"==typeof r)return(0,i.rF)(t,r);return t.getItem(_pfx()+r)}},'
        'set:(t,r,i)=>(t.setItem(_pfx()+r,i),!0),'
        'has:(t,r)=>null!==t.getItem(_pfx()+r),'
        'ownKeys:t=>(0,i.lK)(t).filter(t=>"string"==typeof t&&t.startsWith(_pfx())).map(t=>"string"==typeof t?t.substring(_pfx().length):t),'
        'getOwnPropertyDescriptor(t,r){if(null!==t.getItem(_pfx()+r))return{value:t.getItem(_pfx()+r),enumerable:!0,configurable:!0,writable:!0}},'
        'defineProperty:(t,r,i)=>(t.setItem(_pfx()+r,i.value),!0),'
        'deleteProperty:(t,r)=>(t.removeItem(_pfx()+r),!0)},'
        "n=new Proxy(t.localStorage,r),s=new Proxy(t.sessionStorage,r);"
        "delete t.localStorage,delete t.sessionStorage,"
        'Object.defineProperty(t,"localStorage",{get:()=>n,set:()=>{},configurable:!1,enumerable:!0}),'
        'Object.defineProperty(t,"sessionStorage",{get:()=>s,set:()=>{},configurable:!1,enumerable:!0})}'
    )
    if old_storage_mod in text:
        text = text.replace(old_storage_mod, new_storage_mod, 1)

    old_caches_mod = (
        'e.Proxy("CacheStorage.prototype.delete",{apply(t){t.args[0]=`${e.url.origin}@${t.args[0]}`}})'
    )
    new_caches_mod = (
        'e.Proxy("CacheStorage.prototype.delete",{apply(t){t.args[0]=`${e.url.origin}@${t.args[0]}`}}),'
        'e.Proxy("CacheStorage.prototype.keys",{apply(t){const _p=`${e.url.origin}@`;return t.return(t.call().then(ks=>Array.isArray(ks)?ks.filter(k=>k.startsWith(_p)).map(k=>k.slice(_p.length)):[]))}})'
    )
    if old_caches_mod in text:
        text = text.replace(old_caches_mod, new_caches_mod, 1)

    old_fedcm_delete = 'i.iswindow&&(Reflect.deleteProperty(Navigator.prototype,"serviceWorker"),'
    new_fedcm_delete = (
        'i.iswindow&&(Reflect.deleteProperty(Navigator.prototype,"serviceWorker"),'
        'r("IdentityCredential"),r("FederatedCredential"),'
        '(()=>{try{t.CredentialsContainer&&e.Proxy("CredentialsContainer.prototype.get",{apply(t){try{const o=t.args[0];if(o&&("identity"in o||"federated"in o))return t.return(Promise.reject(new DOMException("FedCM disabled in proxied context","NotAllowedError")))}catch(_){}}})}catch(_){}})(),'
    )
    if old_fedcm_delete in text:
        text = text.replace(old_fedcm_delete, new_fedcm_delete, 1)

    old_win_open = (
        'let r=t.call();return r?(i.p in r||e.init.hookSubcontext(r),r):t.return(r)}}),'
        'e.Trap("window.frameElement",{get(e){let t=e.get();return t?t.ownerDocument.defaultView[i.p]?t:null:t}})'
    )
    new_win_open = (
        'let r=t.call();'
        'if(!r&&t.args[0]){try{r=window.top?.__x_openModalPopup?.(t.args[0],t.args[1],e.global)}catch(_){}}'
        'return r?(i.p in r||e.init.hookSubcontext(r),t.return(r)):t.return(r)}}),'
        'e.Trap("window.frameElement",{get(e){let t=e.get();return t?(t.__x_modal_opener?null:(t.ownerDocument.defaultView[i.p]?t:null)):t}}),'
        'e.Trap("window.opener",{get(r){let o=r.get();if(o)return o;try{const fe=e.descriptors.get("window.frameElement",e.global);if(fe&&fe.__x_modal_opener)return fe.__x_modal_opener}catch(_){}return o}}),'
        'e.Proxy("window.close",{apply(r){try{const fe=e.descriptors.get("window.frameElement",e.global);if(fe&&fe.__x_modal_close){fe.__x_modal_close();return r.return(void 0)}}catch(_){}}})'
    )
    if old_win_open in text:
        text = text.replace(old_win_open, new_win_open, 1)

    old_parent_top_exact = (
        '(0,o.pS)(t.Object.prototype,e.config.globals.wrappropertybase+"parent",'
        '{get:function(){return e.wrapfn(this.parent,!1)},set(e){this.parent=e},configurable:!1,enumerable:!1}),'
        '(0,o.pS)(t.Object.prototype,e.config.globals.wrappropertybase+"top",'
        '{get:function(){return e.wrapfn(this.top,!1)},set(e){this.top=e},configurable:!1,enumerable:!1})'
    )
    new_parent_top_exact = (
        '(()=>{try{'
        'e.Proxy(["Object.getOwnPropertyNames","Reflect.ownKeys"],{apply(t){let r=t.call();return t.return(Array.isArray(r)?r.filter(k=>"string"!=typeof k||(!k.startsWith("$scram")&&!k.startsWith("__x_"))):r)}});'
        'const _np=t.Navigator&&t.Navigator.prototype;if(_np&&t.navigator){'
        'if(t.navigator.webdriver){const _wd=Object.getOwnPropertyDescriptor(_np,"webdriver");if(_wd&&_wd.get){const _wg=new Proxy(_wd.get,{apply:()=>!1});e.box.unproxy.set(_wg,_wd.get);Object.defineProperty(_np,"webdriver",{..._wd,get:_wg})}}'
        'const _u=String(t.navigator.userAgent||"");if(_u.includes("HeadlessChrome/")){'
        'const _c=_u.replace(/HeadlessChrome\\//g,"Chrome/"),_av=_c.replace(/^Mozilla\\//,"");'
        'const _ud=Object.getOwnPropertyDescriptor(_np,"userAgent");if(_ud&&_ud.get){const _ug=new Proxy(_ud.get,{apply:()=>_c});e.box.unproxy.set(_ug,_ud.get);Object.defineProperty(_np,"userAgent",{..._ud,get:_ug})}'
        'const _ad=Object.getOwnPropertyDescriptor(_np,"appVersion");if(_ad&&_ad.get){const _ag=new Proxy(_ad.get,{apply:()=>_av});e.box.unproxy.set(_ag,_ad.get);Object.defineProperty(_np,"appVersion",{..._ad,get:_ag})}'
        '}}'
        '}catch(_){}})(),'
        '(0,o.pS)(t.Object.prototype,e.config.globals.wrappropertybase+"parent",'
        '{get:function(){return this===t||this===t.globalThis||this&&this.window===this?e.wrapfn(this.parent,!1):this.parent},set(e){this.parent=e},configurable:!1,enumerable:!1}),'
        '(0,o.pS)(t.Object.prototype,e.config.globals.wrappropertybase+"top",'
        '{get:function(){return this===t||this===t.globalThis||this&&this.window===this?e.wrapfn(this.top,!1):this.top},set(e){this.top=e},configurable:!1,enumerable:!1})'
    )
    if old_parent_top_exact in text:
        text = text.replace(old_parent_top_exact, new_parent_top_exact, 1)

    old_wrappm = (
        "(0,s.pS)(t,e.config.globals.wrappostmessagefn,"
        '{value:function(e){return e&&"function"==typeof e.postMessage?{postMessage:e.postMessage.bind(e)}:e},'
        "configurable:!1,writable:!1,enumerable:!1})"
    )
    new_wrappm = (
        "(0,s.pS)(t,e.config.globals.wrappostmessagefn,"
        '{value:function(r){return r&&"function"==typeof r.postMessage?{postMessage:function(...a){const u=this&&o.POLLUTANT in this?this[o.POLLUTANT]:t;try{(0,s.pS)(r,o.POLLUTANT,{value:u,writable:!0,configurable:!0,enumerable:!1})}catch(_){}try{return r.postMessage(...a)}finally{try{delete r[o.POLLUTANT]}catch(_){}}}}:r},'
        "configurable:!1,writable:!1,enumerable:!1})"
    )
    if old_wrappm in text:
        text = text.replace(old_wrappm, new_wrappm, 1)

    old_smap_push = (
        '!function(e,t,r){let i=Uint8Array.from(t),n=new DataView(i.buffer),s=new TextDecoder("utf-8"),o=[],a=n.getUint32(0,!0),A=4;'
        'for(let e=0;e<a;e++){let e=n.getUint32(A,!0);A+=4;let t=n.getUint32(A,!0);A+=4;let r=n.getUint8(A);'
        'if(A+=1,0==r)o.push({type:r,start:e,size:t});else if(1==r){let a=e+t,l=n.getUint32(A,!0);A+=4;let c=s.decode(i.subarray(A,A+l));o.push({type:r,start:e,end:a,str:c}),A+=l}}'
        "e.box.sourcemaps[r]=o}(e,t,r)"
    )
    new_smap_push = (
        "(()=>{const o=Uint8Array.from(t);"
        "try{(top.__x_smaps||(top.__x_smaps={}))[r]=o}catch(_){}"
        "(globalThis.__x_smaps||(globalThis.__x_smaps={}))[r]=e.box.sourcemaps[r]=o})()"
    )
    if old_smap_push in text:
        text = text.replace(old_smap_push, new_smap_push, 1)

    old_ftostr_tag = 'if(-1===r)throw n.error("unreachable",e,t,r),new i.$D("unreachable");let o=e.substring(t+2,r).split(" ");if(3!==o.length||"scramtag"!==o[0]||!(0,i.Aw)(+o[1]))throw n.error("invalid tag",e,t,r,o),new i.$D("invalid tag");'
    new_ftostr_tag = 'if(-1===r)return null;let o=e.substring(t+2,r).split(" ");if(3!==o.length||"scramtag"!==o[0]||!(0,i.Aw)(+o[1]))return null;'
    if old_ftostr_tag in text:
        text = text.replace(old_ftostr_tag, new_ftostr_tag, 1)

    old_ftostr = 'u=e.box.sourcemaps[a];if(!u)return n.warn("failed to get rewrites for tag",a),t.return(r);'
    new_ftostr = (
        'u=e.box.sourcemaps[a]||globalThis.__x_smaps?.[a]||(()=>{try{return top.__x_smaps?.[a]}catch(_){return null}})();'
        'if(!u)return t.return(r.replace(/\\/\\*scramtag [^*]*\\*\\//g,""));'
        "if(u instanceof Uint8Array||ArrayBuffer.isView(u)){"
        'let _i=new Uint8Array(u.buffer,u.byteOffset,u.byteLength),_n=new DataView(_i.buffer,_i.byteOffset,_i.byteLength),_s=new TextDecoder("utf-8"),_o=[],_a=_n.getUint32(0,!0),_A=4;'
        "for(let _e=0;_e<_a;_e++){let _st=_n.getUint32(_A,!0);_A+=4;let _sz=_n.getUint32(_A,!0);_A+=4;let _tp=_n.getUint8(_A);_A+=1;"
        "if(0==_tp)_o.push({type:_tp,start:_st,size:_sz});else if(1==_tp){let _ed=_st+_sz,_ln=_n.getUint32(_A,!0);_A+=4;let _tx=_s.decode(_i.subarray(_A,_A+_ln));_o.push({type:_tp,start:_st,end:_ed,str:_tx}),_A+=_ln}}"
        "u=e.box.sourcemaps[a]=(globalThis.__x_smaps||(globalThis.__x_smaps={}))[a]=_o;try{(top.__x_smaps||(top.__x_smaps={}))[a]=_o}catch(_){}}"
    )
    if old_ftostr in text:
        text = text.replace(old_ftostr, new_ftostr, 1)

    old_ftostr_end = 'f+=r.slice(m),f=f.replace(`${s}${l} ${a}*/`,""),t.return(f)'
    new_ftostr_end = 'f+=r.slice(m),f=f.replace(`${s}${l} ${a}*/`,"").replace(/\\/\\*scramtag [^*]*\\*\\//g,""),t.return(f)'
    if old_ftostr_end in text:
        text = text.replace(old_ftostr_end, new_ftostr_end, 1)

    old_msg_null = 'origin(){return i.iswindow?"object"==typeof this.data&&"$scramjet$origin"in this.data?this.data.$scramjet$origin:e.url.origin:""},data(){return"object"==typeof this.data&&"$scramjet$data"in this.data?this.data.$scramjet$data:this.data}'
    new_msg_null = 'origin(){return i.iswindow?"object"==typeof this.data&&null!==this.data&&"$scramjet$origin"in this.data?this.data.$scramjet$origin:e.url.origin:""},data(){return"object"==typeof this.data&&null!==this.data&&"$scramjet$data"in this.data?this.data.$scramjet$data:this.data}'
    if old_msg_null in text:
        text = text.replace(old_msg_null, new_msg_null, 1)

    old_smap = "let e=globalThis[r.config.globals.pushsourcemapfn];"
    new_smap = "let e=(n?.base?.defaultView||globalThis)[r.config.globals.pushsourcemapfn]||globalThis[r.config.globals.pushsourcemapfn];"
    if old_smap in text:
        text = text.replace(old_smap, new_smap, 1)

    old_stack = 'let r=(t,r)=>{let n=t.stack;for(let t=0;t<r.length;t++){let s=r[t].getFileName();try{if(e.config.maskedfiles.some(e=>s.endsWith(e))){let e=n.split("\\n"),t=e.find(e=>e.includes(s));e.splice(t,1),n=e.join("\\n");continue}}catch{}try{n=n.replaceAll(s,(0,i.v2)(s,e.context))}catch{}}return n};e.Trap("Error.prepareStackTrace",{get:e=>r,set(e){}})'
    new_stack = 'let _inSt=!1,_usrSt=null,r=(t,a)=>{if(_inSt)return String(t);_inSt=!0;try{if("function"==typeof _usrSt)return _usrSt(t,a);let n=[String(t)];for(let o=0;o<a.length;o++){let c=a[o],s=String(c),f="";try{f=c.getFileName()||""}catch{}try{const _fc=f.split("?")[0];if(f&&(_fc.includes("/x/runtime/")||_fc.endsWith("scramjet.js")||_fc.endsWith("scramjet.wasm.js")||_fc.endsWith("controller.inject.js")||e.config.maskedfiles.some(m=>_fc.endsWith(m))))continue}catch{}try{s=s.replace(/https?:\\/\\/[^\\s)]+\\/x\\/~\\/sj\\/(?:[^/]+\\/){0,2}(https?(?:%3A|:)[^\\s):]+)/gi,(_,u)=>{try{return decodeURIComponent(u).split("?")[0]}catch{return _}})}catch{}n.push("    at "+s)}return n.join("\\n")}finally{_inSt=!1}};try{Error.prepareStackTrace=r}catch{}e.Trap("Error.prepareStackTrace",{get:()=>_usrSt||r,set(v){_usrSt="function"==typeof v?v:null;try{Error.prepareStackTrace=r}catch{}}})'
    if old_stack in text:
        text = text.replace(old_stack, new_stack, 1)

    old_unrew = 'if(!r.href.startsWith(t.prefix.href))return o.error("unrewriteurl: unexpected url",e),e;'
    new_unrew = (
        'if(!r.href.startsWith(t.prefix.href)){'
        'try{const _k=r.searchParams?.get("k");if(_k){let _b=_k.replace(/-/g,"+").replace(/_/g,"/");while(_b.length%4)_b+="=";return decodeURIComponent(atob(_b).split("").reverse().join(""))}}catch(_){}'
        'return r.searchParams?.get("url")||e;'
        "}"
    )
    if old_unrew in text:
        text = text.replace(old_unrew, new_unrew, 1)

    old_srcset = 'function x(e,t,r){return e.split(/ .*,/).map'
    new_srcset = 'function x(e,t,r){return e.split(",").map'
    if old_srcset in text:
        text = text.replace(old_srcset, new_srcset, 1)

    old_srcset_prop = "credentialless:[t.HTMLIFrameElement],src:[t.HTMLImageElement,"
    new_srcset_prop = "credentialless:[t.HTMLIFrameElement],srcset:[t.HTMLImageElement,t.HTMLSourceElement],src:[t.HTMLImageElement,"
    if old_srcset_prop in text:
        text = text.replace(old_srcset_prop, new_srcset_prop, 1)

    old_blob = 'if(e.startsWith("blob:"))return t.prefix.href+e;'
    new_blob = 'if(e.startsWith("blob:"))return l(e,t,r);'
    if old_blob in text:
        text = text.replace(old_blob, new_blob, 1)

    text = text.replace(
        'e.Trap("Node.prototype.baseURI",',
        'e.Trap(["HTMLImageElement.prototype.currentSrc","HTMLMediaElement.prototype.currentSrc"],{get:t=>(0,l.v2)(t.get(),e.context)}),e.Trap("Node.prototype.baseURI",',
        1,
    )

    old_rew = 'let l=t.interface.codecEncode(A.hash.slice(1));A.hash="";'
    new_rew = (
        "try{"
        'if((A.pathname==="/x/runtime/image-relay"||A.pathname==="/x/runtime/media-relay")&&(A.searchParams.has("k")||A.searchParams.has("url")))return A.href;'
        'const _h=A.hostname.toLowerCase(),_p=A.pathname||"";'
        'const _isPureImg=(_h==="pbs.twimg.com"||_h==="ton.twimg.com"||_h==="si0.twimg.com"||_h==="emoji.twimg.com"||_h==="cdn.syndication.twimg.com"||_h.endsWith(".googleusercontent.com")||_h==="googleusercontent.com"||_h==="media.tenor.com"||_h==="c.tenor.com"||_h==="media.riffsy.com"||_h.endsWith(".giphy.com")||_h==="giphy.com");'
        'const _isMixedImg=(_h==="abs.twimg.com"||_h==="abs-0.twimg.com"||_h.endsWith(".twimg.com")||_h.endsWith(".gstatic.com")||_h.endsWith(".googleapis.com")||_h.endsWith(".cdn-apple.com"))&&/\\.(png|jpe?g|gif|webp|svg|ico|avif|bmp|woff2?|ttf|otf)(\\?|$)/i.test(_p);'
        'if((_isPureImg||_isMixedImg)&&!/\\.(js|mjs|cjs|json|css|html|wasm|m3u8)(\\?|$)/i.test(_p)&&!o?.isModule&&o?.destination!=="script"&&o?.destination!=="worker"&&o?.destination!=="sharedworker"&&o?.destination!=="style"){'
        'return t.prefix.origin+"/x/runtime/image-relay?k="+btoa(encodeURIComponent(A.href).split("").reverse().join("")).replace(/\\+/g,"-").replace(/\\//g,"_").replace(/=+$/,"");'
        "}"
        "}catch(_){}"
        'let l=t.interface.codecEncode(A.hash.slice(1));A.hash="";'
    )
    if old_rew in text:
        text = text.replace(old_rew, new_rew, 1)

    old_fn_ctor = 'e.RawProxy(i.prototype,"constructor",r)'
    new_fn_ctor = 'Object.defineProperty(i.prototype,"constructor",{value:t.Function,writable:!0,enumerable:!1,configurable:!0})'
    if old_fn_ctor in text:
        text = text.replace(old_fn_ctor, new_fn_ctor, 1)

    old_nonce_rule = '{fn:()=>null,nonce:"*",csp:["iframe"],credentialless:["iframe"]}'
    new_nonce_rule = '{fn:()=>null,csp:["iframe"],credentialless:["iframe"]}'
    if old_nonce_rule in text:
        text = text.replace(old_nonce_rule, new_nonce_rule, 1)

    old_attr_iter = '"getNamedItemNS"===n?(e,t)=>r[`${e}:${t}`]:'
    new_attr_iter = '"getNamedItemNS"===n?(e,t)=>r[`${e}:${t}`]:"item"===n?e=>r[e]:n===Symbol.iterator?function*(){const _ks=(0,i.BR)(r);for(let _k=0;_k<_ks.length;_k++)yield t[_ks[_k]]}:'
    if old_attr_iter in text:
        text = text.replace(old_attr_iter, new_attr_iter, 1)

    old_perf = 'e.Trap("PerformanceEntry.prototype.name",{get(t){let r=(0,i.Qf)(t.get());return r&&r.startsWith(e.context.prefix.href)?e.unrewriteUrl(r):r}}),e.Proxy(["Performance.prototype.getEntries","Performance.prototype.getEntriesByType","Performance.prototype.getEntriesByName","PerformanceObserverEntryList.prototype.getEntries","PerformanceObserverEntryList.prototype.getEntriesByType","PerformanceObserverEntryList.prototype.getEntriesByName"],{apply(t){let r=t.call();return t.return(r.filter(t=>{for(let r of e.config.maskedfiles)if((0,i.Qf)(e.descriptors.get("PerformanceEntry.prototype.name",t)).endsWith(r))return!1;return!0}))}})'
    new_perf = 'e.Trap("PerformanceEntry.prototype.name",{get(t){let r=(0,i.Qf)(t.get());return r&&(r.startsWith(e.context.prefix.href)||r.includes("/x/runtime/image-relay")||r.includes("/x/runtime/media-relay"))?e.unrewriteUrl(r):r}}),e.Proxy(["Performance.prototype.getEntries","Performance.prototype.getEntriesByType","Performance.prototype.getEntriesByName","PerformanceObserverEntryList.prototype.getEntries","PerformanceObserverEntryList.prototype.getEntriesByType","PerformanceObserverEntryList.prototype.getEntriesByName"],{apply(t){let r=t.call();return t.return(r.filter(t=>{const _nm=(0,i.Qf)(e.descriptors.get("PerformanceEntry.prototype.name",t))||"",_nc=_nm.split("?")[0];if(_nc.includes("/x/runtime/scramjet")||_nc.includes("/x/runtime/controller")||_nc.endsWith("scramjet.wasm.js"))return!1;for(let r of e.config.maskedfiles)if(_nc.endsWith(r))return!1;return!0}))}})'
    if old_perf in text:
        text = text.replace(old_perf, new_perf, 1)

    old_wasm_init = "(0,n.QR)({module:new WebAssembly.Module(i)});"
    new_wasm_init = "0===c.length&&(0,n.QR)({module:new WebAssembly.Module(i)});"
    if old_wasm_init in text:
        text = text.replace(old_wasm_init, new_wasm_init, 1)

    old_loc_ret = "return o.toString=new Proxy(t.location.toString,{apply:()=>e.url.href}),"
    new_loc_ret = (
        'if(n.iswindow){(0,s.pS)(o,"ancestorOrigins",{configurable:!1,enumerable:!0,get(){'
        'const a=[];try{let w=t;const pfx=e.context?.prefix?.pathname||"/x/~/sj/";'
        'while(w&&w.parent&&w.parent!==w){w=w.parent;let h="";try{h=String(w.location.href||"")}catch(_){}'
        'if(!h||!h.includes(pfx))break;try{const u=e.unrewriteUrl(h);if(u)a.push(new s.xP(u).origin)}catch(_){break}}'
        '}catch(_){}'
        'try{a.item=function(i){return i>=0&&i<this.length?this[i]:null};a.contains=function(v){return this.includes(String(v))}}catch(_){}'
        'return a}})}'
        "return o.toString=new Proxy(t.location.toString,{apply:()=>e.url.href}),"
    )
    if old_loc_ret in text:
        text = text.replace(old_loc_ret, new_loc_ret, 1)

    preamble = (
        'try{if(typeof navigator!=="undefined"){'
        'const _np=typeof Navigator!=="undefined"&&Navigator.prototype?Navigator.prototype:Object.getPrototypeOf(navigator);'
        'if(navigator.webdriver&&_np){Object.defineProperty(_np,"webdriver",{get:()=>false,enumerable:true,configurable:true});}'
        'if(String(navigator.userAgent||"").includes("HeadlessChrome/")&&_np){'
        'const _ua=navigator.userAgent.replace(/HeadlessChrome\\//g,"Chrome/");'
        'Object.defineProperty(_np,"userAgent",{get:()=>_ua,enumerable:true,configurable:true});'
        'Object.defineProperty(_np,"appVersion",{get:()=>_ua.replace(/^Mozilla\\//,""),enumerable:true,configurable:true});'
        '}}}catch(_){}\n'
    )
    if not text.startswith("try{if(typeof navigator"):
        text = preamble + text
    return text.encode("utf-8")


@router.get("/x/runtime/scramjet.js", include_in_schema=False)
async def x_scramjet_js():
    resp = await _fetch_scramjet_asset("scramjet.js")
    if getattr(resp, "status_code", 500) != 200 or not getattr(resp, "body", b""):
        return resp
    patched = _patch_scramjet_js(bytes(resp.body))
    return Response(
        patched,
        media_type="application/javascript",
        headers={"Cache-Control": "public, max-age=3600"},
    )


@router.get("/x/runtime/controller.api.js", include_in_schema=False)
async def x_controller_api():
    resp = await _fetch_scramjet_asset("controller.api.js")
    if getattr(resp, "status_code", 500) != 200 or not getattr(resp, "body", b""):
        return resp
    patched = _patch_controller_api(bytes(resp.body))
    return Response(
        patched,
        media_type="application/javascript",
        headers={"Cache-Control": "public, max-age=3600"},
    )


@router.get("/x/runtime/controller.sw.js", include_in_schema=False)
async def x_controller_sw():
    resp = await _fetch_scramjet_asset("controller.sw.js")
    if getattr(resp, "status_code", 500) != 200 or not getattr(resp, "body", b""):
        return resp
    patched = _patch_controller_sw(bytes(resp.body))
    return Response(
        patched,
        media_type="application/javascript",
        headers={"Cache-Control": "public, max-age=3600"},
    )


@router.get("/x/runtime/controller.inject.js", include_in_schema=False)
async def x_controller_inject():
    resp = await _fetch_scramjet_asset("controller.inject.js")
    if getattr(resp, "status_code", 500) != 200 or not getattr(resp, "body", b""):
        return resp
    patched = _patch_controller_inject(bytes(resp.body))
    return Response(
        patched,
        media_type="application/javascript",
        headers={"Cache-Control": "public, max-age=3600"},
    )


_SW_TEMPLATE = r"""
importScripts('/x/runtime/controller.sw.js?v=__RUNTIME_REV__');
const X_MEDIA_CACHE = 'x-media-v1';
const X_PURE_IMAGE_SUFFIXES = [
  'pbs.twimg.com','ton.twimg.com','si0.twimg.com','emoji.twimg.com',
  'cdn.syndication.twimg.com','lh3.googleusercontent.com','googleusercontent.com',
  'media.tenor.com','c.tenor.com','media.riffsy.com','giphy.com'
];
const X_MIXED_STATIC_SUFFIXES = [
  'abs.twimg.com','abs-0.twimg.com','twimg.com',
  'fonts.gstatic.com','www.gstatic.com','gstatic.com',
  'fonts.googleapis.com','cdn-apple.com'
];
const X_IMAGE_SUFFIXES = X_PURE_IMAGE_SUFFIXES.concat(X_MIXED_STATIC_SUFFIXES);
const X_VIDEO_MEDIA_SUFFIXES = ['video.twimg.com','pscp.tv','video.pscp.tv','watch.x.com'];

function encodeMediaKey(urlStr) {
  try {
    const rev = encodeURIComponent(String(urlStr)).split('').reverse().join('');
    return btoa(rev).replace(/\+/g, '-').replace(/\//g, '_').replace(/=+$/, '');
  } catch {
    return '';
  }
}
function decodeMediaKey(k) {
  try {
    let b = String(k || '').replace(/-/g, '+').replace(/_/g, '/');
    while (b.length % 4) b += '=';
    return decodeURIComponent(atob(b).split('').reverse().join(''));
  } catch {
    return '';
  }
}
function matchSuffixList(host, suffixes) {
  const h = String(host || '').toLowerCase().replace(/\.$/, '');
  return suffixes.some(x => h === x || h.endsWith('.' + x));
}
function isAllowedImageTarget(target) {
  if (!target || !matchSuffixList(target.hostname, X_IMAGE_SUFFIXES)) return false;
  const h = String(target.hostname || '').toLowerCase().replace(/\.$/, '');
  const p = String(target.pathname || '');
  if (/\.(js|mjs|cjs|json|css|html|wasm|m3u8)(\?|$)/i.test(p)) return false;
  if (matchSuffixList(h, X_PURE_IMAGE_SUFFIXES)) return true;
  return /\.(png|jpe?g|gif|webp|svg|ico|avif|bmp|woff2?|ttf|otf)(\?|$)/i.test(p);
}
function isAllowedVideoMediaTarget(target) {
  if (!target || !matchSuffixList(target.hostname, X_VIDEO_MEDIA_SUFFIXES)) return false;
  const p = String(target.pathname || '');
  if (/\.m3u8(\?|$)/i.test(p) || /\.(js|mjs|cjs|json|css|html|wasm)(\?|$)/i.test(p)) return false;
  return true;
}
function decodeRepeated(value) {
  let out = String(value || '');
  for (let i = 0; i < 5; i++) {
    try { const next = decodeURIComponent(out); if (next === out) break; out = next; } catch { break; }
  }
  return out;
}
function stripScramjetParams(target) {
  try {
    for (const k of [...target.searchParams.keys()]) {
      if (k.startsWith('$')) target.searchParams.delete(k);
    }
  } catch {}
  return target;
}
function extractAnyVirtualUrl(url) {
  try {
    const u = new URL(url);
    if (u.pathname === '/x/runtime/image-relay' || u.pathname === '/x/runtime/media-relay') {
      const kv = u.searchParams.get('k');
      const uv = kv ? decodeMediaKey(kv) : u.searchParams.get('url');
      if (uv) return stripScramjetParams(new URL(uv));
    }
    const marker = '/x/~/sj/';
    const i = u.pathname.indexOf(marker);
    if (i < 0) return null;
    const rawAfter = u.pathname.slice(i + marker.length);
    const directMatch = rawAfter.match(/(?:^|\/)(https?(?:%3A|:)(?:%2F|\/){2}.*)$/i);
    if (directMatch && directMatch[1]) {
      try {
        const decoded = decodeRepeated(directMatch[1]);
        const target = new URL(decoded);
        if (u.search) {
          const extra = new URLSearchParams(u.search);
          for (const [k, v] of extra.entries()) {
            if (!k.startsWith('$') && !target.searchParams.has(k)) target.searchParams.set(k, v);
          }
        }
        stripScramjetParams(target);
        target.hash = '';
        return target;
      } catch {}
    }
    const tail = decodeRepeated(rawAfter);
    const bits = tail.split('/');
    for (let n = Math.min(3, bits.length); n >= 0; n--) {
      const candidate = decodeRepeated(bits.slice(n).join('/'));
      try {
        const target = stripScramjetParams(new URL(candidate));
        target.hash = '';
        return target;
      } catch {}
    }
  } catch {}
  return null;
}
function checkShortCircuit(target) {
  if (!target) return null;
  const h = String(target.hostname || '').toLowerCase().replace(/\.$/, '');
  const p = target.pathname || '';
  if (
    h === 'analytics.x.com' || h === 'analytics.twitter.com' ||
    h === 'ads-api.x.com' || h === 'ads-api.twitter.com' ||
    h === 'ads-twitter.com' || h.endsWith('.ads-twitter.com') ||
    h.endsWith('doubleclick.net') || h.endsWith('googlesyndication.com') ||
    h.endsWith('googleadservices.com') || h.includes('adservice.google') ||
    h.endsWith('google-analytics.com')
  ) {
    return new Response('{}', {
      status: 200,
      headers: {'Content-Type': 'application/json', 'Access-Control-Allow-Origin': '*'},
    });
  }
  if (
    p.startsWith('/1.1/jot/') ||
    p.startsWith('/i/api/1.1/jot/') ||
    p.startsWith('/i/jot') ||
    h === 'play.google.com' ||
    h.endsWith('.play.google.com')
  ) {
    return new Response('{}', {
      status: 200,
      headers: {'Content-Type': 'application/json', 'Access-Control-Allow-Origin': '*'},
    });
  }
  return null;
}

self.addEventListener('install', () => self.skipWaiting());
self.addEventListener('activate', event => event.waitUntil(self.clients.claim()));
self.addEventListener('fetch', event => {
  try {
    const reqUrlObj = new URL(event.request.url);
    const sjIdx = reqUrlObj.pathname.indexOf('/x/~/sj/');
    if (sjIdx >= 0) {
      const afterSj = decodeRepeated(reqUrlObj.pathname.slice(sjIdx + 8));
      const blobM = afterSj.match(/(?:^|\/)(blob:https?:\/\/[^?#]+)/i);
      if (blobM && blobM[1]) {
        event.respondWith(fetch(blobM[1]).catch(() => new Response(null, {status: 204})));
        return;
      }
    }
    const anyTarget = extractAnyVirtualUrl(event.request.url);
    if (anyTarget) {
      const sc = checkShortCircuit(anyTarget);
      if (sc) {
        event.respondWith(sc);
        return;
      }
    }
    if (event.request.method === 'GET' || event.request.method === 'HEAD') {
      const asSynthetic = (r, m) => new Response((m === 'HEAD' || [101, 204, 205, 304].includes(r.status)) ? null : r.body, {
        status: r.status,
        statusText: r.statusText,
        headers: r.headers,
      });
      if (anyTarget && isAllowedVideoMediaTarget(anyTarget)) {
        const mediaRelay = new URL('/x/runtime/media-relay', self.location.origin);
        mediaRelay.searchParams.set('k', encodeMediaKey(anyTarget.href));
        const fwdHeaders = {};
        const rng = event.request.headers.get('range');
        if (rng) fwdHeaders['Range'] = rng;
        const acc = event.request.headers.get('accept');
        if (acc) fwdHeaders['Accept'] = acc;
        event.respondWith(
          fetch(mediaRelay.href, {
            method: event.request.method,
            headers: fwdHeaders,
            credentials: 'omit',
          })
        );
        return;
      }
      if (
        anyTarget &&
        isAllowedImageTarget(anyTarget) &&
        event.request.destination !== 'script' &&
        event.request.destination !== 'worker' &&
        event.request.destination !== 'sharedworker' &&
        event.request.destination !== 'style' &&
        !event.request.url.includes('%24module=module') &&
        !event.request.url.includes('$module=module')
      ) {
        const relay = new URL('/x/runtime/image-relay', self.location.origin);
        relay.searchParams.set('k', encodeMediaKey(anyTarget.href));
        const method = event.request.method;
        const acc = event.request.headers.get('accept');
        event.respondWith((async () => {
          if (method === 'GET' && typeof caches !== 'undefined') {
            try {
              const cache = await caches.open(X_MEDIA_CACHE);
              const hit = await cache.match(relay.href);
              if (hit) return asSynthetic(hit, method);
              const resp = await fetch(relay.href, {
                method: 'GET',
                headers: acc ? {'Accept': acc} : {},
                credentials: 'omit',
              });
              if (resp && resp.status === 200) {
                try { await cache.put(relay.href, resp.clone()); } catch {}
              }
              return asSynthetic(resp, method);
            } catch {}
          }
          const resp = await fetch(relay.href, {
            method,
            headers: acc ? {'Accept': acc} : {},
            credentials: 'omit',
          });
          return asSynthetic(resp, method);
        })());
        return;
      }
    }
    if (typeof $scramjetController !== 'undefined' && $scramjetController.shouldRoute(event)) {
      event.respondWith($scramjetController.route(event));
      return;
    }
  } catch (error) {
    console.error('[X SW]', error);
    event.respondWith(new Response('Internal Service Worker Error: ' + (error?.message || error), {status: 500}));
  }
});
self.addEventListener('message', event => {
  if (event.data === 'keepalive') return;
  if (event.data === 'claim') {
    try { event.waitUntil(self.clients.claim()); } catch {}
    return;
  }
});
"""


@router.api_route("/x/sw.js", methods=["GET", "HEAD"], include_in_schema=False)
async def x_sw(request: Request) -> Response:
    code = _SW_TEMPLATE.replace("__RUNTIME_REV__", RUNTIME_REV)
    return Response(
        code,
        media_type="application/javascript",
        headers={
            "Cache-Control": "no-store, no-cache, must-revalidate",
            "Service-Worker-Allowed": "/x/",
        },
    )


_CURL_SESSION: StatelessCurlSession | None = None
_CURL_SESSION_LOCK = asyncio.Lock()
_MEDIA_HTTP_CLIENT: httpx.AsyncClient | None = None
_MEDIA_HTTP_CLIENT_LOCK = asyncio.Lock()
_IMAGE_CACHE: dict[str, tuple[float, int, str, bytes, str]] = {}
_IMAGE_CACHE_TTL = 3600.0
_IMAGE_CACHE_MAX_ITEMS = 512
_IMAGE_CACHE_MAX_BYTES = 1024 * 1024
_STATIC_ASSET_CACHE: dict[str, tuple[float, int, str, list[list[str]], bytes]] = {}
_STATIC_ASSET_TTL = 1800.0
_STATIC_ASSET_MAX_ITEMS = 1024
_STATIC_ASSET_MAX_BYTES = 4 * 1024 * 1024

_RELAY_STRIP_REQ_HEADERS = {
    "host",
    "connection",
    "keep-alive",
    "proxy-connection",
    "transfer-encoding",
    "upgrade",
    "content-length",
    "accept-encoding",
}

_RELAY_STRIP_RESP_HEADERS = {
    "content-encoding",
    "transfer-encoding",
    "content-length",
    "connection",
    "keep-alive",
    "alt-svc",
    "strict-transport-security",
    "content-security-policy",
    "content-security-policy-report-only",
    "x-frame-options",
    "cross-origin-opener-policy",
    "cross-origin-embedder-policy",
    "cross-origin-resource-policy",
}

_DESKTOP_CHROME_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)


async def _get_curl_session():
    global _CURL_SESSION
    if StatelessCurlSession is None:
        return None
    if _CURL_SESSION is not None:
        return _CURL_SESSION
    async with _CURL_SESSION_LOCK:
        if _CURL_SESSION is None:
            _CURL_SESSION = StatelessCurlSession(
                impersonate="chrome131",
                allow_redirects=False,
                timeout=25,
                max_clients=64,
            )
    return _CURL_SESSION


async def _get_media_http_client() -> httpx.AsyncClient:
    global _MEDIA_HTTP_CLIENT
    if _MEDIA_HTTP_CLIENT is not None and not _MEDIA_HTTP_CLIENT.is_closed:
        return _MEDIA_HTTP_CLIENT
    async with _MEDIA_HTTP_CLIENT_LOCK:
        if _MEDIA_HTTP_CLIENT is None or _MEDIA_HTTP_CLIENT.is_closed:
            limits = httpx.Limits(
                max_connections=300, max_keepalive_connections=150, keepalive_expiry=60.0
            )
            timeout = httpx.Timeout(connect=5.0, read=45.0, write=10.0, pool=10.0)
            if not (os.getenv("HTTPS_PROXY") or os.getenv("HTTP_PROXY")):
                transport = httpx.AsyncHTTPTransport(
                    local_address="0.0.0.0",
                    retries=2,
                    limits=limits,
                )
                _MEDIA_HTTP_CLIENT = httpx.AsyncClient(
                    transport=transport,
                    follow_redirects=True,
                    timeout=timeout,
                )
            else:
                _MEDIA_HTTP_CLIENT = httpx.AsyncClient(
                    follow_redirects=True,
                    limits=limits,
                    timeout=timeout,
                )
    return _MEDIA_HTTP_CLIENT


def _strip_dollar_query(raw_url: str) -> str:
    if "?" not in raw_url:
        return raw_url
    try:
        p = urlparse(raw_url)
        if not p.query:
            return raw_url
        clean_parts = [
            part
            for part in p.query.split("&")
            if part and not unquote(part.split("=", 1)[0]).startswith("$")
        ]
        return urlunparse(
            (p.scheme, p.netloc, p.path, p.params, "&".join(clean_parts), "")
        )
    except Exception:
        return raw_url


def _encode_media_key(url: str) -> str:
    rev = quote(url, safe="-_.!~*'()")[::-1].encode("ascii")
    return base64.urlsafe_b64encode(rev).rstrip(b"=").decode("ascii")


def _decode_media_key(k: str) -> str:
    if not k:
        return ""
    try:
        s = k.strip()
        pad = (-len(s)) % 4
        if pad:
            s += "=" * pad
        raw = base64.urlsafe_b64decode(s.encode("ascii")).decode("ascii")
        return unquote(raw[::-1])
    except Exception:
        return ""


def _is_host_in_suffixes(host: str, suffixes: tuple[str, ...]) -> bool:
    h = (host or "").lower().rstrip(".")
    return any(h == s or h.endswith("." + s) for s in suffixes)


def _is_allowed_image_target(host: str, path: str) -> bool:
    if not _is_host_in_suffixes(host, X_IMAGE_SUFFIXES):
        return False
    p = (path or "").lower()
    if re.search(r"\.(js|mjs|cjs|json|css|html|wasm|m3u8)(\?|$)", p):
        return False
    if _is_host_in_suffixes(host, X_PURE_IMAGE_SUFFIXES):
        return True
    return bool(
        re.search(
            r"\.(png|jpe?g|gif|webp|svg|ico|avif|bmp|woff2?|ttf|otf)(\?|$)", p
        )
    )


async def _serve_x_image_url(
    raw_url: str, method: str, accept_header: str = ""
) -> Response:
    if not raw_url:
        return Response(b"missing url", status_code=400)
    try:
        for _ in range(3):
            p_check = urlparse(raw_url)
            if p_check.path == "/x/runtime/image-relay":
                qs = parse_qs(p_check.query)
                k_nested = (qs.get("k") or [""])[0]
                nested = (
                    _decode_media_key(k_nested)
                    if k_nested
                    else (qs.get("url") or [""])[0]
                )
                if nested:
                    raw_url = nested
                    continue
            break
        raw_url = _strip_dollar_query(raw_url)
        parsed = urlparse(raw_url)
        host = (parsed.hostname or "").lower().rstrip(".")
        if (
            parsed.scheme not in ("http", "https")
            or parsed.username
            or parsed.password
            or parsed.port not in (None, 80, 443)
            or not _is_allowed_image_target(host, parsed.path or "")
        ):
            return Response(b"disallowed image host", status_code=403)
    except Exception:
        return Response(b"bad image url", status_code=400)

    now = time.time()
    cached = _IMAGE_CACHE.get(raw_url)
    if cached and (now - cached[0]) < _IMAGE_CACHE_TTL:
        _, c_status, c_media_type, c_body, c_cc = cached
        body_out = b"" if method == "HEAD" else c_body
        return Response(
            body_out,
            status_code=c_status,
            headers={
                "Access-Control-Allow-Origin": "*",
                "Cross-Origin-Resource-Policy": "cross-origin",
                "Cache-Control": c_cc,
                "Content-Length": str(len(body_out)),
            },
            media_type=c_media_type,
        )

    req_headers = {
        "User-Agent": _DESKTOP_CHROME_UA,
        "Accept": accept_header
        or "image/avif,image/webp,image/apng,image/svg+xml,image/*,*/*;q=0.8",
        "Accept-Encoding": "identity",
        "Referer": "https://x.com/",
    }
    try:
        client = await _get_media_http_client()
        resp = await client.request(method, raw_url, headers=req_headers)
        media_type = resp.headers.get("content-type") or "image/jpeg"
        body = b"" if method == "HEAD" else bytes(resp.content or b"")
        cc = resp.headers.get("cache-control") or "public, max-age=86400"
        if (
            method == "GET"
            and resp.status_code == 200
            and 0 < len(body) <= _IMAGE_CACHE_MAX_BYTES
        ):
            if len(_IMAGE_CACHE) >= _IMAGE_CACHE_MAX_ITEMS:
                oldest_k = next(iter(_IMAGE_CACHE))
                _IMAGE_CACHE.pop(oldest_k, None)
            _IMAGE_CACHE[raw_url] = (now, resp.status_code, media_type, body, cc)
        out_headers = {
            "Access-Control-Allow-Origin": "*",
            "Cross-Origin-Resource-Policy": "cross-origin",
            "Cache-Control": cc,
            "Content-Length": str(len(body)),
        }
        return Response(
            body,
            status_code=resp.status_code,
            headers=out_headers,
            media_type=media_type,
        )
    except Exception as exc:
        return Response(
            f"image error: {exc}".encode("utf-8", "ignore"), status_code=502
        )


@router.api_route(
    "/x/runtime/image-relay",
    methods=["GET", "HEAD"],
    include_in_schema=False,
)
async def x_runtime_image_relay(request: Request):
    k_val = (request.query_params.get("k") or "").strip()
    raw_url = (
        _decode_media_key(k_val)
        if k_val
        else (request.query_params.get("url") or "").strip()
    )
    return await _serve_x_image_url(
        raw_url, request.method, request.headers.get("accept") or ""
    )


async def _serve_x_media_url(
    raw_url: str, method: str, client_range: str = ""
) -> Response:
    if not raw_url:
        return Response(b"missing url", status_code=400)
    try:
        raw_url = _strip_dollar_query(raw_url)
        parsed = urlparse(raw_url)
        host = (parsed.hostname or "").lower().rstrip(".")
        if (
            parsed.scheme not in ("http", "https")
            or parsed.username
            or parsed.password
            or parsed.port not in (None, 80, 443)
            or not _is_host_in_suffixes(host, X_VIDEO_MEDIA_SUFFIXES)
        ):
            return Response(b"disallowed media host", status_code=403)
    except Exception:
        return Response(b"bad media url", status_code=400)

    req_headers = {
        "User-Agent": _DESKTOP_CHROME_UA,
        "Accept": "*/*",
        "Accept-Encoding": "identity",
        "Referer": "https://x.com/",
    }
    if client_range:
        req_headers["Range"] = client_range

    try:
        client = await _get_media_http_client()
        req = client.build_request(method, raw_url, headers=req_headers)
        resp = await client.send(req, stream=True)
        out_headers = {
            "Accept-Ranges": resp.headers.get("accept-ranges") or "bytes",
            "Cache-Control": resp.headers.get("cache-control")
            or "public, max-age=3600",
            "Access-Control-Allow-Origin": "*",
            "Cross-Origin-Resource-Policy": "cross-origin",
        }
        for h_name in ("content-range", "content-length", "last-modified", "etag"):
            val = resp.headers.get(h_name)
            if val:
                out_headers[h_name.title()] = val
        media_type = resp.headers.get("content-type") or "video/mp4"
        if method == "HEAD":
            await resp.aclose()
            return Response(
                b"",
                status_code=resp.status_code,
                headers=out_headers,
                media_type=media_type,
            )

        async def _stream_body(upstream_resp=resp):
            try:
                async for chunk in upstream_resp.aiter_bytes(64 * 1024):
                    if chunk:
                        yield chunk
            except Exception:
                pass
            finally:
                try:
                    await upstream_resp.aclose()
                except Exception:
                    pass

        return StreamingResponse(
            _stream_body(),
            status_code=resp.status_code,
            headers=out_headers,
            media_type=media_type,
        )
    except Exception as exc:
        return Response(
            f"media error: {exc}".encode("utf-8", "ignore"), status_code=502
        )


@router.api_route(
    "/x/runtime/media-relay",
    methods=["GET", "HEAD"],
    include_in_schema=False,
)
async def x_runtime_media_relay(request: Request):
    k_val = (request.query_params.get("k") or "").strip()
    raw_url = (
        _decode_media_key(k_val)
        if k_val
        else (request.query_params.get("url") or "").strip()
    )
    return await _serve_x_media_url(
        raw_url,
        request.method,
        request.headers.get("range") or "",
    )


_PUBLIC_HOST_CACHE: dict[tuple[str, int], float] = {}


async def _ensure_public_host(hostname: str, port: int) -> None:
    host = (hostname or "").strip().lower().rstrip(".")
    if (
        not host
        or host in ("localhost", "localhost.localdomain")
        or host.endswith((".local", ".internal", ".localhost"))
    ):
        raise PermissionError(f"blocked host {host}")
    try:
        ip_lit = ipaddress.ip_address(host)
        if (
            ip_lit.is_private
            or ip_lit.is_loopback
            or ip_lit.is_link_local
            or ip_lit.is_reserved
            or ip_lit.is_multicast
        ):
            raise PermissionError(f"non-public literal address {host}")
        return
    except ValueError:
        pass
    if "." not in host:
        raise PermissionError(f"blocked single-label host {host}")

    key = (host, port)
    now = time.time()
    cached = _PUBLIC_HOST_CACHE.get(key)
    if cached and (now - cached) < 300.0:
        return
    _trusted_suffixes = (
        "x.com",
        "twitter.com",
        "twimg.com",
        "t.co",
        "pscp.tv",
        "x.ai",
        "grok.com",
        "google.com",
        "gstatic.com",
        "googleapis.com",
        "googleusercontent.com",
        "youtube.com",
        "apple.com",
        "cdn-apple.com",
        "arkoselabs.com",
        "funcaptcha.com",
        "castle.io",
        "recaptcha.net",
        "prelude.dev",
        "tenor.com",
        "giphy.com",
        "riffsy.com",
        "doubleclick.net",
        "googlesyndication.com",
        "googleadservices.com",
        "gvt1.com",
        "gvt2.com",
        "1e100.net",
    )
    if any(host == sfx or host.endswith("." + sfx) for sfx in _trusted_suffixes):
        _PUBLIC_HOST_CACHE[key] = now
        return
    if not (os.getenv("HTTPS_PROXY") or os.getenv("HTTP_PROXY")):
        loop = asyncio.get_running_loop()
        try:
            infos = await loop.run_in_executor(
                None,
                lambda: socket.getaddrinfo(
                    host, port, socket.AF_INET, socket.SOCK_STREAM
                ),
            )
        except Exception:
            infos = await loop.run_in_executor(
                None, lambda: socket.getaddrinfo(host, port, 0, socket.SOCK_STREAM)
            )
        for _, _, _, _, sockaddr in infos:
            ip_text = sockaddr[0]
            try:
                ip = ipaddress.ip_address(ip_text)
            except ValueError:
                continue
            if (
                ip.is_private
                or ip.is_loopback
                or ip.is_link_local
                or ip.is_multicast
            ):
                raise PermissionError(f"non-public address {ip_text}")
    _PUBLIC_HOST_CACHE[key] = now


def _is_cacheable_static_asset(method: str, url: str) -> bool:
    if method != "GET":
        return False
    try:
        parsed = urlparse(url)
        host = (parsed.hostname or "").lower().rstrip(".")
        path = parsed.path or ""
        if host in ("abs.twimg.com", "abs-0.twimg.com") and (
            path.startswith(("/x-web/", "/responsive-web/", "/fonts/", "/emoji/"))
            or path.endswith(
                (".js", ".mjs", ".css", ".woff2", ".woff", ".svg", ".png", ".jpg", ".webp")
            )
        ):
            return True
        if host in ("fonts.gstatic.com", "www.gstatic.com", "fonts.googleapis.com") and (
            path.endswith((".woff2", ".woff", ".ttf", ".svg", ".png", ".css", ".js"))
            or path.startswith("/s/i/")
        ):
            return True
    except Exception:
        pass
    return False


def _pack_relay_response(
    status: int, status_text: str, headers_list: list[list[str]], body: bytes
) -> Response:
    meta_bytes = json.dumps(
        {
            "status": status,
            "statusText": status_text,
            "headers": headers_list,
        },
        ensure_ascii=False,
    ).encode("utf-8")
    payload = struct.pack(">I", len(meta_bytes)) + meta_bytes + body
    return Response(
        payload,
        media_type="application/octet-stream",
        headers={
            "Cache-Control": "private, no-store, no-cache, must-revalidate",
            "Pragma": "no-cache",
            "Vary": "*",
        },
    )


def _decode_repeated_str(val: str) -> str:
    out = val or ""
    for _ in range(5):
        nxt = unquote(out)
        if nxt == out:
            break
        out = nxt
    return out


def _extract_sj_virtual_url(raw_rest: str, query_str: str) -> str:
    decoded_rest = _decode_repeated_str(raw_rest)
    m = re.search(r"(https?://.*)$", decoded_rest, re.I)
    if not m:
        return ""
    base = m.group(1)
    if query_str:
        qs_parts = [
            p
            for p in query_str.split("&")
            if p and not unquote(p.split("=", 1)[0]).startswith("$")
        ]
        if qs_parts:
            sep = "&" if "?" in base else "?"
            base = base + sep + "&".join(qs_parts)
    return _strip_dollar_query(base)


_WASM_JS_CACHE: bytes = b""


async def _serve_virtual_wasm_js() -> Response:
    global _WASM_JS_CACHE
    if not _WASM_JS_CACHE:
        try:
            resp = await _fetch_scramjet_asset("scramjet.wasm")
            raw_wasm = bytes(getattr(resp, "body", b"") or b"")
            if raw_wasm:
                b64 = base64.b64encode(raw_wasm).decode("ascii")
                _WASM_JS_CACHE = f"self.WASM = '{b64}';".encode("ascii")
        except Exception:
            pass
    return Response(
        _WASM_JS_CACHE or b"",
        media_type="application/javascript",
        headers={"Cache-Control": "public, max-age=3600"},
    )


@router.api_route(
    "/x/~/sj/{rest:path}",
    methods=["GET", "HEAD", "POST", "OPTIONS"],
    include_in_schema=False,
)
async def x_sj_direct_fallback(rest: str, request: Request):
    if request.method == "OPTIONS":
        return Response(
            status_code=204,
            headers={
                "Access-Control-Allow-Origin": "*",
                "Access-Control-Allow-Methods": "GET, HEAD, POST, OPTIONS",
                "Access-Control-Allow-Headers": "*",
            },
        )
    if request.method == "POST":
        virtual_post_url = _extract_sj_virtual_url(rest, request.url.query)
        if virtual_post_url:
            try:
                p_post = urlparse(virtual_post_url)
                h_post = (p_post.hostname or "").lower().rstrip(".")
                if h_post == "play.google.com" or h_post in AUTH_HOSTS:
                    post_body = await request.body()
                    session = await _get_curl_session()
                    if session is not None:
                        await session.request(
                            method="POST",
                            url=virtual_post_url,
                            headers={
                                "User-Agent": request.headers.get("user-agent")
                                or _DESKTOP_CHROME_UA,
                                "Content-Type": request.headers.get("content-type")
                                or "application/x-www-form-urlencoded;charset=UTF-8",
                            },
                            data=post_body if post_body else None,
                            allow_redirects=False,
                            timeout=6,
                        )
            except Exception:
                pass
        return Response(
            status_code=204,
            headers={
                "Access-Control-Allow-Origin": "*",
                "Access-Control-Allow-Methods": "GET, HEAD, POST, OPTIONS",
                "Access-Control-Allow-Headers": "*",
            },
        )
    if rest.endswith("scramjet.wasm.js"):
        return await _serve_virtual_wasm_js()
    decoded_rest = _decode_repeated_str(rest)
    m_data = re.search(
        r"(data:([A-Za-z0-9.+/-]+);base64,([A-Za-z0-9+/=]+))", decoded_rest
    )
    if m_data:
        try:
            raw_bytes = base64.b64decode(m_data.group(3))
            return Response(
                b"" if request.method == "HEAD" else raw_bytes,
                media_type=m_data.group(2),
                headers={
                    "Access-Control-Allow-Origin": "*",
                    "Cache-Control": "public, max-age=86400",
                },
            )
        except Exception:
            pass
    virtual_url = _extract_sj_virtual_url(rest, request.url.query)
    if not virtual_url:
        return Response(b"invalid virtual url", status_code=404)
    try:
        parsed = urlparse(virtual_url)
        if parsed.path == "/x/runtime/image-relay":
            qs = parse_qs(parsed.query)
            k_nested = (qs.get("k") or [""])[0]
            nested = (
                _decode_media_key(k_nested)
                if k_nested
                else (qs.get("url") or [""])[0]
            )
            if nested:
                return await _serve_x_image_url(
                    nested, request.method, request.headers.get("accept") or ""
                )
        if parsed.path == "/x/runtime/media-relay":
            qs = parse_qs(parsed.query)
            k_nested = (qs.get("k") or [""])[0]
            nested = (
                _decode_media_key(k_nested)
                if k_nested
                else (qs.get("url") or [""])[0]
            )
            if nested:
                return await _serve_x_media_url(
                    nested, request.method, request.headers.get("range") or ""
                )
        host = (parsed.hostname or "").lower().rstrip(".")
        if _is_host_in_suffixes(host, X_VIDEO_MEDIA_SUFFIXES) and not (
            parsed.path or ""
        ).lower().endswith(".m3u8"):
            return await _serve_x_media_url(
                virtual_url, request.method, request.headers.get("range") or ""
            )
        if _is_allowed_image_target(host, parsed.path or ""):
            return await _serve_x_image_url(
                virtual_url, request.method, request.headers.get("accept") or ""
            )
    except Exception:
        return Response(b"bad virtual url", status_code=400)
    return Response(b"Service Worker route required", status_code=404)


_X_AUTH_COOKIE_MARKERS = ("auth_token=", "kdt=", "twid=")
_GOOGLE_AUTH_COOKIE_MARKERS = (
    "SID=",
    "HSID=",
    "SSID=",
    "APISID=",
    "SAPISID=",
    "__Secure-1PSID=",
    "__Secure-3PSID=",
    "__Secure-1PAPISID=",
    "__Secure-3PAPISID=",
    "LOGIN_INFO=",
    "__Host-GAPS=",
)

_SET_COOKIE_DOMAIN_RE = re.compile(
    r"(;\s*domain=)(x\.com|twitter\.com|google\.com|apple\.com)\b",
    re.IGNORECASE,
)


def _normalize_set_cookie_header(value: str) -> str:
    if value.lstrip().lower().startswith("__host-"):
        return value
    return _SET_COOKIE_DOMAIN_RE.sub(lambda m: f"{m.group(1)}.{m.group(2).lower()}", value)


def _rewrite_proxy_leak_header(val: str, target_origin: str, request: Request) -> str:
    if not val or not target_origin:
        return val
    try:
        proxy_host = (request.url.hostname or "").lower()
        p = urlparse(val)
        h = (p.hostname or "").lower()
        if h in ("localhost", "127.0.0.1", "0.0.0.0", proxy_host):
            if p.path.startswith("/x/~/sj/"):
                inner = _extract_sj_virtual_url(p.path.split("/x/~/sj/", 1)[1], p.query)
                if inner:
                    ip = urlparse(inner)
                    if val == f"{p.scheme}://{p.netloc}":
                        return f"{ip.scheme}://{ip.netloc}"
                    return inner
            return target_origin
    except Exception:
        pass
    return val


def _maybe_patch_x_payload(
    parsed_url, headers_list: list[list[str]], resp_body: bytes
) -> bytes:
    host = (parsed_url.hostname or "").lower().rstrip(".")
    if host not in X_HOSTS and host not in X_API_HOSTS:
        return resp_body
    ctype = ""
    for k, v in headers_list:
        if k.lower() == "content-type":
            ctype = v.lower()
            break
    if "html" not in ctype:
        return resp_body
    try:
        text = resp_body.decode("utf-8")
    except Exception:
        return resp_body
    cleaned = re.sub(
        r'<meta[^>]+http-equiv=["\']Content-Security-Policy(?:-Report-Only)?["\'][^>]*>',
        "",
        text,
        flags=re.IGNORECASE,
    )
    if cleaned != text:
        return cleaned.encode("utf-8")
    return resp_body


@router.post("/x/runtime/http-relay", include_in_schema=False)
async def x_http_relay(request: Request):
    raw = await request.body()
    if len(raw) < 4:
        return Response(b"invalid frame", status_code=400)
    meta_len = struct.unpack(">I", raw[:4])[0]
    if len(raw) < 4 + meta_len:
        return Response(b"truncated frame", status_code=400)
    try:
        meta = json.loads(raw[4 : 4 + meta_len].decode("utf-8"))
    except Exception:
        return Response(b"bad json", status_code=400)

    req_body = raw[4 + meta_len :]
    url = str(meta.get("url") or "").strip()
    method = str(meta.get("method") or "GET").upper().strip()
    raw_headers = meta.get("headers") or []

    try:
        parsed = urlparse(url)
    except Exception:
        return Response(b"bad url", status_code=400)

    if parsed.scheme not in ("http", "https") or not parsed.hostname:
        return Response(b"unsupported scheme", status_code=400)

    url = _strip_dollar_query(url)
    parsed = urlparse(url)
    host = parsed.hostname.lower().rstrip(".")
    port = parsed.port or (443 if parsed.scheme == "https" else 80)
    if port not in (80, 443):
        return Response(b"unsupported port", status_code=403)

    try:
        await _ensure_public_host(host, port)
    except Exception:
        return Response(b"blocked host", status_code=403)

    cacheable = _is_cacheable_static_asset(method, url)
    if cacheable:
        cached = _STATIC_ASSET_CACHE.get(url)
        if cached and (time.time() - cached[0]) < _STATIC_ASSET_TTL:
            _, c_status, c_text, c_headers, c_body = cached
            return _pack_relay_response(c_status, c_text, c_headers, c_body)

    req_headers: list[tuple[str, str]] = []
    seen_ua = False
    seen_al = False
    if isinstance(raw_headers, list):
        items = raw_headers
    elif isinstance(raw_headers, dict):
        items = list(raw_headers.items())
    else:
        items = []

    _STRIP_CH_HEADERS = {
        "sec-ch-ua",
        "sec-ch-ua-mobile",
        "sec-ch-ua-platform",
        "sec-ch-ua-platform-version",
        "sec-ch-ua-full-version",
        "sec-ch-ua-full-version-list",
        "sec-ch-ua-arch",
        "sec-ch-ua-bitness",
        "sec-ch-ua-model",
        "sec-ch-ua-wow64",
        "sec-ch-ua-form-factors",
    }

    is_x_host = (
        host in X_HOSTS
        or host in X_API_HOSTS
        or host.endswith((".x.com", ".twitter.com", ".twimg.com", ".grok.com", ".x.ai"))
    )
    is_auth_req = (
        not is_x_host
        and (
            host in AUTH_HOSTS
            or host.endswith(".google.com")
            or host.endswith(".gstatic.com")
            or host.endswith(".apple.com")
            or host.endswith(".cdn-apple.com")
        )
    )

    client_ua = ""
    client_ch_ua = ""
    client_ch_mobile = ""
    client_ch_platform = ""
    for item in items:
        if isinstance(item, (list, tuple)) and len(item) >= 2:
            ik = str(item[0]).strip().lower()
            iv = str(item[1]).strip()
            if ik == "user-agent":
                client_ua = iv.replace("HeadlessChrome/", "Chrome/")
            elif ik == "sec-ch-ua":
                client_ch_ua = iv
            elif ik == "sec-ch-ua-mobile":
                client_ch_mobile = iv
            elif ik == "sec-ch-ua-platform":
                client_ch_platform = iv

    is_safari_ua = (
        bool(client_ua)
        and "Safari/" in client_ua
        and "Chrome/" not in client_ua
        and "Chromium/" not in client_ua
        and "CriOS/" not in client_ua
        and "Edg/" not in client_ua
    )

    effective_ua = (
        client_ua if (is_auth_req and len(client_ua) >= 20) else _DESKTOP_CHROME_UA
    )
    target_origin = f"{parsed.scheme}://{parsed.netloc}"

    for item in items:
        if not isinstance(item, (list, tuple)) or len(item) < 2:
            continue
        k = str(item[0]).strip()
        v = str(item[1]).strip()
        kl = k.lower()
        if (
            not k
            or kl in _RELAY_STRIP_REQ_HEADERS
            or kl in _STRIP_CH_HEADERS
            or kl.startswith(":")
        ):
            continue
        if kl == "user-agent":
            seen_ua = True
            v = effective_ua
        elif kl == "accept-language":
            seen_al = True
        elif kl in ("origin", "referer"):
            v = _rewrite_proxy_leak_header(v, target_origin, request)
        req_headers.append((k, v))

    if not seen_ua:
        req_headers.append(("User-Agent", effective_ua))
    if not seen_al:
        req_headers.append(("Accept-Language", "ja,en-US;q=0.9,en;q=0.8"))
    if not (is_auth_req and is_safari_ua):
        if is_auth_req:
            m_ver = re.search(r"(?:Chrome|Chromium)/(\d+)", effective_ua)
            c_ver = m_ver.group(1) if m_ver else "131"
            ch_ua = (
                client_ch_ua
                or f'"Google Chrome";v="{c_ver}", "Chromium";v="{c_ver}", "Not_A Brand";v="24"'
            )
            ch_mob = client_ch_mobile or (
                "?1" if ("Mobile" in effective_ua and "iPad" not in effective_ua) else "?0"
            )
            if client_ch_platform:
                ch_plat = client_ch_platform
            elif "Android" in effective_ua:
                ch_plat = '"Android"'
            elif "CrOS" in effective_ua:
                ch_plat = '"Chrome OS"'
            elif "Macintosh" in effective_ua or "Mac OS X" in effective_ua:
                ch_plat = '"macOS"'
            elif "Linux" in effective_ua:
                ch_plat = '"Linux"'
            else:
                ch_plat = '"Windows"'
            req_headers.extend(
                [
                    ("sec-ch-ua", ch_ua),
                    ("sec-ch-ua-mobile", ch_mob),
                    ("sec-ch-ua-platform", ch_plat),
                ]
            )
        else:
            req_headers.extend(
                [
                    (
                        "sec-ch-ua",
                        '"Google Chrome";v="131", "Chromium";v="131", "Not_A Brand";v="24"',
                    ),
                    ("sec-ch-ua-mobile", "?0"),
                    ("sec-ch-ua-platform", '"Windows"'),
                ]
            )

    header_dict: dict[str, str] = {}
    cookie_parts: list[str] = []
    for k, v in req_headers:
        if k.lower() == "cookie":
            cookie_parts.append(v)
        else:
            header_dict[k] = v
    if cookie_parts:
        header_dict["Cookie"] = "; ".join(cookie_parts)

    existing_cookie_str = header_dict.get("Cookie") or ""
    has_user_auth_cookie = any(
        m in existing_cookie_str
        for m in (_X_AUTH_COOKIE_MARKERS + _GOOGLE_AUTH_COOKIE_MARKERS)
    )
    has_non_x_auth_hdr = (
        not is_x_host
        and any(k.lower() in ("authorization", "x-goog-authuser") for k in header_dict)
    )
    has_sensitive_auth = has_user_auth_cookie or is_auth_req or has_non_x_auth_hdr

    ephemeral_session: StatelessCurlSession | None = None
    try:
        if StatelessCurlSession is not None:
            if has_sensitive_auth or (is_auth_req and is_safari_ua):
                tls_imp = "chrome131"
                if is_auth_req and is_safari_ua:
                    tls_imp = (
                        "safari18_0_ios"
                        if (
                            "iPad" in client_ua
                            or "iPhone" in client_ua
                            or "Mobile" in client_ua
                        )
                        else "safari18_0"
                    )
                ephemeral_session = StatelessCurlSession(
                    impersonate=tls_imp,
                    allow_redirects=False,
                    timeout=25,
                    max_clients=4,
                )
                session = ephemeral_session
            else:
                session = await _get_curl_session()
        else:
            session = None

        if session is not None:
            upstream = await session.request(
                method=method,
                url=url,
                headers=header_dict,
                data=req_body if req_body else None,
                allow_redirects=False,
                timeout=22,
            )
            status = int(upstream.status_code)
            status_text = str(getattr(upstream, "reason", "") or "OK")
            resp_body = bytes(upstream.content or b"")
            raw_multi = upstream.headers.multi_items()
        else:
            client = await _get_media_http_client()
            upstream = await client.request(
                method=method,
                url=url,
                headers=header_dict,
                content=req_body if req_body else None,
                follow_redirects=False,
            )
            status = int(upstream.status_code)
            status_text = str(upstream.reason_phrase or "OK")
            resp_body = bytes(upstream.content or b"")
            raw_multi = list(upstream.headers.multi_items())
    except Exception as exc:
        err_msg = f"upstream error: {exc}".encode("utf-8", "ignore")
        return _pack_relay_response(
            502,
            "Bad Gateway",
            [["content-type", "text/plain; charset=utf-8"]],
            err_msg,
        )
    finally:
        if ephemeral_session is not None:
            try:
                await ephemeral_session.close()
            except Exception:
                pass

    out_headers: list[list[str]] = []
    has_set_cookie = False
    for k, v in raw_multi:
        kl = k.lower()
        if kl in _RELAY_STRIP_RESP_HEADERS or kl.startswith(":"):
            continue
        if kl == "set-cookie":
            has_set_cookie = True
            v = _normalize_set_cookie_header(v)
        out_headers.append([k, v])

    if is_x_host and status == 200 and resp_body:
        resp_body = _maybe_patch_x_payload(parsed, out_headers, resp_body)

    if (
        cacheable
        and not has_set_cookie
        and not cookie_parts
        and not has_sensitive_auth
        and status == 200
        and 0 < len(resp_body) <= _STATIC_ASSET_MAX_BYTES
    ):
        if len(_STATIC_ASSET_CACHE) >= _STATIC_ASSET_MAX_ITEMS:
            oldest_key = next(iter(_STATIC_ASSET_CACHE))
            _STATIC_ASSET_CACHE.pop(oldest_key, None)
        _STATIC_ASSET_CACHE[url] = (
            time.time(),
            status,
            status_text,
            out_headers,
            resp_body,
        )

    return _pack_relay_response(status, status_text, out_headers, resp_body)


WISP_BUFFER = 2048
WISP_REPLENISH = 1024
WISP_MAX_STREAMS = 128
WISP_CONNECT_TIMEOUT = 12.0
WISP_IDLE_TIMEOUT = 900.0


def _wisp_packet(kind: int, stream_id: int, payload: bytes = b"") -> bytes:
    return struct.pack("<BI", kind, stream_id) + payload


def _wisp_info() -> bytes:
    return _wisp_packet(0x05, 0, bytes((2, 1)))


def _wisp_continue(stream_id: int, remaining_packets: int) -> bytes:
    return _wisp_packet(0x03, stream_id, struct.pack("<I", max(1, remaining_packets)))


def _wisp_close(stream_id: int, reason: int) -> bytes:
    return _wisp_packet(0x04, stream_id, bytes((reason & 0xFF,)))


def _wisp_extensions(payload: bytes) -> set[int]:
    extensions: set[int] = set()
    if len(payload) < 2:
        return extensions
    pos = 2
    while pos + 5 <= len(payload):
        ext_id = payload[pos]
        size = struct.unpack_from("<I", payload, pos + 1)[0]
        pos += 5
        if size > len(payload) - pos:
            break
        extensions.add(ext_id)
        pos += size
    return extensions


async def _public_tcp(hostname: str, port: int):
    loop = asyncio.get_running_loop()
    infos = await loop.run_in_executor(
        None, lambda: socket.getaddrinfo(hostname, port, 0, socket.SOCK_STREAM)
    )
    infos.sort(key=lambda item: 0 if item[0] == socket.AF_INET else 1)
    seen = set()
    last_error = None
    for family, _, proto, _, sockaddr in infos:
        ip_text = sockaddr[0]
        key = (family, ip_text, sockaddr[1])
        if key in seen:
            continue
        seen.add(key)
        try:
            ip = ipaddress.ip_address(ip_text)
            if (
                ip.is_private
                or ip.is_loopback
                or ip.is_link_local
                or ip.is_reserved
                or ip.is_multicast
            ):
                continue
        except ValueError:
            continue
        try:
            reader, writer = await asyncio.wait_for(
                asyncio.open_connection(ip_text, sockaddr[1], family=family, proto=proto),
                WISP_CONNECT_TIMEOUT,
            )
            try:
                sock = writer.get_extra_info("socket")
                if sock is not None:
                    sock.setsockopt(socket.SOL_SOCKET, socket.SO_KEEPALIVE, 1)
            except Exception:
                pass
            return reader, writer
        except Exception as exc:
            last_error = exc
    raise last_error or OSError("no public destination")


async def _x_wisp_endpoint(websocket: WebSocket):
    requested = list(websocket.scope.get("subprotocols", []) or [])
    v2 = bool(requested)
    try:
        await websocket.accept(subprotocol=requested[0] if requested else None)
    except Exception:
        return

    streams: dict[int, asyncio.StreamWriter] = {}
    tasks: dict[int, asyncio.Task] = {}
    pending_queues: dict[int, list[bytes]] = {}
    extensions: set[int] = set()
    alive = True

    async def send_packet(data: bytes) -> bool:
        nonlocal alive
        if not alive:
            return False
        try:
            await websocket.send_bytes(data)
            return True
        except Exception:
            alive = False
            return False

    async def close_stream(stream_id: int, reason: int = 2, notify: bool = True):
        pending_queues.pop(stream_id, None)
        writer = streams.pop(stream_id, None)
        task = tasks.pop(stream_id, None)
        if task and task is not asyncio.current_task():
            task.cancel()
        if writer:
            try:
                writer.close()
                await writer.wait_closed()
            except Exception:
                pass
        if notify:
            await send_packet(_wisp_close(stream_id, reason))

    async def pump(stream_id: int, reader: asyncio.StreamReader):
        try:
            while alive:
                data = await asyncio.wait_for(
                    reader.read(64 * 1024), WISP_IDLE_TIMEOUT
                )
                if not data:
                    await send_packet(_wisp_close(stream_id, 2))
                    break
                if not await send_packet(_wisp_packet(0x02, stream_id, data)):
                    break
        except Exception:
            await send_packet(_wisp_close(stream_id, 0x03))
        finally:
            pending_queues.pop(stream_id, None)
            writer = streams.pop(stream_id, None)
            tasks.pop(stream_id, None)
            if writer:
                try:
                    writer.close()
                    await writer.wait_closed()
                except Exception:
                    pass

    try:
        if v2:
            await send_packet(_wisp_info())
            while True:
                message = await websocket.receive()
                if message.get("type") == "websocket.disconnect":
                    return
                raw = message.get("bytes") or b""
                if len(raw) < 5:
                    continue
                kind = raw[0]
                stream_id = struct.unpack_from("<I", raw, 1)[0]
                payload = raw[5:]
                if stream_id != 0:
                    await send_packet(_wisp_close(stream_id, 0x41))
                    continue
                if kind == 0x05:
                    if len(payload) < 2 or payload[0] != 2:
                        await send_packet(_wisp_close(0, 0x04))
                        return
                    extensions = _wisp_extensions(payload)
                    break
                if kind == 0x03:
                    v2 = False
                    break
                if kind == 0x04:
                    return
                await send_packet(_wisp_close(0, 0x04))
                return

        await send_packet(_wisp_continue(0, WISP_BUFFER))
        while True:
            message = await websocket.receive()
            if message.get("type") == "websocket.disconnect":
                break
            raw = message.get("bytes")
            if not raw or len(raw) < 5:
                continue
            kind = raw[0]
            stream_id = struct.unpack_from("<I", raw, 1)[0]
            payload = raw[5:]
            if kind == 0x01:
                if (
                    stream_id == 0
                    or stream_id in streams
                    or stream_id in pending_queues
                    or len(streams) + len(pending_queues) >= WISP_MAX_STREAMS
                    or len(payload) < 3
                ):
                    await send_packet(_wisp_close(stream_id, 0x41))
                    continue
                stream_type = payload[0]
                port = struct.unpack_from("<H", payload, 1)[0]
                try:
                    host = (
                        payload[3:]
                        .decode("utf-8", "strict")
                        .strip()
                        .rstrip(".")
                        .lower()
                    )
                except UnicodeDecodeError:
                    await send_packet(_wisp_close(stream_id, 0x41))
                    continue
                if (
                    stream_type != 1
                    or not host
                    or len(host) > 253
                    or not (1 <= port <= 65535)
                    or any(c.isspace() for c in host)
                ):
                    await send_packet(_wisp_close(stream_id, 0x41))
                    continue

                pending_queues[stream_id] = []

                async def open_one(sid=stream_id, hostname=host, dst_port=port):
                    try:
                        reader, writer = await _public_tcp(hostname, dst_port)
                        buf = pending_queues.pop(sid, None)
                        if buf is None:
                            writer.close()
                            try:
                                await writer.wait_closed()
                            except Exception:
                                pass
                            return
                        streams[sid] = writer
                        if v2 and 0x05 in extensions:
                            await send_packet(_wisp_continue(sid, WISP_BUFFER))
                        if buf:
                            for chunk in buf:
                                writer.write(chunk)
                            await writer.drain()
                            await send_packet(_wisp_continue(sid, WISP_REPLENISH))
                        tasks[sid] = asyncio.create_task(pump(sid, reader))
                    except Exception:
                        pending_queues.pop(sid, None)
                        await send_packet(_wisp_close(sid, 0x03))

                tasks[stream_id] = asyncio.create_task(open_one())
            elif kind == 0x02:
                writer = streams.get(stream_id)
                if writer is not None:
                    try:
                        if payload:
                            writer.write(payload)
                            await writer.drain()
                            await send_packet(
                                _wisp_continue(stream_id, WISP_REPLENISH)
                            )
                    except Exception:
                        await close_stream(stream_id, 0x03)
                elif stream_id in pending_queues:
                    if payload:
                        pending_queues[stream_id].append(payload)
            elif kind == 0x04:
                await close_stream(stream_id, 0x02)
    except (WebSocketDisconnect, asyncio.CancelledError):
        pass
    finally:
        pending_queues.clear()
        for task in list(tasks.values()):
            if task is not asyncio.current_task():
                task.cancel()
        if tasks:
            await asyncio.gather(*tasks.values(), return_exceptions=True)
        for writer in list(streams.values()):
            try:
                writer.close()
                await writer.wait_closed()
            except Exception:
                pass
        try:
            await websocket.close()
        except Exception:
            pass


@router.websocket("/wisp-x/")
async def wisp_x_route(websocket: WebSocket):
    await _x_wisp_endpoint(websocket)


@router.websocket("/x/wisp/")
async def x_wisp_route(websocket: WebSocket):
    await _x_wisp_endpoint(websocket)


@router.get("/x/google-login", include_in_schema=False)
async def x_google_login(request: Request):
    target = request.query_params.get("url", GOOGLE_LOGIN)
    try:
        parsed = urlparse(target)
        host = (parsed.hostname or "").lower().rstrip(".")
        if (
            host not in {"accounts.google.com", "google.com", "www.google.com"}
            and not host.endswith(".google.com")
        ):
            return Response("invalid google auth target", status_code=400)
        if parsed.scheme not in ("http", "https") or parsed.username or parsed.password:
            return Response("invalid google auth target", status_code=400)
        clean = urlunparse(
            (
                "https",
                parsed.netloc,
                parsed.path or "/",
                "",
                parsed.query,
                "",
            )
        )
        return RedirectResponse(
            "/x/?q=" + quote(clean, safe=""),
            status_code=302,
            headers={"Cache-Control": "no-store"},
        )
    except Exception:
        return Response("invalid google auth target", status_code=400)


def _hostname(value: str) -> str:
    try:
        return (urlparse(value).hostname or "").lower().rstrip(".")
    except Exception:
        return ""


def _is_official_x_url(value: str) -> bool:
    try:
        parsed = urlparse(value)
    except Exception:
        return False
    return (
        parsed.scheme == "https"
        and parsed.port in (None, 443)
        and not parsed.username
        and not parsed.password
        and _hostname(value) in X_HOSTS
    )


def _is_auth_url(value: str) -> bool:
    try:
        parsed = urlparse(value)
    except Exception:
        return False
    return (
        parsed.scheme == "https"
        and parsed.port in (None, 443)
        and not parsed.username
        and not parsed.password
        and _hostname(value) in AUTH_HOSTS
    )


def _canonical_official_url(value: str) -> str:
    parsed = urlparse(value)
    host = (parsed.hostname or "").lower().rstrip(".")
    if host in (
        "www.x.com",
        "mobile.x.com",
        "m.x.com",
        "twitter.com",
        "www.twitter.com",
        "mobile.twitter.com",
        "m.twitter.com",
    ):
        host = "x.com"
    elif host == "pro.twitter.com":
        host = "pro.x.com"
    port = parsed.port
    netloc = host
    if port is not None and port != 443:
        netloc += f":{port}"
    return urlunparse(
        (
            "https",
            netloc,
            parsed.path or "/",
            parsed.params,
            parsed.query,
            parsed.fragment,
        )
    )


def _target_from_input(raw: str) -> str:
    value = (raw or "").strip()
    if len(value) > 2048:
        value = value[:2048]
    if not value:
        return X_HOME

    if HANDLE_RE.match(value):
        return f"https://x.com/{value[1:]}"

    candidate = value
    lower = candidate.lower()
    if lower.startswith(
        (
            "http://x.com",
            "http://www.x.com",
            "http://mobile.x.com",
            "http://m.x.com",
            "http://pro.x.com",
            "http://twitter.com",
            "http://www.twitter.com",
            "http://mobile.twitter.com",
            "http://m.twitter.com",
            "http://t.co",
            "http://accounts.google.com",
            "http://appleid.apple.com",
        )
    ):
        candidate = "https://" + candidate[7:]
    if lower in (
        "x.com",
        "www.x.com",
        "mobile.x.com",
        "m.x.com",
        "pro.x.com",
        "twitter.com",
        "www.twitter.com",
        "mobile.twitter.com",
        "m.twitter.com",
    ):
        candidate = "https://" + candidate + "/"
    elif lower.startswith(
        (
            "x.com/",
            "www.x.com/",
            "mobile.x.com/",
            "m.x.com/",
            "pro.x.com/",
            "twitter.com/",
            "www.twitter.com/",
            "mobile.twitter.com/",
            "m.twitter.com/",
            "t.co/",
            "accounts.google.com/",
            "appleid.apple.com/",
        )
    ):
        candidate = "https://" + candidate

    if _is_official_x_url(candidate) or _is_auth_url(candidate):
        return _canonical_official_url(candidate)

    return "https://x.com/search?q=" + quote(value, safe="")


def _js_literal(value: str) -> str:
    return (
        json.dumps(value, ensure_ascii=False)
        .replace("<", "\\u003c")
        .replace(">", "\\u003e")
        .replace("&", "\\u0026")
        .replace("\u2028", "\\u2028")
        .replace("\u2029", "\\u2029")
    )


_SHELL_HTML_TEMPLATE = r"""<!doctype html>
<html lang="ja">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1,maximum-scale=1,user-scalable=no,viewport-fit=cover">
<meta name="theme-color" content="#000000">
<meta name="color-scheme" content="dark">
<title>X</title>
<style>
:root{--bg:#000000;--surface:#16181c;--border:#2f3336;--text:#e7e9ea;--muted:#71767b}
*{box-sizing:border-box;touch-action:manipulation}
html,body{margin:0;width:100%;height:100%;overflow:hidden;background:var(--bg);color:var(--text);font-family:-apple-system,BlinkMacSystemFont,"Segoe UI",Roboto,Arial,sans-serif;touch-action:manipulation}
.stage{position:fixed;inset:0;width:100%;height:100%;background:#000;touch-action:manipulation}
#frame{position:fixed;inset:0;display:block;width:100%;height:100%;border:0;background:#000;touch-action:manipulation}
.hidden{display:none}
.cover{position:fixed;inset:0;z-index:5;display:grid;place-items:center;padding:32px;background:#000000;color:var(--muted);font-size:13px;text-align:center}
.cover.hidden{display:none}
.help{position:fixed;z-index:80;left:10px;right:10px;bottom:10px;display:none;padding:10px 12px;border:1px solid #2f3336;border-radius:8px;background:#16181c;color:#e7e9ea;font-size:12px;box-shadow:0 12px 34px rgba(0,0,0,.5)}
.help.show{display:block}
.auth-modal{position:fixed;inset:0;z-index:60;display:none;align-items:center;justify-content:center;background:rgba(0,0,0,.72);padding:16px}
.auth-modal.open{display:flex}
.auth-sheet{width:min(520px,100%);height:min(700px,92vh);display:flex;flex-direction:column;background:var(--surface);border:1px solid var(--border);border-radius:14px;overflow:hidden;box-shadow:0 24px 60px rgba(0,0,0,.65)}
.auth-bar{height:44px;display:flex;align-items:center;justify-content:space-between;padding:0 14px;border-bottom:1px solid var(--border);font-size:12px;color:var(--muted)}
.auth-close{background:#272a2e;color:var(--text);border:1px solid var(--border);border-radius:6px;padding:4px 10px;font-size:12px;cursor:pointer}
.auth-frame{flex:1;width:100%;border:0;background:#fff}
</style>
</head>
<body>
<main class="stage">
  <div class="cover" id="cover">Xを読み込んでいます…</div>
  <iframe id="frame" title="X"
    allow="autoplay; clipboard-read; clipboard-write; encrypted-media; fullscreen; picture-in-picture"
    referrerpolicy="strict-origin-when-cross-origin"></iframe>
</main>
<div class="auth-modal" id="authModal" aria-hidden="true">
  <div class="auth-sheet">
    <div class="auth-bar">
      <span id="authOrigin">認証ウィンドウ</span>
      <button class="auth-close" id="authClose" type="button">閉じる</button>
    </div>
    <iframe class="auth-frame" id="authFrame" title="Auth"></iframe>
  </div>
</div>
<div class="help" id="help"></div>

<script src="/x/runtime/scramjet.js?v=__RUNTIME_REV__"></script>
<script src="/x/runtime/controller.api.js?v=__RUNTIME_REV__"></script>
<script src="/scramjet/scramjet-utils.js?v=__UTILS_VERSION__"></script>
<script>
(() => {
  "use strict";

  const HOME = __HOME_JS__;
  const LOGIN = __LOGIN_JS__;
  const INITIAL = __INITIAL_JS__;
  const WISP_OVERRIDE = __WISP_OVERRIDE_JS__;
  const SW = "/x/sw.js?v=__RUNTIME_REV__";
  const SW_SCOPE = "/x/";
  const PREFIX = "/x/~/sj/";
  const WISP_PATH = "/wisp-x/";
  const RELAY_ENDPOINT = "/x/runtime/http-relay";
  const IMAGE_RELAY_ENDPOINT = "/x/runtime/image-relay";
  const MEDIA_RELAY_ENDPOINT = "/x/runtime/media-relay";
  const STATIC_CACHE_NAME = "x-static-v1";
  const MEDIA_CACHE_NAME = "x-media-v1";
  const X_HOSTS = new Set([
    "x.com","www.x.com","mobile.x.com","m.x.com","pro.x.com",
    "twitter.com","www.twitter.com","mobile.twitter.com","m.twitter.com","pro.twitter.com","t.co"
  ]);
  const AUTH_HOSTS = new Set(["accounts.google.com","accounts.youtube.com","myaccount.google.com","appleid.apple.com"]);
  const X_PURE_IMAGE_SUFFIXES = [
    "pbs.twimg.com","ton.twimg.com","si0.twimg.com","emoji.twimg.com",
    "cdn.syndication.twimg.com","lh3.googleusercontent.com","googleusercontent.com",
    "media.tenor.com","c.tenor.com","media.riffsy.com","giphy.com"
  ];
  const X_MIXED_STATIC_SUFFIXES = [
    "abs.twimg.com","abs-0.twimg.com","twimg.com",
    "fonts.gstatic.com","www.gstatic.com","gstatic.com",
    "fonts.googleapis.com","cdn-apple.com"
  ];
  const X_IMAGE_SUFFIXES = X_PURE_IMAGE_SUFFIXES.concat(X_MIXED_STATIC_SUFFIXES);
  const X_VIDEO_MEDIA_SUFFIXES = ["video.twimg.com","pscp.tv","video.pscp.tv","watch.x.com"];
  const SESSION_KEY = "x.target.v1";
  const SW_GUARD = "x.sw-reload.v1";
  const MAX_RECOVERY = 3;
  const CONTROL_WAIT = 12000;
  const HEALTH_DELAY = 22000;
  const DEFAULT_UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36";

  let controller = null;
  let frame = null;
  let transport = null;
  let transportName = "";
  let registration = null;
  let recovery = 0;
  let healthTimer = 0;
  let recoveryTimer = 0;
  let keepaliveTimer = 0;
  let pollTimer = 0;
  let ready = false;
  let navigationToken = 0;
  let lastUrl = INITIAL;
  let lastTitle = "";

  const $ = (id) => document.getElementById(id);
  const cover = $("cover");
  const help = $("help");
  const frameEl = $("frame");
  const authModal = $("authModal");
  const authFrame = $("authFrame");
  const authOrigin = $("authOrigin");
  const authClose = $("authClose");

  function closeAuthModal() {
    if (!authModal) return;
    authModal.classList.remove("open");
    authModal.setAttribute("aria-hidden", "true");
    if (authFrame) {
      try { authFrame.__x_modal_opener = null; } catch (_) {}
      try { authFrame.__x_modal_close = null; } catch (_) {}
      authFrame.src = "about:blank";
    }
  }
  if (authClose) authClose.addEventListener("click", closeAuthModal);

  window.__x_openModalPopup = (urlStr, _name, openerWin) => {
    try {
      if (!authModal || !authFrame) return null;
      const targetStr = String(urlStr || "");
      let label = "認証ウィンドウ";
      try {
        const u = new URL(targetStr, location.origin);
        const m = u.pathname.match(/\/x\/~\/sj\/(?:[^/]+\/)*(https?(?:%3A|:).*)$/i);
        const real = m ? new URL(decodeURIComponent(m[1])) : u;
        label = real.hostname || label;
      } catch (_) {}
      if (authOrigin) authOrigin.textContent = label;
      authFrame.__x_modal_opener = openerWin || frameEl.contentWindow;
      authFrame.__x_modal_close = closeAuthModal;
      authModal.classList.add("open");
      authModal.setAttribute("aria-hidden", "false");
      authFrame.src = targetStr;
      return authFrame.contentWindow;
    } catch (_) {
      return null;
    }
  };

  function fail(msg, error) {
    console.error("[X]", msg, error);
  }

  async function withTimeout(promise, ms, label) {
    let timer = 0;
    try {
      return await Promise.race([
        Promise.resolve(promise),
        new Promise((_, reject) => {
          timer = setTimeout(() => reject(new Error(label + " timed out after " + ms + "ms")), ms);
        }),
      ]);
    } finally {
      clearTimeout(timer);
    }
  }

  function notify(text, ms = 8500) {
    if (!help) return;
    help.textContent = String(text);
    help.classList.add("show");
    clearTimeout(notify.timer);
    notify.timer = setTimeout(() => help.classList.remove("show"), ms);
  }

  function wispUrl() {
    if (WISP_OVERRIDE) {
      try {
        const u = new URL(WISP_OVERRIDE, location.href);
        if (u.protocol === "ws:" || u.protocol === "wss:") return u.href;
      } catch (error) {
        console.warn("[X] invalid SCRAMJET_WISP_URL override", error);
      }
    }
    return (location.protocol === "https:" ? "wss://" : "ws://") + location.host + WISP_PATH;
  }

  function remember(url) {
    if (!url) return;
    const s = String(url);
    lastUrl = s;
    if (isExternalAuthTarget(s)) return;
    try { sessionStorage.setItem(SESSION_KEY, s); } catch (error) { console.debug("[X] sessionStorage write", error); }
    try { localStorage.setItem(SESSION_KEY, s); } catch (error) { console.debug("[X] localStorage write", error); }
  }

  function restore() {
    try {
      const params = new URLSearchParams(location.search);
      if (params.get("q")) return INITIAL;
      const saved = sessionStorage.getItem(SESSION_KEY) || localStorage.getItem(SESSION_KEY);
      if (saved && !isExternalAuthTarget(saved)) return saved;
      return INITIAL;
    } catch (error) {
      console.debug("[X] storage read", error);
      return INITIAL;
    }
  }

  function normalize(raw) {
    let value = String(raw || "").trim();
    if (value.length > 2048) value = value.slice(0, 2048);
    if (!value) return HOME;
    if (/^@[A-Za-z0-9_]{1,30}$/.test(value)) {
      return "https://x.com/" + value.slice(1);
    }

    let candidate = value;
    const bareOfficial = /^(?:x\.com|www\.x\.com|mobile\.x\.com|m\.x\.com|pro\.x\.com|twitter\.com|www\.twitter\.com|mobile\.twitter\.com|m\.twitter\.com|t\.co|accounts\.google\.com|appleid\.apple\.com)(?:\/|$)/i;
    if (bareOfficial.test(candidate)) candidate = "https://" + candidate;

    try {
      const u = new URL(candidate);
      const host = (u.hostname || "").toLowerCase().replace(/\.$/, "");
      const allowed = X_HOSTS.has(host) || AUTH_HOSTS.has(host);
      if (allowed && (u.protocol === "http:" || u.protocol === "https:")) {
        if (u.username || u.password || (u.port && u.port !== "443")) throw new Error("unsafe URL authority");
        u.protocol = "https:";
        if (
          host === "www.x.com" || host === "mobile.x.com" || host === "m.x.com" ||
          host === "twitter.com" || host === "www.twitter.com" ||
          host === "mobile.twitter.com" || host === "m.twitter.com"
        ) {
          u.hostname = "x.com";
        }
        return u.href;
      }
    } catch (_) {}

    return "https://x.com/search?q=" + encodeURIComponent(value);
  }

  function cleanTargetUrl(rawUrl) {
    if (!rawUrl || typeof rawUrl !== "string") return "";
    try {
      const u = new URL(rawUrl);
      if (u.protocol !== "http:" && u.protocol !== "https:") return "";
      for (const k of [...u.searchParams.keys()]) {
        if (k.startsWith("$")) u.searchParams.delete(k);
      }
      return u.href;
    } catch (_) {
      return "";
    }
  }

  function observeUrl(url) {
    const cleaned = cleanTargetUrl(url);
    if (!cleaned) return;
    if (cleaned !== lastUrl) {
      lastUrl = cleaned;
      remember(cleaned);
      ensureXExperience();
    }
  }

  function isExternalAuthTarget(urlStr) {
    if (!urlStr) return false;
    try {
      const h = new URL(urlStr).hostname.toLowerCase().replace(/\.$/, "");
      if (
        X_HOSTS.has(h) || h.endsWith(".x.com") || h.endsWith(".twitter.com") ||
        h.endsWith(".twimg.com") || h.endsWith(".grok.com") || h.endsWith(".x.ai")
      ) {
        return false;
      }
      return (
        AUTH_HOSTS.has(h) || h.endsWith(".google.com") || h.endsWith(".gstatic.com") ||
        h.endsWith(".apple.com") || h.endsWith(".cdn-apple.com")
      );
    } catch (_) {
      return false;
    }
  }

  function matchSuffixList(host, suffixes) {
    const h = String(host || "").toLowerCase().replace(/\.$/, "");
    return suffixes.some(x => h === x || h.endsWith("." + x));
  }

  function isAllowedImageTarget(u) {
    if (!u || !matchSuffixList(u.hostname, X_IMAGE_SUFFIXES)) return false;
    const h = String(u.hostname || "").toLowerCase().replace(/\.$/, "");
    const p = String(u.pathname || "");
    if (/\.(js|mjs|cjs|json|css|html|wasm|m3u8)(\?|$)/i.test(p)) return false;
    if (matchSuffixList(h, X_PURE_IMAGE_SUFFIXES)) return true;
    return /\.(png|jpe?g|gif|webp|svg|ico|avif|bmp|woff2?|ttf|otf)(\?|$)/i.test(p);
  }

  function isClientCacheableAsset(method, urlStr) {
    if (method !== "GET") return false;
    try {
      const u = new URL(urlStr);
      const h = u.hostname.toLowerCase().replace(/\.$/, "");
      const p = u.pathname || "";
      if ((h === "abs.twimg.com" || h === "abs-0.twimg.com") && (p.startsWith("/x-web/") || p.startsWith("/responsive-web/") || p.startsWith("/fonts/") || /\.(js|mjs|css|woff2|svg|png|jpg|webp)$/i.test(p))) return true;
      if ((h === "fonts.gstatic.com" || h === "www.gstatic.com" || h === "fonts.googleapis.com") && (p.startsWith("/s/i/") || /\.(woff2|woff|ttf|svg|png|css|js)$/i.test(p))) return true;
    } catch (_) {}
    return false;
  }

  function checkTransportShortCircuit(urlStr) {
    try {
      const u = new URL(urlStr);
      const h = u.hostname.toLowerCase().replace(/\.$/, "");
      const p = u.pathname || "";
      if (
        h === "analytics.x.com" || h === "analytics.twitter.com" ||
        h === "ads-api.x.com" || h === "ads-api.twitter.com" ||
        h === "ads-twitter.com" || h.endsWith(".ads-twitter.com") ||
        h.endsWith("doubleclick.net") || h.endsWith("googlesyndication.com") ||
        h.endsWith("googleadservices.com") || h.includes("adservice.google") ||
        h.endsWith("google-analytics.com") ||
        p.startsWith("/1.1/jot/") || p.startsWith("/i/api/1.1/jot/") || p.startsWith("/i/jot") ||
        h === "play.google.com" || h.endsWith(".play.google.com")
      ) {
        const b = new TextEncoder().encode("{}").buffer;
        return {
          body: b,
          headers: [["content-type", "application/json"], ["access-control-allow-origin", "*"]],
          status: 200,
          statusText: "OK",
        };
      }
    } catch (_) {}
    return null;
  }

  function normalizeHeadersList(headers, targetUrl = "") {
    const rawBrowserUa = String(navigator.userAgent || "").replace(/HeadlessChrome\//g, "Chrome/");
    const isAuthTarget = isExternalAuthTarget(targetUrl);
    const effectiveUa = (isAuthTarget && rawBrowserUa.length >= 20)
      ? rawBrowserUa
      : DEFAULT_UA;
    const list = Array.isArray(headers)
      ? headers.map(([k, v]) => [String(k), String(v)])
      : (headers && typeof headers === "object" ? Object.entries(headers).map(([k, v]) => [String(k), String(v)]) : []);
    const has = (name) => list.some(([k]) => k.toLowerCase() === name.toLowerCase());
    if (!has("user-agent")) {
      list.push(["User-Agent", effectiveUa]);
    } else {
      for (let i = 0; i < list.length; i++) {
        if (list[i][0].toLowerCase() === "user-agent") {
          list[i][1] = effectiveUa;
        }
      }
    }
    if (isAuthTarget && navigator.userAgentData && Array.isArray(navigator.userAgentData.brands)) {
      try {
        const chUa = navigator.userAgentData.brands
          .map((b) => `"${String(b.brand || "").replace(/"/g, '\\"')}";v="${String(b.version || "")}"`)
          .join(", ");
        if (chUa && !has("sec-ch-ua")) list.push(["sec-ch-ua", chUa]);
        if (!has("sec-ch-ua-mobile")) list.push(["sec-ch-ua-mobile", navigator.userAgentData.mobile ? "?1" : "?0"]);
        if (navigator.userAgentData.platform && !has("sec-ch-ua-platform")) {
          list.push(["sec-ch-ua-platform", `"${String(navigator.userAgentData.platform)}"`]);
        }
      } catch (_) {}
    }
    if (!has("accept-language")) {
      list.push(["Accept-Language", "ja,en-US;q=0.9,en;q=0.8"]);
    }
    return list;
  }

  async function serializeRequestBody(body) {
    if (!body) return new Uint8Array(0);
    if (body instanceof Uint8Array) return body;
    if (body instanceof ArrayBuffer) return new Uint8Array(body);
    if (ArrayBuffer.isView(body)) return new Uint8Array(body.buffer, body.byteOffset, body.byteLength);
    if (typeof body === "string") return new TextEncoder().encode(body);
    if (body instanceof Blob) return new Uint8Array(await body.arrayBuffer());
    if (body instanceof ReadableStream) return new Uint8Array(await new Response(body).arrayBuffer());
    return new TextEncoder().encode(String(body));
  }

  function decorateTransportClient(client) {
    if (!client || typeof client.request !== "function") return client;
    const origRequest = client.request.bind(client);
    client.request = async (remote, method, body, headers, signal) => {
      const urlStr = remote instanceof URL ? remote.href : String(remote || "");
      const list = normalizeHeadersList(headers, urlStr);
      return await origRequest(remote, method, body, list, signal);
    };
    return client;
  }

  async function loadTransportCtor(kind) {
    const path = kind === "libcurl"
      ? "/scramjet/libcurl/index.mjs?v=" + "__LIBCURL_VERSION__"
      : "/scramjet/epoxy/index.mjs?v=" + "__EPOXY_VERSION__";
    const mod = await import(path);
    const Ctor = mod.default ||
      mod.LibcurlClient || mod.EpoxyClient ||
      mod.LibcurlTransport?.LibcurlClient ||
      mod.EpoxyTransport?.EpoxyClient;
    if (typeof Ctor !== "function") {
      throw new Error(kind + " transport constructor not exported by " + path);
    }
    return Ctor;
  }

  class HybridTransport {
    constructor() {
      this.wispClient = null;
      this.wispPromise = null;
    }
    async init() {
      return;
    }
    async ensureWispClient() {
      if (this.wispClient) return this.wispClient;
      if (this.wispPromise) return await this.wispPromise;
      this.wispPromise = (async () => {
        for (const kind of ["libcurl", "epoxy"]) {
          try {
            const Ctor = await loadTransportCtor(kind);
            const c = decorateTransportClient(new Ctor({ wisp: wispUrl() }));
            if (typeof c.init === "function") {
              await withTimeout(Promise.resolve().then(() => c.init()), 9000, kind + " init");
            }
            this.wispClient = c;
            return c;
          } catch (e) {
            console.warn("[X] fallback wisp transport init failed", kind, e);
          }
        }
        throw new Error("All Wisp fallback transports failed");
      })();
      try {
        return await this.wispPromise;
      } finally {
        this.wispPromise = null;
      }
    }
    async request(remote, method, body, headers, signal) {
      const urlStr = remote instanceof URL ? remote.href : String(remote || "");
      const m = String(method || "GET").toUpperCase();
      const sc = checkTransportShortCircuit(urlStr);
      if (sc) return sc;
      if (m === "GET" || m === "HEAD") {
        try {
          let u = new URL(urlStr);
          if (u.pathname === "/x/runtime/image-relay") {
            const kv = u.searchParams.get("k");
            const uv = kv ? decodeMediaKey(kv) : u.searchParams.get("url");
            if (uv) u = new URL(uv);
          }
          if (isAllowedImageTarget(u)) {
            const relayUrl = IMAGE_RELAY_ENDPOINT + "?k=" + encodeMediaKey(u.href);
            if (m === "GET" && typeof caches !== "undefined") {
              try {
                const cache = await caches.open(MEDIA_CACHE_NAME);
                const hit = await cache.match(relayUrl);
                if (hit) {
                  return {
                    body: await hit.arrayBuffer(),
                    headers: [...hit.headers.entries()],
                    status: hit.status,
                    statusText: hit.statusText || "OK",
                  };
                }
                const r = await fetch(relayUrl, { method: "GET", credentials: "omit", signal });
                if (r.status === 200) {
                  try { await cache.put(relayUrl, r.clone()); } catch (_) {}
                }
                return {
                  body: await r.arrayBuffer(),
                  headers: [...r.headers.entries()],
                  status: r.status,
                  statusText: r.statusText || "OK",
                };
              } catch (_) {}
            }
            const r = await fetch(relayUrl, { method: m, credentials: "omit", signal });
            return {
              body: m === "HEAD" ? new ArrayBuffer(0) : await r.arrayBuffer(),
              headers: [...r.headers.entries()],
              status: r.status,
              statusText: r.statusText || "OK",
            };
          }
        } catch (_) {}
      }

      const list = normalizeHeadersList(headers, urlStr);
      const hasCookie = list.some(([k]) => k.toLowerCase() === "cookie");
      const canClientCache = !hasCookie && isClientCacheableAsset(m, urlStr);
      if (canClientCache && typeof caches !== "undefined") {
        try {
          const cache = await caches.open(STATIC_CACHE_NAME);
          const hit = await cache.match(urlStr);
          if (hit) {
            return {
              body: await hit.arrayBuffer(),
              headers: [...hit.headers.entries()],
              status: hit.status || 200,
              statusText: "OK",
            };
          }
        } catch (_) {}
      }

      try {
        const bodyBytes = await serializeRequestBody(body);
        const metaBytes = new TextEncoder().encode(JSON.stringify({
          url: urlStr,
          method: m,
          headers: list,
        }));
        const frameBuf = new Uint8Array(4 + metaBytes.byteLength + bodyBytes.byteLength);
        new DataView(frameBuf.buffer).setUint32(0, metaBytes.byteLength, false);
        frameBuf.set(metaBytes, 4);
        frameBuf.set(bodyBytes, 4 + metaBytes.byteLength);

        const resp = await fetch(RELAY_ENDPOINT, {
          method: "POST",
          credentials: "omit",
          cache: "no-store",
          headers: { "content-type": "application/octet-stream" },
          body: frameBuf,
          signal,
        });
        if (!resp.ok) throw new Error("HTTP relay status " + resp.status);
        const rawBuf = await resp.arrayBuffer();
        if (rawBuf.byteLength < 4) throw new Error("HTTP relay short buffer");
        const metaLen = new DataView(rawBuf).getUint32(0, false);
        if (rawBuf.byteLength < 4 + metaLen) throw new Error("HTTP relay truncated meta");
        const metaJson = new TextDecoder().decode(new Uint8Array(rawBuf, 4, metaLen));
        const meta = JSON.parse(metaJson);
        const payloadBytes = new Uint8Array(rawBuf, 4 + metaLen);
        const respBody = (m === "HEAD" || meta.status === 204 || meta.status === 304)
          ? new ArrayBuffer(0)
          : payloadBytes.buffer.slice(payloadBytes.byteOffset, payloadBytes.byteOffset + payloadBytes.byteLength);
        const respHeaders = Array.isArray(meta.headers) ? meta.headers : [];
        if (controller) {
          try {
            const setCookieEntries = [];
            for (const [k, v] of respHeaders) {
              if (String(k || "").toLowerCase() === "set-cookie" && v) {
                let scStr = String(v);
                if (!/^__host-/i.test(scStr.trimStart())) {
                  scStr = scStr.replace(/;\s*domain=google\.com\b/gi, "; Domain=.google.com");
                  scStr = scStr.replace(/;\s*domain=x\.com\b/gi, "; Domain=.x.com");
                  scStr = scStr.replace(/;\s*domain=twitter\.com\b/gi, "; Domain=.twitter.com");
                  scStr = scStr.replace(/;\s*domain=apple\.com\b/gi, "; Domain=.apple.com");
                }
                setCookieEntries.push({ url: urlStr, cookie: scStr });
              }
            }
            if (setCookieEntries.length > 0) {
              controller.applyCookieSyncEntries?.(setCookieEntries);
              await controller.persistCookies?.();
              await controller.propagateCookieSync?.(setCookieEntries, {});
            }
          } catch (_) {}
        }
        const statusNum = Number(meta.status || 200);
        if (canClientCache && statusNum === 200 && respBody.byteLength > 0 && typeof caches !== "undefined") {
          try {
            const hObj = new Headers();
            for (const [k, v] of respHeaders) {
              if (k && k.toLowerCase() !== "set-cookie") {
                try { hObj.append(k, v); } catch (_) {}
              }
            }
            const cache = await caches.open(STATIC_CACHE_NAME);
            await cache.put(urlStr, new Response(respBody.slice(0), { status: 200, headers: hObj }));
          } catch (_) {}
        }
        return {
          body: respBody,
          headers: respHeaders,
          status: statusNum,
          statusText: String(meta.statusText || "OK"),
        };
      } catch (relayError) {
        console.warn("[X] relay fallback to wisp for", urlStr, relayError);
        const wisp = await this.ensureWispClient();
        return await wisp.request(remote, method, body, list, signal);
      }
    }
    connect(url, protocols, requestHeaders, onopen, onmessage, onclose, onerror) {
      this.ensureWispClient()
        .then((wisp) => wisp.connect(url, protocols, requestHeaders, onopen, onmessage, onclose, onerror))
        .catch((err) => {
          try { onerror?.(err); } catch (_) {}
          try { onclose?.(1006, "Wisp connect failed"); } catch (_) {}
        });
    }
    destroy() {
      try { this.wispClient?.destroy?.(); } catch (_) {}
    }
    close() {
      try { this.wispClient?.close?.(); } catch (_) {}
    }
  }

  async function getTransport(kind) {
    if (kind === "hybrid") {
      const hybrid = new HybridTransport();
      await hybrid.init();
      return hybrid;
    }
    const Ctor = await loadTransportCtor(kind);
    const client = decorateTransportClient(new Ctor({ wisp: wispUrl() }));
    try {
      if (typeof client.init === "function") {
        await withTimeout(
          Promise.resolve().then(() => client.init()),
          9000,
          kind + " transport init"
        );
      }
      return client;
    } catch (error) {
      try { client.destroy?.(); } catch (_) {}
      try { client.close?.(); } catch (_) {}
      throw error;
    }
  }

  function buildPlugins() {
    const U = globalThis.ScramjetUtils || globalThis.$scramjetUtils || {};
    const result = [];
    if (typeof U.HttpCachePlugin === "function") {
      try { result.push(new U.HttpCachePlugin()); } catch (e) { console.debug("HttpCachePlugin", e); }
    }
    if (typeof U.UrlWatcherPlugin === "function") {
      try {
        result.push(new U.UrlWatcherPlugin((url) => observeUrl(String(url))));
      } catch (e) { console.debug("UrlWatcherPlugin", e); }
    }
    if (typeof U.CatchEscapedLinksPlugin === "function") {
      try { result.push(new U.CatchEscapedLinksPlugin(() => new URL(location.href))); } catch (e) { console.debug("CatchEscapedLinksPlugin", e); }
    }
    return result;
  }

  function readFrameTarget() {
    try {
      let href = "";
      try { href = frameEl.contentWindow?.location?.href || ""; } catch (_) {}
      if (!href || href === "about:blank") {
        try { href = frameEl.contentDocument?.location?.href || ""; } catch (_) {}
      }
      if (!href || href === "about:blank") return "";

      if (href.startsWith("http://") || href.startsWith("https://")) {
        try {
          const u = new URL(href);
          if (X_HOSTS.has(u.hostname.toLowerCase())) {
            const cleaned = cleanTargetUrl(href);
            if (cleaned) return cleaned;
          }
        } catch (_) {}
      }

      const fPrefix = frame?.prefix || "/x/~/sj/";
      try {
        const hrefUrl = new URL(href);
        const idx = hrefUrl.pathname.indexOf(fPrefix);
        if (idx >= 0) {
          let rawTail = hrefUrl.pathname.slice(idx + fPrefix.length);
          for (let k = 0; k < 3; k++) {
            try {
              const n = decodeURIComponent(rawTail);
              if (n === rawTail) break;
              rawTail = n;
            } catch (_) { break; }
          }
          if (hrefUrl.search) {
            try {
              const tu = new URL(rawTail);
              const extra = new URLSearchParams(hrefUrl.search);
              for (const [k, v] of extra.entries()) {
                if (!k.startsWith("$") && !tu.searchParams.has(k)) tu.searchParams.set(k, v);
              }
              rawTail = tu.href;
            } catch (_) {}
          }
          const cleaned = cleanTargetUrl(rawTail);
          if (cleaned) return cleaned;
        }
      } catch (_) {}
      const m = href.match(/\/x\/~\/sj\/(?:[^/]+\/[^/]+\/)?(https?(?:%3A|:).*)$/i);
      if (m && m[1]) {
        let rawPart = m[1];
        for (let k = 0; k < 3; k++) {
          try {
            const n = decodeURIComponent(rawPart);
            if (n === rawPart) break;
            rawPart = n;
          } catch (_) { break; }
        }
        const cleaned = cleanTargetUrl(rawPart);
        if (cleaned) return cleaned;
      }
      return "";
    } catch (error) {
      console.debug("[X] frame URL unavailable", error);
      return "";
    }
  }

  function encodeMediaKey(urlStr) {
    try {
      const rev = encodeURIComponent(String(urlStr)).split("").reverse().join("");
      return btoa(rev).replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/, "");
    } catch (_) {
      return "";
    }
  }
  function decodeMediaKey(k) {
    try {
      let b = String(k || "").replace(/-/g, "+").replace(/_/g, "/");
      while (b.length % 4) b += "=";
      return decodeURIComponent(atob(b).split("").reverse().join(""));
    } catch (_) {
      return "";
    }
  }
  function extractVirtualMediaFromAttr(rawVal) {
    if (!rawVal || typeof rawVal !== "string") return null;
    try {
      const u = new URL(rawVal, location.origin);
      if (u.pathname === "/x/runtime/image-relay") {
        if (u.searchParams.has("k")) return null;
        if (u.searchParams.has("url")) {
          const t = new URL(u.searchParams.get("url"));
          if (isAllowedImageTarget(t)) return t;
        }
        return null;
      }
      const marker = "/x/~/sj/";
      const idx = u.pathname.indexOf(marker);
      let candidate = "";
      if (idx >= 0) {
        const rawAfter = u.pathname.slice(idx + marker.length);
        const m = rawAfter.match(/(?:^|\/)(https?(?:%3A|:)(?:%2F|\/){2}.*)$/i);
        if (m && m[1]) {
          let out = m[1];
          for (let k = 0; k < 4; k++) {
            try { const n = decodeURIComponent(out); if (n === out) break; out = n; } catch (_) { break; }
          }
          candidate = out;
        }
      } else if (u.origin !== location.origin && (u.protocol === "https:" || u.protocol === "http:")) {
        candidate = u.href;
      }
      if (!candidate) return null;
      const target = new URL(candidate);
      for (const k of [...target.searchParams.keys()]) {
        if (k.startsWith("$")) target.searchParams.delete(k);
      }
      if (isAllowedImageTarget(target)) return target;
    } catch (_) {}
    return null;
  }

  function ensureXExperience() {
    try {
      const doc = frameEl.contentDocument;
      if (!doc || !doc.body) return;
      const rawSetAttr = window.Element.prototype.setAttribute;
      const rawGetAttr = window.Element.prototype.getAttribute;
      const rawRemoveAttr = window.Element.prototype.removeAttribute;
      const allImgs = doc.querySelectorAll("img");
      for (let i = 0; i < allImgs.length; i++) {
        const img = allImgs[i];
        const actualSrc = rawGetAttr.call(img, "src") || "";
        const origSrc = rawGetAttr.call(img, "scramjet-attr-src") || "";
        if ((actualSrc || origSrc) && !actualSrc.includes("/x/runtime/image-relay?k=")) {
          const target = extractVirtualMediaFromAttr(actualSrc) || extractVirtualMediaFromAttr(origSrc);
          if (target) {
            const directUrl = location.origin + "/x/runtime/image-relay?k=" + encodeMediaKey(target.href);
            rawSetAttr.call(img, "src", directUrl);
            if (rawGetAttr.call(img, "srcset")) rawRemoveAttr.call(img, "srcset");
            if (rawGetAttr.call(img, "scramjet-attr-srcset")) rawRemoveAttr.call(img, "scramjet-attr-srcset");
          }
        }
      }
    } catch (err) {
      console.debug("[X] ensureXExperience error", err);
    }
  }

  function currentDocumentHealthy() {
    try {
      const win = frameEl.contentWindow;
      const href = String(win?.location?.href || "");
      const doc = frameEl.contentDocument;
      if (!doc || href === "about:blank") {
        return { healthy: false, loading: false, title: "", textLength: 0, children: 0 };
      }
      const body = doc.body;
      const title = String(doc.title || "").trim();
      const text = String(body?.innerText || "").replace(/\s+/g, " ").trim();
      const children = Number(body?.children?.length || 0);
      const hasXApp = Boolean(
        doc.querySelector("#react-root, #layers, main, [data-testid='primaryColumn'], [data-testid='tweet'], input[type='email'], input[name='text'], #identifierId, form")
      );
      const isProxied = href.includes(PREFIX);
      const loading = isProxied && (doc.readyState === "loading" || doc.readyState === "interactive");
      const healthy = Boolean(
        isProxied && (
          hasXApp ||
          title.length > 0 ||
          text.length > 16 ||
          children >= 1
        )
      );
      return {
        healthy,
        loading,
        title,
        textLength: text.length,
        children,
      };
    } catch (_) {
      return { healthy: false, loading: false, title: "", textLength: 0, children: 0 };
    }
  }

  function showHealthy(url = "") {
    clearTimeout(healthTimer);
    clearTimeout(recoveryTimer);
    recoveryTimer = 0;
    recovery = 0;
    cover.classList.add("hidden");
    const detected = url || readFrameTarget();
    if (detected) observeUrl(detected);
    ensureXExperience();
    const snap = currentDocumentHealthy();
    if (snap.title) lastTitle = snap.title;
  }

  function armHealthCheck(token, waitMs = HEALTH_DELAY) {
    clearTimeout(healthTimer);
    healthTimer = setTimeout(() => {
      if (!frame || token !== navigationToken) return;
      const snap = currentDocumentHealthy();
      if (snap.healthy) {
        showHealthy();
        return;
      }
      if (snap.loading) {
        armHealthCheck(token, 8000);
        return;
      }
      recover("blank-or-unhydrated");
    }, waitMs);
  }

  async function createController(kind) {
    const C = globalThis.$scramjetController?.Controller;
    if (typeof C !== "function") throw new Error("Scramjet Controller not found");
    const client = await getTransport(kind);
    const sj = globalThis.$scramjet;
    const scramjetConfig = {
      flags: {
        ...(sj?.defaultConfig?.flags || {}),
        allowInvalidJs: true,
        allowFailedIntercepts: true,
        encapsulateWorkers: true,
      },
    };

    let instance = null;
    try {
      instance = new C({
        serviceworker: navigator.serviceWorker.controller,
        transport: client,
        config: {
          prefix: PREFIX,
          scramjetPath: "/x/runtime/scramjet.js?v=__RUNTIME_REV__",
          injectPath: "/x/runtime/controller.inject.js?v=__RUNTIME_REV__",
          wasmPath: "/scramjet/scramjet.wasm",
          virtualWasmPath: "scramjet.wasm.js",
          codec: {
            encode: (value) => value ? encodeURIComponent(value) : value,
            decode: (value) => value ? decodeURIComponent(value) : value,
          },
        },
        scramjetConfig,
      });
      await withTimeout(instance.wait(), 20000, "Scramjet Controller");
      return { instance, client };
    } catch (error) {
      try { client?.destroy?.(); } catch (_) {}
      try { client?.close?.(); } catch (_) {}
      throw error;
    }
  }

  async function switchTransport(kind) {
    if (!controller || transportName === kind) return true;
    try {
      const next = await getTransport(kind);
      if (typeof controller.setTransport !== "function") return false;
      const old = transport;
      controller.setTransport(next);
      transport = next;
      transportName = kind;
      try { old?.destroy?.(); } catch (_) {}
      try { old?.close?.(); } catch (_) {}
      return true;
    } catch (e) {
      console.warn("[X] transport switch failed", kind, e);
      return false;
    }
  }

  const isOurSw = (c) => Boolean(c && String(c.scriptURL || "").includes("/x/sw.js"));

  async function waitForWorkerControl(reg) {
    if (isOurSw(navigator.serviceWorker.controller)) {
      try { sessionStorage.removeItem(SW_GUARD); } catch (_) {}
      return;
    }
    try { reg?.active?.postMessage("claim"); } catch (_) {}
    const pendingSw = reg?.installing || reg?.waiting;
    if (pendingSw) {
      await new Promise((resolve) => {
        let done = false;
        const finish = () => {
          if (done) return;
          done = true;
          clearTimeout(t);
          navigator.serviceWorker.removeEventListener("controllerchange", finish);
          resolve();
        };
        navigator.serviceWorker.addEventListener("controllerchange", finish);
        pendingSw.addEventListener("statechange", () => {
          if (pendingSw.state === "activated") {
            try { pendingSw.postMessage("claim"); } catch (_) {}
            if (isOurSw(navigator.serviceWorker.controller)) finish();
          } else if (pendingSw.state === "redundant") {
            finish();
          }
        });
        const t = setTimeout(finish, 3500);
      });
    }
    if (isOurSw(navigator.serviceWorker.controller)) {
      try { sessionStorage.removeItem(SW_GUARD); } catch (_) {}
      return;
    }
    try { reg?.active?.postMessage("claim"); } catch (_) {}
    let settled = false;
    let timer = 0;
    let onChange = null;
    const waitForChange = new Promise(resolve => {
      onChange = () => {
        if (settled) return;
        settled = true;
        clearTimeout(timer);
        navigator.serviceWorker.removeEventListener("controllerchange", onChange);
        resolve();
      };
      navigator.serviceWorker.addEventListener("controllerchange", onChange);
      timer = setTimeout(() => {
        if (settled) return;
        settled = true;
        navigator.serviceWorker.removeEventListener("controllerchange", onChange);
        resolve();
      }, CONTROL_WAIT);
    });
    await waitForChange;
    if (isOurSw(navigator.serviceWorker.controller)) {
      try { sessionStorage.removeItem(SW_GUARD); } catch (_) {}
      return;
    }
    let reloaded = false;
    try { reloaded = sessionStorage.getItem(SW_GUARD) === "1"; } catch (_) {}
    if (!reloaded) {
      try { sessionStorage.setItem(SW_GUARD, "1"); } catch (_) {}
      location.reload();
      throw new Error("Service Worker control reload scheduled");
    }
    throw new Error("Service Worker did not take control");
  }

  async function recover(reason) {
    if (!frame || recoveryTimer) return;
    const snap = currentDocumentHealthy();
    if (snap.healthy) {
      showHealthy();
      return;
    }
    if (recovery >= MAX_RECOVERY) {
      cover.classList.remove("hidden");
      cover.textContent = "Xを安定して読み込めませんでした。ページを再読み込みしてください。";
      fail("自動復旧を終了 (" + reason + ")", reason);
      notify("Scramjet/X側で復旧できない状態です。手動再読み込みで再試行できます。", 12000);
      return;
    }

    recovery += 1;
    const attempt = recovery;
    clearTimeout(healthTimer);
    navigationToken += 1;
    const recoveryToken = navigationToken;
    cover.classList.remove("hidden");
    cover.textContent = "Xを復旧中… (" + attempt + "/" + MAX_RECOVERY + ")";

    recoveryTimer = setTimeout(async () => {
      recoveryTimer = 0;
      try {
        try { controller?.setupMessagePort?.(); } catch (_) {}
        if (attempt === 2 && transportName === "hybrid") await switchTransport("libcurl");
        else if (attempt === 3) await switchTransport("hybrid");
        const target = readFrameTarget() || lastUrl || HOME;
        lastUrl = target;
        remember(target);
        frame.go(target);
        armHealthCheck(recoveryToken, HEALTH_DELAY);
      } catch (e) {
        console.warn("[X] recovery failed", reason, e);
      }
    }, attempt === 1 ? 1000 : attempt === 2 ? 1500 : 2000);
  }

  function startFrameMonitor() {
    clearInterval(pollTimer);
    pollTimer = setInterval(() => {
      if (!ready || !frame) return;
      const snap = currentDocumentHealthy();
      if (snap.healthy) {
        const target = readFrameTarget();
        if (!cover.classList.contains("hidden")) {
          showHealthy(target);
        } else {
          if (target && target !== lastUrl) observeUrl(target);
          ensureXExperience();
          if (snap.title && snap.title !== lastTitle) {
            lastTitle = snap.title;
          }
        }
      }
    }, 650);
  }

  function bindFrame() {
    frameEl.addEventListener("load", () => {
      const token = navigationToken;
      const snap = currentDocumentHealthy();
      if (snap.healthy) {
        showHealthy();
      } else {
        setTimeout(() => {
          const s2 = currentDocumentHealthy();
          if (s2.healthy) showHealthy();
        }, 1000);
        armHealthCheck(token, 12000);
      }
    });
    frameEl.addEventListener("error", () => {
      recover("iframe-error");
    });
    startFrameMonitor();
  }

  async function navigate(raw) {
    if (!frame) throw new Error("frame not ready");
    const target = normalize(raw);
    navigationToken += 1;
    recovery = 0;
    lastUrl = target;
    remember(target);
    cover.classList.remove("hidden");
    cover.textContent = "Xを読み込んでいます…";
    clearTimeout(healthTimer);
    frame.go(target);
    armHealthCheck(navigationToken, HEALTH_DELAY);
  }

  function keepalive() {
    clearInterval(keepaliveTimer);
    const ping = () => {
      try { navigator.serviceWorker.controller?.postMessage("keepalive"); } catch (_) {}
    };
    ping();
    keepaliveTimer = setInterval(ping, 15000);
  }

  async function boot() {
    try {
      if (localStorage.getItem("x:rev") !== "__RUNTIME_REV__") {
        localStorage.setItem("x:rev", "__RUNTIME_REV__");
        if (typeof caches !== "undefined") {
          const keys = await caches.keys();
          await Promise.all(keys.filter(k => k.startsWith("x-") && k !== STATIC_CACHE_NAME && k !== MEDIA_CACHE_NAME).map(k => caches.delete(k)));
        }
      }
    } catch (_) {}
    if (!("serviceWorker" in navigator)) throw new Error("Service Worker unavailable");
    if (isOurSw(navigator.serviceWorker.controller) && String(navigator.serviceWorker.controller?.scriptURL || "").includes("__RUNTIME_REV__")) {
      try { sessionStorage.removeItem(SW_GUARD); } catch (_) {}
      navigator.serviceWorker.getRegistration(SW_SCOPE).then((r) => { if (r) registration = r; }).catch(() => {});
    } else {
      registration = await withTimeout(
        navigator.serviceWorker.register(SW, { scope: SW_SCOPE, updateViaCache: "none", type: "classic" }),
        4500,
        "SW register"
      ).catch(async () => await navigator.serviceWorker.getRegistration(SW_SCOPE));
      await waitForWorkerControl(registration);
    }
    navigator.serviceWorker.addEventListener("controllerchange", () => {
      try { controller?.setupMessagePort?.(); } catch (_) {}
    });
    keepalive();
    let created;
    try {
      created = await createController("hybrid");
      transportName = "hybrid";
    } catch (_) {
      try {
        created = await createController("libcurl");
        transportName = "libcurl";
      } catch (e) {
        created = await createController("epoxy");
        transportName = "epoxy";
      }
    }

    controller = created.instance;
    window.__x_controller = controller;
    transport = created.client;
    frame = controller.createFrame(frameEl, { plugins: buildPlugins() });
    bindFrame();
    ready = true;

    const stored = restore();
    await navigate(stored);
  }

  window.addEventListener("online", () => {
    if (!ready || !frame) return;
    try { frame.reload(); } catch (_) {}
    armHealthCheck(++navigationToken, HEALTH_DELAY);
  });

  window.addEventListener("beforeunload", () => {
    try { controller?.persistCookies?.(); } catch (_) {}
    clearInterval(keepaliveTimer);
    clearInterval(pollTimer);
  });

  boot().catch((error) => {
    fail("boot failed", error);
    console.error("[X] boot failed", error);
    cover.classList.remove("hidden");
    cover.textContent = "Xを起動できませんでした。ページを再読み込みしてください。";
    notify("Service Worker / Scramjet / Wispの初期化に失敗しました。ページを再読み込みしてください。", 12000);
  });

  document.addEventListener("visibilitychange", () => {
    if (document.visibilityState === "hidden") {
      try { controller?.persistCookies?.(); } catch (error) { console.warn("[X] cookie persist", error); }
    } else if (document.visibilityState === "visible") {
      if (ready && frame) armHealthCheck(navigationToken, 8000);
    }
  });
})();
</script>
</body>
</html>"""


def _shell_html(initial_target: str) -> str:
    return (
        _SHELL_HTML_TEMPLATE.replace("__HOME_JS__", _js_literal(X_HOME))
        .replace("__LOGIN_JS__", _js_literal(GOOGLE_LOGIN))
        .replace("__INITIAL_JS__", _js_literal(initial_target))
        .replace("__WISP_OVERRIDE_JS__", _js_literal(SCRAMJET_WISP_URL))
        .replace("__RUNTIME_REV__", RUNTIME_REV)
        .replace("__UTILS_VERSION__", UTILS_VERSION)
        .replace("__LIBCURL_VERSION__", LIBCURL_VERSION)
        .replace("__EPOXY_VERSION__", EPOXY_VERSION)
    )


@router.get("/x", include_in_schema=False)
async def x_redirect():
    return RedirectResponse("/x/", status_code=307)


@router.get("/x/", response_class=HTMLResponse, include_in_schema=False)
async def x_home(q: str = ""):
    target = _target_from_input(q)
    response = HTMLResponse(_shell_html(target))
    response.headers["Cache-Control"] = "no-store, no-cache, must-revalidate"
    response.headers["Pragma"] = "no-cache"
    response.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["Content-Security-Policy"] = (
        "default-src 'self' data: blob:; "
        "base-uri 'self'; object-src 'none'; form-action 'self'; "
        "script-src 'self' 'unsafe-inline' 'unsafe-eval' 'wasm-unsafe-eval' data: blob:; "
        "style-src 'self' 'unsafe-inline' data: blob:; "
        "img-src 'self' data: blob: https:; font-src 'self' data: blob: https:; "
        "connect-src 'self' data: blob: ws: wss: https:; "
        "frame-src 'self' data: blob: https:; "
        "worker-src 'self' data: blob:; "
        "media-src 'self' data: blob: https:; "
        "child-src 'self' data: blob: https:; "
        "frame-ancestors 'self'"
    )
    return response


@router.get("/", include_in_schema=False)
async def root_redirect():
    return RedirectResponse("/x/", status_code=307)


@router.get("/healthz", include_in_schema=False)
async def healthz():
    return {"ok": True, "service": SERVICE_NAME, "scramjet": SCRAMJET_VERSION}


@router.get("/x/health", include_in_schema=False)
async def x_health():
    return {
        "ok": True,
        "service": SERVICE_NAME,
        "router_path": SERVICE_PATH,
        "scramjet": SCRAMJET_VERSION,
        "controller": CONTROLLER_VERSION,
        "utils": UTILS_VERSION,
        "libcurl": LIBCURL_VERSION,
        "epoxy": EPOXY_VERSION,
        "service_worker": "/x/sw.js",
        "wisp": SCRAMJET_WISP_URL or "/wisp-x/",
        "wisp_mode": "official-override" if SCRAMJET_WISP_URL else "builtin",
        "virtual_prefix": "/x/~/sj/",
        "transports": ["hybrid", "libcurl", "epoxy"],
        "features": [
            "search",
            "handle-navigation",
            "google-login-gsi-popup-and-fedcm-bypass",
            "apple-sso-ready",
            "back",
            "forward",
            "reload",
            "spa-url-watch",
            "escaped-link-capture",
            "cookie-persistence",
            "cross-popup-cookie-sync",
            "cache-storage-isolation",
            "bounded-auto-recovery",
            "visibility-recovery",
            "wisp-stream-packet-buffer",
            "webkit-stream-transfer-compat",
            "webkit-sw-post-body-compat",
            "http2-chrome-tls-relay",
            "streaming-video-media-relay",
        ],
    }


app = FastAPI()
app.include_router(router)

if __name__ == "__main__":
    import uvicorn

    uvicorn.run(app, host="0.0.0.0", port=int(os.getenv("PORT", "8000")))
