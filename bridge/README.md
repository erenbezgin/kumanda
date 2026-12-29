# kumanda köprüsü (bridge)

Windows'ta çalışan küçük bir servis. Bu bilgisayardaki AI kodlama agent'larını
(**Claude Code**, **Codex**, **Gemini CLI**, **Antigravity CLI `agy`**) bir WebSocket üzerinden
telefondan yönetmeyi sağlar: oturum açma (agent, CLI, model ve effort seçerek), prompt
gönderme, araç onaylarını (dosya yazma, komut çalıştırma…) telefondan verme ya da
reddetme, projeyi PC'deki bir IDE'de açma ve repodaki değişikliklere salt okunur bakma.

- Protokol: [SCHEMA.md](SCHEMA.md) (JSON-RPC 2.0, ACP adlarıyla)
- Agent'larla ilgili keşif bulguları: [../FINDINGS.md](../FINDINGS.md)

## Gereksinimler

- Windows 10/11. Süreç ağacı yönetimi için Windows Job Object kullanılır.
- **Python 3.11 veya üstü** (3.12 önerilir). Python 3.10.0'daki bir dataclass hatası
  pytest'i çökertiyor. `py -0p` ile kurulu sürümleri görebilirsiniz.
- En az bir agent, kurulu ve giriş yapılmış. Köprü sizin CLI'larınızı ve hesaplarınızı
  kullanır; hangisinin hazır olduğunu başlarken loglar ve uygulamaya bildirir.
  - **Claude Code:** bir kez `claude` çalıştırıp giriş yapın.
  - **Codex:** `codex login` (ya da `OPENAI_API_KEY`). Ayrı kurulum gerekmez; Codex
    masaüstü uygulamasının gömülü `codex.exe`'si de bulunur.
  - **Gemini CLI:** `npm i -g @google/gemini-cli` ve köprüyü `GEMINI_API_KEY` ortam
    değişkeniyle başlatın. Google hesabıyla giriş bu kullanımda artık reddediliyor.
  - **Antigravity CLI (`agy`):** kurulumu `~/.gemini/bin/agy.exe`'ye koyar; bir kez `agy`
    çalıştırıp Google hesabıyla giriş yapın. Uygulamada "Gemini" agent'ının ikinci CLI'ı
    olarak görünür. agy `%TEMP%` altındaki klasörlerde dosya yazmalarını sormaz; Temp
    klasörlerini `allowed_roots`'a eklemeyin.
- Git ekranı için PATH'te `git`. IDE'de açma için VS Code, Antigravity IDE ya da Cursor
  (varsayılan kurulum yerlerinde aranır).

## Kurulum

```powershell
cd bridge
py -3.12 -m venv .venv
.venv\Scripts\python -m pip install --upgrade pip
.venv\Scripts\python -m pip install -r requirements.txt
```

`requirements.txt`, `claude-agent-sdk` paketini küçük kaynak paketinden (sdist, ~0,4 MB)
kurar. PyPI'deki platform paketi kendi `claude.exe`'sini taşıdığı için ~170 MB'tır ve
yavaş bağlantılarda takılabilir. Köprü zaten kurulu olan CLI'ınızı kullanır.

## Ayarlar

İlk çalıştırmada `config.example.toml`, `config.toml` olarak kopyalanır. Ayarlarınızı
`config.toml`'da yapın. Bu dosya kişisel yollar içerdiği için git'e girmez.

**En önemli ayar `allowed_roots`.** Oturumlar yalnızca bu klasörlerin içinde açılabilir.
Liste boşken hiçbir oturum açılamaz:

```toml
allowed_roots = ["C:/Users/ben/projeler"]
```

| Ayar | Varsayılan | |
|---|---|---|
| `server.host` / `server.port` | `127.0.0.1` / `8765` | Dinlenen adres |
| `claude.cli_path` | boş (otomatik) | `claude.exe` yolu. `.cmd` kabul edilmez. |
| `claude.setting_sources` | `["user", "project", "local"]` | Yüklenecek Claude ayarları ve CLAUDE.md dosyaları |
| `claude.permission_mode` | `default` | `default`, `acceptEdits` veya `plan`. `bypassPermissions` bilerek yasak. |
| `codex.cli_path` | boş (otomatik) | `codex.exe` yolu. Boşsa PATH, npm paketi, masaüstü uygulaması sırasıyla aranır. |
| `gemini.cli_path` / `gemini.node_path` | boş (otomatik) | `gemini.js` (ya da exe) ve onu çalıştıracak `node.exe` |
| `antigravity.cli_path` | boş (otomatik) | `agy.exe` yolu. Boşsa `~/.gemini/bin/agy.exe`, sonra PATH. |
| `tailscale.https_port` / `tailscale.local_port` | `443` / `8766` | `--tailscale` ile: tailnet'teki HTTPS portu (443, 8443, 10000) ve `tailscale serve`'ün bağlandığı yerel port |
| `tailscale.allowed_logins` | `[]` | Tailscale üzerinden bağlanabilecek hesaplar; boşsa bilgisayarın kendi Tailscale hesabı |
| `tailscale.cli_path` / `verify_peer` / `wait_seconds` | boş / `true` / `60` | `tailscale.exe` yolu, yerel portun gerçekten Tailscale servisinden geldiği kontrolü, oturum açılışında Tailscale'i bekleme süresi |
| `approvals.max_mode` | `all` | Telefondan seçilebilecek en otomatik onay modu: `ask`, `edits`, `all` |
| `approvals.never_auto_commands` / `never_auto_paths` | `[]` | Her modda sorulacak ek komutlar (regex) ve dosyalar (glob) |
| `permissions.timeout_seconds` | `600` | Cevapsız onay bu sürenin sonunda otomatik reddedilir |
| `storage.data_dir` | `.data` | Token ve veritabanı klasörü |
| `storage.replay_limit` | `200` | Yeniden bağlanan istemciye tekrar gönderilecek en fazla olay |

