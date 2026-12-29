# DURUM: gece/kumanda-v1

Başlangıç (`main` + `feat/notifications`): köprü 449 test, uygulama 163 test geçti; `flutter analyze` temiz.

| İş | Durum |
|---|---|
| A. Bağlantı | Neden bulundu, köprü yeniden çalışıyor. Kalıcı düzeltme, `doctor` ve telefondaki tanı ekranı yapılıyor |
| B. Masaüstü uygulaması | Yapılıyor |
| C. Dosyalar | Güvenlik tasarımı yazılıyor |
| D. Terminal | Güvenlik tasarımı yazılıyor |
| E. Farklı özellikler | Seçildi: Kanıtlı Bitti, Dinamik ada bağlantısı (FIKIRLER.md). Kod A ve B bitince |

## A. Bulunan nedenler

1. Otomatik başlatma görevi, proje klasörü taşındığı için artık var olmayan bir yolu çalıştırıyordu (`0x80070002`).
2. Tailscale oturum açılışında 60 saniyede hazır olmayınca köprü tekrar denemeden kapanıyordu.
3. `allowed_roots` ayarı yorum satırında kaldığı için liste boştu; bağlantı olsa bile oturum açılamazdı.
4. Telefonun Tailscale'i 28 gündür çevrimdışı görünüyor (telefonda denenmeli).
