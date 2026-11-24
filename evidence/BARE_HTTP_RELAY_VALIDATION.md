# ローカル動作検証レポート

実施日: 2026-11-24。FastAPIアプリを`127.0.0.1:8000`、TompHTTP Bare Serverを`127.0.0.1:8081`で起動し、Linux上のChromiumとPlaywright/WebKitで確認しました。WebKitはLinux上のテストエンジンであり、iPad実機Safariではありません。

## 確認結果

- 起動時に外部サイトへ移動せず、初期画面に`Hello, world!`を表示しました。選択中の標準transportはBare Serverです。初期画面の画像は[`hello-bare-chromium.png`](hello-bare-chromium.png)です。
- `HTTP relay only`を追加し、Bare URLを未設定にしても自動的にHTTP relay専用で起動することを確認しました。`example.com`を表示し、relay処理2件・Bare/Wisp要求0件でした。試験時にrelayを503にした場合も、Bare/Wispへfallbackしないことを確認しました。証拠画像は[`hello-http-relay-only.png`](hello-http-relay-only.png)と[`http-relay-only-example.png`](http-relay-only-example.png)です。このモードはWebSocket非対応です。
- `BARE_SERVER_URL`を設定した場合はBare Serverが既定選択のままになり、HTTP relayを403にした試験で公式Bare transportに切り替わってExample Domainを表示しました。Bare endpointの応答は200でした。証拠画像は[`bare-fallback-after-proxy-transport-update.png`](bare-fallback-after-proxy-transport-update.png)です。
- Scramjet 2用`ProxyTransport`契約の`init()`、`ready`、`request()`、`connect()`をアダプターが公開するよう実装しました。
- Bare transport経由でGoogleのトップページを開き、ページ本文を表示しました。証拠画像は[`google_bare_webkit.png`](google_bare_webkit.png)です。
- Bare transport経由でYouTubeのトップページを開き、ページ本文を表示しました。証拠画像は[`youtube_bare_webkit.png`](youtube_bare_webkit.png)です。ログインや動画の再生は試していません。
- Bare Serverを通した`example.com`のHTTP応答を確認し、Bare WSS echoも送受信成功しました。
- HTTP relayをテスト時だけ403にするブラウザー側フックを使うと、`example.com`がBare経由へfallbackし、Bare endpointが200を返して`Example Domain`本文を表示することを再確認しました。これはfallback動作の試験であり、403フックは成果物には含まれません。
- HTTP relayはHTTP/HTTPSの80・443番制限、loopback拒否、混在DNS（publicとprivate）拒否、接続先IP固定、redirect先の再検査を確認しました。16 MiBを超える要求と12 MiBを超える応答は拒否する設計・制限を確認し、relayのHTTP framingも動作確認しました。
- Bare ServerのOrigin制限、DNS解決先がすべてpublic/global IPの場合に限定する検査、DNS lookupの固定、1クライアントあたり最大128同時接続の設定を確認しました。Bareの宛先TCP portは1–65535です。旧Wisp互換コードも残っており、最大128 streams、public/global IP検査、port 1–65535の制限を維持しています。
- 最終チェックでは`python -m py_compile app.py scramjet_proxy.py`と`node --check bare-server/index.cjs`が成功しました。FastAPIとBare Serverの`/healthz`は両方200を返し、Scramjet JS/WASM、Controller API、Bare transport資材も200でした。`/http-relay`へのGETはPOST専用routeのため405になります。Pythonの5依存はすべて指定バージョンで、Bare Server npm lockは2.0.6（GPL-3.0）です。

機械可読な試験概要は[`bare-browser-test-results.json`](bare-browser-test-results.json)です。

## 試験上の制約

iPadOSの実機Safariでは試していません。WebKitのLinux試験はiPad Safariの互換性を保証しません。Google/YouTubeへのログイン、YouTube動画再生、長時間利用、Renderへのdeploy後の公開環境試験も行っていません。外部サイト側の認証・Cookie・地域制限・bot対策によって表示内容は変わることがあります。

このアプリは独自の閲覧履歴を保存しません。ただし対象サイトがCookieやブラウザーstorageを使うことまでは防止しません。公開前に、Node Bare ServerのGPL-3.0ライセンス条件を確認してください。[2]

## 関連資料

Scramjet `2.0.67-alpha.2` / Controller `0.0.14`はScramjet 2系です。旧`bare-mux`は使わず、BareClientは公式`bare-transport@1.0.0`から読み込みます。公式Bare transportはScramjet 2が受け取る新しい`ProxyTransport` interfaceを実装し、npm metadataで`@mercuryworkshop/proxy-transports` `^1.0.2`を依存に宣言しています。[1] [3] [4] 現在のproxy-transports最新dist-tagは`1.0.2`です。[5] Bare ServerはTompHTTPのNode実装です。[2] バージョン・接続方式の検討履歴は[`BARE_TRANSPORT_RESEARCH.md`](BARE_TRANSPORT_RESEARCH.md)を参照してください。

## References

[1]: https://github.com/MercuryWorkshop/bare-transport "MercuryWorkshop bare-transport repository"
[2]: https://github.com/tomphttp/bare-server-node "TompHTTP bare-server-node repository"
[3]: https://github.com/MercuryWorkshop/proxy-transports "MercuryWorkshop proxy-transports repository"
[4]: https://registry.npmjs.org/@mercuryworkshop%2Fbare-transport/latest "npm metadata for MercuryWorkshop bare-transport"
[5]: https://registry.npmjs.org/@mercuryworkshop%2Fproxy-transports/latest "npm metadata for MercuryWorkshop proxy-transports"