`cli_path` boşsa CLI sırasıyla şu yollarda aranır:
`%APPDATA%\npm\node_modules\@anthropic-ai\claude-code\bin\claude.exe`, ardından
`~\.local\bin\claude.exe`, ardından `PATH`'teki `claude.exe`.

## Çalıştırma

```powershell
cd bridge
.venv\Scripts\python -m kumanda_bridge
```

İlk çalıştırmada rastgele bir erişim token'ı üretilir (`.data/token`) ve terminale bir
**QR kod** ile eşleştirme adresi basılır. Token olmadan bağlantı kabul edilmez.
"Eşleştirme adresi" satırında token maskelidir (`#token=••••`); tam adres yalnızca
`--show-url` ile yazılır. Log dosyasına (`--log-file`, otomatik başlatma) QR ve token hiçbir
zaman yazılmaz, yalnızca maskeli adres.

| Seçenek | |
|---|---|
| `--config YOL` | Başka bir config dosyası kullan |
| `--host` / `--port` | Config'teki adresi geçersiz kıl |
| `--tailscale` | `tailscale serve` ile tailnet içinde `https://<makine>.<tailnet>.ts.net` olarak yayınla (aşağıda) |
| `--qr` | QR kodu ve eşleştirme adresini tekrar göster |
| `--show-url` | Eşleştirme adresini token'ıyla tam yaz (elle giriş için; ekranı paylaşmayın) |
| `--rotate-token` | Başlarken yeni token üret. Eşleşmiş cihazlar yeniden eşleşmeli. |
| `rotate-token` | Köprüyü başlatmadan yeni token üret, terminal anahtarını sil ve yeni QR'ı göster (`--tailscale` ile Tailscale adresi de). Eski token hemen geçersiz olur; **çalışan köprü** (otomatik başlatılan dahil) birkaç saniye içinde yeni token'a geçer ve bağlı cihazları keser. |
| `switch` | PC anahtarlarını görüntüle veya değiştir (`files-write on\|off`, `terminal on\|off [--new-key]`; aşağıda **Dosyalar ve terminal**). |
| `check` | Turn sonu kontrol komutlarını yönet (`set`, `remove`; aşağıda **Kanıtlı Bitti**). |
| `audit` | Denetim kayıtlarını göster (`--limit N`, `--action ACT`, `--json`; son 10.000 satır tutulur). |
| `--log-level debug` | Ayrıntılı log (CLI'ın stderr çıktısı dahil) |
| `--log-file YOL` | Logları dosyaya yaz (otomatik başlatmada `.data/bridge.log`) |
| `install-autostart` / `uninstall-autostart` | Windows açılınca pencere açmadan başlatmayı kur / kaldır (aşağıda) |
| `doctor` / `doctor --json` | Köprü, Tailscale, görev ve uyku ayarlarını değiştirmeden kontrol et (aşağıda) |

Kapatmak için `Ctrl+C` (ya da `Ctrl+Break`, konsolu kapatmak). Köprü kapanırken açık oturumları
ve agent süreçlerini kapatır, `--tailscale` ile eklediği serve ayarını geri alır.
uvicorn'un `--reload`/`--workers` modlarıyla çalıştırmayın: Windows'ta o modlar agent
süreçlerini başlatamayan bir event loop'a geçer.

## Test sayfası

Köprü çalışırken tarayıcıda `http://127.0.0.1:8765/` adresini açın. QR'daki adresi
açarsanız token kendiliğinden dolar. Değilse `.data/token` içeriğini yapıştırın.

1. **Bağlan.**
2. Proje klasörünü (`allowed_roots` içinde) yazıp **Oturum başlat**.
3. Prompt yazıp **Gönder**.
4. Claude bir araç için izin isteyince **Bekleyen onaylar** bölümünde kart çıkar:
   - **İzin ver**
   - **Reddet (devam etsin)**: isteğe bağlı not Claude'a iletilir.
   - **Reddet ve durdur**: turn durur, sonuç `cancelled_by_user` olur.

Sayfayı yenileseniz ya da bağlantı kopsa bile bekleyen onaylar ve son olaylar
yeniden gelir.

## Telefondan erişim

Köprü varsayılan olarak yalnızca `127.0.0.1`'i dinler, yani dışarıdan erişilemez.
Telefona açmanın yolları, önerilenden riskliye:

1. **Tailscale (`--tailscale`, önerilen):** her yerden (mobil veri dahil), TLS ile,
   hiçbir port açmadan. Köprü yine yalnızca `127.0.0.1`'i dinler. Aşağıda.
2. **USB ile (adb):** `adb reverse tcp:8765 tcp:8765`. Telefon `127.0.0.1:8765`'e bağlanır.
3. **Yerel ağ (LAN) IP'si:** `server.host`'u LAN IP'si yapın. Bağlantı `ws://`, yani
   **şifresizdir**; token dahil her şey ağda düz metin gider. Yalnızca güvendiğiniz bir
   ağda kullanın. `127.0.0.1` dışında bir adres dinlenirken köprü başlangıçta uyarı verir.

Uygulama bir köprünün bütün adreslerini saklar ve her bağlanışta sırayla dener: önce
Tailscale (wss), sonra yerel adres. Yani evde USB ile, dışarıda Tailscale ile aynı
eşleştirme çalışır.

### Tailscale kurulumu

Bir kerelik:

1. **Bilgisayara** Tailscale'i kurun (<https://tailscale.com/download/windows>) ve görev
   çubuğundaki simgeden giriş yapın.
2. **Telefona** Tailscale uygulamasını kurun ve **aynı hesapla** giriş yapın.
3. Yönetim panelinde <https://login.tailscale.com/admin/dns>:
   - **MagicDNS**'i açın (bilgisayara `<makine>.<tailnet>.ts.net` adı verir),
   - sayfanın altındaki **HTTPS Certificates** bölümünde **Enable HTTPS** deyin.
4. Kontrol: bilgisayarda `tailscale status` her iki cihazı da göstermeli.

Sonra köprüyü Tailscale ile başlatın ve **QR'ı yeniden okutun** (yeni QR Tailscale
adresini de taşır):

