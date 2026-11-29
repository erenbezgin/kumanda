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

## AŞAMA 1 — KÖPRÜ v0 (kullanıcı onay verince başlar)

- `claude-agent-sdk` ile bir proje klasöründe Claude oturumu başlatan servis.
- Her olayı (mesaj, tool kullanımı, onay isteği, bitiş) ortak bir JSON şemasına
  çevir; bu şema diğer agent'lar için de kullanılacak (adapter deseni).
- WebSocket üzerinden yayınla; telefondan prompt ve onay cevabı alabilsin.
- Olayları SQLite'a kaydet (geçmiş özelliği için).
- **Güvenlik:** varsayılan olarak `127.0.0.1`'e bağlan, ilk çalıştırmada rastgele bir
  token üret ve terminale QR kod olarak bas; token olmadan bağlantı yok.
- Test için basit bir HTML test sayfası ekle.
