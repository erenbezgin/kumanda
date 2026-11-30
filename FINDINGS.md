# AŞAMA 0 — Keşif Bulguları

Tarih: 2026-11-29 · Makine: Windows 11 Pro (10.0.26300), Python 3.10.0, Node 22.11.0

Bu belge, köprünün (`/bridge`) hangi agent'la nasıl konuşacağına karar vermek için
yapılan keşfin sonuçlarıdır. "Test edildi" diye işaretlenen her şey bu makinede
çalıştırıldı; "Kaynak" diye işaretlenenler yalnızca dokümantasyon/issue'lara dayanır.

## 1. Kurulu agent'lar

| Agent | Durum | Sürüm | Konum / not |
|---|---|---|---|
| Claude Code | ✅ Kurulu, giriş yapılmış | 2.1.330 | npm global (`claude.ps1` / `claude.cmd`) |
| Codex CLI | ⚠️ PATH'te yok, ama gömülü | codex-cli 0.167.0-alpha.4.1 | Codex masaüstü uygulamasının içinde: `~\.codex\plugins\.plugin-appserver\codex.exe`. Giriş yapılmış. |
| Gemini CLI | ⚠️ Kurulu, **giriş yapılmamış** | 0.70.0 | npm global. Auth yok → istek atılamıyor. |
| Antigravity CLI (`agy`) | ❌ Kurulu değil (AŞAMA 4'te ✅ 1.5.20, §5) | — | Sadece Antigravity IDE (VS Code fork'u, 1.107.0) var; IDE'nin CLI'ı agent çalıştırmıyor. |

**Yapılması gerekenler (kullanıcı):**
- Gemini: `gemini` komutunu bir kez etkileşimli çalıştırıp Google ile giriş yap
  (veya `GEMINI_API_KEY` ayarla).
- Codex: Köprü gömülü `codex.exe`'yi tam yoluyla kullanabilir; ama masaüstü uygulaması
  güncellendiğinde yol/sürüm değişebilir. Kalıcı çözüm: `npm i -g @openai/codex`.
- agy: Kullanılacaksa ayrıca kurulmalı (Antigravity CLI).

## 2. Agent bazında bulgular

### 2.1 Claude Code

- **Headless:** ✅ Test edildi. `claude -p "<prompt>" --output-format stream-json --verbose`
  satır başına bir JSON olayı üretiyor: `system/init` (session_id, araç listesi) →
  `assistant` (mesaj içeriği) → `rate_limit_event` → `result` (maliyet, süre, usage).
  `--input-format stream-json` ile çift yönlü (çok turlu) akış da destekleniyor.
- **Python SDK (`claude-agent-sdk`):** ✅ Test edildi, sürüm 0.2.189, Python 3.10, Windows x64.
  Test script'i: [spikes/claude_sdk_smoke.py](spikes/claude_sdk_smoke.py).
  - `cli_path` **verilmeden**: `CLINotFoundError`. SDK, npm'in `claude.cmd` shim'ini reddediyor
    ve gömülü CLI de yok (aşağıdaki kurulum notuna bakın).
  - `cli_path` = npm paketinin içindeki native exe
    (`%APPDATA%\npm\node_modules\@anthropic-ai\claude-code\bin\claude.exe`):
    "merhaba" prompt'u → `SystemMessage(init)` → `AssistantMessage("merhaba")` →
    `RateLimitEvent` → `ResultMessage(success)`. Çalışıyor.
  - `ClaudeSDKClient` + `can_use_tool`: Write aracı için onay isteği **yakalandı**,
    `PermissionResultDeny(interrupt=True)` ile reddedildi, dosya oluşmadı. Dikkat:
    `interrupt=True` ile red, `ResultMessage(subtype="error_during_execution", is_error=True)`
    üretiyor — köprü bunu "kullanıcı iptal etti" olarak yorumlamalı, çökme olarak değil.
  - **Kurulum notu:** PyPI'deki platform wheel'leri CLI'ı gömülü taşıdığı için ~170 MB.
    Bu makinede PyPI CDN'inden indirme ~127 KB/s idi ve pip bu wheel'de iki kez takıldı
    (bağlantı açık, veri akmıyor). Çözüm: 0,4 MB'lık sdist'ten kurmak
    (`pip install claude-agent-sdk --no-binary claude-agent-sdk`) ve `cli_path` ile
    kullanıcının zaten kurulu, giriş yapılmış CLI'ını kullanmak. Bu yol ayrıca köprünün
    kullanıcının CLI sürümüyle (2.1.330) çalışmasını sağlıyor; gömülü CLI farklı sürüm olabilir.
