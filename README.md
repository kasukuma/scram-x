# Generic Scramjet Proxy (Python + Bare Server)

`youtube_scramjet_proxy.py` を参考に、YouTube固有の処理を除いて全サイト向けにしたScramjetプロキシです。FastAPIアプリがHTTP relayと画面を提供し、別のNode.jsサービスがTompHTTP Bare Serverを提供します。Dockerは不要ですが、Bare ServerにはNode.jsが必要です。

初期画面は **Hello, world!** で、URLを入力して「開く」まで外部サイトを読み込みません。Bare URLが設定済みなら標準の通信方式はBare Serverで、HTTP/HTTPSはPythonの`/http-relay`を先に使い、relayの通信失敗や403時はBare transportへ切り替えます。WebSocketはBare transportを使います。`HTTP relay only`を選ぶとBare/Wispへfallbackせず、HTTP/HTTPSだけを中継します（WebSocketは非対応）。Bare URLが未設定の環境では画面起動のためHTTP relay onlyを自動選択します。Libcurl/Epoxyは互換性のため残してあり、Wisp endpointをfallbackに使います。

## ローカル起動

別々のターミナルで起動します。

```bash
# Terminal 1: TompHTTP Bare Server
cd bare-server
npm ci
BARE_ALLOWED_ORIGINS=http://127.0.0.1:8000 PORT=8081 npm start
```

```bash
# Terminal 2: FastAPI / Scramjet
python -m venv .venv
. .venv/bin/activate
pip install -r requirements.txt
BARE_SERVER_URL=http://127.0.0.1:8081/bare/ uvicorn app:app --host 0.0.0.0 --port 8000
```

開くURLは `http://127.0.0.1:8000/` です。Bareサービスのhealth checkは`/healthz`です。開発環境では`BARE_ALLOWED_ORIGINS`を画面Originと完全一致させてください。

## Render設定

`render.yaml`はPythonサービスとNode Bareサービスの2つを定義します。Blueprint設定時に、Pythonサービスの`BARE_SERVER_URL`へBareサービスのHTTPS URLと`/bare/`を付けた値を設定します。Bareサービスの`BARE_ALLOWED_ORIGINS`にはPythonサービスのOriginを設定します。例：

- `BARE_SERVER_URL=https://your-bare-service.onrender.com/bare/`
- `BARE_ALLOWED_ORIGINS=https://your-scramjet-service.onrender.com`

両サービスをHTTPSで公開し、URLやOriginを変更した後はサービスを再起動してください。この作業ではGitHubへのpushやRenderへのdeployはしていません。

## 通信制限と履歴

Python HTTP relayはHTTP/HTTPSの80・443番ポートだけを許可します。宛先DNSが一つでも非公開IPを返す場合は拒否し、接続時には検査済みIPへ固定します。redirect先も個別に再検査します。要求frameは最大16 MiB、応答は最大12 MiBです。

Bare ServerはHTTP/HTTPS/WS/WSSと有効なTCP port 1–65535を受け付け、DNS結果がすべてpublic/global IPである宛先だけを許可します。Bare側の同時接続上限はクライアントIPごとに128です。旧Wisp実装も互換性のため残し、1 WebSocketあたり最大128 streams、1–65535 port、public/global IP限定を維持しています。

アプリ独自の閲覧履歴一覧、URLのlocal/session storage保存・復元はありません。親ページのURLは対象ページに合わせて書き換えず、サーバーも訪問先URLをログに記録しません。ただし閲覧先サイト自身のCookieやブラウザー側storageの利用までは抑止しません。

## 固定バージョン

Python requirementsは`fastapi==0.141.1`、`uvicorn==0.52.4`、`httpx==0.28.1`、`websockets==17.1`、`curl_cffi==0.16.2`です。Browser assetsはScramjet `2.0.67-alpha.2`、Controller `0.0.14`、Utils `0.0.3`、Libcurl `2.0.5`、Epoxy `3.0.1`、`@mercuryworkshop/bare-transport@1.0.0`に固定しています。Bare transportは新APIの`@mercuryworkshop/proxy-transports`に依存し、旧`bare-mux`は使用しません。Node Bare Serverは`@tomphttp/bare-server-node@2.0.6`です。

`@tomphttp/bare-server-node`はGPL-3.0、`@mercuryworkshop/bare-transport`はLGPL-3.0です。公開・再配布の前に両方のライセンス条件を確認してください。スクリーンショットと試験結果は[`evidence/BARE_HTTP_RELAY_VALIDATION.md`](evidence/BARE_HTTP_RELAY_VALIDATION.md)にあります。