```powershell
.venv\Scripts\python -m kumanda_bridge --tailscale --qr
```

Köprü başlarken:

- `tailscale.exe`'yi bulur (PATH, sonra `C:\Program Files\Tailscale\`), Tailscale'in
  çalıştığını, giriş yapıldığını, MagicDNS'in ve HTTPS sertifikalarının açık olduğunu
  kontrol eder. Tailscale henüz hazır değilse (ör. oturum açılışında `NoState`, kapalı,
  giriş bekliyor) **köprü kapanmaz**: yerel portu hemen açar, Tailscale portunu ise
  kurulum tamamlanıp izinli hesaplar bilinene kadar kapalı tutar (her isteğe `403`) ve
  arka planda 15 sn'de bir tekrar dener (sorun metni değişmedikçe logu tekrarlamaz).
  Yalnızca etiketli (tagged) bir cihazda `allowed_logins` boşsa hata verip çıkar (kod 3).
- `127.0.0.1:8766`'yı (`tailscale.local_port`) ayrıca dinler ve
  `tailscale serve --bg --https=443 http://127.0.0.1:8766` ayarını yapar. Adres
  `https://<makine>.<tailnet>.ts.net/`, WebSocket `wss://<makine>.<tailnet>.ts.net/ws`.
  Sertifikayı Tailscale alır ve yeniler.
- Yayınlandıktan sonra 60 sn'de bir serve yönlendirmesinin hâlâ köprüye baktığını
  kontrol eder; silindiyse (slot boşsa) geri koyar, başka bir programa ait bir ayara
  hiç dokunmaz.
- 443 başka bir serve ayarına aitse ona dokunmaz; uyarı verip `https_port = 8443`
  önerir. Tailnet'iniz serve'ü ilk kez kullanıyorsa Tailscale bir onay bağlantısı
  verebilir; köprü bu bağlantıyı gösterir.
- Kapanırken eklediği serve ayarını kaldırır (kapanış sırasında biten bir kurulumu da
  temizler). Köprü zorla kapatılırsa (Görev Yöneticisi, elektrik kesintisi) ayar kalır;
  bir sonraki `--tailscale` başlangıcı onu tanır ve kapanışta yine kaldırır. Elle
  kaldırmak için: `tailscale serve --https=443 off`.

Funnel (internete açma) **kullanılmaz**; adres yalnızca tailnet'inizdeki cihazlardan
görünür.

### Windows açılınca kendiliğinden başlatma

```powershell
.venv\Scripts\python -m kumanda_bridge --tailscale install-autostart
.venv\Scripts\python -m kumanda_bridge uninstall-autostart
```

