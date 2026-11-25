from __future__ import annotations

"""Self-hosted X.com Scramjet proxy with a destination allowlist.

Do not expose this service publicly without authentication and TLS. Login cookies and
request bodies transit this server. This implementation does not bypass CAPTCHA,
account protections, or browser fingerprint checks.
"""

import asyncio
import ipaddress
import json
import os
import socket
import struct
from urllib.parse import urlparse

import httpx
from fastapi import FastAPI, Request, WebSocket, WebSocketDisconnect
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse, Response

SCRAMJET_VERSION = "2.0.67-alpha.2"
CONTROLLER_VERSION = "0.0.14"
UTILS_VERSION = "0.0.3"
LIBCURL_VERSION = "2.0.5"
EPOXY_VERSION = "3.0.1"
WISP_PATH = "/wisp-x/"
RELAY_PATH = "/x/runtime/http-relay"

# Domain boundaries are exact hostnames or suffixes; never accept arbitrary targets.
ALLOWED_SUFFIXES = (
    "x.com", "twitter.com", "twimg.com", "t.co",
    "google.com", "gstatic.com", "googleapis.com", "googleusercontent.com",
)
ALLOWED_EXACT = {"t.co", "x.com", "twitter.com", "google.com", "gstatic.com"}
BLOCKED_HEADERS = {
    "host", "connection", "keep-alive", "proxy-connection", "transfer-encoding",
    "content-length", "accept-encoding", "upgrade", "te", "trailer",
}
ASSET_URLS = {
    "scramjet.js": f"https://cdn.jsdelivr.net/npm/@mercuryworkshop/scramjet@{SCRAMJET_VERSION}/dist/scramjet.js",
    "scramjet.wasm": f"https://cdn.jsdelivr.net/npm/@mercuryworkshop/scramjet@{SCRAMJET_VERSION}/dist/scramjet.wasm",
    "scramjet-utils.js": f"https://cdn.jsdelivr.net/npm/@mercuryworkshop/scramjet-utils@{UTILS_VERSION}/dist/scramjet-utils.js",
    "controller.api.js": f"https://cdn.jsdelivr.net/npm/@mercuryworkshop/scramjet-controller@{CONTROLLER_VERSION}/dist/controller.api.js",
    "controller.inject.js": f"https://cdn.jsdelivr.net/npm/@mercuryworkshop/scramjet-controller@{CONTROLLER_VERSION}/dist/controller.inject.js",
    "controller.sw.js": f"https://cdn.jsdelivr.net/npm/@mercuryworkshop/scramjet-controller@{CONTROLLER_VERSION}/dist/controller.sw.js",
}
TRANSPORT_BASE = {
    "libcurl": f"https://cdn.jsdelivr.net/npm/@mercuryworkshop/libcurl-transport@{LIBCURL_VERSION}/dist/",
    "epoxy": f"https://cdn.jsdelivr.net/npm/@mercuryworkshop/epoxy-transport@{EPOXY_VERSION}/dist/",
}
asset_cache: dict[str, tuple[bytes, str]] = {}
transport_cache: dict[str, tuple[bytes, str]] = {}
http = httpx.AsyncClient(timeout=httpx.Timeout(30, connect=8), follow_redirects=False)
app = FastAPI(title="X Scramjet Proxy", docs_url=None, redoc_url=None)


def allowed_host(host: str) -> bool:
    h = (host or "").lower().rstrip(".")
    return h in ALLOWED_EXACT or any(h.endswith("." + s) for s in ALLOWED_SUFFIXES)


async def validate_target(url: str) -> tuple[str, int]:
    try:
        u = urlparse(url)
        host = (u.hostname or "").lower().rstrip(".")
        port = u.port or (443 if u.scheme == "https" else 80)
    except Exception as exc:
        raise ValueError("invalid target URL") from exc
    if u.scheme not in ("http", "https") or not host or not allowed_host(host):
        raise ValueError("target host is not on the proxy allowlist")
    if port not in (80, 443) or (u.scheme == "https" and port != 443) or (u.scheme == "http" and port != 80):
        raise ValueError("unsupported target port")
    try:
        literal = ipaddress.ip_address(host)
        if not literal.is_global:
            raise ValueError("non-public target")
        raise ValueError("IP literals are not allowed")
    except ValueError as exc:
        if str(exc) in ("non-public target", "IP literals are not allowed"):
            raise
    # Check all resolved records to reduce DNS rebinding/SSRF exposure.
    loop = asyncio.get_running_loop()
    try:
        records = await loop.run_in_executor(None, lambda: socket.getaddrinfo(host, port, type=socket.SOCK_STREAM))
    except OSError as exc:
        raise ValueError("target DNS resolution failed") from exc
    if not records:
        raise ValueError("target DNS resolution failed")
    for record in records:
        ip = ipaddress.ip_address(record[4][0])
        if not ip.is_global:
            raise ValueError("target resolves to a non-public address")
    return host, port


