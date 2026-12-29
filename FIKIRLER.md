# FIKIRLER: kumanda'yı farklı yapacak özellikler

Fikir turuna Neon, Helium ve Opus 5'er fikirle katıldı. Carbon iki denemede de cevap vermedi, yalnız çürütme turunda (düşük eforla) yer aldı. Neon'un çürütme cevabı yarıda kesildi, sayılmadı.

## Seçilenler

**1. Kanıtlı Bitti.** Ajan "bitti" deyince köprü, bilgisayarda bir kez tanımlanan test komutunu kendisi çalıştırır. Telefona ajanın sözü yerine geçti / kaldı sonucu gelir.
- Neden: testi olan her projede her gün işe yarar, kilitli ekranda çalışır, videoda tek bakışta anlaşılır.
- Sınırlar: komut yalnız bilgisayardan tanımlanır, telefon veya ajan değiştiremez. Komut yoksa "test yok" yazar.
- Zayıf yanı: testi olmayan projede kanıt yoktur.

**2. Dinamik ada bağlantısı.** Bilgisayar başındaysan onay ekranın üstündeki adada, kilitleyip kalktıysan telefonda çıkar.
- Neden: her gün kullanılır ve PC ile telefonu tek akışta birleştirir.
- Sınırlar: bu gece yalnız köprü tarafı yapılır, ada projesinin koduna dokunulmaz. Ada odak çalmamalı, onay yalnız açık bir fare tıklamasıyla verilmeli.
- Zayıf yanı: ada tarafı yazılmadan son kullanıcıya görünmez.

## Rakiplerde bakılan yerler

- README'lerde anahtar kelime araması yapıldı (test, verify, island, overlay): [Happier](https://github.com/happier-dev/happier), [Happy](https://github.com/slopus/happy), [amux](https://github.com/mixpeek/amux), [MobileCLI](https://github.com/MobileCLI/mobilecli), [Omnara](https://github.com/omnara-ai/omnara).
- Kanıtlı Bitti: bu README'lerde ve bir web aramasında bulamadık. Genel "ajan testini kendi çalıştırsın" [yazıları](https://thenewstack.io/automate-ai-agent-verification/) var.
- Dinamik ada: fikir tek başına yeni değil. macOS'ta onay veren adalar var ([Vibe Island](https://vibeisland.app/), [CodeIsland](https://github.com/wxtsky/CodeIsland)). Windows'ta durum gösteren [Glint](https://github.com/anasm266/glint) var. PC kilitliyse telefona geçen bir Windows sürümü bulamadık.
- Bakılmadı: mcode, ÆthelHook, Agent Control, MuxAgent ve Claude Code Remote Control'ün kendi belgeleri.

## Elenenler

| Fikir | Neden |
|---|---|
| Ajan devri | Happier oturum ortasında ajan değiştiriyor |
| İkinci Göz (çapraz inceleme) | Happier'da var, ek kota harcar |
| Kota Nöbetçisi | Happier limit sıfırlanınca devam ediyor, CLI'lar saati güvenilir vermiyor |
| Gece Ekibi | Her gün kullanılmaz, onay beklerken durur, bir geceye sığmaz |
| Model yarışı | Çift kota, telefonda iki diff karşılaştırmak zor |
| Pencere görüntüsü | Kilitli ekranda siyah kare, yanlış pencereden veri sızabilir |
| Döngü freni | Uzun derlemede yanlış alarm verir |
| Zaman Makinesi | Gizli dosyaların görünmez kopyalarını tutar; ileride yeniden bakılabilir |
| Cepten Dene | Yalnız arayüz işlerinde, geliştirme sunucusunu ağa açar |
| Otomatik geçiş, PC'yi uyutma, widget | Tek başına ayırt edici değil |
