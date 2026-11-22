from __future__ import annotations

"""Minimal Scramjet demo host.

At process startup this app clones/updates MercuryWorkshop/scramjet main,
builds the official browser runtime and a small custom demo UI, then serves
those assets plus a Wisp-over-WebSocket TCP relay.

This is intentionally a small demo host, not a hardened public proxy service.
"""

import asyncio
import contextlib
import ipaddress
import json
import logging
import os
import shutil
import socket
import struct
import subprocess
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

from fastapi import FastAPI, WebSocket, WebSocketDisconnect
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles

LOG = logging.getLogger("scramjet_proxy")
BASE_DIR = Path(__file__).resolve().parent
WORK_DIR = Path(os.getenv("SCRAMJET_WORK_DIR", BASE_DIR / ".scramjet-work")).resolve()
REPO_DIR = WORK_DIR / "scramjet"
DEMO_DIR = REPO_DIR / "packages" / "demo"
DIST_DIR = DEMO_DIR / "dist"
REPO_URL = "https://github.com/MercuryWorkshop/scramjet.git"
SCRAMJET_REF = os.getenv("SCRAMJET_REF", "main").strip() or "main"
BUILD_TIMEOUT = int(os.getenv("SCRAMJET_BUILD_TIMEOUT", "1800"))
WISP_CONNECT_TIMEOUT = 12.0
WISP_IDLE_TIMEOUT = 900.0
WISP_MAX_STREAMS = 128
WISP_BUFFER = 2048
WISP_REPLENISH = 1024