def packed(status: int, text: str, headers: list[list[str]], body: bytes) -> Response:
    meta = json.dumps({"status": status, "statusText": text, "headers": headers}, separators=(",", ":")).encode()
    return Response(struct.pack(">I", len(meta)) + meta + body, media_type="application/octet-stream",
                    headers={"Cache-Control": "no-store", "Pragma": "no-cache"})


@app.get("/", include_in_schema=False)
async def home_redirect():
    return RedirectResponse("/x/", status_code=307)


@app.get("/healthz", include_in_schema=False)
async def health():
    return JSONResponse({"ok": True, "service": "X.com", "scramjet": SCRAMJET_VERSION,
                         "controller": CONTROLLER_VERSION, "wisp": WISP_PATH,
                         "allowlist": list(ALLOWED_SUFFIXES)})


@app.get("/x/health", include_in_schema=False)
async def x_health():
    return await health()


@app.get("/x/", response_class=HTMLResponse, include_in_schema=False)
async def shell():
    # Deliberately no browser fingerprint spoofing or login credential collection.
    page = r'''<!doctype html><html lang="ja"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>X proxy</title>
<style>body{margin:0;background:#07090d;color:#e7e9ea;font:15px system-ui}header{height:54px;display:flex;gap:10px;align-items:center;padding:0 14px;border-bottom:1px solid #29313b}input{flex:1;min-width:80px;background:#151a21;color:white;border:1px solid #384453;border-radius:22px;padding:10px 14px}button{background:#1d9bf0;color:white;border:0;border-radius:22px;padding:10px 18px;cursor:pointer}main{height:calc(100dvh - 55px)}iframe{width:100%;height:100%;border:0;background:#fff}#notice{font-size:12px;color:#9aa7b3;max-width:460px}</style></head><body>
<header><b>X</b><input id="url" value="https://x.com/" aria-label="URL"><button id="go">移動</button><span id="notice">ログイン情報はこのサーバーを経由します。信頼できる自分の環境でのみ使用してください。</span></header><main><iframe id="frame" title="X" allow="clipboard-read; clipboard-write; autoplay; encrypted-media; picture-in-picture" referrerpolicy="strict-origin-when-cross-origin"></iframe></main>
<script src="/x/runtime/scramjet.js"></script><script src="/x/runtime/controller.api.js"></script><script src="/scramjet/scramjet-utils.js"></script><script>
(async()=>{const $=x=>document.getElementById(x), prefix='/x/~/sj/', sw='/x/sw.js', relay='/x/runtime/http-relay';
const allowed=h=>['x.com','twitter.com','twimg.com','t.co','google.com','gstatic.com','googleapis.com','googleusercontent.com'].some(s=>h===s||h.endsWith('.'+s));
function normal(v){let u;try{u=new URL(v.includes('://')?v:'https://'+v)}catch{throw Error('URLが不正です')};if(!['http:','https:'].includes(u.protocol)||!allowed(u.hostname)||u.username||u.password)throw Error('XまたはGoogleの許可済みホストのみ利用できます');return u.href}
const wisp=(location.protocol==='https:'?'wss://':'ws://')+location.host+'/wisp-x/';
async function encodeBody(b){if(!b)return new Uint8Array();if(b instanceof Uint8Array)return b;if(b instanceof ArrayBuffer)return new Uint8Array(b);if(ArrayBuffer.isView(b))return new Uint8Array(b.buffer,b.byteOffset,b.byteLength);if(typeof b==='string')return new TextEncoder().encode(b);if(b instanceof Blob)return new Uint8Array(await b.arrayBuffer());if(b instanceof ReadableStream)return new Uint8Array(await new Response(b).arrayBuffer());return new TextEncoder().encode(String(b))}
class RelayTransport{async init(){} async request(remote,method,body,headers,signal){const u=remote instanceof URL?remote.href:String(remote);const m=String(method||'GET').toUpperCase();const parsed=new URL(u);if(!allowed(parsed.hostname))throw Error('blocked destination');const hs=Array.isArray(headers)?headers:[...new Headers(headers||{}).entries()];const mb=new TextEncoder().encode(JSON.stringify({url:u,method:m,headers:hs})),bb=await encodeBody(body),frame=new Uint8Array(4+mb.length+bb.length);new DataView(frame.buffer).setUint32(0,mb.length,false);frame.set(mb,4);frame.set(bb,4+mb.length);const r=await fetch(relay,{method:'POST',headers:{'content-type':'application/octet-stream'},body:frame,signal,cache:'no-store'});if(!r.ok)throw Error('HTTP relay '+r.status);const buf=await r.arrayBuffer();if(buf.byteLength<4)throw Error('bad relay frame');const n=new DataView(buf).getUint32(0,false);const meta=JSON.parse(new TextDecoder().decode(new Uint8Array(buf,4,n)));const b=buf.slice(4+n),respHeaders=meta.headers||[];try{const ctrl=window.__x_controller;const entries=respHeaders.filter(x=>String(x[0]).toLowerCase()==='set-cookie'&&x[1]).map(x=>({url:u,cookie:String(x[1])}));if(entries.length&&ctrl){ctrl.applyCookieSyncEntries?.(entries);await ctrl.persistCookies?.();await ctrl.propagateCookieSync?.(entries,{})}}catch(_){}return {body:(m==='HEAD'||[204,304].includes(meta.status))?new ArrayBuffer(0):b,headers:respHeaders,status:meta.status||200,statusText:meta.statusText||'OK'}}
async connect(url,protocols,headers,onopen,onmessage,onclose,onerror){try{const mod=await import('/scramjet/epoxy/index.mjs');const C=mod.default||mod.EpoxyClient||mod.EpoxyTransport?.EpoxyClient;const c=new C({wisp});await c.init?.();c.connect(url,protocols,headers,onopen,onmessage,onclose,onerror)}catch(e){onerror?.(e);onclose?.(1006,'Wisp connection failed')}} destroy(){} close(){}}
await navigator.serviceWorker.register(sw,{scope:'/x/',updateViaCache:'none'});await navigator.serviceWorker.ready;if(!navigator.serviceWorker.controller){await new Promise((resolve,reject)=>{const timer=setTimeout(()=>reject(Error('Service Worker control timeout')),12000);navigator.serviceWorker.addEventListener('controllerchange',()=>{clearTimeout(timer);resolve()},{once:true})})}
const Controller=globalThis.$scramjetController?.Controller;if(!Controller)throw Error('Scramjet Controller unavailable');const transport=new RelayTransport();const c=new Controller({serviceworker:navigator.serviceWorker.controller,transport,config:{prefix,scramjetPath:'/x/runtime/scramjet.js',injectPath:'/x/runtime/controller.inject.js',wasmPath:'/scramjet/scramjet.wasm',codec:{encode:encodeURIComponent,decode:decodeURIComponent}}});await c.wait();window.__x_controller=c;const frame=c.createFrame($('frame'));function go(){try{let target=normal($('url').value);$('url').value=target;frame.go(target)}catch(e){$('notice').textContent=e.message}}$('go').onclick=go;$('url').onkeydown=e=>{if(e.key==='Enter')go()};frame.go('https://x.com/');})().catch(e=>{console.error(e);document.getElementById('notice').textContent='初期化に失敗しました: '+e.message});
</script></body></html>'''
    return HTMLResponse(page, headers={"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff",
                                     "Referrer-Policy": "strict-origin-when-cross-origin"})


