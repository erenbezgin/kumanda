# DURUM: gece/kumanda-v1

> Son durum (30 Aralık): güncel özet [SABAH.md](SABAH.md) dosyasında. Aşağıdaki B, C, D ve E satırları eski.

Başlangıç (`main` + `feat/notifications`): köprü 449 test, uygulama 163 test geçti; `flutter analyze` temiz.

| İş | Durum |
|---|---|
| A. Bağlantı | **Bitti (emülatörde).** Köprü durup açılınca uygulama 4-7 saniyede kendiliğinden bağlandı, uçak modundan sonra 11 saniyede. Dört arıza doğru gösterildi: bilgisayara ulaşılamıyor, telefonda ağ yok, köprü çalışmıyor (502), hesaba izin yok (403). Gerçek telefonda denenmedi |
| B. Masaüstü uygulaması | Kurulum dosyası temiz klasöre kuruldu, köprü terminalsiz çalıştı. Son eklenenlerle (terminal dosyaları, tepsideki iki izin) yeni sürüm yeniden denenecek |
| C. Dosyalar | Köprüde okuma tarafı ve telefon ekranları hazır, testleri geçiyor. Yazma tarafı ve sunucuya bağlama yapılıyor. Güvenlik denetimi bekliyor |
| D. Terminal | Köprüde sekmeler ve kilit hazır, gerçek PowerShell ile testleri geçiyor. Sunucuya bağlama ve telefon ekranı yapılıyor. Güvenlik denetimi bekliyor |
| E. Farklı özellikler | Seçildi: Kanıtlı Bitti, Dinamik ada bağlantısı (FIKIRLER.md). Kod A ve B bitince |

## A. Bulunan nedenler

1. Otomatik başlatma görevi, proje klasörü taşındığı için artık var olmayan bir yolu çalıştırıyordu (`0x80070002`).
2. Tailscale oturum açılışında 60 saniyede hazır olmayınca köprü tekrar denemeden kapanıyordu.
3. `allowed_roots` ayarı yorum satırında kaldığı için liste boştu; bağlantı olsa bile oturum açılamazdı.
4. Telefonun Tailscale'i 28 gündür çevrimdışı görünüyor (telefonda denenmeli).
