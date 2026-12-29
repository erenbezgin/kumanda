# Ada (Dynamic Island) Bağlantı Rehberi

Windows masaüstü ada programının kumanda WebSocket protokolüne nasıl bağlanacağını özetler.

## 1. Bağlantı ve Kimlik Doğrulama

- Yalnızca yerel loopback adresine bağlanın: `ws://127.0.0.1:8765/ws` (`server.port`).
  **Tailscale portuna** (`tailscale.local_port`) bağlanmayın; `presence/set` oradan reddedilir.
- Token'ı asla URL'ye, loglara veya düz metin çıktılara yazmayın.
- İlk mesajda `initialize` gönderin ve `clientInfo.kind` alanını `"island"` yapın:

```json
{"jsonrpc":"2.0","id":1,"method":"initialize",
 "params":{"token":"<token>","lastSeq":null,
           "clientInfo":{"name":"kumanda-ada","kind":"island","version":"0.1.0"}}}
```

Cevap `sessions`, `presence: {"atPc": bool}` ve `latestSeq` alanlarını içerir; ardından
replay ve bekleyen `session/request_permission` istekleri gelir.

## 2. Oturum Durumlarını Okuma

- Durumlar `session/update` bildirimleriyle gelir (`params.seq` sırasını takip edin):
  - `session_state`: `idle`, `running`, `closed`
  - `turn_end`: `completed`, `cancelled_by_user`, `error`
  - `verification`: `running`, `passed`, `failed`, `timeout`, `cancelled`, `error`
  - `permission_requested` / `permission_resolved` / `agent_error`

## 3. Onayları Yanıtlama ve Odak Almama

- `session/request_permission` isteğine `allow`, `deny` veya `deny_and_stop` ile yanıt verin.
- **Yalnızca gerçek bir fare tıklamasından sonra** yanıtlayın; zamanlayıcı, hover veya
  klavye kısayoluyla otomatik onay/ret göndermeyin.
- `permission_resolved` geldiğinde açık onay kartını hemen kapatın.
- Pencere **asla odak (focus) almamalıdır** (Windows'ta `WS_EX_NOACTIVATE` kullanın).

## 4. Varlık Bildirimi (`presence/set`)

- **Yalnızca bilgisayar kilitsizken VE kullanıcı aktifken** (yakın zamanda fare/klavye
  girdisi varken) her **20 saniyede bir** yenileyin:

```json
{"jsonrpc":"2.0","id":2,"method":"presence/set","params":{"atPc":true}}
```

- Kilitlenince, boşta kalınca veya kapanmadan önce `{"atPc": false}` gönderin.
- Son yenilemeden **60 sn** sonra veya bağlantı kopunca köprü otomatik `false` yapar
  ve herkese `presence/changed {"atPc": bool}` bildirimi yollar.

## 5. Güvenlik Sınırları

- `presence` hiçbir onayı onaylamaz, reddetmez veya gizlemez; onaylar tüm istemcilere
  gider (telefon yalnızca bildirimini kısa süre geciktirebilir).
- `presence/set` yalnızca loopback, `kind: "island"` ve Tailscale dışı bağlantıda çalışır.
- Ada hiçbir RPC ile `checks.json` veya `switches.json` değiştiremez.