`install-autostart`, Görev Zamanlayıcı'ya **bu Windows kullanıcısı oturum açınca, 30 sn
sonra**, `pythonw.exe` ile (pencere açmadan) köprüyü başlatan `kumanda-bridge` görevini
ekler. Köprü çökerse Görev Zamanlayıcı 1 dakika arayla en fazla 10 kez yeniden başlatır
(`RestartOnFailure`). Verdiğiniz `--config`, `--tailscale`, `--host`, `--port`,
`--log-level` seçenekleri göreve yazılır; config önce kontrol edilir. Yönetici izni
gerekmez, görev normal haklarla çalışır. Loglar `.data/bridge.log`'a gider (5 MB'ı
geçince `bridge.log.1` olur). Tailscale oturum açılışında henüz hazır değilse köprü
çıkıp gitmez; yerel portu açar ve Tailscale hazır olana kadar arka planda bekleyip
tekrar dener.

- Hemen başlatmak: `schtasks /Run /TN kumanda-bridge`
- Durdurmak: Görev Yöneticisi → Ayrıntılar → `pythonw.exe` (köprüye ait olanı) → Görevi sonlandır.
  Zorla kapatıldığı için serve ayarı kalır; yukarıda anlatıldığı gibi sonraki başlangıç
  onu kullanır.
- Görev çalışırken köprüyü elle de başlatırsanız ikincisi "port kullanımda" diye çıkar.

**Bilgisayar uyku modundayken (ya da kapalıyken, oturum açılmamışken) köprüye
bağlanılamaz.** Uzaktan kullanacaksanız Windows'un güç ayarlarında uykuyu kapatın ya da
uzatın.

### Sorun tanılama (`doctor`)

```powershell
.venv\Scripts\python -m kumanda_bridge doctor
.venv\Scripts\python -m kumanda_bridge doctor --json
```

`doctor` hiçbir dosya ya da ayarı değiştirmeden bağlantı zincirindeki her halkayı sırayla
kontrol eder ve her biri için durumu (`tamam` / `uyarı` / `hata` / `atlandı`), kısa Türkçe
açıklamayı ve gerekiyorsa `Düzeltme:` satırını yazar:

- `config.toml` okunabiliyor mu; `allowed_roots` dolu mu ve her klasör diskte var mı
  (yorum satırı `#` içinde bırakılmış `allowed_roots` atamasını da yakalar);
- token dosyası var ve geçerli mi (token'ın kendisini asla yazdırmaz);
- yerel köprü portu yanıt veriyor ve gerçekten `kumanda-bridge` mi (`/healthz`);
- Tailscale kurulu mu, servis erişilebilir mi, giriş yapılmış ve `Running` mi,
  MagicDNS ve HTTPS sertifikaları açık mı;
- `tailscale serve` yönlendirmesi köprünün yerel portuna mı bakıyor;
- tailnet'te en az bir Android telefon var mı, çevrimiçi mi (çevrimdışıysa ne kadar
  önce görüldüğüyle birlikte uyarı);
- Windows otomatik başlatma görevi var mı, komutu ve çalışma klasörü diskte mevcut ve
  bu kuruluma mı ait (klasör taşındıysa yakalar);
- bilgisayarın prizde (AC) ve pilde (DC) uyku süreleri (`powercfg` ile, yalnızca uyarı).

Bağımsız bir halka hata verse bile sonraki bağımsız kontroller çalışmaya devam eder;
bağımlı olanlar `atlandı` olarak işaretlenir. Hiç `hata` yoksa çıkış kodu `0`, en az bir
`hata` varsa `1` olur. `--json` seçeneği masaüstü uygulamaları için her halkayı
`{id, status, title, detail, fix}` biçiminde (`status`: `ok` / `warn` / `error` / `skip`)
JSON listesi olarak yazar.

## Güvenlik modeli

- **Token:** 256 bit, rastgele, sabit zamanlı karşılaştırılır. URL'de taşınmaz,
  bağlantının ilk mesajında (`initialize`) gönderilir. Tailscale ile de aynen gerekir.
- **Tailscale:** bağlantı tailnet içinde uçtan uca şifreli, üstüne Tailscale'in
  sertifikasıyla TLS (uygulama sertifikayı tam doğrular). İki ek katman:
  - **Hesap kontrolü:** `tailscale serve` her isteğe bağlanan cihazın sahibini
    `Tailscale-User-Login` başlığıyla ekler (istemcinin gönderdiği sahte başlığı siler).
    Köprü yalnızca `tailscale.allowed_logins`'teki hesapları (boşsa bilgisayarın kendi
    Tailscale hesabını) kabul eder; tailnet'inize eklediğiniz başka birinin cihazı
    token'ı bilse bile bağlanamaz. Etiketli (tagged) cihazlardan ve Funnel'dan gelen
    isteklerde bu başlık olmadığı için onlar da reddedilir.
  - **Başlıklara yalnızca serve portunda güvenilir:** başlıklar yalnızca
    `tailscale.local_port`'a gelen bağlantılarda okunur; normal port (`8765`, adb)
    onlara hiç bakmaz. Serve portuna gelen bağlantının da gerçekten Tailscale servisi
    (`tailscaled`) tarafından açıldığı Windows TCP tablosundan kontrol edilir
    (`verify_peer`); bilgisayardaki başka bir program o porta sahte başlıkla
    bağlanamaz.
