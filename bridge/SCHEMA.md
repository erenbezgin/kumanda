# kumanda köprü protokolü (v1)

Köprü ile istemciler (telefon uygulaması, HTML test sayfası) arasındaki WebSocket
protokolü. Mesajlar **JSON-RPC 2.0** biçimindedir ve adlar **ACP (Agent Client
Protocol)** kavramlarından alınmıştır. Her agent adapter'ı (Claude, Codex, Gemini CLI,
Antigravity `agy`) kendi olaylarını bu tek şemaya çevirir. İstemci hangi agent'ın
çalıştığını bilmek zorunda kalmaz.

Aşağıda her öğe iki gruptan birine girer:

- **ACP**: ACP'deki ad ve biçimle aynı.
- **uzantı**: kumanda'ya özgü. ACP'de yok ya da farklı.

Bölüm 9'da tam eşleme tablosu var. Dosyalar bölüm 11'de, terminal bölüm 12'de.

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

Köprü `--tailscale` ile çalışırken QR'daki ana adres Tailscale adresidir ve yerel adres
fragment'ta `addr` olarak gelir (URL-kodlu ya da düz; birden fazla olabilir):

```
https://<makine>.<tailnet>.ts.net/#token=<token>&addr=http://127.0.0.1:8765/
```

İstemci adresleri bu sırayla saklar ve dener: `https` adresi `wss://<ad>/ws` (port
yoksa 443, sertifika tam doğrulanır), `http` adresi `ws://<host>:<port>/ws` (port
yoksa 8765). Tailscale adresinden gelen bağlantılar ayrıca hesap kontrolünden geçer;
izin verilmeyen hesapta WebSocket el sıkışması HTTP 403 ile reddedilir. Token kontrolü
her adreste aynıdır.

```json
{"jsonrpc": "2.0", "id": 1, "method": "initialize",
 "params": {"token": "<token>", "lastSeq": 41,
            "clientInfo": {"name": "kumanda-android", "version": "0.1.0"}}}
```

| Parametre | Tür | |
|---|---|---|
| `token` | string | **uzantı.** ACP'de kimlik doğrulama ayrı bir `authenticate` çağrısıdır. |
| `lastSeq` | int \| null | İstemcinin gördüğü son `seq`. Bölüm 5'e bakın. |
| `clientInfo` | object | Serbest; yalnızca loglanır. Masaüstü ada istemcisi `kind: "island"` gönderir (`presence/set` için). |

Cevap:

```json
{"jsonrpc": "2.0", "id": 1, "result": {
  "protocolVersion": 1,
  "agentInfo": {"name": "kumanda-bridge", "title": "kumanda bridge", "version": "0.1.0"},
  "agents": [
    {"id": "claude", "title": "Claude Code", "status": "available", "message": "Hazır",
     "defaultBackend": "claude-code",
     "backends": [{"id": "claude-code", "title": "Claude Code", "status": "available", "message": "Hazır",
                   "models": [{"id": "opus", "name": "Opus 5.5", "description": "…",
                               "efforts": ["low", "medium", "high", "xhigh", "max"], "defaultEffort": null}],
                   "defaultModel": null, "modelsSource": "cli"}]},
    {"id": "codex", "title": "Codex", "status": "available", "message": "Hazır", "defaultBackend": "codex-cli",
     "backends": [ … ]},
    {"id": "gemini", "title": "Gemini", "status": "available", "message": "Hazır",
     "defaultBackend": "antigravity",
     "backends": [{"id": "gemini-cli", "title": "Gemini CLI", "status": "not_logged_in",
                   "message": "GEMINI_API_KEY ayarlanmamış. …", "models": [ … ], …},
                  {"id": "antigravity", "title": "Antigravity (agy)", "status": "available", …}]}],
  "ides": [{"id": "vscode", "title": "VS Code"}, {"id": "cursor", "title": "Cursor"}],
  "sessions": [
    {"sessionId": "sess_3f…", "agent": "claude", "cwd": "C:\\projeler\\app", "state": "idle",
     "createdAt": "2026-11-29T15:17:53.112Z", "closedAt": null, "closeReason": null,
     "agentSessionId": "64836f99-…", "backend": "claude-code", "model": "sonnet", "effort": "high",
     "verification": {"defined": false}}
  ],
  "latestSeq": 57,
  "replay": {"count": 16, "truncated": false},
  "pendingPermissions": 1,
  "permissionTimeoutSeconds": 600,
  "features": {"files": {"write": false, "maxEditBytes": 524288, "maxTransferBytes": 104857600, "chunkBytes": 262144},
               "terminal": {"enabled": false, "paired": false, "idleSeconds": 600, "maxTabs": 4}},
  "presence": {"atPc": false}
}}
```

`agents` (**uzantı**) köprünün tanıdığı her agent'ı ve durumunu verir:

| `status` | Anlamı |
|---|---|
| `available` | Kurulu ve giriş yapılmış; oturum açılabilir. |
| `not_installed` | CLI bulunamadı. |
| `not_logged_in` | CLI var ama giriş/anahtar yok. |

`message` kullanıcıya gösterilecek kısa açıklamadır (Türkçe): ne eksik, nasıl
düzeltilir. Durum dosya, ortam değişkenleri ve (agy için) Windows Kimlik Bilgisi
Yöneticisi'ne bakılarak bulunur, 30 sn önbellekte tutulur. Bu yüzden `available`
görünen bir agent yine de başlayamazsa `session/new` nedenini `-32004` ile söyler.
Agent'lar ve nasıl çalıştırıldıkları için bölüm 10'a bakın.

**Backend'ler (uzantı).** Bir agent bir model ailesidir; `backends` onu çalıştırabilen
programlardır (Gemini: `gemini-cli` ve `antigravity`). Her backend'in kendi `status` /
`message` değeri vardır. Agent'ın `status`, `message` ve `defaultBackend` değerleri
varsayılan backend'inkidir: çalışabilen ilk backend, yoksa çalışmaya en yakın olan.

