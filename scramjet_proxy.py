from __future__ import annotations

"""Generic, Docker-free Scramjet proxy host.

The UI and Wisp relay are served by FastAPI. Pinned Scramjet browser assets are served under /scramjet/ from public package
CDNs; the Wisp v2 TCP relay retains the attached implementation limits.
"""

import asyncio
import contextlib
import ipaddress
import json
import logging
import os
import socket
import struct
from urllib.parse import quote, urljoin, urlsplit

import httpx
from curl_cffi import CurlOpt
from curl_cffi.requests import AsyncSession as CurlAsyncSession
from fastapi import APIRouter, FastAPI, Request, WebSocket, WebSocketDisconnect
from fastapi.responses import HTMLResponse, Response

LOG = logging.getLogger("scramjet")
SCRAMJET_VERSION = "2.0.67-alpha.2"
CONTROLLER_VERSION = "0.0.14"
UTILS_VERSION = "0.0.3"
LIBCURL_VERSION = "2.0.5"
EPOXY_VERSION = "3.0.1"
BARE_TRANSPORT_VERSION = "1.0.0"
BARE_SERVER_URL = os.getenv("BARE_SERVER_URL", "").strip()
WISP_BUFFER = 2048
WISP_REPLENISH = 1024
WISP_MAX_STREAMS = 128
WISP_CONNECT_TIMEOUT = 12.0
WISP_IDLE_TIMEOUT = 900.0

