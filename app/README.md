# kumanda uygulaması (Android)

Bilgisayarınızdaki [köprüye](../bridge/README.md) bağlanıp AI kodlama agent'larını
(**Claude Code**, **Codex**, **Gemini** — Gemini CLI ya da Antigravity `agy`) telefondan yöneten
Flutter uygulaması:

- **Eşleştirme:** köprünün terminalde bastığı QR kodu okutun ya da adres ve token'ı
  elle girin. Token telefonda `flutter_secure_storage` ile (Android Keystore) saklanır.
  Bir köprünün birden fazla adresi saklanır (Tailscale `wss` ve yerel) ve her bağlanışta
  sırayla denenir: önce Tailscale, sonra yerel.
- **Oturumlar:** aktif ve bitmiş oturumlar, bekleyen onaylar en üstte; her oturumda
  agent'ın ikonu ve adı. Yeni oturumda agent'ı (köprünün çalıştıramadıkları gri ve
  nedeniyle) ve köprünün `allowed_roots` klasörleri içinden bir klasör seçersiniz.
  Aynı klasörde başka agent'lar çalışıyorsa uyarı gösterilir.
- **Oturum seçenekleri:** yeni oturumda **Seçenekler** satırından agent'ı çalıştıran CLI
  (Gemini: Gemini CLI ya da Antigravity), model, effort (düşünme seviyesi) ve
  "başlarken IDE'de aç" (VS Code, Antigravity IDE, Cursor; köprünün bulduğu IDE'ler)
  seçilir. Model listeleri CLI'lardan gelir; yenile düğmesi CLI'lara yeniden sorar.
  Uygulama her agent için son seçimi hatırlar. Seçimler oturum başlığında ve listede
  görünür.
- **Oturum:** canlı mesaj akışı, araç çağrıları kart olarak (girdi, çıktı, onay
  sonucu), prompt kutusu, çalışan işi durdurma, oturumu kapatma, **PC'de aç** (klasörü
  bilgisayardaki IDE'de açar).
- **Değişiklikler sekmesi (salt okunur git):** oturum klasörünün reposunda dal,
  commit'lenmemiş değişiklikler (dosya, tür, +/-), commit listesi (mesaj, yazar, zaman,
  dosya sayısı, +/-; sayfalı) ve renkli, satır numaralı diff. Bir oturum sırasında
  atılan commit'ler o oturumun agent ikonuyla, bu oturumunkiler "bu oturum" ile
  işaretlenir. Turn bitince sekme kendini yeniler; aşağı çekerek de yenilenir.