CUSTOM_DEMO_TSX = r'''import LibcurlClient from "@mercuryworkshop/libcurl-transport";
import { defaultConfigDev } from "@mercuryworkshop/scramjet";
import { Controller } from "@mercuryworkshop/scramjet-controller";
import { CatchEscapedLinksPlugin, UrlWatcherPlugin } from "@mercuryworkshop/scramjet-utils";

const app = document.querySelector<HTMLDivElement>("#app")!;
app.innerHTML = `
  <main class="shell">
    <header class="topbar">
      <div class="brand"><span class="mark">S</span><span>Scramjet</span></div>
      <form id="nav" class="nav">
        <button class="icon" id="back" type="button" aria-label="戻る">‹</button>
        <button class="icon" id="forward" type="button" aria-label="進む">›</button>
        <button class="icon" id="reload" type="button" aria-label="再読み込み">↻</button>
        <input id="url" autocomplete="url" spellcheck="false" placeholder="URLを入力（例: https://example.com）" value="https://example.com/" />
        <button class="go" type="submit">開く</button>
      </form>
      <div id="state" class="state"><i></i>準備中</div>
    </header>
    <section class="viewport"><iframe id="browser" title="プロキシ表示" referrerpolicy="no-referrer"></iframe></section>
    <footer class="foot"><span id="message">Scramjet runtime を初期化しています</span><span>Scramjet main · 起動時ビルド</span></footer>
  </main>`;

const style = document.createElement("style");
style.textContent = `
  :root { color-scheme: dark; font-family: Inter, ui-sans-serif, system-ui, -apple-system, BlinkMacSystemFont, "Segoe UI", sans-serif; background:#08090d; color:#eef0f6; }
  * { box-sizing:border-box; }
  html, body, #app { margin:0; width:100%; height:100%; overflow:hidden; }
  .shell { height:100%; display:grid; grid-template-rows:auto 1fr auto; background:radial-gradient(ellipse at 50% -30%, #172334 0%, #0b0d12 55%, #08090d 100%); }
  .topbar { min-height:68px; display:flex; align-items:center; gap:24px; padding:12px 22px; background:rgba(12,14,20,.94); border-bottom:1px solid #252a35; box-shadow:0 8px 28px #0005; }
  .brand { display:flex; align-items:center; gap:10px; flex:0 0 auto; font-size:16px; font-weight:680; letter-spacing:.01em; }
  .mark { display:grid; place-items:center; width:31px; height:31px; border-radius:9px; color:#fff; font-weight:800; background:linear-gradient(140deg,#6d5dfc,#2489e8); box-shadow:0 4px 16px #4e66fa45; }
  .nav { display:flex; align-items:center; gap:7px; flex:1; max-width:960px; margin:auto; }
  button { color:#e9ebf2; border:1px solid #323846; background:#171b24; cursor:pointer; }
  .icon { width:34px; height:36px; border-radius:9px; font-size:21px; line-height:1; color:#bac1d0; }
  .icon:hover,.go:hover { background:#252b38; border-color:#4b566b; }
  input { min-width:0; flex:1; height:38px; padding:0 14px; outline:none; color:#f2f4f8; background:#11151c; border:1px solid #303746; border-radius:10px; font-size:13px; }
  input:focus { border-color:#6579ff; box-shadow:0 0 0 3px #6579ff22; }
  .go { height:38px; padding:0 17px; border-radius:10px; font-size:13px; font-weight:650; background:#555ff2; border-color:#6570ff; }
  .state { display:flex; align-items:center; gap:8px; color:#9ca5b5; font-size:12px; white-space:nowrap; }
  .state i { width:7px; height:7px; border-radius:50%; background:#e5aa48; }
  .state.ready i { background:#46cf91; box-shadow:0 0 9px #46cf9170; }
  .state.error i { background:#ed6678; }
  .viewport { min-height:0; padding:16px 18px 12px; }
  iframe { width:100%; height:100%; display:block; border:1px solid #282e3a; border-radius:12px; background:#fff; box-shadow:0 22px 70px #0006; }
  .foot { display:flex; justify-content:space-between; gap:20px; padding:9px 22px 12px; color:#737d8e; font-size:11px; }
  @media(max-width:760px) { .topbar { gap:12px; padding:10px; flex-wrap:wrap; } .brand { width:100%; } .nav { order:2; flex-basis:100%; } .state { position:absolute; top:19px; right:12px; } .viewport { padding:8px; } .foot { padding:7px 10px; } }
`;
document.head.append(style);

const input = document.querySelector<HTMLInputElement>("#url")!;
const frameEl = document.querySelector<HTMLIFrameElement>("#browser")!;
const message = document.querySelector<HTMLSpanElement>("#message")!;
const state = document.querySelector<HTMLDivElement>("#state")!;
let controller: InstanceType<typeof Controller> | null = null;
let frame: any = null;

function setState(text: string, kind: "ready" | "error" | "loading" = "loading") {
  state.className = `state ${kind === "ready" ? "ready" : kind === "error" ? "error" : ""}`;
  state.lastChild!.textContent = text;
  message.textContent = text;
}
function normalizeTarget(raw: string): string {
  const value = raw.trim();
  if (!value) throw new Error("URLを入力してください");
  const target = new URL(/^[a-zA-Z][a-zA-Z\d+.-]*:\/\//.test(value) ? value : `https://${value}`);
  if (!/^https?:$/.test(target.protocol) || target.username || target.password) {
    throw new Error("HTTP/HTTPSのURLを入力してください");
  }
  return target.href;
}
function navigate() {
  try {
    const target = normalizeTarget(input.value);
    input.value = target;
    setState("ページを開いています…");
    frame.go(target);
  } catch (error) {
    setState(error instanceof Error ? error.message : String(error), "error");
  }
}

async function boot() {
  try {
    const goto = new URL(location.href).searchParams.get("goto");
    if (goto) {
      input.value = goto;
      history.replaceState(null, "", location.pathname);
    }
    const registration = await navigator.serviceWorker.register("/sw.js", { scope: "/" });
    await navigator.serviceWorker.ready;
    const sw = navigator.serviceWorker.controller ?? registration.active;
    if (!sw) throw new Error("Service Workerが有効になりませんでした");
    const wisp = `${location.protocol === "https:" ? "wss:" : "ws:"}//${location.host}/wisp/`;
    const transport = new LibcurlClient({ wisp });
    controller = new Controller({ serviceworker: sw, transport, scramjetConfig: defaultConfigDev });
    await controller.wait();
    frame = controller.createFrame(frameEl, {
      plugins: [
        new UrlWatcherPlugin((url: string) => { try { input.value = new URL(url).href; } catch {} }),
        new CatchEscapedLinksPlugin((url: URL) => new URL(`/?goto=${encodeURIComponent(url.href)}`, location.origin)),
      ],
    });
    setState("接続可能", "ready");
    navigate();
  } catch (error) {
    console.error("Scramjet startup failed", error);
    setState(error instanceof Error ? error.message : String(error), "error");
  }
}

document.querySelector<HTMLFormElement>("#nav")!.addEventListener("submit", (event) => { event.preventDefault(); navigate(); });
document.querySelector<HTMLButtonElement>("#back")!.addEventListener("click", () => frame?.back());
document.querySelector<HTMLButtonElement>("#forward")!.addEventListener("click", () => frame?.forward());
document.querySelector<HTMLButtonElement>("#reload")!.addEventListener("click", () => frame?.reload());
input.addEventListener("keydown", (event) => { if (event.key === "Escape") input.blur(); });
void boot();
'''