@app.get("/x/runtime/{asset}", include_in_schema=False)
async def runtime_asset(asset: str):
    if asset not in ASSET_URLS:
        return Response(status_code=404)
    if asset not in asset_cache:
        r = await http.get(ASSET_URLS[asset])
        if r.status_code != 200 or not r.content:
            return Response("upstream asset unavailable", status_code=502)
        asset_cache[asset] = (r.content, "application/wasm" if asset.endswith(".wasm") else "application/javascript")
    body, media = asset_cache[asset]
    return Response(body, media_type=media, headers={"Cache-Control": "public, max-age=3600"})


@app.get("/scramjet/{transport}/{path:path}", include_in_schema=False)
async def transport_asset(transport: str, path: str):
    base = TRANSPORT_BASE.get(transport)
    if not base or not path or ".." in path.split("/"):
        return Response(status_code=404)
    key = transport + "/" + path
    if key not in transport_cache:
        r = await http.get(base + path)
        if r.status_code != 200 or not r.content:
            return Response("upstream transport unavailable", status_code=502)
        media = "application/wasm" if path.endswith(".wasm") else "application/javascript" if path.endswith((".js", ".mjs")) else "application/octet-stream"
        transport_cache[key] = (r.content, media)
    body, media = transport_cache[key]
    return Response(body, media_type=media, headers={"Cache-Control": "public, max-age=3600"})


