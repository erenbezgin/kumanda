# kumanda — Proje Planı

Windows PC'de çalışan AI kodlama agent'larını (Claude Code, Codex CLI, Gemini CLI,
Antigravity CLI "agy") Android telefondan kontrol etmeyi sağlayan açık kaynak proje.

Monorepo:
- `/bridge` → Windows'ta çalışan Python servis (FastAPI + WebSocket)
- `/app` → Flutter Android uygulaması (sonraki aşama)

Her aşamanın sonunda durulur ve kullanıcı onayı beklenir.

> **Not (2026-11-29):** Git işlemleri (commit, push) kullanıcının kararıyla Claude
> tarafından yapılır; kurallar için bkz. [CLAUDE.md](CLAUDE.md). GitHub Desktop
> yalnızca görüntüleme için kullanılıyor.

## AŞAMA 0 — KEŞİF ✅

Sadece araştır ve yaz, uygulama kodu yazma. Sonuçlar: [FINDINGS.md](FINDINGS.md)

- Makinede hangi agent CLI'larının kurulu olduğunu ve sürümlerini kontrol et.
- Her biri için test et:
  - Etkileşimsiz/headless mod var mı? (ör. `claude -p --output-format stream-json`,
    `codex exec --json`, gemini'nin JSON çıktı modu, agy'nin seçenekleri)
  - ACP (Agent Client Protocol) desteği var mı?
  - Tool/izin onayları programatik olarak yakalanabiliyor mu?
  - Windows'ta bilinen sorunlar
- Claude için Python `claude-agent-sdk` paketinin Windows'ta çalıştığını küçük bir
  test script'iyle doğrula (sadece "merhaba de" gibi zararsız bir prompt).
- Sonunda her agent için önerilen entegrasyon yolunu içeren bir tablo yap.

## AŞAMA 1 — KÖPRÜ v0 ✅

Kod ve belgeler: [bridge/](bridge/) · protokol: [bridge/SCHEMA.md](bridge/SCHEMA.md)

- `claude-agent-sdk` ile bir proje klasöründe Claude oturumu başlatan servis.
- Her olayı (mesaj, tool kullanımı, onay isteği, bitiş) ortak bir JSON şemasına
  çevir; bu şema diğer agent'lar için de kullanılacak (adapter deseni).
- WebSocket üzerinden yayınla; telefondan prompt ve onay cevabı alabilsin.
- Olayları SQLite'a kaydet (geçmiş özelliği için).
- **Güvenlik:** varsayılan olarak `127.0.0.1`'e bağlan, ilk çalıştırmada rastgele bir
  token üret ve terminale QR kod olarak bas; token olmadan bağlantı yok.
- Test için basit bir HTML test sayfası ekle.

Ek gereksinimler (kullanıcı, AŞAMA 1 onayıyla birlikte):