- **ACP:** Yerleşik değil. Resmî adaptör `agentclientprotocol/claude-agent-acp`
  (TypeScript, Claude Agent SDK üzerine kurulu) — Kaynak.
- **Onay yakalama:** ✅ SDK'da `can_use_tool` callback'i her araç izni için çağrılıyor;
  izin ver / reddet / girdiyi değiştir cevabı dönülebiliyor. CLI tarafında
  `--permission-prompt-tool` (MCP aracı) ve `--permission-prompts host` seçenekleri var.
- **Windows sorunları:**
  - Python SDK, Windows'ta `.cmd` / `.bat` CLI yollarını çalıştırmayı **reddediyor**
    (SDK ≥ 0.2.124). npm'in kurduğu `claude.cmd` bu yüzden kullanılamaz; SDK önce
    x64 wheel'in gömülü `claude.exe`'sini, sonra bulduğu native `claude.exe`'yi dener —
    Kaynak: Agent SDK troubleshooting. **Test edildi**: sdist kurulumunda gömülü exe yok
    ve npm'in native exe'si PATH'te olmadığı için otomatik bulunamıyor → `cli_path` şart.
  - Köprü, `cli_path`'i otomatik bulmalı (önce `%APPDATA%\npm\node_modules\@anthropic-ai\claude-code\bin\claude.exe`,
    sonra `~\.local\bin\claude.exe` gibi native kurulum yolları) ve ayardan değiştirilebilir olmalı.

### 2.2 Codex CLI

- **Headless:** ✅ Test edildi. `codex exec --json --skip-git-repo-check --ephemeral -s read-only "<prompt>"`
  JSONL üretiyor: `thread.started` → `turn.started` → `item.completed` (agent_message) →
  `turn.completed` (usage). Not: stdin açıksa "Reading additional input from stdin..."
  deyip **bekliyor**; alt süreçte stdin mutlaka kapatılmalı / null'a yönlendirilmeli.
- **App server (asıl entegrasyon yolu):** `codex app-server` — JSON-RPC, transport olarak
  `stdio://` (varsayılan) veya `ws://IP:PORT`, WebSocket için token/JWT auth seçenekleri
  var. `generate-json-schema` ile protokol şeması çıkarıldı (test edildi). Şemada
  sunucunun istemciye sorduğu onay istekleri ayrı tipler olarak tanımlı:
  `CommandExecutionRequestApproval`, `FileChangeRequestApproval`, `ApplyPatchApproval`,
  `ExecCommandApproval`, `PermissionsRequestApproval`, `McpServerElicitationRequest`.
  VS Code eklentisinin kullandığı yol da bu.
- **ACP:** Yerleşik değil. Zed'in açık kaynak `codex-acp` adaptörü var (paket adı
  `@zed-industries/codex-acp` → `@agentclientprotocol/codex-acp` geçişinde) — Kaynak.
- **Onay yakalama:** ✅ app-server üzerinden programatik (yukarıdaki istek tipleri).
  `exec` modunda onaylar etkileşimli sorulamaz; sadece politika ile (`-a never`,
  `-s read-only/workspace-write`) önceden belirlenir.