def _run(command: list[str], *, cwd: Path | None = None, timeout: int = BUILD_TIMEOUT) -> str:
    LOG.info("Running: %s", " ".join(command))
    proc = subprocess.run(
        command,
        cwd=str(cwd) if cwd else None,
        text=True,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        timeout=timeout,
        check=False,
    )
    if proc.returncode:
        tail = "\n".join(proc.stdout.splitlines()[-80:])
        raise RuntimeError(f"Command failed ({proc.returncode}): {' '.join(command)}\n{tail}")
    return proc.stdout


def _command_exists(name: str) -> bool:
    return shutil.which(name) is not None


def _prepare_scramjet() -> dict[str, str]:
    """Fetch current ref and build upstream artifacts before serving the UI."""
    if not _command_exists("git"):
        raise RuntimeError("git is required to fetch Scramjet")
    if not (_command_exists("pnpm") or _command_exists("corepack")):
        raise RuntimeError("pnpm or corepack is required; install Node.js and pnpm first")

    WORK_DIR.mkdir(parents=True, exist_ok=True)
    if (REPO_DIR / ".git").exists():
        _run(["git", "-C", str(REPO_DIR), "fetch", "--depth", "1", "origin", SCRAMJET_REF])
        _run(["git", "-C", str(REPO_DIR), "checkout", "-B", "runtime-build", "FETCH_HEAD"])
        _run(["git", "-C", str(REPO_DIR), "submodule", "update", "--init", "--depth", "1", "--recursive"])
    else:
        if REPO_DIR.exists():
            shutil.rmtree(REPO_DIR)
        _run([
            "git", "clone", "--depth", "1", "--recurse-submodules", "--shallow-submodules",
            "--branch", SCRAMJET_REF, REPO_URL, str(REPO_DIR),
        ])

    pnpm = shutil.which("pnpm")
    if pnpm:
        pnpm_cmd = [pnpm]
    else:
        pnpm_cmd = [shutil.which("corepack") or "corepack", "pnpm"]
    _run([*pnpm_cmd, "install", "--frozen-lockfile"], cwd=REPO_DIR)
    _run([*pnpm_cmd, "--dir", "packages/core", "rewriter:build"], cwd=REPO_DIR)
    _run([*pnpm_cmd, "--dir", "packages/core", "build"], cwd=REPO_DIR)

    # Build the official demo dependency graph, but replace only its UI entry
    # with this small browser shell. Vite copies the freshly built core and
    # controller distributions into packages/demo/dist.
    tsx = DEMO_DIR / "src" / "index.tsx"
    tsx.write_text(CUSTOM_DEMO_TSX, encoding="utf-8")
    _run([*pnpm_cmd, "--dir", "packages/demo", "build"], cwd=REPO_DIR)

    required = [
        DIST_DIR / "index.html",
        DIST_DIR / "sw.js",
        DIST_DIR / "scramjet" / "scramjet.js",
        DIST_DIR / "controller" / "controller.api.js",
        DIST_DIR / "controller" / "controller.sw.js",
    ]
    missing = [str(path.relative_to(DIST_DIR)) for path in required if not path.is_file()]
    if missing:
        raise RuntimeError("Scramjet build missing required assets: " + ", ".join(missing))

    commit = _run(["git", "-C", str(REPO_DIR), "rev-parse", "HEAD"]).strip()
    version_file = REPO_DIR / "packages" / "core" / "package.json"
    version_data = json.loads(version_file.read_text(encoding="utf-8"))
    LOG.info("Built Scramjet %s from %s", version_data.get("version", "unknown"), commit)
    return {"commit": commit, "version": str(version_data.get("version", "unknown")), "ref": SCRAMJET_REF}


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