- **`allowed_roots`:** Oturumun **başlatıldığı** klasörü sınırlar. Kontrol gerçek
  yollarla yapılır: `..`, junction ve symlink ile dışarı çıkılamaz,
  `C:\projeler-baska` gibi önek benzerlikleri geçmez. Bu bir sandbox değildir. Claude'un
  klasör dışındaki erişimleri Claude Code'un kendi izin kurallarına tabidir. Onay
  gerektirenler (yazma, komut çalıştırma, izinli dizin dışı erişim) telefona gelir.
- **Onaylar:** `permission_mode = "default"` ile CLI'ın soracağı her araç izni
  telefona gelir. Cevapsız onay süre dolunca reddedilir.
- **Geçici klasörler:** `allowed_roots` içinde `%TEMP%` / `AppData\Local\Temp` altındaki
  bir klasör varsa köprü başlamaz; izinli bir kökün içindeki Temp klasörlerinde de
  oturum açılmaz. agy bu klasörlerde dosya yazmalarını sormuyor (FINDINGS.md §5).
- **Onay modları** (`edits`, `all`): kararı tek bir kural motoru (`rules.py`) verir;
  oturum klasörü dışı yollar, gizli dosyalar, toplu silme, force push, `reset --hard`,
  disk/registry/kapatma, indirip çalıştırma gibi işlemler hiçbir modda otomatik geçmez.
  Codex'e `all` sunulmaz, `edits`'te bile shell komutları sorulur. Her otomatik karar
  `auto:<kural>` olarak kaydedilir. Ayrıntılar SCHEMA.md §3.2. Köprü yalnızca agent'ın
  sorduklarına karar verebilir.
- **IDE'de açma (`ide/open`):** yalnızca `allowed_roots` içindeki klasörler, yalnızca
  köprünün sabit kurulum yollarında bulduğu IDE exe'leri; shell yok, klasör tek argüman.
- **Git ekranı:** salt okunur; repo ve kökü `allowed_roots` içinde olmalı. Git argüman
  listesiyle çalışır, kullanıcı girdisi yalnızca doğrulanmış commit hash'i ve
  `:(literal)` yol olarak gider; repo ayarındaki harici diff, textconv, fsmonitor ve
  pager devre dışıdır. Büyük diff'ler kırpılır.
- **Model seçimi:** model kimliği komut satırına gidebildiği için biçimi doğrulanır
  (`-` ile başlayamaz, boşluk ve shell karakteri içeremez).
- **Süreç ağacı:** Her agent süreci bir Windows Job Object'e bağlanır. Oturum
  kapanınca, agent çıkınca ya da köprü çökünce agent'ın başlattığı tüm alt süreçler
  sonlandırılır.
- **Veri:** `.data/kumanda.db` oturumların tüm geçmişini tutar: promptlar, araç
  girdileri, dosya içerikleri, çıktılar. `.data/token` erişim anahtarıdır. İkisi de
  git dışındadır. Klasörü başkalarıyla paylaşmayın.

## Dosyalar ve terminal

- **Dosyalar:** `allowed_roots` içinde listeleme, okuma, arama ve indirme varsayılan
  olarak açıktır. Yazma, yeni dosya/klasör oluşturma, yükleme ve silme ise PC'deki
  `files-write` anahtarı açılana kadar kapalıdır. Diski değiştiren işlemler yalnızca
  loopback/Tailscale bağlantısından ve köprü yönetici olarak çalışmıyorken kabul
  edilir. Gizli dosyalar (`.env`, anahtarlar, kimlik bilgileri), `.git` içi ve
  köprünün kendi dosyaları her zaman engellidir. Silinen dosya ve klasörler kalıcı
  silinmez, **Geri Dönüşüm Kutusu'na** gönderilir. (Dosya yazma açıkken `package.json`,
  `.vscode/tasks.json`, agent kancaları gibi dosyaları değiştirmenin o projede kod
  çalıştırmaya yakın olduğunu unutmayın.)
- **Terminal:** PC'deki `terminal` anahtarı açılana ve telefon kendi terminal
  anahtarını QR ile eşleştirene kadar kapalıdır. Telefonda **Android 11+** ve parmak
  izi veya ekran kilidi ister; **10 dakika** boşta kalınca (ayrıca uygulama 60 sn arka
  planda kalınca veya ekran kapanınca) tekrar sorulur. Parmak izini telefon doğrular;
  köprü yalnızca anahtar kanıtını görür. **Gerçek bir PowerShell'dir ve
  `allowed_roots` ile sınırlı değildir:** bilgisayar kilitliyken bile Windows
  hesabınızın yapabildiği her şeyi yapabilir; gizli dosya kuralları terminalde geçerli
  değildir. Token yenilemek (`rotate-token`) terminal anahtarını da siler.
- **Masaüstü uygulaması:** sistem tepsisi simgesiyle durum, eşleştirme QR'ı ve PC
  anahtarları yönetilir.
