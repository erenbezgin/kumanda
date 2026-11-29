# kumanda köprü protokolü (v1)

Köprü ile istemciler (telefon uygulaması, HTML test sayfası) arasındaki WebSocket
protokolü. Mesajlar **JSON-RPC 2.0** biçimindedir ve adlar **ACP (Agent Client
Protocol)** kavramlarından alınmıştır. Her agent adapter'ı (şimdilik Claude; ileride
Gemini, Codex, agy) kendi olaylarını bu tek şemaya çevirir. İstemci hangi agent'ın
çalıştığını bilmek zorunda kalmaz.

Aşağıda her öğe iki gruptan birine girer:

- **ACP**: ACP'deki ad ve biçimle aynı.
- **uzantı**: kumanda'ya özgü. ACP'de yok ya da farklı.

Bölüm 9'da tam eşleme tablosu var.

---

## 1. Bağlantı

| | |
|---|---|
| Adres | `ws://<host>:<port>/ws` (varsayılan `ws://127.0.0.1:8765/ws`) |
| Çerçeve | Her text frame tek bir JSON-RPC 2.0 nesnesi. Binary frame kullanılmaz. |
| Canlılık | Sunucu her 20 sn'de WebSocket ping gönderir (uvicorn varsayılanı). |
| En büyük mesaj | 4 MB |

İstek nesnelerinde `"jsonrpc": "2.0"` zorunludur. `id` taşıyan istek bir cevap alır,
`id` taşımayan istek bildirimdir (notification) ve cevap almaz.

---

## 2. Kimlik doğrulama: `initialize`

Bağlantı açıldıktan sonra **ilk mesaj**, geçerli token'lı bir `initialize` olmak
zorundadır. 10 saniye içinde gelmezse bağlantı `4408` koduyla kapanır. Token yanlışsa,
eksikse ya da ilk mesaj başka bir şeyse, sunucu önce `-32000` hata cevabı gönderir,
sonra bağlantıyı `4401` koduyla kapatır.

Token hiçbir zaman URL'de taşınmaz. Eşleştirme QR kodundaki adres
`http://<host>:<port>/#token=<token>` biçimindedir. `#` sonrası (fragment) tarayıcı
tarafından sunucuya gönderilmez, bu yüzden token sunucu loglarına düşmez.

```json
{"jsonrpc": "2.0", "id": 1, "method": "initialize",
 "params": {"token": "<token>", "lastSeq": 41,
            "clientInfo": {"name": "kumanda-android", "version": "0.1.0"}}}
```

| Parametre | Tür | |
|---|---|---|
| `token` | string | **uzantı.** ACP'de kimlik doğrulama ayrı bir `authenticate` çağrısıdır. |
| `lastSeq` | int \| null | İstemcinin gördüğü son `seq`. Bölüm 5'e bakın. |
| `clientInfo` | object | Serbest; yalnızca loglanır. |

Cevap:

```json
{"jsonrpc": "2.0", "id": 1, "result": {
  "protocolVersion": 1,
  "agentInfo": {"name": "kumanda-bridge", "title": "kumanda bridge", "version": "0.1.0"},
  "agents": [
    {"id": "claude", "title": "Claude Code", "status": "available", "message": "Hazır"},
    {"id": "codex", "title": "Codex", "status": "available", "message": "Hazır"},
    {"id": "gemini", "title": "Gemini CLI", "status": "not_logged_in",
     "message": "GEMINI_API_KEY ayarlanmamış. …"}],
  "sessions": [
    {"sessionId": "sess_3f…", "agent": "claude", "cwd": "C:\\projeler\\app", "state": "idle",
     "createdAt": "2026-11-29T15:17:53.112Z", "closedAt": null, "closeReason": null,
     "agentSessionId": "64836f99-…"}
  ],
  "latestSeq": 57,
  "replay": {"count": 16, "truncated": false},
  "pendingPermissions": 1,
  "permissionTimeoutSeconds": 600
}}
```

`agents` (**uzantı**) köprünün tanıdığı her agent'ı ve durumunu verir:

| `status` | Anlamı |
|---|---|
| `available` | Kurulu ve giriş yapılmış; oturum açılabilir. |
| `not_installed` | CLI bulunamadı. |
| `not_logged_in` | CLI var ama giriş/anahtar yok. |