ASSET_URLS: dict[str, tuple[str, ...]] = {
    "scramjet.js": (
        f"https://cdn.jsdelivr.net/npm/@mercuryworkshop/scramjet@{SCRAMJET_VERSION}/dist/scramjet.js",
        f"https://unpkg.com/@mercuryworkshop/scramjet@{SCRAMJET_VERSION}/dist/scramjet.js",
    ),
    "scramjet.wasm": (
        f"https://cdn.jsdelivr.net/npm/@mercuryworkshop/scramjet@{SCRAMJET_VERSION}/dist/scramjet.wasm",
        f"https://unpkg.com/@mercuryworkshop/scramjet@{SCRAMJET_VERSION}/dist/scramjet.wasm",
    ),
    "scramjet-utils.js": (
        f"https://cdn.jsdelivr.net/npm/@mercuryworkshop/scramjet-utils@{UTILS_VERSION}/dist/scramjet-utils.js",
        f"https://unpkg.com/@mercuryworkshop/scramjet-utils@{UTILS_VERSION}/dist/scramjet-utils.js",
    ),
    "controller.api.js": (
        f"https://cdn.jsdelivr.net/npm/@mercuryworkshop/scramjet-controller@{CONTROLLER_VERSION}/dist/controller.api.js",
        f"https://unpkg.com/@mercuryworkshop/scramjet-controller@{CONTROLLER_VERSION}/dist/controller.api.js",
    ),
    "controller.inject.js": (
        f"https://cdn.jsdelivr.net/npm/@mercuryworkshop/scramjet-controller@{CONTROLLER_VERSION}/dist/controller.inject.js",
        f"https://unpkg.com/@mercuryworkshop/scramjet-controller@{CONTROLLER_VERSION}/dist/controller.inject.js",
    ),
    "controller.sw.js": (
        f"https://cdn.jsdelivr.net/npm/@mercuryworkshop/scramjet-controller@{CONTROLLER_VERSION}/dist/controller.sw.js",
        f"https://unpkg.com/@mercuryworkshop/scramjet-controller@{CONTROLLER_VERSION}/dist/controller.sw.js",
    ),
    "epoxy-client.js": (
        f"https://cdn.jsdelivr.net/npm/@mercuryworkshop/epoxy-transport@{EPOXY_VERSION}/dist/index.js",
        f"https://unpkg.com/@mercuryworkshop/epoxy-transport@{EPOXY_VERSION}/dist/index.js",
    ),
}
TRANSPORT_ASSET_URLS = {
    "libcurl": (
        f"https://cdn.jsdelivr.net/npm/@mercuryworkshop/libcurl-transport@{LIBCURL_VERSION}/dist/",
        f"https://unpkg.com/@mercuryworkshop/libcurl-transport@{LIBCURL_VERSION}/dist/",
    ),
    "epoxy": (
        f"https://cdn.jsdelivr.net/npm/@mercuryworkshop/epoxy-transport@{EPOXY_VERSION}/dist/",
        f"https://unpkg.com/@mercuryworkshop/epoxy-transport@{EPOXY_VERSION}/dist/",
    ),
    "bare": (
        f"https://cdn.jsdelivr.net/npm/@mercuryworkshop/bare-transport@{BARE_TRANSPORT_VERSION}/dist/",
        f"https://unpkg.com/@mercuryworkshop/bare-transport@{BARE_TRANSPORT_VERSION}/dist/",
    ),
}
_asset_cache: dict[str, bytes] = {}
_asset_locks: dict[str, asyncio.Lock] = {}
_http: httpx.AsyncClient | None = None
RELAY_MAX_FRAME = 16 * 1024 * 1024
RELAY_MAX_RESPONSE = 12 * 1024 * 1024
RELAY_MAX_REDIRECTS = 8
RELAY_METHODS = {"GET", "HEAD", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"}
RELAY_DROP_REQUEST_HEADERS = {
    "host", "connection", "keep-alive", "proxy-connection", "transfer-encoding",
    "upgrade", "content-length", "accept-encoding", "proxy-authorization",
}
RELAY_DROP_RESPONSE_HEADERS = {
    "content-encoding", "transfer-encoding", "content-length", "connection",
    "keep-alive", "alt-svc", "strict-transport-security", "content-security-policy",
    "content-security-policy-report-only", "x-frame-options", "cross-origin-opener-policy",
    "cross-origin-embedder-policy", "cross-origin-resource-policy",
}

async def _client() -> httpx.AsyncClient:
    global _http
    if _http is None:
        _http = httpx.AsyncClient(
            timeout=httpx.Timeout(30.0, connect=12.0),
            follow_redirects=True,
            headers={"User-Agent": "Scramjet-Python-Host/1.0"},
        )
    return _http


async def _validate_relay_url(raw_url: str):
    parsed = urlsplit(raw_url)
    if parsed.scheme.lower() not in {"http", "https"} or not parsed.hostname or parsed.username or parsed.password:
        raise ValueError("Only credential-free HTTP/HTTPS URLs are supported")
    try:
        port = parsed.port or (443 if parsed.scheme.lower() == "https" else 80)
    except ValueError as exc:
        raise ValueError("Invalid destination port") from exc
    if port not in {80, 443}:
        raise PermissionError("Only destination ports 80 and 443 are allowed by HTTP relay")
    host = parsed.hostname.rstrip(".").lower()
    if not host or host in {"localhost", "localhost.localdomain"} or host.endswith((".localhost", ".local", ".internal")):
        raise PermissionError("Non-public destination is blocked")
    try:
        addresses = [ipaddress.ip_address(host)]
    except ValueError:
        if "." not in host:
            raise PermissionError("Single-label destinations are blocked")
        loop = asyncio.get_running_loop()
        try:
            records = await loop.run_in_executor(
                None, lambda: socket.getaddrinfo(host, port, 0, socket.SOCK_STREAM)
            )
        except Exception as exc:
            raise PermissionError("Destination DNS resolution failed") from exc
        addresses = []
        for record in records:
            try:
                address = ipaddress.ip_address(record[4][0])
                if address not in addresses:
                    addresses.append(address)
            except ValueError:
                continue
    if not addresses or any(not address.is_global for address in addresses):
        raise PermissionError("Destination must resolve exclusively to public/global IP addresses")
    return parsed, [str(address) for address in addresses], port


async def _read_limited_request_body(request: Request, limit: int) -> bytes:
    length = request.headers.get("content-length")
    if length:
        try:
            if int(length) > limit:
                raise OverflowError
        except ValueError as exc:
            raise ValueError("Invalid Content-Length") from exc
        except OverflowError as exc:
            raise OverflowError("Relay request exceeds size limit") from exc
    chunks = bytearray()
    async for chunk in request.stream():
        chunks.extend(chunk)
        if len(chunks) > limit:
            raise OverflowError("Relay request exceeds size limit")
    return bytes(chunks)


async def _relay_upstream(url: str, method: str, body: bytes, headers: dict[str, str]):
    current_url, current_method, current_body = url, method, body
    current_headers = dict(headers)
    client = CurlAsyncSession(max_clients=1, timeout=30.0, trust_env=False)
    try:
        for hop in range(RELAY_MAX_REDIRECTS + 1):
            parsed, addresses, port = await _validate_relay_url(current_url)
            try:
                ipaddress.ip_address(parsed.hostname or "")
                client.curl_options = {}
            except ValueError:
                # CURLOPT_RESOLVE pins libcurl to the IP that passed the public-IP check.
                pinned_ip = addresses[0]
                resolve_address = f"[{pinned_ip}]" if ":" in pinned_ip else pinned_ip
                client.curl_options = {CurlOpt.RESOLVE: [f"{parsed.hostname}:{port}:{resolve_address}"]}
            upstream = await client.request(
                current_method,
                current_url,
                headers=current_headers,
                data=None if current_method in {"GET", "HEAD"} else current_body,
                timeout=(12.0, 30.0),
                allow_redirects=False,
                stream=True,
                impersonate="chrome",
            )
            location = upstream.headers.get("location")
            if upstream.status_code in {301, 302, 303, 307, 308} and location:
                if hop >= RELAY_MAX_REDIRECTS:
                    await upstream.aclose()
                    raise RuntimeError("Too many redirects")
                next_url = urljoin(current_url, location)
                next_host = (urlsplit(next_url).hostname or "").lower()
                await upstream.aclose()
                if next_host != (parsed.hostname or "").lower():
                    current_headers.pop("authorization", None)
                    current_headers.pop("cookie", None)
                    current_headers.pop("proxy-authorization", None)
                if upstream.status_code == 303 or (upstream.status_code in {301, 302} and current_method == "POST"):
                    current_method, current_body = "GET", b""
                    current_headers.pop("content-type", None)
                current_url = next_url
                continue
            declared_length = upstream.headers.get("content-length")
            if declared_length:
                try:
                    if int(declared_length) > RELAY_MAX_RESPONSE:
                        await upstream.aclose()
                        raise OverflowError("Upstream response exceeds relay size limit")
                except ValueError:
                    pass
            response_body = bytearray()
            try:
                async for chunk in upstream.aiter_content(chunk_size=64 * 1024):
                    if not chunk:
                        continue
                    response_body.extend(chunk)
                    if len(response_body) > RELAY_MAX_RESPONSE:
                        raise OverflowError("Upstream response exceeds relay size limit")
            finally:
                await upstream.aclose()
            response_headers = [
                [key, value]
                for key, value in upstream.headers.multi_items()
                if key.lower() not in RELAY_DROP_RESPONSE_HEADERS
            ]
            metadata = {
                "status": upstream.status_code,
                "statusText": getattr(upstream, "reason", "") or "OK",
                "headers": response_headers,
                "responseUrl": str(upstream.url),
            }
            meta_bytes = json.dumps(metadata, ensure_ascii=False).encode("utf-8")
            return struct.pack(">I", len(meta_bytes)) + meta_bytes + bytes(response_body)
        raise RuntimeError("Too many redirects")
    finally:
        await client.close()


def _asset_type(name: str) -> str:
    lower = name.lower()
    if lower.endswith(".wasm"):
        return "application/wasm"
    if lower.endswith((".js", ".mjs")):
        return "application/javascript"
    if lower.endswith(".map"):
        return "application/json"
    return "application/octet-stream"


async def _fetch_asset(key: str, urls: tuple[str, ...]) -> Response:
    if key in _asset_cache:
        return Response(_asset_cache[key], media_type=_asset_type(key), headers={"Cache-Control": "public, max-age=86400, immutable"})
    lock = _asset_locks.setdefault(key, asyncio.Lock())
    async with lock:
        if key in _asset_cache:
            return Response(_asset_cache[key], media_type=_asset_type(key), headers={"Cache-Control": "public, max-age=86400, immutable"})
        client = await _client()
        for url in urls:
            try:
                upstream = await client.get(url)
                upstream.raise_for_status()
                body = upstream.content
                if not body or (key.endswith(".js") and b"<!doctype html" in body[:1024].lower()):
                    continue
                _asset_cache[key] = body
                return Response(body, media_type=_asset_type(key), headers={"Cache-Control": "public, max-age=86400, immutable"})
            except Exception as exc:
                LOG.warning("Asset fetch failed (%s): %s", key, exc)
        return Response(f"Could not fetch pinned Scramjet asset: {key}", status_code=502, media_type="text/plain", headers={"Cache-Control": "no-store"})


SHELL_HTML = r'''<!doctype html>
<html lang="ja"><head>
<meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<meta name="color-scheme" content="dark"><meta name="referrer" content="no-referrer">
<title>Scramjet</title>
<style>
:root{color-scheme:dark;background:#090b10;color:#edf0f7;font-family:system-ui,-apple-system,"Segoe UI",sans-serif}*{box-sizing:border-box}html,body{width:100%;height:100%;margin:0;overflow:hidden}main{height:100%;display:grid;grid-template-rows:auto minmax(0,1fr) auto;background:radial-gradient(ellipse at 50% -40%,#1b2940,#0b0e14 58%,#090b10)}header{display:flex;align-items:center;gap:16px;padding:12px 18px;border-bottom:1px solid #252b37;background:#0c0f16}.brand{white-space:nowrap;font-size:15px;font-weight:700}.mark{display:inline-grid;place-items:center;width:28px;height:28px;margin-right:8px;border-radius:8px;background:#5865ef}form{display:flex;gap:7px;max-width:920px;width:100%;margin:auto}input{min-width:0;flex:1;height:38px;padding:0 12px;border:1px solid #353d4d;border-radius:9px;background:#141923;color:#f5f6fa;font-size:14px;outline:none}input:focus{border-color:#727fff}button{padding:0 16px;border:1px solid #6874ff;border-radius:9px;background:#5662f0;color:white;font-weight:650;cursor:pointer}button:hover{background:#6974ff}#status{min-width:72px;color:#a6afbe;font-size:12px;white-space:nowrap}.viewport{min-height:0;padding:12px}.viewport iframe{width:100%;height:100%;border:1px solid #262d3a;border-radius:10px;background:white}footer{padding:8px 16px;color:#7f8999;font-size:11px;border-top:1px solid #202530}.err{color:#ff8793!important}@media(max-width:650px){header{gap:8px;padding:9px}.brand{font-size:13px}form{gap:5px}input{font-size:12px;padding:0 8px}button{padding:0 10px}#status{position:absolute;right:12px;top:15px}.viewport{padding:6px}}
</style></head><body>
<main><header><div class="brand"><span class="mark">S</span>Scramjet</div><form id="nav"><input id="url" type="text" autocomplete="off" autocapitalize="off" spellcheck="false" placeholder="https://example.com"><button type="submit">開く</button></form><button id="open-tab" type="button">別タブで開く</button><select id="transport" aria-label="通信方式"><option value="bare" selected>Bare Server</option><option value="httprelay">HTTP relay only (HTTP(S) only)</option><option value="libcurl">Libcurl (Wisp)</option><option value="epoxy">Epoxy (Wisp)</option></select><div id="status">起動中</div></header>
<section class="viewport"><div id="welcome"><div><h1>Hello, world!</h1><p>URLを入力して、通信方式を選んでください。</p></div></div><iframe id="browser" title="プロキシ表示" referrerpolicy="no-referrer" allow="autoplay; clipboard-read; clipboard-write; fullscreen; encrypted-media; picture-in-picture" hidden></iframe></section>
<footer>URL履歴は保存しません。この画面では閲覧履歴一覧・永続ストレージを使用しません。</footer></main>
<style>#welcome[hidden],#browser[hidden]{display:none!important}#open-tab{white-space:nowrap}#transport{height:38px;padding:0 9px;border:1px solid #353d4d;border-radius:9px;background:#141923;color:#f5f6fa;font-size:13px}.viewport{position:relative}#welcome{height:100%;display:grid;place-items:center;text-align:center;padding:24px;border:1px solid #262d3a;border-radius:10px;background:#0c0f16;color:#edf0f7}#welcome h1{margin:0 0 8px;font-size:clamp(24px,5vw,40px)}#welcome p{margin:0;color:#a6afbe;font-size:14px}@media(max-width:650px){main{grid-template-columns:minmax(0,1fr)}#status{display:none}header{display:grid;grid-template-columns:minmax(0,1fr) auto;grid-template-areas:"brand transport" "nav open";min-width:0;gap:8px;padding:9px}.brand{grid-area:brand;flex:0 0 auto;font-size:13px}#transport{grid-area:transport}#nav{grid-area:nav;width:auto;min-width:0;flex:initial;margin:0}#url{width:0}#nav button{padding:0 8px}#open-tab{grid-area:open;padding:0 8px;font-size:11px}}</style>
<script src="/scramjet/scramjet.js"></script><script src="/scramjet/controller.api.js"></script>
<script>
(()=>{
 const BARE_SERVER_URL=__BARE_SERVER_URL_JSON__;
 const $=id=>document.getElementById(id),input=$("url"),frameEl=$("browser"),welcome=$("welcome"),status=$("status"),openTab=$("open-tab"),transportSelect=$("transport");if(!BARE_SERVER_URL)transportSelect.value="httprelay";let controller=null,frame=null,transportClient=null,activeTarget="",activeTransport=transportSelect.value;
	 const setStatus=(text,error=false)=>{status.textContent=text;status.classList.toggle("err",error)};
 function normalize(value){value=String(value||"").trim();if(!value)throw Error("URLを入力してください");if(!/^[a-z][a-z0-9+.-]*:\/\//i.test(value))value="https://"+value;const u=new URL(value);if(!["http:","https:"].includes(u.protocol)||u.username||u.password)throw Error("HTTPまたはHTTPSのURLを入力してください");return u.href}
 async function makeTransport(kind){
  if(kind==="bare"){
   if(!BARE_SERVER_URL)throw Error("Bare Server URL未設定です。BARE_SERVER_URLを設定してください");
   const serverUrl=new URL(BARE_SERVER_URL,location.href);
   if(!["http:","https:"].includes(serverUrl.protocol)||serverUrl.username||serverUrl.password||!serverUrl.pathname.endsWith("/bare/"))throw Error("BARE_SERVER_URLはhttps://ホスト/bare/形式で設定してください");
   if(location.protocol==="https:"&&serverUrl.protocol!=="https:")throw Error("HTTPS画面からはHTTPS Bare Serverが必要です");
   const mod=await import("/scramjet/bare/index.mjs"),BareClient=mod.default||mod.BareClient;
   if(typeof BareClient!=="function")throw Error("Bare transport資材を読み込めません");
   return new BareClient(serverUrl)
  }
  const moduleUrl=kind==="epoxy"?"/scramjet/epoxy/index.mjs":"/scramjet/libcurl/index.mjs";
  const mod=await import(moduleUrl),Transport=kind==="epoxy"?(mod.default||mod.EpoxyTransport||mod.EpoxyClient):(mod.default||mod.LibcurlClient||mod.LibcurlTransport?.LibcurlClient);
  if(typeof Transport!=="function")throw Error(kind+" transport資材を初期化できません");
  return new Transport({wisp:`${location.protocol==="https:"?"wss:":"ws:"}//${location.host}/wisp/`})
 }
 function headerRows(value){if(Array.isArray(value))return value;if(value instanceof Headers)return [...value.entries()];if(value&&typeof value.entries==="function")return [...value.entries()];return Object.entries(value||{})}
 async function bodyBytes(body){if(body==null)return {bytes:new Uint8Array(),contentType:""};if(body instanceof ArrayBuffer)return {bytes:new Uint8Array(body),contentType:""};if(ArrayBuffer.isView(body))return {bytes:new Uint8Array(body.buffer,body.byteOffset,body.byteLength),contentType:""};if(body instanceof URLSearchParams)return {bytes:new TextEncoder().encode(body.toString()),contentType:"application/x-www-form-urlencoded;charset=UTF-8"};if(body instanceof FormData){const req=new Request(location.origin+"/",{method:"POST",body});return {bytes:new Uint8Array(await req.arrayBuffer()),contentType:req.headers.get("content-type")||""}}if(body instanceof Blob)return {bytes:new Uint8Array(await body.arrayBuffer()),contentType:body.type||""};if(body instanceof ReadableStream)return {bytes:new Uint8Array(await new Response(body).arrayBuffer()),contentType:""};if(typeof body==="string")return {bytes:new TextEncoder().encode(body),contentType:""};throw Error("Unsupported request body for HTTP relay")}
 // Implements the ProxyTransport contract expected by Scramjet 2: init, ready, request, and connect.
 class RelayTransport{
  constructor(kind){this.kind=kind;this.client=null;this.clientPromise=null;this.ready=false}
  async init(){if(this.kind!=="httprelay")await this.ensureClient();this.ready=true}
  async ensureClient(){if(this.client)return this.client;if(this.clientPromise)return this.clientPromise;this.clientPromise=(async()=>{const client=await makeTransport(this.kind);if(typeof client.init==="function")await client.init();this.client=client;return client})().finally(()=>{this.clientPromise=null});return this.clientPromise}
  async request(remote,method,body,headers,signal){const url=remote instanceof URL?remote.href:String(remote||""),verb=String(method||"GET").toUpperCase(),payload=await bodyBytes(body),bytes=(verb==="GET"||verb==="HEAD")?new Uint8Array():payload.bytes,rows=headerRows(headers).map(([k,v])=>[String(k),String(v)]);if(payload.contentType&&!rows.some(([k])=>k.toLowerCase()==="content-type"))rows.push(["content-type",payload.contentType]);const metaBytes=new TextEncoder().encode(JSON.stringify({url,method:verb,headers:rows})),frame=new Uint8Array(4+metaBytes.byteLength+bytes.byteLength);new DataView(frame.buffer).setUint32(0,metaBytes.byteLength,false);frame.set(metaBytes,4);frame.set(bytes,4+metaBytes.byteLength);try{const response=await fetch("/http-relay",{method:"POST",credentials:"omit",cache:"no-store",headers:{"content-type":"application/octet-stream"},body:frame,signal});if(!response.ok){const error=Error("HTTP relay returned "+response.status);error.noFallback=[400,413].includes(response.status);throw error}const raw=await response.arrayBuffer();if(raw.byteLength<4)throw Error("HTTP relay response is truncated");const view=new DataView(raw),metaLength=view.getUint32(0,false);if(metaLength>raw.byteLength-4)throw Error("HTTP relay response metadata is invalid");const meta=JSON.parse(new TextDecoder().decode(new Uint8Array(raw,4,metaLength))),responseBody=raw.slice(4+metaLength),responseHeaders=Array.isArray(meta.headers)?meta.headers:[],cookies=responseHeaders.filter(([k])=>String(k).toLowerCase()==="set-cookie").map(([,cookie])=>({url:meta.responseUrl||url,cookie:String(cookie)}));if(cookies.length&&controller){try{controller.applyCookieSyncEntries?.(cookies);await controller.persistCookies?.();await controller.propagateCookieSync?.(cookies,{})}catch(_){}}return {body:responseBody,headers:responseHeaders,status:Number(meta.status||200),statusText:String(meta.statusText||"OK")}}catch(error){if(error.noFallback||signal?.aborted||this.kind==="httprelay")throw error;const client=await this.ensureClient(),fallbackBody=(verb==="GET"||verb==="HEAD")?null:bytes.buffer.slice(bytes.byteOffset,bytes.byteOffset+bytes.byteLength);return await client.request(remote instanceof URL?remote:new URL(url),verb,fallbackBody,rows,signal)}}
  connect(url,protocols,requestHeaders,onopen,onmessage,onclose,onerror){try{if(this.kind==="httprelay")throw Error("HTTP relay only mode supports HTTP/HTTPS, not WebSocket");if(!this.client)throw Error("transport未初期化です");return this.client.connect(url instanceof URL?url:new URL(String(url)),protocols||[],requestHeaders,onopen,onmessage,onclose,onerror)}catch(error){try{onerror?.(error instanceof Error?error.message:String(error))}catch(_){}try{onclose?.(1006,"Bare transport connection failed")}catch(_){}return [()=>{},()=>{}]}}
  destroy(){this.ready=false;try{this.client?.destroy?.()}catch(_){}}
  close(){try{this.client?.close?.()}catch(_){}}
 }
 async function boot(){try{
  if(!( "serviceWorker" in navigator))throw Error("このブラウザはService Workerに対応していません");
  const registration=await navigator.serviceWorker.register("/sw.js",{scope:"/"});await navigator.serviceWorker.ready;let worker=navigator.serviceWorker.controller||registration.active;
  if(!worker){await new Promise((resolve,reject)=>{const timer=setTimeout(()=>reject(Error("Service Workerの起動待ちがタイムアウトしました")),10000);navigator.serviceWorker.addEventListener("controllerchange",()=>{clearTimeout(timer);resolve()},{once:true})});worker=navigator.serviceWorker.controller||registration.active}
  if(!worker)throw Error("Service Workerを取得できませんでした");
  const Controller=globalThis.$scramjetController?.Controller;
  if(typeof Controller!=="function")throw Error("Scramjet Controller資材を初期化できません");
  transportClient=new RelayTransport(transportSelect.value);await transportClient.init();activeTransport=transportSelect.value;
  controller=new Controller({serviceworker:worker,transport:transportClient,config:{prefix:"/~/sj/",scramjetPath:"/scramjet/scramjet.js",injectPath:"/scramjet/controller.inject.js",wasmPath:"/scramjet/scramjet.wasm",virtualWasmPath:"scramjet.wasm.js",codec:{encode:v=>v?encodeURIComponent(v):v,decode:v=>v?decodeURIComponent(v):v}},scramjetConfig:{flags:{...(globalThis.$scramjet?.defaultConfig?.flags||{}),allowInvalidJs:true,allowFailedIntercepts:true,encapsulateWorkers:true}}});
  await controller.wait();frame=controller.createFrame(frameEl);setStatus("接続可能");
 }catch(e){console.error(e);setStatus(e instanceof Error?e.message:String(e),true)}}
 function prepareNavigation(){if(!frame)throw Error("初期化中です");const target=normalize(input.value);input.value=target;frameEl.hidden=false;welcome.hidden=true;frame.go(target);activeTarget=target;return target}
 function navigate(){try{prepareNavigation();setStatus("表示中")}catch(e){setStatus(e instanceof Error?e.message:String(e),true)}}
 $("nav").addEventListener("submit",e=>{e.preventDefault();navigate()});
 transportSelect.addEventListener("change",async()=>{if(!controller)return;transportSelect.disabled=true;setStatus("通信方式切替中…");try{const next=new RelayTransport(transportSelect.value);await next.init();if(typeof controller.setTransport!=="function")throw Error("このControllerではtransportを切り替えできません");const previous=transportClient;controller.setTransport(next);transportClient=next;activeTransport=transportSelect.value;try{previous?.destroy?.();previous?.close?.()}catch(_){}if(activeTarget){frame.go(activeTarget);setStatus("表示中")}else setStatus("接続可能")}catch(e){transportSelect.value=activeTransport;setStatus(e instanceof Error?e.message:String(e),true)}finally{transportSelect.disabled=false}});
 openTab.addEventListener("click",()=>{try{prepareNavigation();const proxyUrl=new URL(frameEl.src,location.href);if(proxyUrl.origin!==location.origin||!proxyUrl.pathname.startsWith("/~/sj/"))throw Error("Scramjet URLを生成できませんでした");const tab=window.open(proxyUrl.href,"_blank");if(!tab)throw Error("新しいタブがブロックされました。Safariのポップアップ設定を確認してください");try{tab.opener=null}catch{}setStatus("新しいタブで開きました")}catch(e){setStatus(e instanceof Error?e.message:String(e),true)}});
 // No visited-URL list, local/session storage, or parent-page history entries.
 history.replaceState(null,"",location.pathname);void boot();
})();
</script></body></html>'''

router = APIRouter()
app = FastAPI(title="Scramjet Proxy")


@router.get("/", response_class=HTMLResponse)
async def home() -> HTMLResponse:
    bare_url_json = json.dumps(BARE_SERVER_URL).replace("<", "\\u003c").replace(">", "\\u003e").replace("&", "\\u0026")
    page = SHELL_HTML.replace("__BARE_SERVER_URL_JSON__", bare_url_json)
    return HTMLResponse(page, headers={"Cache-Control": "no-store, no-cache, must-revalidate", "Pragma": "no-cache", "Referrer-Policy": "no-referrer", "X-Content-Type-Options": "nosniff"})


@router.get("/healthz")
async def healthz() -> dict[str, object]:
    return {"ok": True, "scramjet": SCRAMJET_VERSION, "controller": CONTROLLER_VERSION, "libcurl": LIBCURL_VERSION, "epoxy": EPOXY_VERSION, "bare_transport": BARE_TRANSPORT_VERSION, "bare_server_configured": bool(BARE_SERVER_URL), "build": "CDN-pinned; no local compile"}


@router.get("/scramjet/{asset_name}")
async def scramjet_asset(asset_name: str) -> Response:
    sources = ASSET_URLS.get(asset_name)
    return await _fetch_asset(asset_name, sources) if sources else Response(status_code=404)


@router.get("/scramjet/{transport}/{asset_path:path}")
async def scramjet_transport_asset(transport: str, asset_path: str) -> Response:
    bases = TRANSPORT_ASSET_URLS.get(transport)
    if not bases or not asset_path or asset_path.startswith(".") or ".." in asset_path.split("/") or asset_path.startswith("/"):
        return Response(status_code=404)
    safe_path = quote(asset_path, safe="/._-")
    sources = tuple(base + safe_path for base in bases)
    return await _fetch_asset(f"{transport}/{asset_path}", sources)


@router.get("/sw.js")
async def service_worker() -> Response:
    source = 'importScripts("/scramjet/controller.sw.js");\nself.addEventListener("fetch", (event) => { if (self.$scramjetController.shouldRoute(event)) event.respondWith(self.$scramjetController.route(event)); });\n'
    return Response(source, media_type="application/javascript", headers={"Cache-Control": "no-cache", "Service-Worker-Allowed": "/", "X-Content-Type-Options": "nosniff"})


def _wisp_packet(kind: int, stream_id: int, payload: bytes = b"") -> bytes:
    return struct.pack("<BI", kind, stream_id) + payload


def _wisp_info() -> bytes:
    return _wisp_packet(0x05, 0, bytes((2, 1)))


def _wisp_continue(stream_id: int, remaining: int) -> bytes:
    return _wisp_packet(0x03, stream_id, struct.pack("<I", max(1, remaining)))


def _wisp_close(stream_id: int, reason: int) -> bytes:
    return _wisp_packet(0x04, stream_id, bytes((reason & 0xFF,)))


def _wisp_extensions(payload: bytes) -> set[int]:
    extensions: set[int] = set()
    if len(payload) < 2:
        return extensions
    pos = 2
    while pos + 5 <= len(payload):
        extension_id = payload[pos]
        size = struct.unpack_from("<I", payload, pos + 1)[0]
        pos += 5
        if size > len(payload) - pos:
            break
        extensions.add(extension_id)
        pos += size
    return extensions


async def _open_public_tcp(host: str, port: int) -> tuple[asyncio.StreamReader, asyncio.StreamWriter]:
    host = host.strip().rstrip(".").lower()
    if not 1 <= port <= 65535:
        raise PermissionError("invalid destination port")
    loop = asyncio.get_running_loop()
    records = await loop.run_in_executor(None, lambda: socket.getaddrinfo(host, port, 0, socket.SOCK_STREAM))
    records.sort(key=lambda record: 0 if record[0] == socket.AF_INET else 1)
    seen: set[tuple[int, str, int]] = set()
    last_error: Exception | None = None
    for family, _, proto, _, sockaddr in records:
        address, resolved_port = sockaddr[0], sockaddr[1]
        key = (family, address, resolved_port)
        if key in seen:
            continue
        seen.add(key)
        try:
            if not ipaddress.ip_address(address).is_global:
                continue
        except ValueError:
            continue
        try:
            reader, writer = await asyncio.wait_for(asyncio.open_connection(address, resolved_port, family=family, proto=proto), timeout=WISP_CONNECT_TIMEOUT)
            try:
                sock = writer.get_extra_info("socket")
                if sock:
                    sock.setsockopt(socket.SOL_SOCKET, socket.SO_KEEPALIVE, 1)
            except Exception:
                pass
            return reader, writer
        except Exception as exc:
            last_error = exc
    raise last_error or PermissionError("destination did not resolve to a public IP")


async def _handle_wisp(ws: WebSocket) -> None:
    protocols = list(ws.scope.get("subprotocols", []) or [])
    try:
        await ws.accept(subprotocol=protocols[0] if protocols else None)
    except Exception:
        return
    writers: dict[int, asyncio.StreamWriter] = {}
    tasks: dict[int, asyncio.Task] = {}
    pending: dict[int, list[bytes]] = {}
    extensions: set[int] = set()
    alive = True
    v2 = bool(protocols)

    async def send(packet: bytes) -> bool:
        nonlocal alive
        if not alive:
            return False
        try:
            await ws.send_bytes(packet)
            return True
        except Exception:
            alive = False
            return False

    async def close_stream(sid: int, reason: int = 2, notify: bool = True) -> None:
        pending.pop(sid, None)
        writer = writers.pop(sid, None)
        task = tasks.pop(sid, None)
        if task and task is not asyncio.current_task():
            task.cancel()
        if writer:
            writer.close()
            with contextlib.suppress(Exception):
                await writer.wait_closed()
        if notify:
            await send(_wisp_close(sid, reason))

    async def pump(sid: int, reader: asyncio.StreamReader) -> None:
        try:
            while alive:
                data = await asyncio.wait_for(reader.read(64 * 1024), WISP_IDLE_TIMEOUT)
                if not data:
                    await send(_wisp_close(sid, 2))
                    break
                if not await send(_wisp_packet(0x02, sid, data)):
                    break
        except asyncio.CancelledError:
            raise
        except Exception:
            await send(_wisp_close(sid, 0x03))
        finally:
            pending.pop(sid, None)
            writer = writers.pop(sid, None)
            tasks.pop(sid, None)
            if writer:
                writer.close()
                with contextlib.suppress(Exception):
                    await writer.wait_closed()

    try:
        if v2:
            await send(_wisp_info())
            while True:
                message = await ws.receive()
                if message.get("type") == "websocket.disconnect":
                    return
                raw = message.get("bytes") or b""
                if len(raw) < 5:
                    continue
                kind, sid = raw[0], struct.unpack_from("<I", raw, 1)[0]
                payload = raw[5:]
                if sid != 0:
                    await send(_wisp_close(sid, 0x41))
                    continue
                if kind == 0x05:
                    if len(payload) < 2 or payload[0] != 2:
                        await send(_wisp_close(0, 0x04))
                        return
                    extensions = _wisp_extensions(payload)
                    break
                if kind == 0x03:
                    v2 = False
                    break
                if kind == 0x04:
                    return
                await send(_wisp_close(0, 0x04))
                return
        await send(_wisp_continue(0, WISP_BUFFER))
        while True:
            message = await ws.receive()
            if message.get("type") == "websocket.disconnect":
                break
            raw = message.get("bytes") or b""
            if len(raw) < 5:
                continue
            kind, sid = raw[0], struct.unpack_from("<I", raw, 1)[0]
            payload = raw[5:]
            if kind == 0x01:
                if sid == 0 or sid in writers or sid in pending or len(writers) + len(pending) >= WISP_MAX_STREAMS or len(payload) < 3:
                    await send(_wisp_close(sid, 0x41))
                    continue
                stream_type, port = payload[0], struct.unpack_from("<H", payload, 1)[0]
                try:
                    host = payload[3:].decode("utf-8", "strict").strip().rstrip(".").lower()
                except UnicodeDecodeError:
                    await send(_wisp_close(sid, 0x41))
                    continue
                if stream_type != 1 or not host or len(host) > 253 or not 1 <= port <= 65535 or any(ch.isspace() for ch in host):
                    await send(_wisp_close(sid, 0x41))
                    continue
                pending[sid] = []

                async def open_stream(stream_id: int = sid, target_host: str = host, target_port: int = port) -> None:
                    try:
                        reader, writer = await _open_public_tcp(target_host, target_port)
                        buffered = pending.pop(stream_id, None)
                        if buffered is None:
                            writer.close()
                            with contextlib.suppress(Exception):
                                await writer.wait_closed()
                            return
                        writers[stream_id] = writer
                        if v2 and 0x05 in extensions:
                            await send(_wisp_continue(stream_id, WISP_BUFFER))
                        if buffered:
                            for chunk in buffered:
                                writer.write(chunk)
                            await writer.drain()
                            await send(_wisp_continue(stream_id, WISP_REPLENISH))
                        tasks[stream_id] = asyncio.create_task(pump(stream_id, reader))
                    except asyncio.CancelledError:
                        raise
                    except Exception:
                        pending.pop(stream_id, None)
                        await send(_wisp_close(stream_id, 0x03))

                tasks[sid] = asyncio.create_task(open_stream())
            elif kind == 0x02:
                writer = writers.get(sid)
                if writer:
                    try:
                        if payload:
                            writer.write(payload)
                            await writer.drain()
                            await send(_wisp_continue(sid, WISP_REPLENISH))
                    except Exception:
                        await close_stream(sid, 0x03)
                elif sid in pending and payload:
                    pending[sid].append(payload)
            elif kind == 0x04:
                await close_stream(sid, 0x02)
    except (WebSocketDisconnect, asyncio.CancelledError):
        pass
    finally:
        pending.clear()
        for task in list(tasks.values()):
            if task is not asyncio.current_task():
                task.cancel()
        if tasks:
            await asyncio.gather(*tasks.values(), return_exceptions=True)
        for writer in list(writers.values()):
            writer.close()
            with contextlib.suppress(Exception):
                await writer.wait_closed()
        with contextlib.suppress(Exception):
            await ws.close()


@router.post("/http-relay", include_in_schema=False)
async def http_relay(request: Request) -> Response:
    try:
        framed = await _read_limited_request_body(request, RELAY_MAX_FRAME)
        if len(framed) < 4:
            return Response(b"invalid relay frame", status_code=400, headers={"Cache-Control": "no-store"})
        meta_len = struct.unpack(">I", framed[:4])[0]
        if meta_len > 65536 or len(framed) < 4 + meta_len:
            return Response(b"invalid relay metadata", status_code=400, headers={"Cache-Control": "no-store"})
        meta = json.loads(framed[4:4 + meta_len].decode("utf-8"))
        if not isinstance(meta, dict):
            return Response(b"invalid relay metadata", status_code=400, headers={"Cache-Control": "no-store"})
        url = str(meta.get("url") or "").strip()
        method = str(meta.get("method") or "GET").upper().strip()
        if method not in RELAY_METHODS:
            return Response(b"unsupported method", status_code=400, headers={"Cache-Control": "no-store"})
        raw_headers = meta.get("headers") or []
        if isinstance(raw_headers, dict):
            raw_headers = list(raw_headers.items())
        if not isinstance(raw_headers, list) or len(raw_headers) > 200:
            return Response(b"invalid headers", status_code=400, headers={"Cache-Control": "no-store"})
        headers: dict[str, str] = {}
        token_chars = "!#$%&'*+-.^_`|~0123456789abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ"
        for pair in raw_headers:
            if not isinstance(pair, (list, tuple)) or len(pair) < 2:
                continue
            key, value = str(pair[0]).strip(), str(pair[1]).strip()
            lower = key.lower()
            if (not key or not key.isascii() or any(char not in token_chars for char in key)
                    or "\r" in value or "\n" in value or "\x00" in value):
                return Response(b"invalid header value", status_code=400, headers={"Cache-Control": "no-store"})
            if lower in RELAY_DROP_REQUEST_HEADERS or lower.startswith("sec-websocket-") or lower.startswith("proxy-"):
                continue
            headers[lower] = value
        body = framed[4 + meta_len:]
        if method in {"GET", "HEAD"}:
            body = b""
        try:
            packed = await _relay_upstream(url, method, body, headers)
            return Response(packed, media_type="application/octet-stream", headers={
                "Cache-Control": "private, no-store, no-cache, must-revalidate",
                "Pragma": "no-cache",
                "Vary": "*",
                "X-Content-Type-Options": "nosniff",
            })
        except PermissionError:
            return Response(b"blocked destination", status_code=403, headers={"Cache-Control": "no-store"})
        except ValueError:
            return Response(b"invalid destination", status_code=400, headers={"Cache-Control": "no-store"})
        except OverflowError:
            return Response(b"relay size limit exceeded", status_code=413, headers={"Cache-Control": "no-store"})
        except httpx.TimeoutException:
            return Response(b"upstream timeout", status_code=504, headers={"Cache-Control": "no-store"})
        except httpx.RequestError:
            return Response(b"upstream unavailable", status_code=502, headers={"Cache-Control": "no-store"})
        except Exception:
            LOG.warning("HTTP relay failed without logging the target URL")
            return Response(b"relay failed", status_code=502, headers={"Cache-Control": "no-store"})
    except OverflowError:
        return Response(b"relay request too large", status_code=413, headers={"Cache-Control": "no-store"})
    except (ValueError, UnicodeError, json.JSONDecodeError, struct.error):
        return Response(b"invalid relay frame", status_code=400, headers={"Cache-Control": "no-store"})


@router.websocket("/wisp/")
async def wisp(ws: WebSocket) -> None:
    await _handle_wisp(ws)


@app.on_event("shutdown")
async def shutdown() -> None:
    global _http
    if _http is not None:
        await _http.aclose()
        _http = None


app.include_router(router)

if __name__ == "__main__":
    import uvicorn
    uvicorn.run("app:app", host="0.0.0.0", port=int(os.getenv("PORT", "8000")), log_level="info")