@app.get("/scramjet/scramjet.wasm", include_in_schema=False)
async def wasm_alias():
    return await runtime_asset("scramjet.wasm")


@app.get("/scramjet/scramjet-utils.js", include_in_schema=False)
async def utils_alias():
    return await runtime_asset("scramjet-utils.js")


@app.get("/x/runtime/controller.sw.js", include_in_schema=False)
async def controller_sw():
    return await runtime_asset("controller.sw.js")


@app.get("/x/sw.js", include_in_schema=False)
async def service_worker():
    code = "importScripts('/x/runtime/controller.sw.js'); self.addEventListener('install',()=>self.skipWaiting()); self.addEventListener('activate',e=>e.waitUntil(self.clients.claim())); self.addEventListener('fetch',e=>{try{if(typeof $scramjetController!=='undefined'&&$scramjetController.shouldRoute(e))e.respondWith($scramjetController.route(e))}catch(err){e.respondWith(new Response('Scramjet worker error',{status:500}))}});"
    return Response(code, media_type="application/javascript", headers={"Cache-Control": "no-store", "Service-Worker-Allowed": "/x/"})


@app.post(RELAY_PATH, include_in_schema=False)
async def http_relay(request: Request):
    raw = await request.body()
    if len(raw) < 4:
        return Response("bad frame", status_code=400)
    n = struct.unpack(">I", raw[:4])[0]
    if n > 65536 or len(raw) < 4 + n:
        return Response("invalid metadata length", status_code=400)
    try:
        meta = json.loads(raw[4:4+n])
        url = str(meta["url"])
        method = str(meta.get("method", "GET")).upper()
        host, _ = await validate_target(url)
    except Exception as exc:
        return Response(str(exc), status_code=403)
    if method not in {"GET", "HEAD", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"}:
        return Response("method not allowed", status_code=405)
    items = meta.get("headers", [])
    pairs = list(items.items()) if isinstance(items, dict) else items if isinstance(items, list) else []
    headers = {}
    for pair in pairs:
        if not isinstance(pair, (list, tuple)) or len(pair) < 2:
            continue
        k, v = str(pair[0]).strip(), str(pair[1]).strip()
        if k and k.lower() not in BLOCKED_HEADERS and not k.startswith(":"):
            headers[k] = v
    try:
        upstream = await http.request(method, url, headers=headers, content=raw[4+n:] or None)
    except httpx.HTTPError:
        return Response("upstream request failed", status_code=502)
    out_headers = [[k.lower(), v] for k, v in upstream.headers.multi_items()
                   if k.lower() not in {"content-encoding", "content-length", "transfer-encoding", "connection", "alt-svc"}]
    return packed(upstream.status_code, upstream.reason_phrase or "OK", out_headers,
                  b"" if method == "HEAD" else upstream.content)


def packet(kind: int, sid: int, payload: bytes = b"") -> bytes:
    return struct.pack("<BI", kind, sid) + payload


async def tcp_connect(host: str, port: int):
    await validate_target(("https" if port == 443 else "http") + "://" + host + (":" + str(port) if port not in (80, 443) else "/"))
    infos = await asyncio.get_running_loop().run_in_executor(None, lambda: socket.getaddrinfo(host, port, type=socket.SOCK_STREAM))
    for family, _, proto, _, addr in infos:
        ip = ipaddress.ip_address(addr[0])
        if not ip.is_global:
            continue
        try:
            return await asyncio.wait_for(asyncio.open_connection(addr[0], port, family=family, proto=proto), 8)
        except OSError:
            continue
    raise OSError("destination unavailable")


@app.websocket(WISP_PATH)
async def wisp(ws: WebSocket):
    # Restrict the websocket to same-origin browsers when Origin is present.
    origin = ws.headers.get("origin")
    if not origin:
        await ws.close(code=1008)
        return
    from urllib.parse import urlparse as _urlparse
    if _urlparse(origin).netloc.lower() != ws.headers.get("host", "").lower():
        await ws.close(code=1008)
        return
    await ws.accept(subprotocol=(ws.scope.get("subprotocols") or [None])[0])
    writers: dict[int, asyncio.StreamWriter] = {}
    tasks: dict[int, asyncio.Task] = {}
    queues: dict[int, list[bytes]] = {}
    alive = True
    async def send(b: bytes):
        try:
            await ws.send_bytes(b)
            return True
        except Exception:
            return False
    async def pump(sid: int, reader: asyncio.StreamReader):
        try:
            while True:
                chunk = await asyncio.wait_for(reader.read(65536), 180)
                if not chunk:
                    await send(packet(4, sid, b"\x02")); break
                if not await send(packet(2, sid, chunk)): break
        except Exception:
            await send(packet(4, sid, b"\x03"))
        finally:
            w = writers.pop(sid, None)
            if w:
                w.close()
                try: await w.wait_closed()
                except Exception: pass
    try:
        # Wisp V2 INFO advertises version 2.1 and no optional extensions.
        await send(packet(5, 0, bytes((2, 1))))
        while True:
            msg = await ws.receive()
            if msg.get("type") == "websocket.disconnect": break
            raw = msg.get("bytes") or b""
            if len(raw) < 5: continue
            kind, sid, payload = raw[0], struct.unpack_from("<I", raw, 1)[0], raw[5:]
            if kind == 5 and sid == 0:
                await send(packet(3, 0, struct.pack("<I", 128)))
                continue
            if kind == 1:
                if sid == 0 or sid in writers or sid in tasks or len(writers) + len(tasks) >= 64 or len(payload) < 4:
                    await send(packet(4, sid, b"\x41")); continue
                stype, port = payload[0], struct.unpack_from("<H", payload, 1)[0]
                try: host = payload[3:].decode("utf-8").lower().rstrip(".")
                except UnicodeDecodeError:
                    await send(packet(4, sid, b"\x41")); continue
                if stype != 1 or port not in (80, 443) or not allowed_host(host):
                    await send(packet(4, sid, b"\x48")); continue
                queues[sid] = []
                async def opener(stream_id=sid, target=host, target_port=port):
                    try:
                        reader, writer = await tcp_connect(target, target_port)
                        initial = queues.pop(stream_id, None)
                        if initial is None:
                            writer.close(); return
                        writers[stream_id] = writer
                        await send(packet(3, stream_id, struct.pack("<I", 128)))
                        for chunk in initial: writer.write(chunk)
                        if initial: await writer.drain()
                        tasks[stream_id] = asyncio.create_task(pump(stream_id, reader))
                    except Exception:
                        queues.pop(stream_id, None)
                        await send(packet(4, stream_id, b"\x03"))
                tasks[sid] = asyncio.create_task(opener())
            elif kind == 2:
                w = writers.get(sid)
                if w:
                    try:
                        if payload: w.write(payload); await w.drain(); await send(packet(3, sid, struct.pack("<I", 128)))
                    except Exception: await send(packet(4, sid, b"\x03"))
                elif sid in queues and sum(map(len, queues[sid])) + len(payload) <= 1_048_576:
                    queues[sid].append(payload)
            elif kind == 4:
                queues.pop(sid, None)
                w = writers.pop(sid, None)
                if w:
                    w.close()
                    try: await w.wait_closed()
                    except Exception: pass
                t = tasks.pop(sid, None)
                if t and t is not asyncio.current_task(): t.cancel()
    except (WebSocketDisconnect, asyncio.CancelledError):
        pass
    finally:
        for t in list(tasks.values()): t.cancel()
        for w in list(writers.values()): w.close()
        await asyncio.gather(*tasks.values(), return_exceptions=True)
        try: await ws.close()
        except Exception: pass


@app.on_event("shutdown")
async def shutdown():
    await http.aclose()


if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, host=os.getenv("HOST", "127.0.0.1"), port=int(os.getenv("PORT", "8000")))
