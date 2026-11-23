from __future__ import annotations

"""Generic, Docker-free Scramjet proxy host.

The UI and Wisp relay are served by FastAPI. Pinned Scramjet browser assets are served under /scramjet/ from public package
CDNs; the Wisp v2 TCP relay retains the attached implementation limits.
"""

import asyncio
import contextlib
import ipaddress
import logging
import os
import socket
import struct
from urllib.parse import quote

import httpx
from fastapi import APIRouter, FastAPI, WebSocket, WebSocketDisconnect
from fastapi.responses import HTMLResponse, Response

LOG = logging.getLogger("scramjet")
SCRAMJET_VERSION = "2.0.67-alpha.2"
CONTROLLER_VERSION = "0.0.14"
UTILS_VERSION = "0.0.3"
LIBCURL_VERSION = "2.0.5"
EPOXY_VERSION = "3.0.1"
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
}
_asset_cache: dict[str, bytes] = {}
_asset_locks: dict[str, asyncio.Lock] = {}
_http: httpx.AsyncClient | None = None

async def _client() -> httpx.AsyncClient:
    global _http
    if _http is None:
        _http = httpx.AsyncClient(
            timeout=httpx.Timeout(30.0, connect=12.0),
            follow_redirects=True,
            headers={"User-Agent": "Scramjet-Python-Host/1.0"},
        )
    return _http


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
<main><header><div class="brand"><span class="mark">S</span>Scramjet</div><form id="nav"><input id="url" type="text" autocomplete="off" autocapitalize="off" spellcheck="false" placeholder="https://example.com"><button type="submit">開く</button></form><button id="open-tab" type="button">別タブで開く</button><select id="transport" aria-label="通信方式"><option value="libcurl">Libcurl</option><option value="epoxy">Epoxy</option></select><div id="status">起動中</div></header>
<section class="viewport"><div id="welcome"><div><h1>Hello, world!</h1><p>URLを入力して、通信方式を選んでください。</p></div></div><iframe id="browser" title="プロキシ表示" referrerpolicy="no-referrer" allow="autoplay; clipboard-read; clipboard-write; fullscreen; encrypted-media; picture-in-picture" hidden></iframe></section>
<footer>URL履歴は保存しません。この画面では閲覧履歴一覧・永続ストレージを使用しません。</footer></main>
<style>#welcome[hidden],#browser[hidden]{display:none!important}#open-tab{white-space:nowrap}#transport{height:38px;padding:0 9px;border:1px solid #353d4d;border-radius:9px;background:#141923;color:#f5f6fa;font-size:13px}.viewport{position:relative}#welcome{height:100%;display:grid;place-items:center;text-align:center;padding:24px;border:1px solid #262d3a;border-radius:10px;background:#0c0f16;color:#edf0f7}#welcome h1{margin:0 0 8px;font-size:clamp(24px,5vw,40px)}#welcome p{margin:0;color:#a6afbe;font-size:14px}@media(max-width:650px){main{grid-template-columns:minmax(0,1fr)}#status{display:none}header{display:grid;grid-template-columns:minmax(0,1fr) auto;grid-template-areas:"brand transport" "nav open";min-width:0;gap:8px;padding:9px}.brand{grid-area:brand;flex:0 0 auto;font-size:13px}#transport{grid-area:transport}#nav{grid-area:nav;width:auto;min-width:0;flex:initial;margin:0}#url{width:0}#nav button{padding:0 8px}#open-tab{grid-area:open;padding:0 8px;font-size:11px}}</style>
<script src="/scramjet/scramjet.js"></script><script src="/scramjet/controller.api.js"></script>
<script>
(()=>{
 const $=id=>document.getElementById(id),input=$("url"),frameEl=$("browser"),welcome=$("welcome"),status=$("status"),openTab=$("open-tab"),transportSelect=$("transport");let controller=null,frame=null,transportClient=null,activeTarget="",activeTransport=transportSelect.value;
 const setStatus=(text,error=false)=>{status.textContent=text;status.classList.toggle("err",error)};
 function normalize(value){value=String(value||"").trim();if(!value)throw Error("URLを入力してください");if(!/^[a-z][a-z0-9+.-]*:\/\//i.test(value))value="https://"+value;const u=new URL(value);if(!["http:","https:"].includes(u.protocol)||u.username||u.password)throw Error("HTTPまたはHTTPSのURLを入力してください");return u.href}
 async function makeTransport(kind){const moduleUrl=kind==="epoxy"?"/scramjet/epoxy/index.mjs":"/scramjet/libcurl/index.mjs";const mod=await import(moduleUrl);const Transport=kind==="epoxy"?(mod.default||mod.EpoxyTransport||mod.EpoxyClient):(mod.default||mod.LibcurlClient||mod.LibcurlTransport?.LibcurlClient);if(typeof Transport!=="function")throw Error(kind+" transport資材を初期化できません");const client=new Transport({wisp:`${location.protocol==="https:"?"wss:":"ws:"}//${location.host}/wisp/`});if(typeof client.init==="function")await client.init();return client}
 async function boot(){try{
  if(!( "serviceWorker" in navigator))throw Error("このブラウザはService Workerに対応していません");
  const registration=await navigator.serviceWorker.register("/sw.js",{scope:"/"});await navigator.serviceWorker.ready;let worker=navigator.serviceWorker.controller||registration.active;
  if(!worker){await new Promise((resolve,reject)=>{const timer=setTimeout(()=>reject(Error("Service Workerの起動待ちがタイムアウトしました")),10000);navigator.serviceWorker.addEventListener("controllerchange",()=>{clearTimeout(timer);resolve()},{once:true})});worker=navigator.serviceWorker.controller||registration.active}
  if(!worker)throw Error("Service Workerを取得できませんでした");
  const Controller=globalThis.$scramjetController?.Controller;
  if(typeof Controller!=="function")throw Error("Scramjet Controller資材を初期化できません");
  transportClient=await makeTransport(transportSelect.value);activeTransport=transportSelect.value;
  controller=new Controller({serviceworker:worker,transport:transportClient,config:{prefix:"/~/sj/",scramjetPath:"/scramjet/scramjet.js",injectPath:"/scramjet/controller.inject.js",wasmPath:"/scramjet/scramjet.wasm",virtualWasmPath:"scramjet.wasm.js",codec:{encode:v=>v?encodeURIComponent(v):v,decode:v=>v?decodeURIComponent(v):v}},scramjetConfig:{flags:{...(globalThis.$scramjet?.defaultConfig?.flags||{}),allowInvalidJs:true,allowFailedIntercepts:true,encapsulateWorkers:true}}});
  await controller.wait();frame=controller.createFrame(frameEl);setStatus("接続可能");
 }catch(e){console.error(e);setStatus(e instanceof Error?e.message:String(e),true)}}
 function prepareNavigation(){if(!frame)throw Error("初期化中です");const target=normalize(input.value);input.value=target;frameEl.hidden=false;welcome.hidden=true;frame.go(target);activeTarget=target;return target}
 function navigate(){try{prepareNavigation();setStatus("表示中")}catch(e){setStatus(e instanceof Error?e.message:String(e),true)}}
 $("nav").addEventListener("submit",e=>{e.preventDefault();navigate()});
 transportSelect.addEventListener("change",async()=>{if(!controller)return;transportSelect.disabled=true;setStatus("通信方式切替中…");try{const next=await makeTransport(transportSelect.value);if(typeof controller.setTransport!=="function")throw Error("このControllerではtransportを切り替えできません");controller.setTransport(next);transportClient=next;activeTransport=transportSelect.value;if(activeTarget){frame.go(activeTarget);setStatus("表示中")}else setStatus("接続可能")}catch(e){transportSelect.value=activeTransport;setStatus(e instanceof Error?e.message:String(e),true)}finally{transportSelect.disabled=false}});
 openTab.addEventListener("click",()=>{try{prepareNavigation();const proxyUrl=new URL(frameEl.src,location.href);if(proxyUrl.origin!==location.origin||!proxyUrl.pathname.startsWith("/~/sj/"))throw Error("Scramjet URLを生成できませんでした");const tab=window.open(proxyUrl.href,"_blank");if(!tab)throw Error("新しいタブがブロックされました。Safariのポップアップ設定を確認してください");try{tab.opener=null}catch{}setStatus("新しいタブで開きました")}catch(e){setStatus(e instanceof Error?e.message:String(e),true)}});
 // No visited-URL list, local/session storage, or parent-page history entries.
 history.replaceState(null,"",location.pathname);void boot();
})();
</script></body></html>'''

router = APIRouter()
app = FastAPI(title="Scramjet Proxy")


@router.get("/", response_class=HTMLResponse)
async def home() -> HTMLResponse:
    return HTMLResponse(SHELL_HTML, headers={"Cache-Control": "no-store, no-cache, must-revalidate", "Pragma": "no-cache", "Referrer-Policy": "no-referrer", "X-Content-Type-Options": "nosniff"})


@router.get("/healthz")
async def healthz() -> dict[str, object]:
    return {"ok": True, "scramjet": SCRAMJET_VERSION, "controller": CONTROLLER_VERSION, "libcurl": LIBCURL_VERSION, "epoxy": EPOXY_VERSION, "build": "CDN-pinned; no local compile"}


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
