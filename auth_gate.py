"""Environment-password gate for the proxy ASGI application.

Set PROXY_PASSWORD in the deployment environment. All HTTP routes and WebSocket
connections are protected, except the login page and its login endpoint.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import time
from collections import defaultdict, deque
from typing import Any

_COOKIE_NAME = "proxy_session"
_SESSION_MAX_AGE = 7 * 24 * 60 * 60
_MAX_LOGIN_BODY = 8 * 1024
_LOGIN_PATH = "/login"
_AUTH_PATH = "/auth/login"

# Encode the Unicode HTML after constructing a normal str; Python bytes literals
# only allow ASCII source characters.
_LOGIN_HTML = '''<!doctype html>
<html lang="ja"><head>
<meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<meta name="color-scheme" content="dark"><meta name="referrer" content="no-referrer">
<title>Proxy login</title>
<style>
:root{color-scheme:dark;background:#090b10;color:#edf0f7;font-family:system-ui,-apple-system,"Segoe UI",sans-serif}*{box-sizing:border-box}body{min-height:100vh;margin:0;display:grid;place-items:center;padding:20px}.card{width:min(100%,390px);padding:28px;border:1px solid #293142;border-radius:16px;background:#11151e;box-shadow:0 20px 70px #0008}h1{margin:0 0 8px;font-size:23px}p{color:#aab3c2;font-size:14px;line-height:1.5}label{display:block;margin:20px 0 7px;font-size:13px}input,button{width:100%;height:44px;border-radius:9px;font:inherit}input{padding:0 12px;border:1px solid #353d4d;background:#090b10;color:#fff}button{margin-top:14px;border:0;background:#6377ff;color:#fff;font-weight:650;cursor:pointer}button:disabled{opacity:.6;cursor:wait}#error{min-height:20px;color:#ff8585;font-size:13px}
</style></head><body><main class="card">
<h1>Scramjet</h1><p>続行するにはパスワードを入力してください。</p>
<form id="login"><label for="password">パスワード</label><input id="password" type="password" autocomplete="current-password" required autofocus><button id="submit" type="submit">ログイン</button><div id="error" role="alert"></div></form>
</main><script>
const form=document.getElementById('login'),input=document.getElementById('password'),button=document.getElementById('submit'),error=document.getElementById('error');
form.addEventListener('submit',async e=>{e.preventDefault();button.disabled=true;error.textContent='';try{const r=await fetch('/auth/login',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({password:input.value}),credentials:'same-origin',cache:'no-store'});if(!r.ok){const d=await r.json().catch(()=>({}));throw new Error(d.detail||'ログインできません。設定またはパスワードを確認してください。')}location.replace('/')}catch(x){error.textContent=x.message||'ログインに失敗しました。'}finally{button.disabled=false;input.value='';input.focus()}});
</script></body></html>'''.encode("utf-8")


class PasswordGate:
    """ASGI middleware that gates HTTP routes and WebSocket upgrades."""

    def __init__(self, app: Any) -> None:
        self.app = app
        self._failures: dict[str, deque[float]] = defaultdict(deque)

    @staticmethod
    def _password() -> str:
        return os.getenv("PROXY_PASSWORD", "")

    @staticmethod
    def _secure_cookie(scope: dict[str, Any]) -> bool:
        if os.getenv("PROXY_COOKIE_SECURE", "1").strip().lower() in {"0", "false", "no"}:
            return False
        if scope.get("scheme") == "https":
            return True
        headers = dict(scope.get("headers", []))
        return headers.get(b"x-forwarded-proto", b"").split(b",", 1)[0].strip().lower() == b"https"

    @staticmethod
    def _key(password: str) -> bytes:
        return hashlib.sha256(b"scramjet-proxy-auth-v1\0" + password.encode("utf-8")).digest()

    @classmethod
    def _make_token(cls, password: str, now: int | None = None) -> str:
        issued = int(time.time()) if now is None else now
        payload = str(issued)
        signature = hmac.new(cls._key(password), payload.encode("ascii"), hashlib.sha256).hexdigest()
        return payload + "." + signature

    @classmethod
    def _valid_token(cls, token: str, password: str, now: int | None = None) -> bool:
        try:
            issued_text, supplied = token.split(".", 1)
            issued = int(issued_text)
            current = int(time.time()) if now is None else now
            if issued > current + 60 or current - issued > _SESSION_MAX_AGE:
                return False
            expected = hmac.new(cls._key(password), issued_text.encode("ascii"), hashlib.sha256).hexdigest()
            return hmac.compare_digest(supplied, expected)
        except (ValueError, TypeError, UnicodeError):
            return False

    @staticmethod
    def _cookie(scope: dict[str, Any]) -> str:
        for name, value in scope.get("headers", []):
            if name.lower() == b"cookie":
                for part in value.decode("latin-1", "ignore").split(";"):
                    key, sep, val = part.strip().partition("=")
                    if sep and key == _COOKIE_NAME:
                        return val
        return ""

    @staticmethod
    async def _read_body(receive) -> bytes | None:
        chunks: list[bytes] = []
        size = 0
        while True:
            message = await receive()
            if message["type"] == "http.disconnect":
                return None
            chunk = message.get("body", b"")
            size += len(chunk)
            if size > _MAX_LOGIN_BODY:
                return None
            chunks.append(chunk)
            if not message.get("more_body", False):
                return b"".join(chunks)

    @staticmethod
    async def _send(send, status: int, body: bytes, headers: list[tuple[bytes, bytes]] | None = None) -> None:
        response_headers = [
            (b"content-length", str(len(body)).encode("ascii")),
            (b"cache-control", b"no-store"),
            (b"x-content-type-options", b"nosniff"),
        ]
        if headers:
            response_headers.extend(headers)
        await send({"type": "http.response.start", "status": status, "headers": response_headers})
        await send({"type": "http.response.body", "body": body})

    def _rate_limited(self, client: str) -> bool:
        now = time.monotonic()
        attempts = self._failures[client]
        while attempts and now - attempts[0] > 300:
            attempts.popleft()
        return len(attempts) >= 8

    def _record_failure(self, client: str) -> None:
        now = time.monotonic()
        attempts = self._failures[client]
        while attempts and now - attempts[0] > 300:
            attempts.popleft()
        attempts.append(now)

    async def __call__(self, scope, receive, send) -> None:
        if scope["type"] not in ("http", "websocket"):
            await self.app(scope, receive, send)
            return

        path = scope.get("path", "")
        method = scope.get("method", "GET").upper()

        if scope["type"] == "http" and path == _LOGIN_PATH and method in ("GET", "HEAD"):
            body = _LOGIN_HTML if method == "GET" else b""
            csp = b"default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; connect-src 'self'; base-uri 'none'; form-action 'self'; frame-ancestors 'none'"
            await self._send(send, 200, body, [(b"content-type", b"text/html; charset=utf-8"), (b"content-security-policy", csp)])
            return

        if scope["type"] == "http" and path == _AUTH_PATH and method == "POST":
            password = self._password()
            if not password:
                await self._send(send, 503, b'{"detail":"Server password is not configured."}', [(b"content-type", b"application/json")])
                return
            client = str((scope.get("client") or ("unknown",))[0])
            if self._rate_limited(client):
                await self._send(send, 429, b'{"detail":"Too many attempts. Try again later."}', [(b"content-type", b"application/json"), (b"retry-after", b"300")])
                return
            raw = await self._read_body(receive)
            try:
                payload = json.loads(raw or b"{}") if raw is not None else {}
                supplied = payload.get("password", "") if isinstance(payload, dict) else ""
            except (json.JSONDecodeError, UnicodeDecodeError):
                supplied = ""
            if not isinstance(supplied, str) or not hmac.compare_digest(supplied.encode("utf-8"), password.encode("utf-8")):
                self._record_failure(client)
                await self._send(send, 401, b'{"detail":"Incorrect password."}', [(b"content-type", b"application/json")])
                return
            self._failures.pop(client, None)
            cookie = f"{_COOKIE_NAME}={self._make_token(password)}; Path=/; Max-Age={_SESSION_MAX_AGE}; HttpOnly; SameSite=Strict"
            if self._secure_cookie(scope):
                cookie += "; Secure"
            await self._send(send, 200, b'{"ok":true}', [(b"content-type", b"application/json"), (b"set-cookie", cookie.encode("ascii"))])
            return

        password = self._password()
        authenticated = bool(password) and self._valid_token(self._cookie(scope), password)
        if authenticated:
            await self.app(scope, receive, send)
            return

        if scope["type"] == "websocket":
            await send({"type": "websocket.close", "code": 4401, "reason": "Authentication required"})
            return
        if path == _LOGIN_PATH:
            await self._send(send, 405, b"Method not allowed")
            return
        if method in ("GET", "HEAD"):
            await self._send(send, 303, b"", [(b"location", b"/login")])
            return
        await self._send(send, 401, b"Authentication required", [(b"www-authenticate", b'Bearer realm="Scramjet"')])