- **Ada programı:** kumanda'da henüz ada penceresi yok. Bilgisayardaki ayrı bir program
  [ADA.md](ADA.md)'deki gibi bağlanıp oturumları gösterebilir ve onay yanıtlayabilir.
  Bilgisayar başında olduğunuzu bildirirse telefon bildirimi 20 saniye geciktirir,
  bekleyen onayı yine de gösterir.

Anahtarları açmak etkileşimli bir konsol ve açıkça `evet` yazılmasını ister:

```powershell
.venv\Scripts\python -m kumanda_bridge switch
.venv\Scripts\python -m kumanda_bridge switch files-write on
.venv\Scripts\python -m kumanda_bridge switch files-write off
.venv\Scripts\python -m kumanda_bridge switch terminal on
.venv\Scripts\python -m kumanda_bridge switch terminal on --new-key
.venv\Scripts\python -m kumanda_bridge switch terminal off
.venv\Scripts\python -m kumanda_bridge audit
.venv\Scripts\python -m kumanda_bridge audit --limit 50 --action switch --json
```

## Kanıtlı Bitti

Dosya değiştiren veya komut çalıştıran bir turn `completed` ile bittiğinde köprü, o
oturum klasörü için (en uzun eşleşme) PC'de tanımlı test komutunu `cmd.exe /d /s /c`
ile penceresiz, stdin kapalı, `ProcessTree(breakaway=False)` içinde ve `KUMANDA_*`
ortam değişkenleri temizlenmiş olarak bir kez çalıştırır. Varsayılan zaman aşımı
600 sn'dir (10–3600 sn). Çıktı son 64 KB tamponda tutulur, asla loglanmaz (`tail`:
son 40 satır ve en fazla 4 KB). Yalnızca çıkış kodu `0` geçti sayılır. Kök başına aynı
anda tek kontrol çalışır; yeni prompt, oturum kapanışı veya köprü kapanışı süren
kontrolü iptal eder.

**Güvenlik sınırı:** agent tanımlı kontrol komutunu protokol üzerinden değiştiremez
(telefondaki "Testi yeniden çalıştır" da istemciden komut metni göndermez), **ancak
komutun çalıştırdığı test dosyalarını değiştirebilir**.

Komut eklemek etkileşimli bir konsol ve açıkça `evet` yazılmasını ister:

```powershell
.venv\Scripts\python -m kumanda_bridge check
.venv\Scripts\python -m kumanda_bridge check set <klasör> <komut>
.venv\Scripts\python -m kumanda_bridge check set <klasör> <komut> --timeout 600
.venv\Scripts\python -m kumanda_bridge check remove <klasör>
```

## Testler

```powershell
.venv\Scripts\python -m pip install -r requirements-dev.txt
.venv\Scripts\python -m pytest
```

| Test dosyası | Kapsam |
|---|---|
| `test_schema.py` | SDK mesajlarının ortak şemaya dönüşümü, `cancelled_by_user` kuralı, onay seçenekleri |
| `test_security.py` | Token üretimi ve kontrolü, eşleştirme adresi (Tailscale + yerel) |
| `test_tailscale.py` | Sahte `tailscale` CLI çıktılarıyla: durum ve peer okuma, kurulu değil / giriş yok / MagicDNS ya da HTTPS kapalı / eski sürüm mesajları, serve ayarını ekleme, kalıntıyı sahiplenme, başkasınınkine dokunmama, kapanışta kaldırma, oturum açılışında bekleme, arka planda yeniden deneme, kapanış yarışı ve periyodik serve kontrolü |
| `test_peer.py` | Yerel bir TCP bağlantısının sahibi olan sürecin (gerçek Windows çağrılarıyla) ve servis PID'inin bulunması |
| `test_autostart.py` | Görev Zamanlayıcı XML'i (`RestartOnFailure` dahil), görev sorgulama, `install-autostart`'ın seçenekleri aktarması, gerçek `schtasks` ile kurup kaldırma (geçici bir görev adıyla) |
| `test_doctor.py` | `doctor` komutunun tüm halkaları (config, yorumda `allowed_roots`, token gizliliği, yerel port, Tailscale/serve, Android peer, otomatik başlatma görevi, dil bağımsız `powercfg` uyku ayrıştırması), bağımlı atlama, çıkış kodları ve `--json` |
| `test_config.py` | `allowed_roots` (önek, `..`, junction, boş liste), config doğrulama, `cli_path` bulma |
| `test_server.py` | WebSocket: token reddi, `allowed_roots` reddi, onay akışı, yeniden bağlanmada replay ve bekleyen onaylar; Tailscale portunda hesap kontrolü, normal portta başlıkların yok sayılması. Sahte agent kullanır. |
| `test_permissions.py` | Onayların kalıcılığı, zaman aşımında otomatik red, çift cevap |
| `test_proctree.py` | Job Object ile alt süreç ağacının (öksüz kalanlar dahil) sonlandırılması |
| `test_agents.py` | Agent CLI'larının bulunması (Codex arama sırası, Gemini'nin node ile başlatılması, agy ve giriş kontrolü), backend'ler ve durumları |
| `test_catalog.py` | Model listeleri: `agy models`, Claude initialize, Codex `model/list` ayrıştırma; önbellek ve bilinen listeye dönüş |
| `test_ides.py` | IDE'lerin bulunması, `ide/open`'ın yalnızca izinli klasörleri ve bulunan IDE'leri ayrık süreçle açması |
| `test_gitview.py` | Gerçek geçici repolarla `git/status`, `git/log`, `git/diff`: yeniden adlandırma, ikili dosya, takip edilmeyenler, kırpma, commit/yol doğrulama, repo ayarının program çalıştıramaması, commit'lerin oturumlarla eşleşmesi |
| `test_store.py` | Eski veritabanının yeni oturum sütunlarıyla açılması |
| `test_rules.py` | Onay kural motoru: modlar, Codex kısıtı, yol kaçışları (`..`, junction, büyük/küçük harf, UNC, ADS, kısa adlar), gizli dosyalar, komut varyasyonları (kaçışlar, kısaltmalar, uzun tire) |
| `test_stdio_rpc.py` | Alt süreç JSON-RPC katmanı: istek/cevap, agent'ın istekleri, süreç ağacının kapanması |
| `test_acp_adapter.py` | Gemini ve Antigravity ACP adapter'ları, sahte bir ACP agent'ıyla: akış, onaylar, iptal, API anahtarı, model/effort seçimi |
| `test_codex_adapter.py` | Codex adapter'ı, kaydedilmiş bir oturumdan biçimlenmiş sahte `app-server` ile: komut ve dosya onayları, notun `turn/steer` ile iletilmesi, iptal, hata |

