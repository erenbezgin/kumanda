# kumanda Masaüstü (Windows Sistem Tepsisi)

`kumanda_desktop`, Windows'ta terminale, Python'a ya da metin düzenleyiciye gerek
duymadan **kumanda köprüsünü** yönetmek için hazırlanmış sistem tepsisi
uygulamasıdır.

## Özellikler

- **Sistem tepsisi simgesi (durum renkleri):**
  - Yeşil: **Çalışıyor**
  - Sarı: **Başlatılıyor**
  - Kırmızı: **Sorun var** (ayar hatası, Tailscale hatası, çökme veya port kullanımda)
  - Gri: **Durduruldu**
- **Menü:** `Durum`, `Başlat`, `Durdur`, `QR göster`, `İzinli klasörler`,
  `Tailscale ile yayınla` (aç/kapa), `Windows açılınca başlat`,
  `Uykuyu engelle`, `Tanı`, `Çık`.
- **Süreç yönetimi:** Köprüyü konsol penceresi açmadan, bir Windows Job Object
  içinde çalıştırır; çökerse kademeli bekleme süresiyle (backoff) yeniden başlatır.
  Kapatırken önce temiz kapanış sinyali (`CTRL_BREAK`) gönderir; yalnızca süresi
  dolunca süreç ağacını sonlandırır. Portta zaten çalışan bir köprü varsa ikinci
  bir kopya başlatmaz ve kendi başlatmadığı bir süreci asla kapatmaz.
- **QR penceresi:** Token içerdiği için yalnızca `QR göster`e tıklandığında açılır,
  2 dakika sonra kendiliğinden kapanır. Token loglara ya da komut satırına asla
  yazılmaz.
- **İzinli klasörler:** `config.toml` içindeki `allowed_roots` listesini yorumları
  ve diğer ayarları bozmadan, yedek alarak ve `load_config` ile yeniden doğrulayarak
  atomik şekilde kaydeder. Sürücü köklerini, kullanıcı ana klasörünün kökünü,
  Windows, Program Files ve `TEMP` klasörlerini gerekçesiyle reddeder.
- **Otomatik başlatma:** Masaüstü uygulaması için `HKCU\...\Run` kaydını kullanır
  (yönetici izni gerekmez). Eski `kumanda-bridge` Görev Zamanlayıcı görevi varsa
  iki köprünün birden başlamaması için kaldırmayı önerir.
- **Uykuyu engelle:** Varsayılan olarak kapalıdır. Açıkken yalnızca
  `SetThreadExecutionState(ES_CONTINUOUS | ES_SYSTEM_REQUIRED)` kullanır; güç
  planını değiştirmez.
- **Tanı:** `kumanda_bridge doctor --json` komutunu arka planda çalıştırır ve
  sonuçları Türkçe pencere içinde gösterir.

## Kaynaktan çalıştırma

```powershell
cd bridge
.venv\Scripts\python -m pip install -r requirements-desktop.txt
.venv\Scripts\pythonw -m kumanda_desktop
```

İsterseniz farklı bir ayar dosyası verebilirsiniz:

```powershell
.venv\Scripts\pythonw -m kumanda_desktop --config C:\yol\config.toml
```

Kaynaktan çalıştırıldığında ayarlar `bridge\config.toml` içinde, masaüstü
tercihleri (`desktop.json`) ve logu (`desktop.log`) `bridge\.data\` altında tutulur.

## Tek dosya kurulum (exe) oluşturma

Yalnızca PyInstaller ve Python standart kütüphanesi kullanılır (Inno Setup ya da ek
indirme gerekmez):

```powershell
cd bridge
.venv\Scripts\python -m pip install -r requirements-desktop.txt pyinstaller==6.22.3
powershell -ExecutionPolicy Bypass -File packaging\build.ps1
```

Çıktı: `bridge\packaging\build\dist\kumanda-setup.exe`.

### Kurulum davranışı

- Yönetici izni gerekmez; kullanıcı başına `%LOCALAPPDATA%\Programs\kumanda`
  klasörüne kurulur.
- Başlat menüsü kısayolu ve `HKCU\...\Uninstall\kumanda` kaldırma girdisi ekler.
- Aynı `kumanda.exe` köprüyü de çalıştırabilir: `kumanda.exe --bridge ...`
- Paketli uygulamada ayarlar ve veriler `%LOCALAPPDATA%\kumanda\` altında tutulur
  (`config.toml`, `desktop.json`, `desktop.log` ve `.data\`).
- Kurulum klasörünü testler için geçersiz kılma:

```powershell
kumanda-setup.exe --target C:\test\kumanda --no-shortcuts --silent
```

### Kaldırma

Windows **Uygulamalar ve özellikler** ekranından veya komut satırından:

```powershell
kumanda.exe --uninstall
kumanda-setup.exe --uninstall --target C:\test\kumanda --silent
```

Kaldırma işlemi yalnızca kurulumun `install-manifest.json` dosyasında kayıtlı olan
dosyalarını siler. Kullanıcı verileri (`%LOCALAPPDATA%\kumanda`) siz özellikle
seçmedikçe (`--remove-data` veya kaldırma sorusunda **Evet**) korunur.

## Kod yapısı

```
kumanda_desktop/
  __init__.py    sürüm bilgisi (yalnızca stdlib)
  __main__.py    python -m kumanda_desktop giriş noktası
  entrypoint.py  paketli exe yönlendiricisi (tepsi / --bridge / --uninstall)
  paths.py       kaynak ve paketli mod yol kuralları
  commands.py    köprü, doctor ve otomatik başlatma komut oluşturucuları
  state.py       durum makinesi, çökme backoff'u ve desktop.json tercihleri
  settings.py    yorum koruyan atomik config.toml yazıcı ve klasör doğrulama
  win32.py       uyku engelleme, HKCU Run, CTRL_BREAK, stop event, mutex, port kontrolü
  runner.py      köprü alt süreç gözetmeni (Job Object, /healthz, temiz durdurma)
  tray.py        Pillow simge çizimi ve pystray menüsü
  qr_window.py   2 dakikada kapanan QR eşleştirme penceresi
  windows.py     Durum, İzinli klasörler ve Tanı tkinter pencereleri
  app.py         tek iş parçacıklı tkinter + kuyruk denetleyicisi
  installer.py   yalnızca stdlib kullanan kullanıcı başına kurulum ve kaldırma
```
