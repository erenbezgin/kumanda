# DURUM: gece/kumanda-v1

> Kısa özet ve kararlar: [SABAH.md](SABAH.md).

Başlangıç (`main` + `feat/notifications`): köprü 449 test, uygulama 163 test geçti; `flutter analyze` temiz.

| İş | Durum |
|---|---|
| A. Bağlantı | **Bitti (emülatörde).** Köprü durup açılınca uygulama 4-7 saniyede kendiliğinden bağlandı, uçak modundan sonra 11 saniyede. Dört arıza doğru gösterildi: bilgisayara ulaşılamıyor, telefonda ağ yok, köprü çalışmıyor (502), hesaba izin yok (403). Gerçek telefonda ev ağından, Tailscale üzerinden de bağlandı; mobil veri denenmedi |
| B. Masaüstü uygulaması | **Bitti.** Son koddan üretilen kurulum dosyası temiz klasöre kuruldu, köprü terminalsiz çalıştı, öldürülünce kendiliğinden açıldı. Kaldırınca program dosyası kalmadı, ayarlar korundu |
| C. Dosyalar | **Bitti (emülatörde).** Gezme, düzenleme, çakışma uyarısı, klasör oluşturma, arama, indirme, yükleme ve Geri Dönüşüm Kutusu'na silme denendi. Opus denetiminden geçti |
| D. Terminal | **Bitti (emülatörde).** Gerçek PowerShell, canlı çıktı, Ctrl+C, Tab, ok tuşu, sekmeler, hızlı komut, kopunca devam ve bilgisayardan kapatma denendi. Opus denetiminden geçti |
| E. Farklı özellikler | **Bitti (emülatörde).** Kanıtlı Bitti gerçek Claude oturumuyla denendi: test geçince ve kalınca doğru sonuç göründü. Ada bağlantısı aynı oturumda deneme istemcisiyle çalıştı; ada penceresi yok |

## A. Bulunan nedenler

1. Otomatik başlatma görevi, proje klasörü taşındığı için artık var olmayan bir yolu çalıştırıyordu (`0x80070002`).
2. Tailscale oturum açılışında 60 saniyede hazır olmayınca köprü tekrar denemeden kapanıyordu.
3. `allowed_roots` ayarı yorum satırında kaldığı için liste boştu; bağlantı olsa bile oturum açılamazdı.
4. Telefonun Tailscale'i 28 gündür çevrimdışıydı. Artık bağlı; gerçek telefonda Tailscale üzerinden klasör açıldı (eski uygulama ve eski köprüyle).