`message` kullanıcıya gösterilecek kısa açıklamadır (Türkçe): ne eksik, nasıl
düzeltilir. Durum dosya ve ortam değişkenlerine bakılarak bulunur, 30 sn önbellekte
tutulur. Bu yüzden `available` görünen bir agent yine de başlayamazsa `session/new`
nedenini `-32004` ile söyler. Agent'lar ve nasıl çalıştırıldıkları için bölüm 10'a
bakın.

Cevaptan hemen sonra sırasıyla şunlar gelir: kaçırılan olaylar (replay), bekleyen
onay istekleri, ardından canlı akış.

---

## 3. İstemci → sunucu yöntemleri

| Yöntem | Parametreler | Sonuç | Hatalar | |
|---|---|---|---|---|
| `initialize` | bölüm 2 | bölüm 2 | `-32000` | ACP (+token) |
| `session/new` | `cwd`: mutlak klasör yolu, `agent?` | `{sessionId, cwd}` (`cwd` gerçek yol) | `-32001`, `-32004`, `-32602` | ACP (+`agent`) |
| `session/prompt` | `sessionId`, `prompt`: ContentBlock[] | **Turn bitince**: `{stopReason, status}` | `-32002`, `-32003`, `-32602` | ACP |
| `session/cancel` | `sessionId` | `{cancelled: bool}` | `-32002` | ACP |
| `session/close` | `sessionId` | `{}` | `-32002` | uzantı |
| `session/list` | — | `{sessions: [...]}` (en yeni 50) | — | uzantı |
| `session/history` | `sessionId`, `beforeSeq?`, `limit?` (1–1000, varsayılan 200) | `{events: [...], hasMore}` | `-32002`, `-32602` | uzantı |
| `folders/list` | `path?`: mutlak klasör yolu | `{path, parent, folders: [{name, path}], truncated}` | `-32001` | uzantı |

Ayrıntılar:

- **`session/new`**: `cwd` config'teki `allowed_roots` klasörlerinden birinin kendisi
  ya da içinde olmalı. Göreli yol, var olmayan klasör, `..` ile dışarı çıkma, dışarıyı
  gösteren junction/symlink, liste boşken herhangi bir yol: hepsi `-32001` ile
  reddedilir. `agent` (**uzantı**, isteğe bağlı): `claude`, `codex` ya da `gemini`;
  verilmezse `claude`. Bilinmeyen bir ad `-32602`, `available` olmayan bir agent ise
  durum mesajıyla birlikte `-32004` alır. Aynı klasörde, aynı ya da farklı agent'larla
  birden fazla oturum aynı anda açık olabilir; köprü bunu engellemez, istemci
  kullanıcıyı uyarmalıdır (agent'lar aynı dosyaları değiştirebilir).
- **`session/prompt`**: `prompt` şimdilik yalnızca `{"type": "text", "text": "..."}`
  bloklarından oluşabilir. Bir oturumda aynı anda tek prompt çalışır, ikincisi
  `-32003` alır. ACP'de olduğu gibi cevap turn bittiğinde gelir. İstemci bu arada
  koparsa cevap kaybolur, ama aynı bilgi `turn_end` olayıyla herkese gider. Bu yüzden
  istemciler `turn_end`'e güvenmeli.
- **`session/cancel`**: ACP'de bildirimdir (`id`'siz). `id` ile gönderilirse cevap da
  verilir. Çalışan turn'ü durdurur. Turn bir onay bekliyorsa o onay `deny_and_stop`
  ile kapanır.
- **`session/close`**: bekleyen onaylar `deny_and_stop` ile kapanır, çalışan turn
  kesilir, agent süreci **alt süreç ağacıyla birlikte** sonlandırılır (Windows Job
  Object).
- **`session/history`**: bir oturumun (açık ya da kapalı) kayıtlı olaylarını döner.
  `events`, `session/update` bildirimlerinin `params` nesneleridir (`sessionId`, `seq`,
  `ts`, `update`), eskiden yeniye sıralıdır. Her çağrı, `seq < beforeSeq` olanların
  (`beforeSeq` yoksa hepsinin) en yeni `limit` tanesini döner. Daha eskileri varsa
  `hasMore` `true` olur; sonraki sayfa için ilk olayın `seq`'i `beforeSeq` olarak
  verilir. Replay penceresine (bölüm 5) girmeyen eski oturumları göstermek içindir.
  Bekleyen onaylar burada değil, `initialize`'dan sonra gelir.