### Test klasörleri

Gerçek agent'larla çalışan testler (duman testi, uçtan uca test) proje klasörlerini
`C:\kumanda-tmp\kumanda-<ad>-<rastgele>` altında açar ve sonunda siler; boş kalan
`C:\kumanda-tmp` da silinir. `%TEMP%` kullanılmaz: köprü orada oturum açmaz ve agy
oradaki yazmaları sormaz. Başka bir yer için `KUMANDA_TEST_ROOT`. Test bir klasörü
IDE'de açtıysa, başlığında koşunun rastgele adı geçen IDE pencereleri kapatılır.

### Gerçek agent'larla duman testi

`scripts/smoke_agents.py` de kendi köprüsünü başlatır ve WebSocket protokolüyle,
kullanılabilir her agent için bir selamlaşma ve onaylanan bir dosya yazma dener:

```powershell
.venv\Scripts\python scripts\smoke_agents.py          # hazır olan her agent
.venv\Scripts\python scripts\smoke_agents.py codex    # yalnızca Codex
.venv\Scripts\python scripts\smoke_agents.py claude --model haiku --effort low
.venv\Scripts\python scripts\smoke_agents.py gemini/antigravity --model gemini-3.8-flash --effort low
```

### Uçtan uca test (gerçek Claude ile)

`scripts/e2e_test_page.py` önceden hiçbir şey çalıştırmanızı istemez. Geçici bir klasöre
kendi config'ini, veri klasörünü, izinli bir proje klasörünü ve onun dışında bir klasörü
kurar, boş bir portta ayrı bir köprü başlatır ve test sayfasını headless Edge (yoksa
Chrome) ile bir kullanıcı gibi kullanır:

1. Eşleştirme adresi: token `#fragment`'tan alınır ve adres çubuğundan silinir.
2. İzinli kök dışındaki klasör reddedilir (`-32001`).
3. Write onayı notla reddedilir: Claude devam eder, dosya yazılmaz, not kayda geçer.
4. Onay beklerken sayfa yenilenir: aynı onay geri gelir, onaylanır, dosya yazılır.
5. `deny_and_stop`: turn hata değil `cancelled_by_user` olarak biter.
6. Oturum kapatılır: Claude süreci ve başlattığı alt süreçler sonlanır.

```powershell
.venv\Scripts\python scripts\e2e_test_page.py
.venv\Scripts\python scripts\e2e_test_page.py --keep   # log ve ekran görüntülerini sakla
.venv\Scripts\python scripts\e2e_test_page.py --show   # tarayıcıyı görünür aç
```

- Sizin Claude Code girişinizi ve ayarlarınızı kullanır, üç kısa turn kadar kullanım
  harcar. Ayarlarınız Write'ı sormadan onaylıyorsa onay kartı çıkmaz ve test başarısız
  olur.
- Çıkış kodu `0` her adımın geçtiği anlamına gelir. Başarısız olursa geçici klasör
  silinmez. Yolu çıktıda yazar, içinde `bridge.log` ve ekran görüntüleri vardır.

## Sorun giderme