**Modeller (uzantı).** Her backend `models` listesi taşır: `id` (`session/new`'e
verilecek değer), `name`, `description`, `efforts` (desteklenen reasoning seviyeleri,
boş olabilir) ve `defaultEffort` (bilinmiyorsa `null`). `defaultModel` backend'in
varsayılanıdır (bilinmiyorsa `null`; istemci "varsayılan" seçeneğini kendisi sunar).
`modelsSource`: `cli` (CLI'dan alındı) ya da `known` (köprünün bilinen listesi; CLI
henüz sorulmadı ya da cevap vermedi). Listeler köprü açılınca arka planda alınır, 10 dk
saklanır. Kaynaklar: Claude CLI'ın initialize cevabı, `codex app-server` →
`model/list`, `agy models`; Gemini CLI'ın listesi bilinen listedir.

**IDE'ler (uzantı).** `ides`, köprünün sabit kurulum yollarında bulduğu IDE'lerdir
(`vscode`, `antigravity`, `cursor`). `ide/open` yalnızca bunlarla çalışır.

Cevaptan hemen sonra sırasıyla şunlar gelir: kaçırılan olaylar (replay), bekleyen
onay istekleri, ardından canlı akış.

---

## 3. İstemci → sunucu yöntemleri

| Yöntem | Parametreler | Sonuç | Hatalar | |
|---|---|---|---|---|
| `initialize` | bölüm 2 | bölüm 2 | `-32000` | ACP (+token) |
| `session/new` | `cwd`: mutlak klasör yolu, `agent?`, `backend?`, `model?`, `effort?` | `{sessionId, cwd, backend, model, effort}` (`cwd` gerçek yol) | `-32001`, `-32004`, `-32602` | ACP (+seçenekler) |
| `session/prompt` | `sessionId`, `prompt`: ContentBlock[] | **Turn bitince**: `{stopReason, status}` | `-32002`, `-32003`, `-32602` | ACP |
| `session/cancel` | `sessionId` | `{cancelled: bool}` | `-32002` | ACP |
| `session/close` | `sessionId` | `{}` | `-32002` | uzantı |
| `session/list` | — | `{sessions: [...]}` (en yeni 50) | — | uzantı |
| `session/history` | `sessionId`, `beforeSeq?`, `limit?` (1–1000, varsayılan 200) | `{events: [...], hasMore}` | `-32002`, `-32602` | uzantı |
| `folders/list` | `path?`: mutlak klasör yolu | `{path, parent, folders: [{name, path}], truncated}` | `-32001` | uzantı |
| `agents/list` | `refresh?`: bool | `{agents, ides}` (bölüm 2'deki biçim) | — | uzantı |
| `ide/open` | `path`: klasör, `ide`: IDE kimliği | `{ide, path}` | `-32001`, `-32005` | uzantı |
| `git/status` | `path`: repo ya da içindeki klasör | bölüm 3.1 | `-32001`, `-32006`, `-32007` | uzantı |
| `git/log` | `path`, `limit?` (1–200, varsayılan 50), `skip?` | bölüm 3.1 | `-32001`, `-32006`, `-32007`, `-32602` | uzantı |
| `git/diff` | `path`, `commit?`, `file?` | bölüm 3.1 | `-32001`, `-32006`, `-32007`, `-32602` | uzantı |
| `git/commit` | `path`, `files`: `git/status` yolları (1–1000), `message`, `head`: görülen `head` ya da `null` | `{root, commit}`; bölüm 3.1 | `-32001`, `-32006`, `-32007`, `-32008`, `-32010`, `-32011`, `-32602` | uzantı; dosya yazma açıkken |
| `git/worktree_add` | `path`, `name?` | `{path, branch, root}`; bölüm 3.1 | `-32001`, `-32006`, `-32007`, `-32008` | uzantı; dosya yazma açıkken |
| `git/worktree_remove` | `path`: ayrı kopyanın klasörü | `{root}` | `-32001`, `-32006`, `-32007`, `-32008`, `-32602` | uzantı; dosya yazma açıkken |
| `session/set_approval_mode` | `sessionId`, `mode`, `duration?` | `{mode, duration, expiresAt}` | `-32002`, `-32602` | uzantı, bölüm 3.2 |
| `verification/run` | `sessionId` | `{state, command, exitCode, durationMs, tail}` | `-32002`, `-32003`, `-32602` | uzantı |
| `presence/set` | `atPc`: bool | `{atPc}` | `-32600`, `-32602` | uzantı |
| `files/*` | bölüm 11 | | | uzantı |
| `terminal/*` | bölüm 12 | | | uzantı |

Ayrıntılar:

- **`session/new`**: `cwd` config'teki `allowed_roots` klasörlerinden birinin kendisi
  ya da içinde olmalı. Göreli yol, var olmayan klasör, `..` ile dışarı çıkma, dışarıyı
  gösteren junction/symlink, liste boşken herhangi bir yol: hepsi `-32001` ile
  reddedilir. `agent` (**uzantı**, isteğe bağlı): `claude`, `codex` ya da `gemini`;
  verilmezse `claude`. Bilinmeyen bir ad `-32602`, `available` olmayan bir agent ise
  durum mesajıyla birlikte `-32004` alır. Seçenekler (**uzantı**, hepsi isteğe bağlı):
  `backend` (verilmezse agent'ın `defaultBackend`'i; bilinmeyen backend `-32602`,
  çalışamayan backend `-32004`), `model` (`models[].id`; verilmezse backend'in kendi
  varsayılanı) ve `effort` (`none`, `minimal`, `low`, `medium`, `high`, `xhigh`, `max`,
  `ultra`'dan biri; verilmezse varsayılan). `model` bir komut satırına gidebildiği için
  harf/rakamla başlamalı ve yalnızca `A-Z a-z 0-9 . _ : / @ [ ] -` içermelidir; aksi
  `-32602`. Gemini CLI'ın effort ayarı yoktur, `effort` verilirse `-32602`. Seçimler
  oturum kaydına yazılır ve `session/list`, `session_state` (`idle`) ile döner; model
  seçilmemişse agent'ın bildirdiği model (Claude, Codex) kaydedilir. Aynı klasörde, aynı ya da farklı agent'larla
  birden fazla oturum aynı anda açık olabilir; köprü bunu engellemez, istemci
  kullanıcıyı uyarmalıdır (agent'lar aynı dosyaları değiştirebilir).
- **`session/list`** ve `initialize.sessions` her oturumda ayrıca `title` (ilk isteğin ilk 120
  karakteri, yoksa `null`) ve `lastTurn` döner: `{status, endedAt, durationMs, changedFiles,
  verification}` ya da biten iş yoksa `null`. `verification` yalnız o işten sonraki kontrolün
  durumudur (`passed`, `failed`...), yoksa `null`.
- **`conversations/list`** → `{conversations: [{conversationId, cwd, title, updatedAt, active}]}`:
  bilgisayardaki Claude Code konuşmaları (masaüstü uygulaması, terminal, IDE), en yeni 30.
  Yalnız `allowed_roots` içinde başlamış olanlar listelenir; köprünün kendi oturumları
  listelenmez. `active`: son 2 dakikada yazılmış.
- **`conversations/read`** `{conversationId, before?, after?}` → aynı alanlar ve `{items, start, end,
  hasMore}`. `items`: `{id, role: user|agent|tool, text, ts, tool?, voice?}`. Konumsuz istek son
  sayfayı, `before: start` bir önceki sayfayı, `after: end` o andan sonra yazılanları verir.
  Araç girdisi, araç çıktısı, düşünme ve sistem metni **gönderilmez**; bilinen gizli bilgi
  biçimleri maskelenir. Konuşma dosyasına hiçbir şey yazılmaz.
- **`session/new`** `resume: conversationId` alırsa (yalnız Claude) o konuşmanın **kopyasından**
  devam eder; klasörü konuşma belirler, istemcinin `cwd` değeri kullanılmaz. Bilgisayardaki
  asıl konuşma değişmez. İlk `session_state` olayı `resumedFrom` taşır. Bulunamayan ya da
  izinli klasör dışındaki konuşma `-32002` döner.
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
- **`agents/list`**: agent durumlarını yeniden kontrol eder (önbelleksiz) ve `agents` ile
  `ides`'i döner. `refresh: true` ile model listelerini CLI'lardan yeniden alıp
  (birkaç saniye sürebilir) ondan sonra cevap verir. Yeni oturum ekranı açılırken
  çağrılabilir.
- **`ide/open`**: `path` (`session/new`'deki kontrollerle, `allowed_roots` içinde olmalı)
  klasörünü `ide` ile açar. `ide`, `initialize.ides`'teki kimliklerden biri olmalıdır;
  değilse `-32005`. Köprü IDE'nin kendi exe'sini klasör tek argüman olacak şekilde,
  shell ve `.cmd` sarmalayıcısı olmadan, ayrık süreç olarak başlatır (köprü kapansa da
  IDE açık kalır). IDE başlatılamazsa da `-32005`.
- **`verification/run`**: yalnızca PC'de tanımlı kontrol komutunu (`<data_dir>/checks.json`,
  `python -m kumanda_bridge check set`) yeniden çalıştırır; istemciden komut metni almaz.
  Tanımlı komut yoksa `-32602`, açık prompt sürüyorsa `-32003`. `session/list` ve
  `initialize.sessions` her oturum için `verification: {defined: bool}` taşır.
- **`presence/set`**: yalnızca `initialize.clientInfo.kind == "island"`, TCP eş adresi
  loopback ve Tailscale portu/başlıkları dışındaki bağlantılardan kabul edilir (aksi `-32600`).
  Bellekte tutulur, son yenilemeden 60 sn sonra veya bağlantı kopunca `false` olur. Her
  istemci `presence/changed` bildirimi (`{atPc}`) alır. Onayları hiçbir zaman onaylamaz,
  reddetmez veya gizlemez; ayrıntılar `bridge/ADA.md`.

### 3.1 Git (salt okunur, uzantı)

Uygulamanın "Değişiklikler" sekmesi içindir. Üç yöntemde de `path` bir repo ya da
repo içindeki bir klasördür; `allowed_roots` içinde olmalı, **reponun kökü de**
`allowed_roots` içinde olmalıdır (kökü izinli kökün üstünde olan repo `-32001` alır).
Dosya API'sinin kuralları dosya dosya burada da geçerlidir: ad ve her üst klasör, diskteki
dosyanın gerçek (junction/link sonrası) yolu ve her sabit bağlantı adı denetlenir.
Takip edilmeyen ve gerçek klasörü izinli köklerin dışında kalan adlar hiç listelenmez;
reddedilen dosyaların `git/status` sayıları 0'dır.
Repo değilse `-32006`, git başarısız olursa ya da yoksa `-32007`. Köprü git'i shell
olmadan argüman listesiyle çalıştırır; harici diff, textconv, fsmonitor ve pager
kapalıdır, isteğe bağlı kilitler alınmaz. Hiçbir yöntem repoyu değiştirmez.

**`git/status`** → `{root, branch, detached, head, upstream, ahead, behind, files, truncated, clean}`.
`files[]`: `{path, oldPath, index, worktree, kind, additions, deletions, binary}`.
`index`/`worktree` porcelain v2 kodlarıdır (`M`, `A`, `D`, `R`, `.`, `?`); `kind`:
`modified`, `added`, `deleted`, `renamed`, `copied`, `typechange`, `conflicted`,
`untracked`. Sayılar `HEAD`'e göre (staged + unstaged); takip edilmeyen küçük metin
dosyalarında satır sayısı. En fazla 1000 dosya (`truncated`).

**`git/commit`**, **`git/worktree_add`**, **`git/worktree_remove`** — "dosya yazma"
bilgisayardan açılmadıysa `-32008`. Commit yalnız `files` içindekileri alır (başka
sahnelenmiş dosya girmez); biri bile gizliyse hepsi reddedilir (`-32011`); `head`
değiştiyse ya da dosya artık değişmemişse `-32010`. Buradan **hiçbir git hook'u
çalışmaz**: commit hook'u olan depoda commit yapılmaz, `-32007` döner. Push yoktur.
Ayrı kopya `<repo>/.kumanda/<ad>` klasöründe, `kumanda/<ad>` dalında açılır ve commit
edilmemiş değişiklikleri içermez; commit edilmemiş işi ya da açık oturumu varken
silinmez, silinince dalı kalır.

**`git/log`** → `{root, commits, hasMore}`. `commits[]` (en yeniden eskiye):
`{hash, shortHash, author, authoredAt, committedAt, parents, subject, files, additions,
deletions, sessions}`. Merge commit'lerin sayıları ilk ebeveyne göredir. `sessions`:
commit'in atıldığı anda bu repoda (repo kökünde ya da içindeki bir klasörde) açık olan
oturumlar, `[{sessionId, agent}]`; eşleşme commit zamanı ile oturumun açılış–kapanış
aralığına bakılarak yapılır. Sonraki sayfa için `skip` = şimdiye kadar alınan sayı.

**`git/diff`** → `{root, commit, files, truncated}`.
- `commit` verilirse (4–64 hex karakter; `HEAD`, dal adı ya da `-` ile başlayan değer
  `-32602`) o commit'in ilk ebeveynine göre değişiklikleri, ve `commit` alanında
  `git/log`'daki biçimde bilgisi. Verilmezse çalışma ağacının `HEAD`'e göre
  değişiklikleri (staged + unstaged) ve takip edilmeyen dosyalar (`status: "untracked"`).
- `file` (isteğe bağlı): repo köküne göre göreli yol; yalnızca o dosya. Mutlak yol ya da
  repodan çıkan yol `-32602`. Git'e `:(literal)` pathspec olarak verilir.
- `files[]`: `{path, oldPath, status, additions, deletions, binary, patch, truncated,
  blocked}`.
  `status`: `modified`, `added`, `deleted`, `renamed`, `untracked`. `patch` ilk `@@`
  satırından başlayan hunk metnidir. Dosya başına 2000 satır / 64.000 karakter, toplam
  600.000 karakter; aşan dosyanın `patch`'i kısaltılır (toplam aşılırsa `null`) ve
  `truncated: true` olur. Sayılar her zaman tamdır. Reddedilen dosyaların yalnızca adı gelir:
  `patch: null`, `blocked`: `secret_file` (`.env`, anahtar, kimlik bilgisi), `outside`,
  `hard_link`, `git_internals`, `bridge_files` ya da `temp`; diğerlerinde `blocked` `null`'dır.
  `commit` görünümünde içerik git nesnelerinden gelir, yalnızca ad denetlenir. Takip
  edilmeyen reddedilmiş dosyanın içeriği hiç okunmaz, sayıları 0'dır.

  ```json
  → {"jsonrpc": "2.0", "id": 5, "method": "folders/list", "params": {"path": "C:\\projeler"}}
  ← {"jsonrpc": "2.0", "id": 5, "result": {"path": "C:\\projeler", "parent": null,
     "folders": [{"name": "app", "path": "C:\\projeler\\app"}], "truncated": false}}
  ```

### 3.2 Onay modları (uzantı)

Her oturumun bir onay modu vardır (varsayılan `ask`):

| `mode` | Otomatik onaylananlar |
|---|---|
| `ask` | Hiçbiri; her istek telefona gelir. |
| `edits` | Oturum klasöründeki dosya düzenlemeleri (`kind`: `edit`, `delete`, `move`) ve okuma/arama (`read`, `search`). Komutlar sorulur. |
| `all` | Her şey. |

`duration`: `turn` (çalışan ya da sıradaki turn bitince `ask`'a döner), `30m`
(`expiresAt` anında döner), `session` (oturum kapanana kadar; verilmezse bu). `ask`
için `duration` yoktur.

- **Hiçbir modda otomatik onaylanmayanlar** (her zaman telefona gelir): oturum
  klasörü dışındaki yollar (`..`, junction/symlink, UNC, `\\?\` aygıt yolları, ADS
  `dosya:akış`, `%USERPROFILE%`/`$env:`/`~` gibi ortama bağlı yollar, agent'ın
  bildirdiği `blockedPath`), gizli dosyalar (`.env*`, `.ssh/`, `.aws/`, `*.pem`,
  `*.key`, `id_rsa*`, `credentials*`, `.git-credentials`, `.npmrc`, `token`, …),
  `.git` klasörünün içi, ve komutlarda: toplu silme (`rm -r`, `Remove-Item -Recurse`
  ve kısaltmaları, `del /s`, `rd /s`, joker karakterli silme, `| Remove-Item`,
  `git clean -f`, `rmtree`), `git push --force`/`-f`/`+refspec`/`--delete`,
  `git reset --hard`, format/diskpart/bcdedit/vssadmin gibi disk ve sistem araçları,
  registry, kapatma/yeniden başlatma, indirip çalıştırma (`curl … | sh`, `iwr … | iex`,
  `DownloadString`, `certutil -urlcache`, `mshta`), kodlanmış PowerShell (`-enc`),
  komutta klasör dışını gösteren yol, ve config.toml'daki `approvals.never_auto_commands`
  / `never_auto_paths`. Komutlar karşılaştırılmadan önce küçük harfe çevrilir;
  PowerShell (`` ` ``) ve cmd (`^`) kaçışları, tırnaklar ve uzun tireler (–) temizlenir.
  Köprü ya da masaüstü uygulaması (`kumanda_bridge`, `kumanda_desktop`, `kumanda.exe`)
  anahtar/kontrol sözcükleriyle (`switch…`, `turn_on`, `terminal.key`, `checks`,
  `check set|remove`, `rotate…`) birlikte geçen komutlar ve masaüstü uygulamasını başlatan
  komutlar da böyledir.
- **Sorulmadan reddedilen (her modda, `ask` dahil):** veri klasöründeki `switches.json`,
  `checks.json`, `token` ve `terminal.key` dosyalarını düzenleme istekleri. İstemciye istek
  gönderilmez; `permission_resolved` olayı `optionId: "deny"`,
  `decidedBy: "rule:bridge_files"` ile gelir. (Kabuk komutuyla yazma sorulur.)
- **Codex:** sandbox'sız çalıştığı için `all` hiç sunulmaz; `edits`'te yalnızca dosya
  değişikliği onayları otomatik olur, shell komutları ve ek izin istekleri her zaman
  sorulur.
- `approvals.max_mode` (config.toml) izin verilen en otomatik modu sınırlar.
  `initialize.maxApprovalMode` bunu, `agents[].approvalModes` agent başına sunulan
  modları verir. İzin verilmeyen mod `-32602` alır.
- Mod değişince `approval_mode` olayı yayınlanır (bölüm 4.1). Bekleyen onaylardan yeni
  modun izin verdikleri hemen otomatik onaylanır.
- Otomatik onaylanan bir istek kaydedilir ama istemcilere gönderilmez:
  `permission_requested` ardından `permission_resolved` olayı
  `decidedBy: "auto:<kural>"` (`auto:edits_in_folder`, `auto:read_in_folder`,
  `auto:all`) ve Türkçe `reason` ile gelir. Mod açıkken yine de sorulan bir istekte
  `session/request_permission` parametrelerinde `autoApproval: {rule, reason}` vardır
  (ör. `{"rule": "secret_file", "reason": "gizli bir dosya (.env, anahtar, kimlik bilgisi)"}`).
- Köprü yalnızca agent'ın **sorduğu** istekler için karar verir. Agent'ın hiç sormadığı
  işlemler (ör. agy'nin çalışma alanındaki dosyaları okuması) bu kuralların dışındadır.
- `session/list` ve `initialize.sessions` her oturumun `approvalMode`'unu
  (`{mode, duration, expiresAt}`) içerir.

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
| `tool_call` | `toolCallId`, `title`, `kind`, `status: "pending"`, `rawInput`, `locations?`, `content?` (ACP `diff` öğeleri: `{type: "diff", path, oldText, newText}`), `toolName`ᵘ, `parentToolCallId?`ᵘ | ACP |
| `tool_call_update` | `toolCallId`, `status: "completed" \| "failed"`, `content?: [{type: "content", content: {type: "text", text}}]`, `parentToolCallId?`ᵘ | ACP |
| `session_state` | `state: "idle" \| "running" \| "closed"`, `reason?`, `message?`, `agent?`, `cwd?`, `verification?`: `{defined}` (yalnız `idle`) | uzantı |
| `turn_end` | aşağıda | uzantı |
| `permission_requested` | `permissionId`, `toolCall`, `expiresAt` | uzantı |
| `permission_resolved` | `permissionId`, `toolCallId`, `optionId`, `decidedBy`, `note?`, `reason?` | uzantı |
| `agent_error` | `message` | uzantı |
| `approval_mode` | `mode`, `duration`, `expiresAt`, `reason`: `client`, `turn_end`, `expired` | uzantı |
| `verification` | `state: "running" \| "passed" \| "failed" \| "timeout" \| "cancelled" \| "error"`, `command`, `exitCode`, `durationMs`, `tail` | uzantı |

ᵘ = ACP yapısına eklenmiş uzantı alanı.

- **`kind`** (ACP ToolKind): `read`, `edit`, `search`, `execute`, `fetch`, `think`,
  `switch_mode`, `other`.
- **`parentToolCallId`**: olay bir alt-agent'ın (Task aracı) içinden geliyorsa onu
  başlatan araç çağrısı.
- 20.000 karakteri aşan metinler kısaltılır ve sonuna `…[truncated N chars]` eklenir.
- **`verification`** (**Kanıtlı Bitti**): `turn_end` (`status: "completed"`) sonrasında,
  turn içinde dosya değiştiren veya komut çalıştıran bir `tool_call` (`edit`, `delete`,
  `move`, `execute`, `other`) olduysa ve oturum `cwd`'si tanımlı bir kökün içindeyse
  (en uzun eşleşme) köprü o kökün komutunu `cmd.exe /d /s /c` ile penceresiz, stdin
  kapalı, `ProcessTree(breakaway=False)` içinde ve `KUMANDA_*` ortam değişkenleri
  temizlenmiş olarak bir kez çalıştırır. Varsayılan zaman aşımı 600 sn (10–3600). Çıktı
  son 64 KB'lik tamponda tutulur, asla loglanmaz; `tail` son 40 satır ve en fazla 4 KB
  geçerli metindir. Yalnızca `exitCode == 0` `passed` olur. Kök başına aynı anda tek
  kontrol çalışır; yeni prompt, oturum kapanışı veya köprü kapanışı süren kontrolü
  durdurur (`cancelled`). Agent durumu sonucu değiştirmez, sonuç agent'a geri verilmez.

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
`bridge_restart`, `aborted`, ya da onay modunun kararı `auto:<kural>` (bölüm 3.2).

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
  dışı bir yola erişim varsa), `decisionReason`, `agentId`, `autoApproval` (bölüm 3.2).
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
| `-32001` | path not allowed | `cwd` izinli köklerin dışında, geçici bir klasörde (TEMP) ya da geçersiz |
| `-32002` | session not found | Böyle açık bir oturum yok |
| `-32003` | session busy | Oturumda zaten bir prompt çalışıyor |
| `-32004` | agent start failed | Agent süreci başlatılamadı (ör. CLI bulunamadı) |
| `-32005` | IDE not available | `ide/open`: IDE bulunamadı ya da başlatılamadı |
| `-32006` | not a repository | `git/*`: klasör bir git reposu değil |
| `-32007` | git failed | `git/*`: git yok ya da hata verdi (mesajda ilk satırı) |
| `-32008` | feature disabled | Dosya değiştirme ya da terminal kullanılamıyor. `data`: `{feature: "files_write" \| "terminal", reason: "switched_off" \| "insecure_transport" \| "elevated"}` |
| `-32009` | file not found | Dosya, klasör ya da `uploadId` yok |
| `-32010` | file changed | `data`: `{reason: "changed" \| "exists" \| "gone", version?, size?, modifiedAt?}` |
| `-32011` | file blocked | `data`: `{reason}` (bölüm 11.2) |
| `-32012` | too large | `data`: `{size, max}` |
| `-32013` | not text | `data`: `{size}` |
| `-32014` | file operation failed | `data`: `{reason: "in_use" \| "read_only" \| "access_denied" \| "disk_full" \| "encoding" \| "no_recycle_bin" \| "bad_offset" \| "bad_hash" \| "busy" \| "io"}`. Denetim kaydı yazılamazsa değişiklik yapılmaz ve `io` döner (`terminal/open` için de). |
| `-32015` | terminal locked | `data`: `{reason: "unlock_required" \| "idle" \| "not_paired" \| "bad_proof" \| "too_many_attempts"}` |
| `-32016` | terminal not found | Böyle bir sekme yok |
| `-32017` | terminal failed | `data`: `{reason: "start" \| "max_tabs" \| "input_full"}` |

İzinli köklerin dışındaki bir yol, var olsun olmasın, her zaman `-32001`'dir. Hata
mesajları Türkçedir; dosya içeriği ya da terminal girdisi taşımaz.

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
- Yöntemler: `session/close`, `session/list`, `session/history`, `folders/list`, `agents/list`,
  `ide/open`, `git/status`, `git/log`, `git/diff`.
- `params.seq`, `params.ts`.
- Olay türleri: `session_state`, `turn_end`, `permission_requested`,
  `permission_resolved`, `agent_error`.
- Alanlar: `toolName`, `parentToolCallId`, `session/new`'deki `agent`, `backend`, `model`, `effort`,
  `initialize`'daki `agents` (backend'ler ve modellerle) ve `ides` listeleri.
- Onay cevabındaki `message`.
- `deny_and_stop` seçeneği.
- Prompt cevabındaki `status`.
- Prompt yalnızca metin olabilir.
- Köprü araçları kendi bilgisayarında çalıştırır. Bu yüzden ACP'nin istemci tarafı
  `fs/*` ve `terminal/*` yetenekleri kullanılmaz.
- `files/*` ve `terminal/*` yöntemleri (bölüm 11, 12) adları benzese de ACP'deki
  değildir: istemci köprüdeki dosyaları ve terminali kullanır.

## 10. Agent'lar

| Agent / backend | Nasıl çalışır | Onaylar |
|---|---|---|
| `claude` | `claude-agent-sdk` (Python), CLI: `claude.cli_path` ya da npm'in `claude.exe`'si | SDK'nın `can_use_tool` geri çağrısı |
| `codex` | `codex app-server` (stdio JSON-RPC, v2 API) | `item/commandExecution/requestApproval`, `item/fileChange/requestApproval`, `item/permissions/requestApproval` (ve v1 `execCommandApproval` / `applyPatchApproval`) |
| `gemini` / `gemini-cli` | `node gemini.js --acp` (ACP, stdio); model `-m` ile | ACP `session/request_permission` |
| `gemini` / `antigravity` | `agy acp` (ACP, stdio); model ve effort `session/set_model` ile | ACP `session/request_permission` |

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

**Antigravity (`agy`).** `antigravity.cli_path`, yoksa `~/.gemini/bin/agy.exe`, sonra
PATH'teki `agy.exe`. Google hesabıyla giriş çalışır: belirteç Windows Kimlik Bilgisi
Yöneticisi'nde `gemini:antigravity` adıyla durur (köprü yalnızca varlığına bakar);
`GEMINI_API_KEY` de olur. Oturum `default` modunda açılır: dosya yazma/düzenleme,
çalışma alanı dışı okuma ve komutlar onaya gelir. **Dikkat:** agy `%TEMP%` altındaki
klasörlerde dosya yazmalarını sormuyor (FINDINGS.md §5); bu yüzden Temp klasörleri
`allowed_roots`'a eklenmemeli. agy'nin model kimlikleri effort'u içerir
(`gemini-4-neon-high`); köprü listede bunları model + `efforts` olarak gruplar,
oturum açarken `model-effort` olarak birleştirip `session/set_model` ile seçer. Model
seçilemezse oturum `-32004` ile açılmaz. Araç güncellemelerindeki `name` alanı
(`write_file`, `run_command`, …) `toolName` olur.

**Model ve effort, backend'e göre:**

| Backend | Model | Effort |
|---|---|---|
| `claude-code` | SDK `model` (CLI `--model`) | SDK `effort` |
| `codex-cli` | `thread/start.model` | her `turn/start.effort` |
| `gemini-cli` | `--acp -m <model>` | yok |
| `antigravity` | `session/set_model` (`<model>-<effort>`) | model kimliğinde |

---

## 11. Dosyalar (uzantı)

Bütün `path` değerleri köprünün döndürdüğü mutlak Windows yollarıdır. `~` ve `%DEĞİŞKEN%`
açılmaz. Listeleme, okuma, arama ve indirme izinli köklerde her zaman açıktır. **Diski
değiştiren her yöntem** üç şart ister: PC'deki `files_write` anahtarı açık olmalı
(`python -m kumanda_bridge switch files-write on`; her çağrıda diskten okunur), TCP
bağlantısının karşı ucu loopback olmalı (Tailscale serve ve adb öyle gelir; düz LAN
bağlantısı reddedilir) ve köprü yönetici olarak çalışmıyor olmalı. Aksi `-32008`.
Anahtarı hiçbir RPC yöntemi değiştiremez.

### 11.1 `features` ve `features/changed`

`initialize` cevabındaki `features` nesnesi, PC'de bir anahtar ya da terminal anahtarı
değişince (en geç ~1 sn) `features/changed` bildirimiyle yeniden gönderilir:
`{"features": {"files": {...}, "terminal": {...}}}`.

### 11.2 Yöntemler

| Yöntem | Parametreler | Sonuç | `-32602`, `-32001`, `-32011` dışındaki hatalar |
|---|---|---|---|
| `files/list` | `path?` (yoksa kökler) | `{path, parent, entries: [Entry], truncated}` | `-32009`, `-32014` |
| `files/stat` | `path` | `{path, type, size, modifiedAt, version, items?}` (`items`: klasördeki öğe sayısı, en çok 2001) | `-32009` |
| `files/read` | `path` | `{path, text, encoding, eol, editable, size, version}` | `-32009`, `-32012`, `-32013`, `-32014` |
| `files/search` | `path`, `query` (1–200 karakter), `in`: `name`\|`content`, `caseSensitive?` | `{matches: [{path, line?, preview?}], truncated, reason?}` | `-32009` |
| `files/download` | `path`, `offset`, `length?` (≤ `chunkBytes`), `version?` (`offset` > 0 ise zorunlu) | `{data: base64, offset, size, version, eof}` | `-32009`, `-32010`, `-32012`, `-32014` |
| `files/write` | `path`, `text` (yalnızca LF), `encoding`, `eol`, `baseVersion` (metin; `null` = dosya olmamalı; alan zorunlu) | `{path, size, version}` | `-32008`, `-32009`, `-32010`, `-32012`, `-32014` |
| `files/create_folder` | `path` | `{path}` | `-32008`, `-32009`, `-32010`, `-32014` |
| `files/upload_begin` | `path`, `size`, `baseVersion` | `{uploadId, chunkBytes}` | `-32008`, `-32010`, `-32012`, `-32014` |
| `files/upload_chunk` | `uploadId`, `offset`, `data` (base64) | `{received}` | `-32008`, `-32009`, `-32014` |
| `files/upload_commit` | `uploadId`, `sha256` | `{path, size, version}` | `-32008`, `-32009`, `-32010`, `-32014` |
| `files/upload_abort` | `uploadId` | `{}` (anahtar kapalıyken de çalışır) | |
| `files/delete` | `path`, `version` (dosya), `items` (klasör: kullanıcıya gösterilen sayı) | `{recycled: true}` | `-32008`, `-32009`, `-32010`, `-32014` |

`Entry`: `{name, path, type: "file"|"folder", size, modifiedAt, hidden, link, blocked}`.
Sıra: önce klasörler, sonra ada göre; en çok 2000 öğe. Boş yeni dosya, `text: ""` ve
`baseVersion: null` ile `files/write`'tır. `blocked` `null` ya da bir nedendir:
`secret_file`, `git_internals`, `bridge_files`, `temp`, `outside`; `hard_link` yalnızca
dosya açılırken görülür. Gizli dosyalar, `.git`, köprünün kendi dosyaları ve izinli
klasör dışına çıkan bağlantılar telefondan hiçbir şekilde açılamaz.

**Sürüm ve çakışma.** `version` opak bir metindir (`read`/`write`: içerik özeti,
`stat`/`download`: boyut ve zaman). Köprü değiştirmeden önce yeniden hesaplar; farklıysa
`-32010` döner ve `data.version` güncel sürümdür. Zorla yazma parametresi yoktur.
`files/write` ile var olan ve 512 KB'ı aşmayan bir dosyanın üzerine yazmak `h:` (içerik)
sürümü ister: `s:` sürümü `-32010` (`reason: "changed"`, `data.version` güncel `h:`)
alır. Daha büyük dosyalarda, yüklemede ve silmede `s:` sürümü geçerlidir.

**Silme** yalnızca Geri Dönüşüm Kutusu'na taşır. Kendisinin ya da içindeki herhangi bir
öğenin tam yolu 250 karakter ve üstüyse, ya da boyut (payla birlikte) kutuya sığmıyorsa
hiçbir şeye dokunulmadan reddedilir (`-32014`, `no_recycle_bin`; tek dosyanın uzun yolu
`io`). Klasör içindeki sabit bağlantılar da denetlenir (`-32011`, `hard_link`).
`{recycled: true}` yalnızca kutuda o yol için yeni bir kayıt görülünce döner; öğe gitmiş
ama kayıt yoksa `-32014`, `reason: "not_in_bin"`.

Sırada bekleyen bir değişiklik, bağlantı koptuysa ya da token yenilendiyse uygulanmaz.

**Metin ve boyut.** Düzenleme sınırı diskte 512 KB; en kötü JSON kaçışında bile iki yön de
4 MB mesaj sınırının altında kalır. `encoding`: `utf-8`, `utf-8-sig`, `utf-16-le`,
`utf-16-be` ya da Windows ANSI kod sayfası; `eol`: `lf`, `crlf`, `mixed`. `mixed` dosya,
kullanıcı `lf` ya da `crlf` seçene kadar salt okunurdur. Aktarım sınırı
`files.max_transfer_mb` (varsayılan 100). Parçalar 256 KB'dir ve tek tek istenir.

**Yükleme** önce `<data_dir>/uploads` altında hazırlanır; hedef klasör dosyayı yalnızca
`upload_commit` ile görür. `offset` alınan bayt sayısına eşit olmalı, bağlantı başına en
çok 2 yükleme açılabilir. Bağlantı kopunca, anahtar kapanınca, token yenilenince ve köprü
yeniden başlayınca silinir. Yükleme yalnızca onu açan bağlantıya aittir.

**Arama** yalnızca düz metindir (regex yok). Sınırlar: 200 eşleşme, 20.000 dosya, 10 sn,
içerikte 1 MB'den küçük dosyalar. `reason`: `max_matches`, `max_files`, `timeout`,
`cancelled`. Aynı bağlantıdaki yeni arama ya da bağlantının kopması eskisini iptal eder.

## 12. Terminal (uzantı)

PC'deki `terminal` anahtarı açık olmalı (`switch terminal on`, QR'ı gösterir), bağlantının
karşı ucu loopback olmalı ve köprü yönetici olarak çalışmamalı. Token tek başına yetmez:
telefonun QR'dan aldığı 32 baytlık terminal anahtarı da gerekir.

### 12.1 Kilit açma

`terminal/challenge` → `{nonce, expiresInSeconds: 60}`. Nonce tek kullanımlıktır ve
bağlantıya bağlıdır. `mac = base64url(HMAC-SHA256(anahtar,
"kumanda-terminal-unlock-v1\0" + nonce))` (dolgusuz; anahtar, QR'daki base64url metnin
çözülmüş 32 baytı; `nonce` ASCII metin olarak) ile `terminal/unlock` →
`{grant, idleSeconds}`. Kopan bağlantıdan sonra `{grant}` ile devam edilir. Son kullanım
yalnızca kilit açma, `open` ve `input` ile yenilenir. Süre dolunca `terminal/locked`
gelir, sekmeler ayrılır, shell çalışmaya devam eder. 5 hatalı kanıt (bütün bağlantılar
toplamı) 10 dakika `too_many_attempts` demektir.

### 12.2 Yöntemler

| Yöntem | Parametreler | Sonuç | `-32602` dışındaki hatalar |
|---|---|---|---|
| `terminal/challenge` | — | `{nonce, expiresInSeconds}` | `-32008`, `-32015` |
| `terminal/unlock` | `{nonce, mac}` ya da `{grant}` | `{grant, idleSeconds}` | `-32008`, `-32015` |
| `terminal/open` | `cwd`, `cols`, `rows` | `{terminalId, shell, cwd, cols, rows}`; bağlı olarak açılır | `-32001`, `-32008`, `-32014`, `-32015`, `-32017` |
| `terminal/list` | — | `{terminals: [{terminalId, cwd, createdAt, state, exitCode, start, end}]}` | `-32008`, `-32015` |
| `terminal/attach` | `terminalId`, `fromOffset?` | `{start, end, cols, rows}`, ardından çıktı | `-32008`, `-32015`, `-32016` |
| `terminal/detach` | `terminalId` | `{}` | `-32008`, `-32015`, `-32016` |
| `terminal/input` | `terminalId`, `data` (≤ 64 KB UTF-8), `auto?` (bool) | `{}` | `-32008`, `-32015`, `-32016`, `-32017` |
| `terminal/resize` | `terminalId`, `cols` 20–500, `rows` 5–200 | `{}` | `-32008`, `-32015`, `-32016` |
| `terminal/ack` | `terminalId`, `offset` (bildirim) | — | |
| `terminal/close` | `terminalId` | `{}` | `-32008`, `-32015`, `-32016` |

`input` ve `resize` yalnızca sekmenin bağlı olduğu bağlantıdan kabul edilir (yoksa
`-32016`; önce `attach`). Anahtar kapalıyken `detach`, `resize` ve `close` de `-32008`
alır; bu çağrı zaten bütün sekmeleri `switched_off` ile kapatır.

`auto: true`: veriyi kullanıcı değil emülatör üretti (bir sorguya otomatik cevap). Shell'e
yazılır ama boşta süresini uzatmaz. İşaretsiz gelen ve tamamı bilinen cevap dizilerinden
(DA1/2/3, DSR, CPR, boyut, mod, odak, OSC, DCS) oluşan girdi de uzatmaz; cevapla karışık
yazılan metin kullanımdır.

Sunucudan gelen bildirimler (yalnızca ilgili bağlantıya; `seq` ve geçmiş yoktur):

- `terminal/output` `{terminalId, offset, end, data, gap}`: `offset`/`end` sekme açılışından
  beri UTF-8 bayt sayısıdır. Onaylanmamış en çok 256 KB gönderilir; istemci her 64 KB'de
  ve boşta `terminal/ack` yollar. Halka tampondan düşen çıktı varsa `gap` kayıp bayttır.
  Yavaş istemci bu yüzden onayları geciktirmez ve `1013` ile kesilmez.
- `terminal/exited` `{terminalId, exitCode, reason}`: `exited`, `client`, `unused`,
  `switched_off`, `token_rotated`.
- `terminal/locked` `{reason}`: `idle`, `switched_off`, `token_rotated`.

Tuşlar sıradan girdidir (Ctrl+C `\u0003`, Tab `\t`, oklar `\u001b[A`…`D`).

### 12.3 Kapanış

| Olay | Terminaller | Grant'lar | Yüklemeler |
|---|---|---|---|
| bağlantı koptu | çalışmaya devam eder, ayrılır | boşta süresi işler | o bağlantınınkiler silinir |
| `terminal` kapatıldı | 2 sn içinde hepsi sonlanır | hepsi düşer | |
| `files_write` kapatıldı | | | hepsi silinir |
| token yenilendi | bağlantılar kesilmeden önce hepsi sonlanır | hepsi düşer, anahtar silinir | hepsi silinir |
| köprü kapandı | oturumlardan önce hepsi sonlanır | | silinir |

60 dakika kimsenin bağlı olmadığı sekme kapatılır.

## 13. Dürüst sınırlar

- **Terminal klasör sınırı tanımaz.** İzinli klasörler yalnızca başlangıç yerini belirler;
  buradaki komutlar bilgisayarda sizin yapabildiğiniz her şeyi yapabilir: her dosyayı
  okur, siler, program kurar. Gizli dosya kuralları terminalde geçerli değildir.
  Bilgisayar kilitliyken de çalışır.
- **Köprü parmak izini doğrulamaz.** Parmak izini ya da PIN'i telefon denetler; köprü
  yalnızca telefonun terminal anahtarını bildiğini ve son girdiden beri kendi saatine göre
  geçen süreyi görür. Değiştirilmiş bir uygulama anahtarı düz bellekte tutabilir;
  sensöre kimin dokunduğu ya da telefonun hâlâ sahibinde olduğu bilinemez.
- Zamanlanmış görev, servis, WMI ya da Explorer üzerinden başlatılan programlar terminalin
  süreç ağacında değildir; sekme kapanınca yaşamaya devam edebilirler.
- Anahtarlar telefon protokolünü durdurur, bilgisayarda zaten çalışan kodu değil: bu
  Windows kullanıcısıyla çalışan her program (onaylanmış bir agent komutu, terminalin
  kendisi) `switches.json`, `checks.json`, `token` ve `terminal.key` dosyalarını ve
  köprünün kendi kodunu her zaman değiştirebilir. Onay kuralları bunu yalnızca zorlaştırır;
  komut metnine bakarak her yolu yakalayamaz.
- Git görünümü ve klasör silme önce denetler, sonra git ya da Windows dosyayı kendisi
  okur/taşır; bu arada bilgisayarda çalışan bir program dosyayı değiştirebilir.
- Dosya yazma açıkken bir projedeki dosyaları değiştirmek, orada kod çalıştırmaya yakındır
  (`package.json`, `.vscode/tasks.json`, agent hook'ları).
- Windows PowerShell geçmiş dosyası (PSReadLine) terminalde yazılan komutları her zamanki
  gibi kaydeder.
- Denetim kaydı (`python -m kumanda_bridge audit`) son 10.000 satırı tutar.