- **`folders/list`**: istemcinin `session/new` için klasör seçtirmesine yarar. `path`
  verilmezse `allowed_roots` klasörlerini döner (`path` ve `parent` `null`, liste boş
  olabilir). `path` bir izinli kökün kendisi ya da içindeyse alt klasörlerini ada göre
  sıralı döner. Gizli klasörler (`.` ile başlayanlar, Windows'ta gizli ya da sistem
  olanlar) ve izinli köklerin dışına çıkan junction/symlink'ler listelenmez. `parent` bir
  üst klasördür, kökteyken `null`. En fazla 500 klasör döner, fazlası varsa `truncated`
  `true` olur. `path` için `session/new`'deki kontrollerin aynısı geçerlidir.

  ```json
  → {"jsonrpc": "2.0", "id": 5, "method": "folders/list", "params": {"path": "C:\\projeler"}}
  ← {"jsonrpc": "2.0", "id": 5, "result": {"path": "C:\\projeler", "parent": null,
     "folders": [{"name": "app", "path": "C:\\projeler\\app"}], "truncated": false}}
  ```

### Onay cevabı (sunucunun isteğine JSON-RPC cevabı)

`session/request_permission` isteğine (bölüm 4.2) verilen cevap normal bir JSON-RPC
cevabıdır. `id`, isteğin `id`'sidir (`perm_…`).

```json
{"jsonrpc": "2.0", "id": "perm_7a36…",
 "result": {"outcome": {"outcome": "selected", "optionId": "deny"},
            "message": "Önce testleri çalıştır."}}
```

| `outcome` | Anlamı |
|---|---|
| `{"outcome": "selected", "optionId": "allow"}` | İzin ver. Araç, gösterilen girdiyle çalışır. |
| `{"outcome": "selected", "optionId": "deny"}` | Reddet. Agent'a bildirilir ve turn **devam eder**. |
| `{"outcome": "selected", "optionId": "deny_and_stop"}` | Reddet ve turn'ü **durdur**. |
| `{"outcome": "cancelled"}` | ACP'deki iptal. `deny_and_stop` gibi işlenir. |

- `message` (**uzantı**, isteğe bağlı, en fazla 2000 karakter): yalnızca `deny` ile
  agent'a iletilir. Claude'da red mesajına eklenir. Codex'in onay cevabında metin alanı
  olmadığı için not, çalışan turn'e `turn/steer` ile kullanıcı girdisi olarak eklenir.
  Gemini'ye (ACP'de alan yok) iletilemez. Her durumda `permission_resolved` olayında
  kayıtlıdır.
- `result` yerine `error` dönmek `deny` sayılır.
- İlk geçerli cevap kazanır. Sonraki cevaplar yok sayılır.

---

## 4. Sunucu → istemci

### 4.1 `session/update` bildirimi

```json
{"jsonrpc": "2.0", "method": "session/update",
 "params": {"sessionId": "sess_3f…", "seq": 58, "ts": "2026-11-29T15:18:04.511Z",
            "update": {"sessionUpdate": "agent_message_chunk",
                       "content": {"type": "text", "text": "merhaba"}}}}
```

`seq` (köprü genelinde artan sayı) ve `ts` (UTC, ISO 8601) **uzantıdır**. Her olay
SQLite'a yazılır.

| `sessionUpdate` | Alanlar | |
|---|---|---|
| `user_message_chunk` | `content`: `{type: "text", text}` | ACP |
| `agent_message_chunk` | `content` | ACP |
| `agent_thought_chunk` | `content` (düşünme metni) | ACP |
| `tool_call` | `toolCallId`, `title`, `kind`, `status: "pending"`, `rawInput`, `locations?`, `toolName`ᵘ, `parentToolCallId?`ᵘ | ACP |
| `tool_call_update` | `toolCallId`, `status: "completed" \| "failed"`, `content?: [{type: "content", content: {type: "text", text}}]`, `parentToolCallId?`ᵘ | ACP |
| `session_state` | `state: "idle" \| "running" \| "closed"`, `reason?`, `message?`, `agent?`, `cwd?` | uzantı |
| `turn_end` | aşağıda | uzantı |
| `permission_requested` | `permissionId`, `toolCall`, `expiresAt` | uzantı |
| `permission_resolved` | `permissionId`, `toolCallId`, `optionId`, `decidedBy`, `note?` | uzantı |
| `agent_error` | `message` | uzantı |

ᵘ = ACP yapısına eklenmiş uzantı alanı.

- **`kind`** (ACP ToolKind): `read`, `edit`, `search`, `execute`, `fetch`, `think`,
  `switch_mode`, `other`.