async def _resolve_public_addresses(host: str, port: int) -> list[tuple[int, str, int]]:
    loop = asyncio.get_running_loop()
    records = await loop.run_in_executor(
        None, lambda: socket.getaddrinfo(host, port, 0, socket.SOCK_STREAM)
    )
    valid: list[tuple[int, str, int]] = []
    seen: set[tuple[int, str, int]] = set()
    for family, _, _, _, sockaddr in records:
        address = sockaddr[0]
        key = (family, address, int(sockaddr[1]))
        if key in seen:
            continue
        seen.add(key)
        try:
            ip = ipaddress.ip_address(address)
        except ValueError:
            continue
        if ip.is_global:
            valid.append(key)
    if not valid:
        raise PermissionError("destination did not resolve to a public IP")
    return valid


async def _open_public_tcp(host: str, port: int) -> tuple[asyncio.StreamReader, asyncio.StreamWriter]:
    hostname = host.strip().rstrip(".").lower()
    if not (1 <= port <= 65535):
        raise PermissionError("invalid destination port")
    loop = asyncio.get_running_loop()
    infos = await loop.run_in_executor(
        None, lambda: socket.getaddrinfo(hostname, port, 0, socket.SOCK_STREAM)
    )
    infos.sort(key=lambda item: 0 if item[0] == socket.AF_INET else 1)
    seen: set[tuple[int, str, int]] = set()
    last_error: Exception | None = None
    for family, _, proto, _, sockaddr in infos:
        ip_text = sockaddr[0]
        key = (family, ip_text, sockaddr[1])
        if key in seen:
            continue
        seen.add(key)
        try:
            ip = ipaddress.ip_address(ip_text)
            if ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved or ip.is_multicast:
                continue
        except ValueError:
            continue
        try:
            reader, writer = await asyncio.wait_for(
                asyncio.open_connection(ip_text, sockaddr[1], family=family, proto=proto),
                timeout=WISP_CONNECT_TIMEOUT,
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
    raise last_error or OSError("unable to connect to destination")


async def _handle_wisp(websocket: WebSocket) -> None:
    protocols = list(websocket.scope.get("subprotocols", []) or [])
    try:
        await websocket.accept(subprotocol=protocols[0] if protocols else None)
    except Exception:
        return

    writers: dict[int, asyncio.StreamWriter] = {}
    tasks: dict[int, asyncio.Task[Any]] = {}
    pending: dict[int, list[bytes]] = {}
    extensions: set[int] = set()
    alive = True
    v2 = bool(protocols)

    async def send(packet: bytes) -> bool:
        nonlocal alive
        if not alive:
            return False
        try:
            await websocket.send_bytes(packet)
            return True
        except Exception:
            alive = False
            return False

    async def close_stream(stream_id: int, reason: int = 2, notify: bool = True) -> None:
        pending.pop(stream_id, None)
        writer = writers.pop(stream_id, None)
        task = tasks.pop(stream_id, None)
        if task and task is not asyncio.current_task():
            task.cancel()
        if writer:
            writer.close()
            with contextlib.suppress(Exception):
                await writer.wait_closed()
        if notify:
            await send(_wisp_close(stream_id, reason))

    async def pump(stream_id: int, reader: asyncio.StreamReader) -> None:
        try:
            while alive:
                data = await asyncio.wait_for(reader.read(64 * 1024), WISP_IDLE_TIMEOUT)
                if not data:
                    await send(_wisp_close(stream_id, 2))
                    break
                if not await send(_wisp_packet(0x02, stream_id, data)):
                    break
        except asyncio.CancelledError:
            raise
        except Exception:
            await send(_wisp_close(stream_id, 0x03))
        finally:
            pending.pop(stream_id, None)
            writer = writers.pop(stream_id, None)
            tasks.pop(stream_id, None)
            if writer:
                writer.close()
                with contextlib.suppress(Exception):
                    await writer.wait_closed()

    try:
        if v2:
            await send(_wisp_info())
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
                    await send(_wisp_close(stream_id, 0x41))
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
            message = await websocket.receive()
            if message.get("type") == "websocket.disconnect":
                break
            raw = message.get("bytes") or b""
            if len(raw) < 5:
                continue
            kind = raw[0]
            stream_id = struct.unpack_from("<I", raw, 1)[0]
            payload = raw[5:]
            if kind == 0x01:
                if stream_id == 0 or stream_id in writers or stream_id in pending or len(writers) + len(pending) >= WISP_MAX_STREAMS or len(payload) < 3:
                    await send(_wisp_close(stream_id, 0x41))
                    continue
                stream_type = payload[0]
                port = struct.unpack_from("<H", payload, 1)[0]
                try:
                    host = payload[3:].decode("utf-8", "strict").strip().rstrip(".").lower()
                except UnicodeDecodeError:
                    await send(_wisp_close(stream_id, 0x41))
                    continue
                if stream_type != 1 or not host or len(host) > 253 or not (1 <= port <= 65535) or any(c.isspace() for c in host):
                    await send(_wisp_close(stream_id, 0x41))
                    continue
                pending[stream_id] = []

                async def open_stream(sid: int = stream_id, hostname: str = host, dst_port: int = port) -> None:
                    try:
                        reader, writer = await _open_public_tcp(hostname, dst_port)
                        buffered = pending.pop(sid, None)
                        if buffered is None:
                            writer.close()
                            with contextlib.suppress(Exception):
                                await writer.wait_closed()
                            return
                        writers[sid] = writer
                        if v2 and 0x05 in extensions:
                            await send(_wisp_continue(sid, WISP_BUFFER))
                        if buffered:
                            for chunk in buffered:
                                writer.write(chunk)
                            await writer.drain()
                            await send(_wisp_continue(sid, WISP_REPLENISH))
                        tasks[sid] = asyncio.create_task(pump(sid, reader))
                    except asyncio.CancelledError:
                        raise
                    except Exception:
                        pending.pop(sid, None)
                        await send(_wisp_close(sid, 0x03))

                tasks[stream_id] = asyncio.create_task(open_stream())
            elif kind == 0x02:
                writer = writers.get(stream_id)
                if writer is not None:
                    try:
                        if payload:
                            writer.write(payload)
                            await writer.drain()
                            await send(_wisp_continue(stream_id, WISP_REPLENISH))
                    except Exception:
                        await close_stream(stream_id, 0x03)
                elif stream_id in pending:
                    if payload:
                        pending[stream_id].append(payload)
            elif kind == 0x04:
                await close_stream(stream_id, 0x02)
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
            await websocket.close()


@asynccontextmanager
async def lifespan(app: FastAPI):
    """Fetch and build upstream Scramjet before accepting browser traffic."""
    if os.getenv("SCRAMJET_SKIP_BUILD", "0") == "1":
        if not DIST_DIR.is_dir():
            raise RuntimeError("SCRAMJET_SKIP_BUILD=1 but built dist directory is missing")
        app.state.scramjet_build = {"ref": SCRAMJET_REF, "version": "prebuilt", "commit": "unknown"}
    else:
        app.state.scramjet_build = await asyncio.to_thread(_prepare_scramjet)
    app.mount("/", StaticFiles(directory=str(DIST_DIR), html=True), name="scramjet-static")
    yield


app = FastAPI(title="Minimal Scramjet Proxy", lifespan=lifespan)


@app.get("/healthz")
async def healthz():
    return JSONResponse({"ok": True, "scramjet": app.state.scramjet_build})


@app.websocket("/wisp/")
async def wisp_route(websocket: WebSocket):
    await _handle_wisp(websocket)


if __name__ == "__main__":
    import uvicorn

    uvicorn.run(
        "scramjet_proxy:app",
        host=os.getenv("HOST", "127.0.0.1"),
        port=int(os.getenv("PORT", "8000")),
        reload=False,
        log_level=os.getenv("LOG_LEVEL", "info"),
    )
