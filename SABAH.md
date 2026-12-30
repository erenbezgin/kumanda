# Sabah notu

## 1. Telefon neden bağlanmıyordu?
- Otomatik başlatma görevi silinmiş bir klasörü gösteriyordu. Düzeltildi.
- `allowed_roots` boştu, bu yüzden klasör açılmıyordu. Düzeltildi, gerçek telefonda denendi.
- Köprü, Tailscale 60 saniye hazır olmazsa kapanıyordu. Bu dalda düzeltildi, bilgisayardaki köprüye henüz kurulmadı.
- Telefonda Tailscale 28 gündür kapalıydı. Şimdi bağlı.
- Bilgisayar pilde 3 dakikada uyuyor; uyurken telefon bağlanamaz.

## 2. Ne çalışıyor, ne yarım?
**Emülatörde denendi, çalıştı**
- Dosyalar: gezme, düzenleme, çakışma uyarısı, klasör oluşturma, içerikte arama, indirme, yükleme, Geri Dönüşüm Kutusu'na silme.
- Terminal: ekran kilidiyle açma, canlı çıktı, Ctrl+C, Tab, yukarı ok, iki sekme, hızlı komut, kopunca kaldığı yerden devam, bilgisayardan kapatınca kapanma.

- Kanıtlı Bitti: gerçek Claude oturumunda, test geçince de kalınca da doğru sonucu gösterdi.
- Ada bağlantısı: deneme istemcisi aynı oturumun durumunu, onayını ve test sonucunu gördü.

**Bilgisayarda denendi:** kurulum dosyası kuruluyor, terminalsiz çalışıyor, kaldırınca program dosyası bırakmıyor.

**Denenmedi veya eksik**
- Yeni sürüm sonradan bilgisayara ve gerçek telefona kuruldu; bağlantı, terminal ve klasör oluşturma çalıştı. Mobil veriyle bağlantı denenmedi.
- 10 dakikalık terminal kilidi yalnız testlerle sınandı.
- Ada penceresi yok, yalnız köprü tarafı hazır.
- Test sürerken başka bir oturum dosya değiştirirse sonuç yine "geçti" görünebilir.
- Çok uzun yollu dosya içeren klasörler (derin `node_modules` gibi) telefondan silinemez.

**Güvenlik denetimi (Opus):** dosyalar, terminal ve Kanıtlı Bitti geçti.

## 3. Telefonda denenecekler (yeni sürüm kurulduktan sonra)
1. Yeni QR ile bir kez eşleştir.
2. Dosyalar'dan bir klasör aç.
3. Bilgisayarda dosya yazmayı aç, telefonda bir dosyayı değiştirip kaydet.
4. Bilgisayarda terminali aç, telefonda parmak iziyle gir, `dir` yaz.
5. Wi-Fi'yi kapatıp mobil veriyle aynı sekmeye dön.

## 4. Kararlar
- Dal `main`'e birleştirilsin mi?
- Yeni köprü bilgisayara, yeni uygulama telefona kurulsun mu?
- Yalnız `kumanda` klasörü mü açık kalsın, bütün `projeler` mi?
- Aynı Windows hesabında çalışan bir ajan, sen telefondan onay verirsen köprü ayarlarını bir komutla değiştirebilir. Bu sınır kabul mü?

## 5. Kim ne yaptı?
- Gemini: kodun çoğu, ekranlar, belgeler, ilk bağımsız denetim (Carbon). Haftalık kota %97'den başladı, sonda %72 (alt sınır da %72, yani Gemini'ye yeni iş verilmemeli).
- Claude: Opus güvenlik tasarımı ve denetimi, Sonnet güvenlik düzeltmeleri, başkan birleştirme ve denemeler. Claude kullanım sınırı bir kez doldu; yüzdesi ölçülmedi.

## 6. Test sayıları
| | Başta | Sonda |
|---|---|---|
| Köprü | 449 | 787 (3 atlandı) |
| Uygulama | 163 | 257 |
| Masaüstü | yok | 54 |

## 7. Seçilen özellikler
- Kanıtlı Bitti: ajan "bitti" deyince köprü senin test komutunu kendisi çalıştırır.
- Ada bağlantısı: bilgisayar başındayken telefon bildirimi 20 saniye bekler.
- Bakılmayan rakipler: mcode, ÆthelHook, Agent Control, MuxAgent, Claude Code Remote Control belgeleri.