1. **İzinli klasörler:** `bridge/config.toml`'da `allowed_roots`; oturum yalnızca bu
   klasörlerin içinde açılır, liste boşsa hiç açılmaz. `cli_path` de buradan
   değiştirilebilir (yoksa FINDINGS'teki sırayla otomatik bulunur).
2. **İki tür red:** `deny` (Claude'a mesajla bildir, devam etsin) ve `deny_and_stop`
   (interrupt). Interrupt kaynaklı `error_during_execution` → `cancelled_by_user`,
   hata değil.
3. **Bekleyen onaylar SQLite'ta;** istemci yeniden bağlanınca bekleyen onaylar ve son
   olaylar tekrar gönderilir. Ayarlanabilir süre (varsayılan 10 dk) dolarsa otomatik
   `deny`.
4. Oturum kapanınca **alt süreç ağacının tamamı** sonlandırılır.
5. Ortak olay şeması **ACP kavramlarıyla** adlandırılır ve `bridge/SCHEMA.md`'de
   belgelenir.
6. Sanal ortam `bridge/.venv` (gitignore'da), bağımlılıklar `requirements.txt`'te, SDK
   sdist'ten; çalıştırma talimatı `bridge/README.md`'de.
7. Kritik kısımlar için pytest (şema dönüşümü, token kontrolü, allowed_roots).

Uçtan uca test (headless Edge ile HTML test sayfası üzerinden, gerçek Claude) geçti:
oturum başlatma, izinli kök dışı reddi, Write onayını reddetme (notla), bekleyen onay
varken sayfa yenileme ve onayın geri gelmesi, onaylama, `deny_and_stop` →
`cancelled_by_user`, oturum kapatınca süreç ağacının ölmesi.

## AŞAMA 2 — FLUTTER UYGULAMASI v0 (uygulandı, telefonda deneme bekliyor)

Kod ve belgeler: [app/](app/) · kurulum ve USB hata ayıklama: [app/README.md](app/README.md)

- `/app`, paket `io.github.erenbezgin.kumanda`, yalnızca Android, Material 3 koyu tema,
  Riverpod. Arayüz metinleri tek dosyada: `app/lib/l10n/strings.dart`.
- Protokol katmanı UI'dan ayrı (`app/lib/protocol/`, saf Dart): token'la `initialize`,
  kopunca geri çekilmeli yeniden bağlanma, son `seq`'ten devam ve tekrar ayıklama,
  yeniden bağlanınca bekleyen onayların yeniden senkronu.
- Ekranlar: eşleştirme (QR / adres+token, token `flutter_secure_storage`'da), oturum
  listesi (bekleyen onaylar üstte), yeni oturum (agent + `allowed_roots` içinden klasör),
  oturum (canlı akış, araç kartları, prompt kutusu), onay kartı (Onayla / Reddet + not /
  Reddet ve durdur, süre sayacı).
- Köprüye eklenenler (SCHEMA.md'de uzantı olarak, testleriyle): `folders/list`,
  `session/history`, `session/new`'de isteğe bağlı `agent`. Köprünün uçtan uca test
  script'i: `bridge/scripts/e2e_test_page.py`.
- Testler: protokol ayrıştırma ve istemci davranışı için unit, store ve zaman çizelgesi
  için unit, onay kartı için widget testleri (`flutter test`).

Emülatörde (Pixel 8, `adb reverse`) gerçek Claude ile denendi: elle eşleştirme, klasör
seçip oturum başlatma, Write onayının gelmesi, onay beklerken uygulamayı ve emülatörü
yeniden başlatınca onayın geri gelmesi, notla reddetme, onaylama (dosya yazıldı),
oturumu kapatınca Claude sürecinin sonlanması. QR okuma emülatörde denenmedi.

## AŞAMA 3 — ÇOKLU AGENT (uygulandı, telefonda deneme bekliyor)

- **Gemini adapter:** `node gemini.js --acp` (ACP, stdio); `session/request_permission`
  ortak onay akışına bağlı. Süreç bir Job Object'te: kapatınca ~18 süreçlik ağacın
  tamamı sonlanıyor (gerçek Gemini ile doğrulandı). Bu makinede Gemini
  `not_logged_in`: Google hesabıyla giriş bu istemci için artık reddediliyor,
  `GEMINI_API_KEY` gerekiyor (FINDINGS.md §4).
- **Codex adapter:** `codex app-server` (stdio JSON-RPC, v2). Komut / dosya / izin
  onayları ortak akışa çevriliyor; red notu `turn/steer` ile iletiliyor. Yol: config →
  PATH → npm → masaüstü uygulamasının gömülü exe'si. Windows sandbox sorunu nedeniyle
  `untrusted` onay + `danger-full-access` (FINDINGS.md §4).
- `initialize.agents`: her agent için `available` / `not_installed` / `not_logged_in` ve
  kısa açıklama. Uygulamada kullanılamayanlar gri, nedeni yazıyor.
- Aynı klasörde birden fazla agent oturumu açılabiliyor; uygulama hem yeni oturumda hem
  oturum ekranında "Bu klasörde X agent'ı da çalışıyor…" uyarısı gösteriyor.
- Agent ikonu/rengi: seçicide, oturum listesinde, oturum ekranında ve onay listesinde.
- Testler: sahte ACP ve sahte Codex app-server süreçleriyle adapter testleri, agent
  keşfi, stdio katmanı; `bridge/scripts/smoke_agents.py` gerçek Codex ve Claude ile geçti.
  Emülatörde gerçek Codex: agent seçimi, paylaşılan klasör uyarısı, Shell onay kartı,
  onaylayınca dosyanın yazılması.

## AŞAMA 4 — ANTIGRAVITY, OTURUM SEÇENEKLERİ, GIT EKRANI (uygulandı, telefonda deneme bekliyor)

- **Antigravity (`agy`) keşfi** (FINDINGS.md §5): `agy acp` yerleşik ACP sunucusu;
  Google hesabıyla giriş çalışıyor (belirteç Windows Kimlik Bilgisi Yöneticisi'nde,
  `gemini:antigravity`); TTY'siz asılma (#318) 1.5.20'de yok, ConPTY gerekmedi.
  Dikkat: agy `%TEMP%` altındaki klasörlerde dosya yazmalarını sormuyor.
- **Adapter:** `agy acp` Gemini ile aynı ACP katmanında; model+effort
  `session/set_model` ile (`gemini-3.8-flash-low`). Durum: kurulu mu, kimlik bilgisi
  var mı (süreç başlatmadan).
- **Backend'ler:** agent = model ailesi, backend = onu çalıştıran CLI.
  `initialize.agents[].backends` (durum, mesaj, modeller); Gemini'nin iki backend'i var.
  `session/new` → `backend`, `model`, `effort`; seçim oturum kaydında (SQLite'a yeni
  sütunlar) ve `session_state`'te.
- **Modeller:** Claude CLI'ın initialize cevabı, `codex app-server` `model/list`,
  `agy models`; Gemini CLI için bilinen liste. Arka planda alınır, 10 dk saklanır;
  `agents/list {refresh}` yeniden sorar.
- **IDE:** VS Code, Antigravity IDE, Cursor sabit yollardan bulunur; `ide/open`
  yalnızca `allowed_roots` içindeki klasörü, bulunan IDE exe'siyle, shell'siz ve ayrık
  süreç olarak açar.
- **Git:** `git/status`, `git/log`, `git/diff`; repo ve kökü `allowed_roots` içinde,
  git shell'siz argüman listesiyle, harici diff/textconv/fsmonitor/pager kapalı,
  çıktılar kırpılır. Commit'ler zaman aralığına göre oturumlarla eşleştirilir.
- **Uygulama:** yeni oturumda Seçenekler (CLI, model, effort, başlarken IDE), agent
  başına son seçimin hatırlanması, oturum başlığında seçimler, "PC'de aç", oturumda
  "Değişiklikler" sekmesi (commit'lenmemiş değişiklikler, commit listesi, renkli diff).
- **Testler:** köprüde 206 test (sahte ACP agent'ıyla agy, gerçek geçici repolarla
  git, IDE başlatma, model listeleri); uygulamada 112 test. Gerçek agent'larla duman
  testi: agy (Gemini 3.8 Flash/low), Claude (haiku/low), Codex (gpt-6-luna/low) geçti.
  Emülatörde gerçek agy ile: seçenekler, VS Code'da açılma, düzenleme ve komut onayları,
  agy'nin attığı commit'in "bu oturum" ile işaretlenmesi, commit ve dosya diff'i,
  seçimlerin hatırlanması, oturumu kapatınca `agy acp` sürecinin sonlanması.

## AŞAMA 5 — ONAY MODLARI (uygulandı, telefonda deneme bekliyor)

- **Modlar:** oturum başına "Her şeyi sor" / "Düzenlemeleri otomatik onayla" /
  "Hepsini otomatik onayla"; süre bu turn / 30 dk / oturum. Telefondan
  `session/set_approval_mode` ile değişir; açılınca bekleyen onaylardan izin verilenler
  hemen geçer. `approvals.max_mode` en üst sınırı belirler.
- **Kural motoru** (`bridge/kumanda_bridge/rules.py`, tek yer): her modda sorulanlar:
  oturum klasörü dışı yollar (`..`, junction, UNC, ADS, ortama bağlı yollar), gizli
  dosyalar, `.git` içi, toplu silme, force push, `reset --hard`, disk/sistem araçları,
  registry, kapatma, indirip çalıştırma, kodlanmış PowerShell, config'teki ek kurallar.
  Komutlar kaçışlardan ve uzun tirelerden arındırılıp karşılaştırılıyor. 150 birim test.
- **Codex:** "Hepsini" sunulmuyor; "Düzenlemeler"de yalnızca dosya değişikliği onayları
  otomatik, shell komutları her zaman soruluyor.
- **Kayıt:** otomatik kararlar `permission_resolved` olarak `auto:<kural>` ve gerekçeyle;
  mod açıkken yine de sorulan isteklerde `autoApproval` gerekçesi.
- **Uygulama:** oturum ekranında her zaman görünen mod şeridi (otomatik modda renkli,
  kalan süre, tek dokunuşla "Her şeyi sor"), mod seçici (sunulmayan modlar nedeniyle
  gri), zaman çizelgesinde "Otomatik" rozeti, kartta "Otomatik onaylanmadı: …".
- **Ek istekler:** `allowed_roots`'ta TEMP klasörü varsa köprü başlamıyor, izinli kökün
  içindeki TEMP klasörlerinde oturum açılmıyor; onay kartında butonlar sabit, içerik
  ayrı kayıyor (aynı anda tek kart, kalanların sayısı); agy düzenlemeleri diğer
  agent'larla aynı renkli diff ile; test klasörleri `C:\kumanda-tmp` altında açılıp
  sonunda siliniyor, testin açtığı IDE pencereleri kapatılıyor.
- **Testler:** köprüde 367, uygulamada 124 test. Claude duman testi yeni test kökünde
  geçti. Emülatörde gerçek agy ile: düzenleme kartında diff ve sabit butonlar,
  "Düzenlemeler" modunda otomatik onay ve rozet, "Hepsini · bu turn" modunda
  `git status`'un otomatik geçmesi, `.env` düzenlemesinin "gizli dosya" gerekçesiyle
  sorulması, turn sonunda "Her şeyi sor"a dönüş, Codex'te "Hepsini"nin kapalı olması,
  sonunda VS Code penceresinin kapatılıp test klasörünün silinmesi.
- **Bilinen sınır:** köprü yalnızca agent'ın sorduğu işlemlere karar verebilir; agy
  çalışma alanındaki dosyaları (`.env` dahil) sormadan okuyor (FINDINGS.md §5).

## Yol haritası

| Aşama | Kapsam |
|---|---|
| **AŞAMA 3 — Çoklu agent** (uygulandı) | Gemini (`gemini --acp`) ve Codex (`codex app-server`) adapter'ları, ortak onay akışı; `initialize`'da agent başına durum (kurulu mu, giriş yapılmış mı); aynı klasörde birden fazla agent oturumu ve uygulamada uyarı; agent ikon/renkleri. |
| **AŞAMA 4 — Antigravity, oturum seçenekleri, Git ekranı** (uygulandı) | Antigravity CLI (`agy`) adapter'ı; yeni oturumda aynı aile için CLI seçimi (Gemini: `gemini` ya da `agy`), model ve effort seçimi, IDE'de açma (`ide/open`); salt okunur Git ekranı (`git/status`, `git/log`, `git/diff`) ve uygulamada "Değişiklikler" sekmesi. |
| **AŞAMA 5 — Onay modları** (uygulandı) | Oturum başına "Her şeyi sor" / "Düzenlemeleri otomatik onayla" / "Hepsini otomatik onayla", isteğe bağlı süreyle; köprü tarafında tek kural motoru ve hiçbir modda otomatik geçmeyen kurallar (aşağıda). |
| **AŞAMA 6 — Dışarıdan bağlantı** (uygulandı) | `--tailscale`: köprü 127.0.0.1'de kalır, `tailscale serve` onu tailnet'te https/wss olarak yayınlar; yalnızca izinli Tailscale hesapları; QR'da birden fazla adres, uygulamada sırayla deneme; oturum açılışında otomatik başlatma. |
| **AŞAMA 7 — Arka plan bildirimleri** | Uygulama kapalı/arka plandayken onay istekleri ve turn sonları için bildirim. |

Her aşamanın sonunda durulur, kullanıcı onayı beklenir. Sık commit, aşama sonunda push.

### AŞAMA 4 ayrıntıları

- **A) Antigravity (`agy`) adapter'ı:** `~/.gemini/bin/agy.exe`. Önce keşif (`agy --help`,
  ACP modu, headless stream-json, Google hesabıyla giriş, Windows'ta TTY yokken asılma
  sorunu #318, gerekirse ConPTY). Bulgular FINDINGS.md'de. Durum diğer agent'lar gibi
  (`available` / `not_installed` / `not_logged_in`).
- **B) Oturum seçenekleri (yeni oturum ekranında):**
  - CLI/uygulama: aynı aile için alternatif varsa seçim (Gemini: `gemini` CLI ya da
    `agy`). `initialize`'da her agent için `backends` listesi.
  - Model ve effort: her agent'ın desteklediği modeller (CLI'dan listelenebiliyorsa
    oradan, yoksa bilinen liste) ve varsa effort/reasoning seviyesi. Seçim oturum
    kaydına yazılır, oturum ekranında görünür; uygulama her agent için son seçimi
    hatırlar.
  - IDE: köprü kurulu IDE'leri bulur (VS Code, Antigravity IDE, Cursor; sabit, bilinen
    yollardan). `ide/open {path, ide}`: yalnızca `allowed_roots` içindeki klasörü,
    yalnızca bulunan IDE'lerle, ayrık süreç olarak açar. Oturum ekranında "PC'de aç",
    yeni oturumda "başlarken IDE'de aç".
- **C) Git ekranı (salt okunur):** `git/status`, `git/log`, `git/diff` (commit ya da
  çalışma ağacı; büyük diff'ler kırpılır). Yalnızca `allowed_roots` içindeki repolar;
  git shell olmadan argüman listesiyle çalışır. Uygulamada projeye/oturuma bağlı
  "Değişiklikler" sekmesi: commit'lenmemiş değişiklikler, commit listesi (mesaj, yazar,
  saat, dosya sayısı, +/-), renkli diff görüntüleyici. Bir oturum sırasında atılan
  commit'ler o oturumun agent'ıyla işaretlenir.

### AŞAMA 5 ayrıntıları (AŞAMA 4 bitip onay verilince)

- Oturum başına mod, telefondan oturum sırasında değiştirilebilir: "Her şeyi sor"
  (varsayılan) / "Düzenlemeleri otomatik onayla" / "Hepsini otomatik onayla". İsteğe
  bağlı süre: bu turn / 30 dk / oturum.
- Otomatik onay köprü tarafında, tek bir kural motorunda. **Asla otomatik
  onaylanmayacaklar** (config.toml'dan genişletilebilir liste): oturum klasörü dışındaki
  yollar (`..` ve junction dahil), `.env` / `.ssh` / credentials gibi gizli dosyalar,
  toplu silme (`rm -rf`, `Remove-Item -Recurse`, `del /s`), `git push --force`,
  `git reset --hard`, format/diskpart, registry, shutdown, indirip çalıştırma
  (`curl | iex` vb.). Bunlar her modda telefona sorulur.
- **Codex kısıtlı:** sandbox'sız çalıştığı için "Hepsini otomatik onayla" Codex'te hiç
  sunulmaz; "Düzenlemeler" modunda yalnızca oturum klasörü içindeki dosya değişikliği
  onayları otomatik olur, shell komutları her zaman sorulur.
- config.toml'da izin verilen en yüksek mod sınırı.
- Her otomatik karar `permission_resolved` olarak `auto:<kural>` ile kaydedilir;
  uygulamada ayrı rozetle görünür. Oturum ekranında aktif mod her zaman görünür bir
  şeritte, tek dokunuşla "Her şeyi sor"a dönülür.
- Kural motoru için kapsamlı unit testler (yol kaçışları, büyük/küçük harf, junction,
  komut varyasyonları).

### AŞAMA 6 ayrıntıları

- **`--tailscale`:** köprü `tailscale.exe`'yi bulur (config, PATH, `C:\Program Files\Tailscale`),
  `tailscale status --json` ile çalışıyor mu / giriş var mı / MagicDNS ve HTTPS sertifikaları
  açık mı / sürüm ≥ 1.52 kontrol eder, sorun varsa Türkçe "Düzeltme" satırıyla çıkar.
  Ayrı bir yerel portu (`tailscale.local_port`, 8766) dinler ve
  `tailscale serve --bg --https=443 http://127.0.0.1:8766` ekler; başkasına ait bir 443
  ayarına dokunmaz; önceki çalışmadan kalan kendi ayarını sahiplenir; kapanırken
  (Ctrl+C, Ctrl+Break, konsolu kapatma) kaldırır.
- **Hesap kontrolü:** `Tailscale-User-Login` yalnızca serve portunda ve yalnızca bağlantı
  gerçekten `tailscaled` sürecinden geliyorsa (Windows TCP tablosu + servis PID'i)
  dikkate alınır. İzinli hesaplar `tailscale.allowed_logins`, boşsa bilgisayarın kendi
  hesabı. Token kontrolü aynen.
- **Eşleştirme:** QR `https://<makine>.<tailnet>.ts.net/#token=…&addr=http://127.0.0.1:8765/`.
  Uygulama adres listesini saklar (eski tek adresli kayıt da okunur), önce Tailscale wss
  sonra yerel dener; bağlanamazsa "Telefonda Tailscale açık mı?" ipucu, 403'te hesap
  reddi ipucu. wss sertifikası tam doğrulanır.
- **Otomatik başlatma:** `install-autostart` / `uninstall-autostart`; Görev
  Zamanlayıcı'da oturum açılışında, 30 sn gecikmeyle, `pythonw.exe` ile penceresiz,
  normal haklarla; log `.data/bridge.log`. Uykudaki bilgisayara bağlanılamaz.
- **Test:** köprüde sahte `tailscale` CLI çıktılarıyla birim testleri, gerçek Windows
  çağrılarıyla bağlantı sahibi testi, geçici görev adıyla gerçek `schtasks` kur/kaldır;
  sahte CLI (bat) ile köprü süreci uçtan uca (serve ekleme, sahte başlıklı doğrudan
  bağlantının 403'ü, Ctrl+Break'te geri alma, zorla kapatılınca sonraki başlangıçta
  sahiplenme, `pythonw` ile penceresiz çalışma). Uygulamada adres listesi, sıralı deneme,
  ipuçları ve kendinden imzalı sertifikanın reddi.
- **Gerçek Tailscale testi (1.104.7, 2026-11-30):** `adb reverse` kaldırılmışken telefon
  `wss://<makine>.ts.net` ile bağlandı, Claude oturumunda dosya yazma onayı telefondan
  verildi; otomatik başlatılan köprüye kendiliğinden yeniden bağlandı. Bu test iki hata
  buldu: uvicorn `X-Forwarded-For`'a güvenip istemci adresini değiştiriyordu
  (`proxy_headers=False`), ve serve bağlantısını servis sürecinin `tailscaled.exe` alt
  süreci açıyor (alt süreç de kabul ediliyor).
- **Ek:** `rotate-token` komutu (çalışan köprü yeni token'a geçip bağlantıları keser),
  eşleştirme adresinde maskeli token (`--show-url` ile tam), log dosyasında token yok.

Sonraya not: aynı klasörde çalışan agent'lar için **ayrı git worktree** desteği (her
oturum kendi worktree'sinde, sonra birleştirme). AŞAMA 3'te yalnızca uyarı gösterilir.