- **Windows sorunları (Kaynak):**
  - `codex exec` script/arka plan süreçlerinden çağrılınca stdin yüzünden asılı kalabiliyor.
  - `-s workspace-write` native Windows'ta yazmaları read-only gibi reddedebiliyor (issue #34958).
  - Üst süreç, resources klasörü PATH'te olmayan bir `codex.exe` bulursa exec başarısız olabiliyor (#28278).
  - Shell seçimi Windows'ta yanlış olabiliyor (WSL bash vs Git Bash).

### 2.3 Gemini CLI

- **Headless:** ⚠️ Kısmen test edildi. `gemini -p "<prompt>" -o stream-json` seçeneği var
  (`text` / `json` / `stream-json`), ama giriş yapılmadığı için istek
  "Please set an Auth method..." hatasıyla döndü. Giriş yapıldıktan sonra tekrar test edilmeli.
- **ACP:** ✅ **Yerleşik**, test edildi. `gemini --acp` + `initialize` isteğine geçerli cevap
  geldi: `protocolVersion: 1`, `loadSession: true`, görsel/ses/gömülü bağlam desteği,
  MCP http/sse desteği, 4 auth yöntemi (Google OAuth, API key, Vertex AI, gateway).
  `initialize` giriş gerektirmiyor.
- **Onay yakalama:** ✅ ACP'nin `session/request_permission` isteğiyle (protokol standardı).
  Headless `-p` modunda ise sadece `--approval-mode` (default / auto_edit / yolo / plan)
  ve policy dosyalarıyla önceden belirlenebiliyor.
- **Windows sorunları (Kaynak):** Windows Terminal'de basit promptlarda bile
  30 sn – birkaç dk yavaşlık raporları var. `--acp` alt süreci `cmd /c` ile başlatılınca
  kapatıldıktan sonra arkada `node.exe` kalabiliyor (bu makinede gözlendi) — süreç
  ağacının tamamı sonlandırılmalı.

### 2.4 Antigravity CLI (`agy`) — kurulu değil, sadece kaynak

- **Headless:** `agy -p` + `--output-format json` (tek zarf: status, duration, num_turns,
  conversation_id, usage) veya `stream-json` (NDJSON). `--input-format stream-json`
  çift yönlü akış sağlıyor; `--json-schema` ile yapılandırılmış çıktı.