- **`parentToolCallId`**: olay bir alt-agent'ın (Task aracı) içinden geliyorsa onu
  başlatan araç çağrısı.
- 20.000 karakteri aşan metinler kısaltılır ve sonuna `…[truncated N chars]` eklenir.

**`turn_end`**: her prompt'un sonunda tek bir kez gelir.

| Alan | Değerler |
|---|---|
| `status` | `completed`, `cancelled_by_user`, `error` |
| `stopReason` | ACP StopReason: `end_turn`, `max_tokens`, `max_turn_requests`, `refusal`, `cancelled`. Hata durumunda `null`. |
| `isError` | bool. `cancelled_by_user` hiçbir zaman hata değildir. |
| `subtype`, `terminalReason` | Agent'ın kendi bitiş bilgisi (Claude: `success`, `error_during_execution`, … / `completed`, `aborted_tools`, …) |
| `durationMs`, `numTurns`, `costUsd` | Ölçümler |
| `errorMessage?` | yalnızca `status: "error"` iken |

`cancelled_by_user` kuralı (Claude): köprünün kendi kestiği bir turn'ün
`error_during_execution` sonucu, ya da CLI'ın `aborted_*` bitiş nedeni bildirdiği
turn. Kesmenin kaynağı `deny_and_stop`, `session/cancel` veya `session/close` olabilir.

**`session_state.reason`** (`closed` için): `client`, `agent_exited`,
`bridge_shutdown`, `bridge_restart`, `start_failed`.

**`permission_resolved.decidedBy`**: `client`, `timeout`, `cancel`, `session_closed`,
`bridge_restart`, `aborted`.

### 4.2 `session/request_permission` isteği

Agent bir araç için izin istediğinde **bağlı her istemciye** gider. `id`, onayın
kimliğidir.

```json
{"jsonrpc": "2.0", "id": "perm_7a36…", "method": "session/request_permission",
 "params": {
   "sessionId": "sess_3f…",
   "permissionId": "perm_7a36…",
   "toolCall": {"toolCallId": "toolu_01…", "toolName": "Write",
                "title": "Write C:\\projeler\\app\\hello.txt", "kind": "edit",
                "status": "pending",
                "rawInput": {"file_path": "C:\\projeler\\app\\hello.txt", "content": "selam"},
                "locations": [{"path": "C:\\projeler\\app\\hello.txt"}]},
   "options": [
     {"optionId": "allow", "name": "Allow", "kind": "allow_once"},
     {"optionId": "deny", "name": "Deny", "kind": "reject_once"},
     {"optionId": "deny_and_stop", "name": "Deny and stop", "kind": "reject_once"}],
   "expiresAt": "2026-11-29T15:28:07.000Z",
   "displayName": "Write",
   "description": "hello.txt"}}
```

- `toolCall` ACP'deki ToolCallUpdate'tir. `title` varsa CLI'ın hazır cümlesidir
  (ör. "Claude wants to write hello.txt").
- İsteğe bağlı uzantı alanları: `displayName`, `description`, `blockedPath` (izin
  dışı bir yola erişim varsa), `decisionReason`, `agentId`.
- `expiresAt` anına kadar cevap gelmezse onay **otomatik `deny`** olur
  (`decidedBy: "timeout"`). Süre config'teki `permissions.timeout_seconds`
  (varsayılan 600) ile ayarlanır.
- Sonuç her durumda `permission_resolved` olayıyla herkese duyurulur. İstemciler açık
  diyaloglarını bu olayla kapatmalıdır.

---

## 5. Yeniden bağlanma ve geçmiş

- Her `session/update` köprü genelinde artan bir `seq` alır ve SQLite'a yazılır
  (`<data_dir>/kumanda.db`).
- `initialize.lastSeq` verilirse `seq > lastSeq` olan olaylar gönderilir. Verilmezse
  son olaylar gönderilir. Her iki durumda da en fazla `replay_limit` (varsayılan 200)
  olay gider, eskiden yeniye sıralı. Daha fazlası varsa en yenileri gönderilir ve
  `replay.truncated` `true` olur. Pencereye girmeyen olaylar oturum başına
  `session/history` ile alınabilir.
- Ardından **bekleyen tüm onaylar** aynı `id`'lerle yeniden
  `session/request_permission` olarak gönderilir. İstemci `id`'ye göre tekrarı ayıklar.
