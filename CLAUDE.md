# kumanda

## Git kuralları
- Git işlemlerini sen yap (ben GitHub Desktop'ı sadece bakmak için kullanıyorum).
- SIK commit at: her anlamlı, çalışan küçük değişiklikten sonra
  (bir dosya/özellik/düzeltme = bir commit). Asla büyük toplu commit atma.
- Conventional Commits kullan, mesajlar İngilizce:
  feat:, fix:, docs:, refactor:, test:, chore:
- Commit'ten önce `git status` ve `git diff --staged` ile kontrol et.
- ASLA commit'leme: token, API key, .env, *.db, __pycache__, build/,
  .dart_tool/, kişisel yollar. Şüphelendiğin dosyayı bana sor.
- Her aşamanın sonunda `git push` yap ve bana kısa bir özet ver.
- Geçmişi yeniden yazma (force push, rebase, amend) — sadece ileri commit.