- **ACP:** Çelişkili kaynaklar. `agy acp` adında bir transport'tan bahseden güncel bir
  issue var (#1862); bazı projeler ise yerleşik ACP olmadığını söyleyip headless
  stream-json üzerine ACP sarmalayıcısı yazmış (`sibbl/google-antigravity-acp`).
  Kurulduktan sonra `agy --help` ile doğrulanmalı.
- **Onay yakalama:** Belirsiz; ACP varsa `session/request_permission` üzerinden.
- **Windows sorunları:** `agy -p` Windows'ta TTY olmayan bağlamlarda (alt süreç,
  yönlendirilmiş çıktı) **süresiz asılı kalıyor** raporu var (issue #318). Bu, köprü
  için doğrudan engel olabilir.

## 3. Önerilen entegrasyon yolları

| Agent | Önerilen yol | Onay yakalama | Olgunluk | Not |
|---|---|---|---|---|
| Claude Code | **Python `claude-agent-sdk`** (`ClaudeSDKClient`) | `can_use_tool` callback (test edildi) | Yüksek | Async, köprüyle aynı süreçte. sdist'ten kur + `cli_path` ile native `claude.exe`. AŞAMA 1'in temeli. |
| Codex CLI | **`codex app-server` (stdio JSON-RPC)** | Sunucu → istemci onay istekleri | Orta (experimental) | Alternatif: `codex-acp`. `exec --json` sadece salt-okur görevler için. |
| Gemini CLI | **`gemini --acp`** | `session/request_permission` | Orta-yüksek | Önce giriş yapılmalı. |
| Antigravity (`agy`) | **ACP (varsa) / headless stream-json** | ACP ile; yoksa yok | Düşük | Kurulu değil; Windows'ta non-TTY asılma riski. En son ele alınmalı. |

**Mimari sonuç:** Gemini, Codex (adaptörle) ve muhtemelen agy ACP konuşabildiği için,
köprünün ortak olay şeması **ACP kavramlarına yakın** tasarlanmalı (oturum, prompt
turu, mesaj parçası, araç çağrısı, izin isteği / cevabı, bitiş). Böylece:
- Claude adapter'ı: SDK olaylarını → ortak şema,
- Gemini / agy adapter'ı: ACP JSON-RPC → ortak şema (neredeyse birebir),
- Codex adapter'ı: app-server JSON-RPC → ortak şema.

## 4. AŞAMA 3 güncellemesi (2026-11-29, test edildi)

**Codex (`codex app-server`, masaüstü uygulamasının gömülü exe'si, codex-cli 0.171.0-alpha.13):**
- Konum: `C:\Program Files\WindowsApps\OpenAI.Codex_<sürüm>_x64__…pp
esources\codex.exe`.
  WindowsApps klasörü listelenemiyor; yol, kullanıcının MSIX paket kaydındaki
  `PackageRootFolder` değerinden bulunuyor (`HKCU\Software\Classes\Local Settings\…\AppModel\Repository\Packages`).
  Exe doğrudan çalıştırılabiliyor. Yanında `rg.exe` ve sandbox yardımcıları var.
- v2 protokolü: `initialize` → `initialized` bildirimi → `account/read` → `thread/start`
  (`cwd`, `approvalPolicy`, `sandbox`) → `turn/start` → `item/*` ve `turn/completed`.
  Onaylar sunucunun istekleri: `item/commandExecution/requestApproval`,
  `item/fileChange/requestApproval`, `item/permissions/requestApproval`; kararlar
  `accept` / `decline` / `cancel`.
- Windows'ta Codex dosya yazmak için çoğunlukla `apply_patch` değil PowerShell
  `Set-Content` kullanıyor; onay komut onayı olarak geliyor.
- **Sandbox sorunu doğrulandı (#34958):** `read-only` ve `workspace-write` modlarında
  komutlar `C:\` klasöründe çalışıyor. Onaylanan `Set-Content 'hello.txt'` `C:\hello.txt`'ye
  yazmaya çalışıp "erişim reddedildi" ile düşüyor; `Get-ChildItem` proje yerine `C:\`'yi
  listeliyor. `workspace-write`'ta Codex ikinci denemede mutlak yolla yazabiliyor ama
  okumalar yanlış klasörde kalıyor. `danger-full-access` + `approvalPolicy: untrusted`
  ile komutlar doğru klasörde çalışıyor ve listeleme dahil hemen her komut onaya geliyor.
  Köprü bu ikiliyi kullanıyor; kapı telefondaki onay.
- Onay cevabında metin alanı yok; red notu `turn/steer` ile çalışan turn'e eklenebiliyor.
- Aynı turn'de birden fazla `agentMessage` gelebiliyor (önce açıklama, sonra son cevap).

**Gemini CLI 0.70.0:**
- `gemini --acp` + `initialize` giriş istemiyor; `session/new` auth yoksa `-32000`
  ("Gemini API key is missing or not configured.") dönüyor.
- `~/.gemini/oauth_creds.json` olsa bile `authenticate {methodId: "oauth-personal"}`
  reddediliyor: "This client is no longer supported for Gemini Code Assist for
  individuals. … migrate to the Antigravity suite". Yani bu kullanımda Gemini yalnızca
  `GEMINI_API_KEY` / `GOOGLE_API_KEY` / Vertex AI ile çalışıyor.
- `node gemini.js --acp` tek başına ~18 süreçlik bir ağaç açıyor. Job Object ile
  kapatınca hepsi sonlanıyor (cmd.exe sarmalayıcısı kullanılmadan).
- Bu makinede `~/.gemini/bin/agy.exe` (Antigravity CLI) de artık kurulu; ileride ayrı
  bir adapter olarak değerlendirilebilir.

## 5. AŞAMA 4 güncellemesi: Antigravity CLI (`agy`) (2026-11-30, test edildi)

Sürüm 1.5.20, `~/.gemini/bin/agy.exe` (tek Go exe, ~245 MB; yanında otomatik
güncelleyicinin bıraktığı `agy.exe.old.*` kopyaları ve `agy.version.json`).

- **ACP yerleşik:** `agy acp` (stdio JSON-RPC, varsayılan). `initialize` →
  `protocolVersion: 1`, `loadSession`, `session/{resume,close,load,list}`, 4 auth yöntemi
  (`oauth-personal`, `oauth-business`, `gemini-api-key`, `agent-platform`). Bu, FINDINGS
  §2.4'teki "çelişkili kaynaklar" sorusunu kapatıyor: ayrı bir sarmalayıcı gerekmiyor.
- **Google hesabıyla giriş çalışıyor** (Gemini CLI'ın aksine). Belirteç Windows Kimlik
  Bilgisi Yöneticisi'nde, genel (generic) kimlik bilgisi olarak `gemini:antigravity`
  hedef adıyla tutuluyor; `session/new` ayrıca `authenticate` istemeden oturum açıyor
  (log: `ChainedAuth: authenticated via keyring`). Köprü giriş durumunu bu kimlik
  bilgisinin varlığından (ya da `GEMINI_API_KEY`) anlıyor; süreç başlatmıyor.
- **TTY'siz asılma (#318) bu sürümde tekrarlanmadı:** `agy -p … --output-format
  stream-json` stdin `/dev/null`'a bağlıyken de, hiç kapanmayan açık bir pipe'a bağlıyken
  de ~5–15 sn'de `result` yazıp çıktı. `agy acp` pipe'larla sorunsuz çalışıyor. ConPTY
  (pywinpty) gerekmedi.
- **Headless:** `-p` + `--output-format stream-json` olayları: `init` (araçlar,
  `permission_mode: request-review`), `step_update` (`text_delta`), `result`.
  `--input-format stream-json` çok turlu. Köprü ACP'yi kullanıyor, headless'ı değil.
- **Modeller:** `agy models` (giriş gerekli, ağdan) model kimliklerini effort ekiyle
  listeliyor: `gemini-4-neon-high`, `gemini-3.8-flash-low`, `claude-opus-5-5-medium`, …
  ACP `session/new` aynı listeyi `models.availableModels` olarak, ayrıca
  `configOptions` (`model`, `thought_level`, `mode`) olarak döndürüyor.
  `session/set_model {modelId: "gemini-3.8-flash-low"}` modeli ve effort'u birlikte
  değiştiriyor (doğrulandı). `thought_level` seçenekleri modele göre değişiyor (Flash'ta
  `xhigh` yok).
- **Modlar:** `default` ("Ask before edits and commands"), `accept-edits`, `auto`,
  `plan`. Köprü `default` kullanıyor.
- **Onaylar:** `session/request_permission`, seçenekler `allow` (`allow_once`) ve
  `deny` (`reject_once`). `tool_call` güncellemeleri ACP alanlarına ek olarak `name`
  (`write_file`, `edit_file`, `read_file`, `run_command`) ve `args` taşıyor; düzenlemelerde
  `content: [{type: "diff", path, oldText, newText}]`.
  - Normal bir proje klasöründe `default` modda **her** dosya yazma/düzenleme, çalışma
    alanı dışındaki okumalar ve komutlar soruluyor (kullanıcının IDE ayarlarında
    `permissionPreset: TURBO` ve `nonWorkspaceFileAccessPolicy: ALLOW` olsa bile).
  - **Dikkat:** çalışma klasörü `%LOCALAPPDATA%\Temp` altındaysa agy dosya yazma ve
    düzenlemeleri (klasör dışındakiler dahil) **sormadan** yapıyor, yalnızca komutları
    soruyor; geçici klasörleri karalama alanı sayıyor gibi. Temp klasörleri
    `allowed_roots`'a eklenmemeli.
  - `~/.gemini/antigravity-cli/settings.json`'daki `permissions.ask` kuralları
    (`write_file(*)` vb.) ve `--settings` bayrağı `agy acp`'de bu davranışı
    değiştirmedi.
- **Okumalar sorulmuyor:** `default` modda agy çalışma alanındaki dosyaları (`.env`
  dahil) onay istemeden okuyor; yalnızca düzenleme, komut ve çalışma alanı dışı okuma
  soruluyor (AŞAMA 5 testi). Köprünün onay kuralları agent'ın sormadığı işlemlere
  uygulanamaz.
- **Diğer bildirimler:** `usage_update`, `session_info_update` (otomatik başlık),
  `config_option_update`, `available_commands_update`; köprü bunları göstermiyor.

**IDE yolları (bu makine):** `%LOCALAPPDATA%\Programs\Microsoft VS Code\Code.exe`,
`…\Antigravity IDE\Antigravity IDE.exe` (VS Code çatalı), `…\cursor\Cursor.exe`.
`…\Antigravity\Antigravity.exe` ayrı bir masaüstü uygulaması, IDE değil. Köprü
`.cmd` sarmalayıcılarını değil exe'leri klasör argümanıyla doğrudan çalıştırıyor.

**Model listeleri:** Claude CLI'ın `initialize` kontrol cevabı (`get_server_info()`)
`models[]` içinde `value`, `displayName`, `supportedEffortLevels` veriyor. Codex
app-server'da `model/list` model başına `supportedReasoningEfforts` ve
`defaultReasoningEffort` veriyor; model `thread/start.model`, effort `turn/start.effort`
ile seçiliyor. Gemini CLI'dan giriş olmadan liste alınamıyor; köprü paket içindeki
bilinen adları kullanıyor, effort yok, model `-m` bayrağıyla veriliyor.

## 6. AŞAMA 6: Tailscale (`tailscale serve`, Windows, 1.104.7) (2026-11-30, test edildi)

Gerçek Tailscale ile yapılan testte, sahte CLI ile yapılan testlerin göremediği iki hata çıktı:

- **`X-Forwarded-For`:** `tailscale serve` bu başlığı gönderiyor. uvicorn varsayılan olarak
  127.0.0.1'den gelen proxy başlıklarına güvenip `scope["client"]`'ı telefonun Tailscale
  IP'si ve port 0 ile değiştiriyor. Bağlantının sahibi bu yüzden TCP tablosunda
  bulunamıyor, gerçek istekler de reddediliyordu. Çözüm: `proxy_headers=False`.
- **`tailscaled` alt süreci:** Windows'ta `Tailscale` servisi (`tailscaled.exe`) arka ucu
  bir alt `tailscaled.exe` sürecinde çalıştırıyor. Serve bağlantısını servis PID'i değil
  bu alt süreç açıyor. Çözüm: servis süreci ya da onun aynı exe adlı doğrudan alt süreci
  kabul ediliyor.

## Kaynaklar

- Claude Agent SDK troubleshooting: https://code.claude.com/docs/en/agent-sdk/troubleshooting
- claude-agent-acp: https://github.com/agentclientprotocol/claude-agent-acp
- Zed ACP: https://zed.dev/acp · Codex in Zed: https://zed.dev/blog/codex-is-live-in-zed
- Codex issues: https://github.com/openai/codex/issues/34958 · https://github.com/openai/codex/issues/28278
- codex exec asılma rehberi: https://openclawdc.com/blog/codex-exec-hangs-forever/
- Antigravity headless: https://antigravity.google/docs/cli/headless/
- agy ACP: https://github.com/google-antigravity/antigravity-cli/issues/1862 · https://github.com/sibbl/google-antigravity-acp
- agy Windows asılma: https://github.com/google-antigravity/antigravity-cli/issues/318
- Gemini CLI Windows yavaşlık: https://discuss.ai.google.dev/t/gemini-cli-on-windows/143656