- **Onay kartı:** araç adı ve ne yapacağı (düzenlemelerde her agent için aynı renkli
  diff), kalan süre sayacı, **Onayla** / **Reddet** (isteğe bağlı not agent'a iletilir) /
  **Reddet ve durdur**. Butonlar kartın altında sabittir, içerik ayrı kayar. Birden fazla
  onay bekliyorsa en eskisi gösterilir, kaç tane daha olduğu yazar.
- **Onay modu:** oturum ekranında her zaman görünen şerit. Dokununca "Her şeyi sor" /
  "Düzenlemeleri otomatik onayla" / "Hepsini otomatik onayla" ve süre (bu turn, 30 dk,
  oturum) seçilir; otomatik moddayken şerit renklenir, kalan süreyi gösterir ve tek
  dokunuşla "Her şeyi sor"a döner. Otomatik onaylanan araçlar zaman çizelgesinde
  "Otomatik" rozetiyle, mod açıkken yine de sorulanlar kartta nedeniyle görünür.
- **Bağlantı:** koparsa kendiliğinden yeniden bağlanır, kaldığı `seq`'ten devam eder,
  bekleyen onayları köprüden yeniden alır. Uygulama öne gelince hemen yeniden dener.
- **Arka plan bildirimleri:** uygulama arka plandayken ya da ekran kilitliyken Android
  ön plan servisi (foreground service) kalıcı, sessiz bir "Kumanda bağlı" /
  "Bağlantı yok" bildirimiyle (**Durdur** düğmeli) bağlantıyı açık tutar. Yeni onay
  isteğinde gizli bilgileri sansürleyip kısaltan yüksek öncelikli bildirim çıkar
  (**Onayla** / **Reddet** düğmeli; dokununca ilgili onay kartını açar; onay
  çözülünce otomatik kalkar). Tur bitince ya da hata olunca düşük öncelikli bildirim
  gösterilir. **Ayarlar** ekranından bildirimler ve tur sonu bildirimleri
  açılıp kapatılır, Android 13+ bildirim izni istenir ve pil optimizasyonundan muaf
  tutma ayarlarına geçilir.
- **Arka plan bildirimleri:** uygulama arka plandayken Android foreground service
  (`Kumanda bağlı` / `Bağlantı yok` + **Durdur** düğmesi) bağlantıyı açık tutar.
  Onay istekleri yüksek öncelikli bildirimle (**Onayla** / **Reddet** düğmeleriyle),
  tur sonları ve hatalar düşük öncelikli bildirimle gelir; gizli dosyalar ve
  komutlardaki anahtar/token bilgileri kısaltılıp maskelenir. Sağ üstteki **Ayarlar**
  simgesinden bildirim tercihleri, Android 13+ izinleri ve pil optimizasyonu yönetilir.

Protokol: [bridge/SCHEMA.md](../bridge/SCHEMA.md). Arayüz metinleri tek dosyada:
[lib/l10n/strings.dart](lib/l10n/strings.dart).

## Gereksinimler

- Flutter 3.44+ (`flutter doctor` Android toolchain için ✓ göstermeli)
- Android 7.0 (API 24) veya üstü bir telefon
- Bilgisayarda çalışan köprü (`bridge/README.md`)

`adb`, Android SDK'nın içindedir ve genelde PATH'te değildir:
`%LOCALAPPDATA%\Android\Sdk\platform-tools\adb.exe`. Aşağıdaki komutlarda `adb`
yerine bu yolu yazabilir ya da klasörü PATH'e ekleyebilirsiniz.

## Telefonda USB hata ayıklamayı açma

Menü adları markaya göre biraz değişir; yollar Samsung/Xiaomi/Pixel için benzerdir.

1. **Geliştirici seçeneklerini açın:** Ayarlar → Telefon hakkında → (Samsung:
   Yazılım bilgileri) → **Yapım numarası**na 7 kez dokunun. Xiaomi'de bu satır
   **MIUI/HyperOS sürümü**dür. Kilit kodunuz sorulabilir. "Artık geliştiricisiniz"
   mesajı çıkar.
2. **USB hata ayıklamayı açın:** Ayarlar → Sistem → **Geliştirici seçenekleri**
   (Samsung'da Ayarlar'ın en altında) → **USB hata ayıklama**yı açın. Xiaomi'de ayrıca
   **USB üzerinden yükle**yi de açın.
3. Telefonu USB kablosuyla bilgisayara bağlayın. Telefonda **"USB hata ayıklamaya
   izin verilsin mi?"** sorusu çıkar: **"Bu bilgisayara her zaman izin ver"**i
   işaretleyip **İzin ver**e dokunun.
4. Bilgisayarda kontrol edin:

   ```powershell
   adb devices
   ```

   Telefonunuz `device` olarak görünmeli. `unauthorized` görünüyorsa telefondaki
   izin sorusunu onaylayın; hiç görünmüyorsa kabloyu (veri kablosu olmalı) ve USB
   modunu (Dosya aktarımı) kontrol edin.

## Geliştirme bağlantısı: `adb reverse`

Köprü yalnızca `127.0.0.1`'i dinler. `adb reverse` telefondaki `127.0.0.1:8765`'i USB
üzerinden bilgisayardaki `127.0.0.1:8765`'e bağlar; köprüyü ağa açmanız gerekmez:

```powershell
adb reverse tcp:8765 tcp:8765
adb reverse --list        # kontrol
```

Kabloyu çıkarıp takınca, telefon yeniden başlayınca ya da `adb` sunucusu yeniden
başlayınca bu komutu tekrar çalıştırın. Uygulama bağlanamazsa ilk bakılacak yer
burasıdır.

## Her yerden bağlantı: Tailscale

Köprü `--tailscale` ile çalışınca telefon ona mobil veri dahil her yerden
`wss://<makine>.<tailnet>.ts.net/ws` adresiyle, Tailscale'in sertifikasıyla (TLS) bağlanır.
Kurulum köprünün README'sinde (Telefondan erişim → Tailscale kurulumu). Telefon tarafı:

1. Tailscale uygulamasını kurun, **bilgisayardakiyle aynı hesapla** giriş yapın ve
   bağlanın (VPN izni istenir).
2. Köprüyü `--tailscale --qr` ile başlatıp QR'ı **yeniden okutun**: yeni QR hem Tailscale
   hem yerel adresi taşır. Eski eşleştirme yalnızca yerel adresi bilir.
3. Oturum listesinin altında hangi adresle bağlı olduğunuz görünür
   ("Köprü: https://… (Tailscale)").

Uygulama adresleri sırayla dener; Tailscale adresine ulaşamazsa yerel adrese (USB ile
`adb reverse`) geçer. Hiçbirine ulaşamazsa bağlantı şeridinde **"Telefonda Tailscale
açık mı?"** ipucu çıkar. Köprü Tailscale hesabınızı reddederse (farklı hesap) bunu
ayrıca söyler.

`wss` bağlantısında sertifika tam doğrulanır: telefonun güvendiği bir sertifika
otoritesinin (Tailscale için Let's Encrypt) imzası ve adla eşleşme şart, atlamanın
yolu yok. Bilgisayar uyku modundayken bağlantı olmaz.

## Derleme ve kurulum

```powershell
cd app
flutter pub get
flutter run                     # bağlı telefona derleyip kurar ve başlatır
```

Yalnızca APK için:

```powershell
flutter build apk --debug
adb install -r build\app\outputs\flutter-apk\app-debug.apk
```

## İlk kullanım

1. Bilgisayarda köprüyü başlatın: `cd bridge`, `.venv\Scripts\python -m kumanda_bridge`
   (Tailscale ile: `--tailscale`). QR kodu tekrar görmek için `--qr`.
2. USB ile: `adb reverse tcp:8765 tcp:8765`. Tailscale ile: telefonda Tailscale bağlı olsun.
3. Uygulamada **QR kodu okut** ile terminaldeki kodu okutun. Ya da elle: adres
   `127.0.0.1:8765`, token `bridge\.data\token` dosyasının içeriği.
4. **Yeni oturum** → klasörü seçin → **Bu klasörde başlat** → isteğinizi yazın.
5. Claude bir araç için izin isteyince prompt kutusunun üstünde onay kartı çıkar.
   Süre dolarsa köprü isteği otomatik reddeder.

## Testler

```powershell
flutter analyze
flutter test
```

| Test | Kapsam |
|---|---|
| `test/protocol/jsonrpc_test.dart` | JSON-RPC çerçevesi |
| `test/protocol/models_test.dart` | SCHEMA.md örneklerinin birebir ayrıştırılması, onay cevabının biçimi |
| `test/protocol/pairing_test.dart` | QR adresi (Tailscale + yerel, `addr=`), elle girilen adres/token, Tailscale adreslerinin tanınması, eski tek adresli kaydın okunması |
| `test/protocol/bridge_client_test.dart` | El sıkışma, yeniden bağlanma, `lastSeq`'ten devam, tekrar ayıklama, bekleyen onayların yeniden senkronu, yanlış token, istek/hata eşleme; adreslerin sırayla denenmesi (Tailscale'den yerele geçiş, her turda baştan) |
| `test/protocol/transport_test.dart` | `wss`: güvenilmeyen (kendinden imzalı) sertifikanın reddedilmesi |
| `test/widgets/connection_hints_test.dart` | Bağlanamayınca "Telefonda Tailscale açık mı?" ve hesap reddi ipuçları |
| `test/state/timeline_test.dart` | Olaylardan mesaj/araç/turn öğeleri |
| `test/state/bridge_store_test.dart` | Riverpod store: oturumlar, onaylar, geçmiş |
| `test/widgets/approval_card_test.dart` | Onay kartı: butonlar, not, sayaç, süre dolması |
| `test/protocol/session_options_test.dart` | Backend/model/IDE alanları, git sonuçları, diff satır numaraları, yeni istekler |
| `test/state/session_choices_test.dart` | Seçimlerin hatırlanması ve artık sunulmayan seçimlerin varsayılana dönmesi |
| `test/widgets/session_options_test.dart` | Seçenek formu: CLI değiştirme, model ve effort, IDE |
| `test/widgets/changes_view_test.dart` | Diff görüntüleyici, Değişiklikler sekmesi, repo olmayan klasör |
| `test/widgets/approval_mode_test.dart` | Düzenleme önizlemeleri (Claude, Codex, agy), mod şeridi ve seçici, otomatik karar rozeti |
| `test/notifications/notification_format_test.dart` | Bildirim başlık/gövde biçimlendirme, gizli dosya ve token/anahtar maskeleme, kısaltma |
| `test/notifications/notification_controller_test.dart` | Foreground service durumu, onay tekrar engelleme, bildirim aksiyonları, tur bildirimleri, Durdur |
| `test/widgets/settings_screen_test.dart` | Ayarlar ekranı: anahtarlar, Android 13+ bildirim izni ve pil optimizasyonu |

## Kod yapısı

```
lib/
  main.dart, app.dart     giriş, tema, eşleştirme ↔ oturumlar
  l10n/strings.dart       tüm arayüz metinleri (Türkçe)
  notifications/          bildirim biçimlendirme, Android kanal köprüsü, arka plan denetleyicisi
  protocol/               UI'dan bağımsız protokol katmanı (saf Dart)
    jsonrpc.dart            JSON-RPC 2.0 çerçevesi, hata kodları
    models.dart             SCHEMA.md nesneleri
    git_models.dart         git/status, git/log, git/diff sonuçları, diff satırları
    pairing.dart            QR/adres ayrıştırma
    transport.dart          WebSocket (dart:io), ping ile canlılık
    bridge_client.dart      bağlantı, yeniden bağlanma, replay, istekler
  state/                  Riverpod
    providers.dart          istemci, eşleştirme, bağlantı durumu
    bridge_store.dart       oturumlar, zaman çizelgeleri, bekleyen onaylar
    timeline.dart           olay → ekran öğesi dönüşümü
    pairing_storage.dart    flutter_secure_storage
    notification_settings.dart  bildirim tercihleri (flutter_secure_storage)
    session_choices.dart    agent başına son CLI/model/effort ve IDE seçimi
  ui/                     ekranlar ve widget'lar
    git/                    Değişiklikler sekmesi, commit ve dosya diff ekranları
```

## Bilinen sınırlar (v0)

- Arka plan bildirimleri push (FCM) yerine Android foreground service ile çalışır;
  Android'in uygulamayı kapatmaması için Ayarlar'dan pil optimizasyonu muafiyeti önerilir.
- Claude'un yanıtları düz metin olarak gösterilir (Markdown işlenmez).
- Aynı anda tek köprü ile eşleşilir.
- Yerel adres `ws://` (şifresiz). USB/`adb reverse` dışında (örn. LAN IP'si) kullanmadan
  önce köprünün README'sindeki güvenlik notlarını okuyun; uzaktan erişim için Tailscale
  (`wss`) kullanın.