| Belirti | Çözüm |
|---|---|
| `Claude Code not found` / `CLINotFoundError` | `config.toml`'da `claude.cli_path`'i `claude.exe`'nin tam yoluna ayarlayın |
| `cli_path bir .cmd dosyası` | npm'in `claude.cmd`'si değil, `...\claude-code\bin\claude.exe` |
| `session/new` → `-32001` | Klasör `allowed_roots` içinde değil ya da liste boş |
| pip büyük bir indirmede takılıyor | `requirements.txt` ile kurun (sdist kullanır) |
| pytest `INTERNALERROR … _str_cache` | Python 3.10.0 hatası. venv'i Python 3.12 ile kurun. |
| Port kullanımda / "dinlenemiyor" | Köprü zaten çalışıyor olabilir (otomatik başlatma?); ya da `--port 8775` |
| `Tailscale kullanılamıyor: …` | Mesajdaki "Düzeltme" satırını uygulayın; README → Tailscale kurulumu |
| Telefon Tailscale adresine bağlanamıyor | Telefonda Tailscale açık ve aynı hesapta mı? `tailscale serve status` köprünün ayarını gösteriyor mu? Bilgisayar uykuda mı? |
| Log: `Tailscale bağlantısı reddedildi: … izin verilmiyor` | Telefondaki Tailscale hesabı farklı; aynı hesapla girin ya da `tailscale.allowed_logins`'e ekleyin |
| Otomatik başlatılan köprünün çıktısı | `.data/bridge.log` |
| Telefon Tailscale'de görünüyor ama bağlanamıyor; `tailscale netcheck` "forcibly closed" / UDP yok diyor | Okul, kütüphane, şirket ve otel ağları Tailscale'in bağlantısını engelleyebilir. Bilgisayarı telefonun hotspot'una ya da ev ağına bağlayın. |
| Token sızmış olabilir | `python -m kumanda_bridge rotate-token --tailscale`, sonra telefonda yeniden eşleştirin |

**Log ya da ekran görüntüsü paylaşırken token'ı paylaşmayın.** Loglarda token yoktur ama
`--show-url` çıktısında, QR kodunda ve `.data/token` dosyasında vardır. Yanlışlıkla
paylaştıysanız `rotate-token` ile yenileyin.

## Kod yapısı

```
kumanda_bridge/
  __main__.py        komut satırı, başlangıç
  config.py          config.toml, allowed_roots, cli_path bulma
  security.py        token, QR eşleştirme
  tailscale.py       tailscale CLI: durum kontrolü, serve ayarını ekleme/kaldırma
  identity.py        Tailscale portunda hesap kontrolü (Tailscale-User-Login)
  peer.py            yerel bir bağlantıyı açan süreç (tailscaled mi?)
  autostart.py       oturum açılışında başlatma görevi (Görev Zamanlayıcı)
  doctor.py          salt okunur sorun tanılama (python -m kumanda_bridge doctor)
  rules.py           onay modları için kural motoru (otomatik onay / her zaman sor)
  agents.py          agent'lar ve backend'leri: CLI'ları bulma, durumları (available / not_installed / not_logged_in)
  catalog.py         backend başına model ve effort listeleri (CLI'dan, yoksa bilinen liste)
  ides.py            kurulu IDE'leri bulma, ide/open
  gitview.py         salt okunur git/status, git/log, git/diff
  schema.py          ortak olay şeması (ACP adları), JSON-RPC yardımcıları
  server.py          FastAPI uygulaması, WebSocket protokolü
  hub.py             bağlı istemciler, yayın
  sessions.py        oturum yöneticisi, olay kaydı
  permissions.py     onay istekleri, zaman aşımı
  store.py           SQLite
  proctree.py        Job Object ile süreç ağacı
  adapters/
    claude.py          Claude oturumu (claude-agent-sdk)
    claude_convert.py  SDK mesajı → ortak şema dönüşümü
    stdio_rpc.py       alt süreçte çalışan JSON-RPC agent'ı (Job Object ile)
    rpc_session.py     alt süreç agent'larının ortak oturum yaşam döngüsü
    acp.py, acp_convert.py      Gemini CLI ve Antigravity (ACP)
    codex.py, codex_convert.py  Codex (app-server)
  static/test.html   test sayfası
scripts/
  e2e_test_page.py   uçtan uca test (gerçek Claude, headless tarayıcı)
  smoke_agents.py    gerçek agent'larla duman testi (WebSocket)
  testroot.py        test klasörleri: C:\kumanda-tmp altında, sonunda silinir, açılan IDE pencereleri kapanır
  windows.py         pencereleri başlığa göre bulma/kapatma (test temizliği)
```

Yeni bir agent ya da backend eklemek için: `agents.py`'de CLI'ını bulma ve durum kontrolünü ekleyin
(aynı ailedense o agent'ın `backends` listesine), modelleri için `catalog.py`'ye bir
yükleyici ya da bilinen liste ekleyin,
`adapters/` altına bir oturum sınıfı yazın (stdio JSON-RPC konuşuyorsa
`rpc_session.RpcAgentSession`'dan türetin), olaylarını `schema.py`'deki türlere çevirin
ve `sessions.agent_session_factory`'ye bağlayın.
