# Bare transport実装用の公式確認事項

- [bare-mux repository](https://github.com/MercuryWorkshop/bare-mux) は2026-04-27にアーカイブされ、READMEにもdeprecatedと記載され、後継の`proxy-transports`を案内しています。READMEの例はBareMuxConnectionによるtransport登録ですが、旧Bare client例に該当します。
- [proxy-transports repository](https://github.com/MercuryWorkshop/proxy-transports) は`ProxyTransport` interfaceを定義します。主な要件は`init()`、`ready`、`request(remote, method, body, headers, signal)`、`connect(...)`で、connectは送信/close関数の組を返します。これは新しいtransport APIとしてScramjetとの接続点を検証する際の参照です。
- [MercuryWorkshop/bare-transport repository](https://github.com/MercuryWorkshop/bare-transport) はTompHTTP Bare Server用の`proxy-transports` transportです。READMEの例は`import BareClient from "@mercuryworkshop/bare-transport"`および`new BareClient("https://example.com/bare/")`です。従って新規実装は旧名`bare-as-module3`より、この現行リポジトリ/packageを優先候補とします。
- [tomphttp/bare-server-node repository](https://github.com/tomphttp/bare-server-node) はTompHTTP Bare ServerのNode.js実装です。READMEのquickstartは`npm install --global @tomphttp/bare-server-node`、`npx bare-server-node`、任意の`--port`/`--host`指定を示します。Bare serverはPython FastAPIプロセスとは別のNode.jsサービスとして運用する必要があります。

## 適用上の注意

ユーザー提供の例にある`@mercuryworkshop/bare-as-module3`と`bare-mux`は旧名称・旧経路の可能性があります。現在の公式リポジトリでは`bare-transport`と`proxy-transports`が参照されるため、Scramjet Controller `0.0.14`との実際の互換性を動作試験してから固定します。Bare serverの公開URLは自動的には決めず、独立したNodeサービスの公開URLを設定する必要があります。


## 実装と互換性の確認（2026-11-24）

Scramjet `2.0.67-alpha.2` / Controller `0.0.14`に対し、`@mercuryworkshop/bare-transport@1.0.0`をProxyTransportとして登録し、TompHTTP Bare Server `@tomphttp/bare-server-node@2.0.6`へ接続する構成でLinux ChromiumおよびPlaywright/WebKitの画面試験を実施しました。Google・YouTubeの本文表示、Bare HTTP応答、WSS echoを確認しています。さらに、HTTP relayを試験時だけ403にするとBare transportへfallbackしてExample Domainを表示する経路も再確認しました。実機iPad Safariは未検証です。詳細と画面証拠は[BARE_HTTP_RELAY_VALIDATION.md](BARE_HTTP_RELAY_VALIDATION.md)に記載しました。



## Scramjet 2 ProxyTransport適合確認（2026-11-24）

本体はScramjet `2.0.67-alpha.2` / Controller `0.0.14`を使い、`bare-mux`は使いません。ブラウザーtransportは公式`@mercuryworkshop/bare-transport@1.0.0`を読み込みます。同packageの説明はTompHTTP Bare Server向けの`proxy-transports` transportとし、npm metadataの依存に`@mercuryworkshop/proxy-transports: ^1.0.2`を宣言しています。公式`proxy-transports`のinterfaceは`init`, `ready`, `request`, `connect`を定義しており、アプリ側`RelayTransport`もその契約を実装します。配布ESMで`proxy-transports`を外部bare importしていないことも確認しました（bundle内に含まれます）。

Bare transportのnpm `latest`は`1.0.0`、proxy-transportsのnpm `latest`は`1.0.2`です。Bare Server Nodeのnpm `latest`は`2.0.6`です。出典は[bare-transport公式リポジトリ](https://github.com/MercuryWorkshop/bare-transport)、[proxy-transports公式リポジトリ](https://github.com/MercuryWorkshop/proxy-transports)、[Bare transport npm metadata](https://registry.npmjs.org/@mercuryworkshop%2Fbare-transport/latest)、[proxy-transports npm metadata](https://registry.npmjs.org/@mercuryworkshop%2Fproxy-transports/latest)、[TompHTTP Bare Server Node npm metadata](https://registry.npmjs.org/@tomphttp%2Fbare-server-node/latest)です。

別途追加した`HTTP relay only`はScramjet Controllerのtransport interfaceを満たすアダプターです。HTTP relay以外へfallbackせず、WebSocketは使えません。Bare URLが未設定でもこのモードで初期化してHTTPサイトを開けることをChromiumで確認しました。