- Sıra garantisi: `initialize` cevabı → replay → bekleyen onaylar → canlı akış. Arada
  boşluk ya da tekrar olmaz. İstemci yine de `seq <= sonGörülen` olanları atlamalıdır.
- Köprü yeniden başlarsa önceki çalışmadan kalan açık oturumlar `closed`
  (`reason: "bridge_restart"`) olur, bekleyen onaylar `deny_and_stop`
  (`decidedBy: "bridge_restart"`) ile kapanır. Agent süreçleri zaten köprüyle
  birlikte ölmüştür.

---

## 6. Oturum yaşam döngüsü

```
session/new ──► idle ──session/prompt──► running ──turn_end──► idle
                 │                          │
                 └──────── session/close, agent çıkışı, köprü kapanışı ──► closed
```

- Oturum açılınca agent süreci başlar ve oturum kapanana kadar yaşar. Turn'ler aynı
  süreçte, aynı konuşma bağlamında çalışır.
- Süreç bir Windows Job Object'e bağlanır. Oturum kapanınca, agent kendi kendine
  çıkınca ya da köprü çökünce, agent'ın başlattığı her alt süreç de (shell'ler, MCP
  sunucuları) sonlandırılır.

---

## 7. Hata kodları

| Kod | Ad | Ne zaman |
|---|---|---|
| `-32700` | parse error | Geçersiz JSON |
| `-32600` | invalid request | JSON-RPC 2.0 nesnesi değil; ikinci `initialize` |
| `-32601` | method not found | Bilinmeyen yöntem |
| `-32602` | invalid params | Eksik/hatalı parametre (ör. boş prompt) |
| `-32603` | internal error | Beklenmeyen sunucu hatası |
| `-32000` | auth required | Token yok/yanlış (ACP'deki `auth_required` kodu) |
| `-32001` | path not allowed | `cwd` izinli köklerin dışında ya da geçersiz |
| `-32002` | session not found | Böyle açık bir oturum yok |
| `-32003` | session busy | Oturumda zaten bir prompt çalışıyor |
| `-32004` | agent start failed | Agent süreci başlatılamadı (ör. CLI bulunamadı) |

WebSocket kapanış kodları: `4401` yetkisiz, `4408` `initialize` zaman aşımı,
`1013` istemci mesajları yeterince hızlı okumuyor (kuyruk doldu).

---

## 8. Örnek akış

```text
→ {"jsonrpc":"2.0","id":1,"method":"initialize","params":{"token":"…","lastSeq":null}}
← {"jsonrpc":"2.0","id":1,"result":{"protocolVersion":1, … ,"pendingPermissions":0}}
→ {"jsonrpc":"2.0","id":2,"method":"session/new","params":{"cwd":"C:/projeler/app"}}
← session/update  session_state {state:"idle", agent:"claude", cwd:"C:\\projeler\\app"}
← {"jsonrpc":"2.0","id":2,"result":{"sessionId":"sess_3f…","cwd":"C:\\projeler\\app"}}
→ {"jsonrpc":"2.0","id":3,"method":"session/prompt",
   "params":{"sessionId":"sess_3f…","prompt":[{"type":"text","text":"hello.txt'ye selam yaz"}]}}
← session/update  user_message_chunk
← session/update  session_state {state:"running"}
← session/update  tool_call {toolCallId:"toolu_01…", title:"Write …hello.txt", kind:"edit"}
← session/update  permission_requested {permissionId:"perm_7a…"}
← {"jsonrpc":"2.0","id":"perm_7a…","method":"session/request_permission","params":{…}}
→ {"jsonrpc":"2.0","id":"perm_7a…","result":{"outcome":{"outcome":"selected","optionId":"allow"}}}
← session/update  permission_resolved {optionId:"allow", decidedBy:"client"}
← session/update  tool_call_update {toolCallId:"toolu_01…", status:"completed"}
← session/update  agent_message_chunk {"hello.txt oluşturuldu."}
← session/update  turn_end {status:"completed", stopReason:"end_turn", costUsd:0.08}
← session/update  session_state {state:"idle"}
← {"jsonrpc":"2.0","id":3,"result":{"stopReason":"end_turn","status":"completed"}}
```

---

## 9. ACP ile ilişki

**ACP ile aynı olanlar:**

- Yöntem adları: `initialize`, `session/new`, `session/prompt`, `session/cancel`,
  `session/update`, `session/request_permission`.
- `sessionUpdate` türleri `user_message_chunk`, `agent_message_chunk`,
  `agent_thought_chunk`, `tool_call`, `tool_call_update`.
- ToolCall alanları (`toolCallId`, `title`, `kind`, `status`, `rawInput`,
  `locations`, `content`).
- Onay seçeneği türleri (`allow_once`, `reject_once`) ve cevap biçimi
  (`outcome: selected | cancelled`).
- StopReason değerleri.
- Hata kodu `-32000` (auth).

**kumanda'nın farkları:**

- Token `initialize` içinde gelir.
- Yöntemler: `session/close`, `session/list`, `session/history`, `folders/list`.
- `params.seq`, `params.ts`.
- Olay türleri: `session_state`, `turn_end`, `permission_requested`,
  `permission_resolved`, `agent_error`.
- Alanlar: `toolName`, `parentToolCallId`, `session/new`'deki `agent`, `initialize`'daki `agents` durum listesi.
- Onay cevabındaki `message`.
- `deny_and_stop` seçeneği.
- Prompt cevabındaki `status`.
- Prompt yalnızca metin olabilir.
- Köprü araçları kendi bilgisayarında çalıştırır. Bu yüzden ACP'nin istemci tarafı
  `fs/*` ve `terminal/*` yetenekleri kullanılmaz.

## 10. Agent'lar

| Agent | Nasıl çalışır | Onaylar |
|---|---|---|
| `claude` | `claude-agent-sdk` (Python), CLI: `claude.cli_path` ya da npm'in `claude.exe`'si | SDK'nın `can_use_tool` geri çağrısı |
| `codex` | `codex app-server` (stdio JSON-RPC, v2 API) | `item/commandExecution/requestApproval`, `item/fileChange/requestApproval`, `item/permissions/requestApproval` (ve v1 `execCommandApproval` / `applyPatchApproval`) |
| `gemini` | `node gemini.js --acp` (ACP, stdio) | ACP `session/request_permission` |

Her agent süreci bir Windows Job Object'e bağlanır; oturum kapanınca alt süreçleriyle
birlikte sonlanır (Gemini tek başına ~18 süreçlik bir ağaç açar, cmd.exe sarmalayıcısı
kullanılmaz).

**Codex.** `codex.cli_path`, yoksa PATH'teki `codex.exe`, npm'in `@openai/codex`
paketi, Codex masaüstü uygulamasının gömülü `codex.exe`'si (MSIX paket kaydından
bulunur) sırasıyla aranır. Giriş: `~/.codex/auth.json` ya da `OPENAI_API_KEY`.
Thread'ler `approvalPolicy: "untrusted"` ve `sandbox: "danger-full-access"` ile
açılır: Codex bilinen salt-okur komutlar dışında her şey için onay ister ve onay
telefona gelir. Sandbox kapalıdır, çünkü Windows'ta sandbox'lı modlar komutu `C:\`
klasöründe çalıştırıyor (göreli yollar proje dışına düşüyor, listeleme `C:\`'yi
gösteriyor; bkz. FINDINGS.md). Eşleme:

| Codex | Ortak şema |
|---|---|
| `agentMessage` öğesi | `agent_message_chunk` (aynı turn'deki ikinci mesaj boş satırla ayrılır) |
| `reasoning`, `plan` öğesi | `agent_thought_chunk` |
| `commandExecution` | `tool_call` (`kind: execute`, `toolName: Shell`, PowerShell sarmalayıcısı atılmış komut) |
| `fileChange` | `tool_call` (`kind: edit`, `toolName: Edit`, değişiklikler `rawInput.changes`) |
| `mcpToolCall`, `dynamicToolCall`, `webSearch` | `tool_call` |
| öğe bitişi | `tool_call_update` (`declined` → `failed`) |
| `turn/completed` | `turn_end` (`interrupted` → `cancelled_by_user`, `failed` → `error`) |
| `allow` / `deny` / `deny_and_stop` | `accept` / `decline` / `cancel` |

**Gemini.** `gemini.cli_path` (gemini.js ya da exe), yoksa npm'in
`@google/gemini-cli` paketi. Giriş için `GEMINI_API_KEY` (ya da `GOOGLE_API_KEY`,
Vertex AI) gerekir: Google hesabıyla giriş bu istemci için artık reddediliyor. ACP
güncellemeleri olduğu gibi geçer; agent'ın prompt yankısı, plan ve komut listesi
gösterilmez. `deny_and_stop` → `cancelled` cevabı ve `session/cancel`.
