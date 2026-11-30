/// Every user-visible text of the app, in one place (Turkish for now).
///
/// Widgets never contain literal UI text; they read it from [S]. To add
/// languages later, move these entries into ARB files (flutter gen-l10n)
/// under the same names.
library;

import '../protocol/models.dart' show AgentAvailability;

abstract final class S {
  static const appTitle = 'kumanda';

  // ------------------------------------------------------------ common
  static const cancel = 'Vazgeç';
  static const retry = 'Tekrar dene';
  static const retryNow = 'Şimdi dene';
  static const close = 'Kapat';

  // -------------------------------------------------------- connection
  static const statusIdle = 'Eşleşmiş köprü yok.';
  static const statusConnecting = 'Köprüye bağlanılıyor…';
  static const statusWaiting = 'Köprüye bağlı değil. Tekrar denenecek.';
  static const statusAuthFailed = "Köprü bu token'ı kabul etmedi. Yeniden eşleştirin.";
  static const connectionHelp =
      'Köprü çalışıyor mu? USB ile bağlıysanız bilgisayarda '
      '"adb reverse tcp:8765 tcp:8765" komutunu yeniden çalıştırın.';
  static const tailscaleHint =
      'Telefonda Tailscale açık mı? Tailscale uygulamasında bağlı olduğunuzu ve bilgisayardakiyle '
      'aynı hesabı kullandığınızı kontrol edin.';
  static const tailscaleForbidden =
      "Köprü bu Tailscale hesabına izin vermedi. Telefonda bilgisayardakiyle aynı hesapla giriş yapın "
      "ya da hesabı config.toml'daki [tailscale] allowed_logins listesine ekleyin.";
  static const repair = 'Yeniden eşleştir';
  static String technicalDetail(String detail) => 'Ayrıntı: $detail';

  // ----------------------------------------------------------- pairing
  static const pairingTitle = 'Köprüye bağlan';
  static const pairingIntro =
      'Bilgisayarınızda köprüyü başlatın (python -m kumanda_bridge, Tailscale ile --tailscale) '
      've terminalde çıkan QR kodu okutun. QR kodu tekrar görmek için --qr seçeneğini kullanın.';
  static const scanQr = 'QR kodu okut';
  static const orTypeIt = 'ya da elle girin';
  static const addressLabel = 'Adres';
  static const addressHint = '127.0.0.1:8765';
  static const addressHelper = 'USB (adb reverse): 127.0.0.1:8765 · Tailscale: https://<makine>.<tailnet>.ts.net';
  static const tokenLabel = 'Token';
  static const tokenHelper = 'bridge/.data/token dosyasının içeriği';
  static const showToken = "Token'ı göster";
  static const hideToken = "Token'ı gizle";
  static const connect = 'Bağlan';
  static const invalidAddress = 'Adres geçersiz. Örnek: 127.0.0.1:8765';
  static const invalidToken = 'Token geçersiz görünüyor: en az 32 karakter olmalı, boşluk içermemeli.';
  static const notAPairingCode = 'Bu bir kumanda eşleştirme kodu değil.';
  static const pairingSaveFailed = 'Eşleştirme kaydedilemedi.';

  // ----------------------------------------------------------- scanner
  static const scannerTitle = 'QR kodu okut';
  static const scannerHint = 'Köprünün terminalindeki QR kodu çerçeveye getirin.';
  static const cameraDenied = 'Kamera izni verilmedi. Ayarlardan izin verin ya da adresi elle girin.';
  static String cameraFailed(String detail) => 'Kamera açılamadı: $detail';
  static const torch = 'Fener';

  // ---------------------------------------------------------- sessions
  static const sessionsTitle = 'Oturumlar';
  static const activeSessions = 'Aktif';
  static const finishedSessions = 'Bitmiş';
  static const noSessions = 'Henüz oturum yok.\nYeni bir oturum başlatmak için aşağıdaki düğmeye dokunun.';
  static const newSession = 'Yeni oturum';
  static const refresh = 'Yenile';
  static const forgetPairing = 'Eşleştirmeyi kaldır';
  static const forgetPairingQuestion =
      "Bu telefondaki köprü adresi ve token silinsin mi? Tekrar bağlanmak için QR kodu yeniden okutmanız gerekir.";
  static const forget = 'Kaldır';
  static String pendingApprovals(int count) => '$count onay bekliyor';
  static String connectedTo(String address, String version, {bool tailscale = false}) {
    final via = tailscale ? ' (Tailscale)' : '';
    return version.isEmpty ? 'Köprü: $address$via' : 'Köprü: $address$via · sürüm $version';
  }

  static String sessionState(String state) => switch (state) {
    'starting' => 'Başlıyor',
    'idle' => 'Hazır',
    'running' => 'Çalışıyor',
    'closed' => 'Kapalı',
    _ => 'Bilinmiyor',
  };

  static String closeReason(String? reason) => switch (reason) {
    'client' => 'kapatıldı',
    'agent_exited' => 'agent kapandı',
    'bridge_shutdown' => 'köprü kapandı',
    'bridge_restart' => 'köprü yeniden başladı',
    'start_failed' => 'başlatılamadı',
    null => 'kapandı',
    _ => reason,
  };

  static String agentName(String agent) => switch (agent) {
    'claude' => 'Claude Code',
    'gemini' => 'Gemini',
    'codex' => 'Codex',
    _ => agent,
  };

  static String agentAvailability(AgentAvailability availability) => switch (availability) {
    AgentAvailability.available => 'Hazır',
    AgentAvailability.notInstalled => 'Kurulu değil',
    AgentAvailability.notLoggedIn => 'Giriş yapılmamış',
    AgentAvailability.unknown => 'Kullanılamıyor',
  };

  static const noAgents = 'Köprü henüz agent listesini göndermedi.';
  static const noAgentAvailable = 'Bu köprüde şu an kullanılabilir agent yok.';

  /// [agents] are the display names of agents with other open sessions in the folder.
  static String sharedFolderWarning(List<String> agents) {
    final names = agents.toSet().toList();
    final joined = names.length == 1
        ? names.single
        : '${names.sublist(0, names.length - 1).join(', ')} ve ${names.last}';
    final noun = names.length == 1 ? "agent'ı" : "agent'ları";
    return 'Bu klasörde $joined $noun da çalışıyor, aynı dosyaları değiştirebilirler.';
  }

  static const justNow = 'az önce';
  static String minutesAgo(int minutes) => '$minutes dk önce';
  static String hoursAgo(int hours) => '$hours sa önce';
  static String daysAgo(int days) => '$days gün önce';

  // ------------------------------------------------------- new session
  static const newSessionTitle = 'Yeni oturum';
  static const agentLabel = 'Agent';
  static const folderLabel = 'Klasör';
  static const allowedFolders = 'İzinli klasörler';
  static const noAllowedRoots =
      'Köprüde izinli klasör yok. Bilgisayarda bridge/config.toml dosyasındaki allowed_roots '
      'listesine bir klasör ekleyip köprüyü yeniden başlatın.';
  static const noSubfolders = 'Bu klasörde alt klasör yok. Oturumu burada başlatabilirsiniz.';
  static const foldersTruncated = 'Liste uzun olduğu için kısaltıldı.';
  static const upOneFolder = 'Üst klasör';
  static const backToRoots = 'İzinli klasörlere dön';
  static const startHere = 'Bu klasörde başlat';
  static const pickFolderFirst = 'Önce izinli klasörlerden birini açın.';
  static const startingSession = 'Oturum başlatılıyor…';
  static const foldersFailed = 'Klasörler alınamadı.';

  // --------------------------------------------------- session options
  static const optionsLabel = 'Seçenekler';
  static const optionsTitle = 'Oturum seçenekleri';
  static const backendLabel = 'Çalıştıran CLI';
  static const modelLabel = 'Model';
  static const effortLabel = 'Düşünme seviyesi (effort)';
  static const defaultChoice = 'Varsayılan';
  static const modelsFromKnownList = "Liste köprünün bilinen listesinden; CLI'ın kendi listesi henüz alınamadı.";
  static const refreshModels = 'Modelleri yenile';
  static const modelsRefreshFailed = 'Model listesi yenilenemedi.';
  static const startInIde = "Başlarken IDE'de aç";
  static const noIdeChoice = 'Açma';
  static const noIdesFound = 'Köprü bu bilgisayarda VS Code, Antigravity IDE ya da Cursor bulamadı.';
  static const done = 'Tamam';
  static String effortName(String effort) => switch (effort) {
    'none' => 'Kapalı',
    'minimal' => 'En az',
    'low' => 'Düşük',
    'medium' => 'Orta',
    'high' => 'Yüksek',
    'xhigh' => 'Çok yüksek',
    'max' => 'En yüksek',
    'ultra' => 'Ultra',
    _ => effort,
  };
  static String ideOpenFailedAfterStart(String detail) => "Oturum başladı ama IDE açılamadı: $detail";

  // ----------------------------------------------------------- session
  static const tabSession = 'Oturum';
  static const tabChanges = 'Değişiklikler';
  static const openOnPc = "PC'de aç";
  static String openingInIde(String ide) => '$ide açılıyor…';
  static String promptHint(String agent) => '$agent ne yapsın?';
  static const send = 'Gönder';
  static const stop = 'Durdur';
  static const closeSession = 'Oturumu kapat';
  static const closeSessionQuestion =
      'Oturum kapatılsın mı? Çalışan iş durdurulur, agent ve başlattığı tüm süreçler sonlandırılır.';
  static const sessionIsClosed = 'Bu oturum kapalı. Yeni bir istek için yeni oturum başlatın.';
  static String agentWorking(String agent) => '$agent çalışıyor…';
  static const loadOlder = 'Daha eski olayları yükle';
  static const loadingHistory = 'Geçmiş yükleniyor…';
  static const historyFailed = 'Geçmiş alınamadı.';
  static const emptyTimeline = 'Henüz mesaj yok. Aşağıya bir istek yazın.';
  static const you = 'Siz';
  static const thinking = 'Düşünme';
  static String sessionStarted(String cwd) => 'Oturum başladı · $cwd';
  static String sessionClosedNotice(String? reason) => 'Oturum kapandı (${closeReason(reason)})';
  static String agentErrorNotice(String message) => 'Agent hatası: $message';

  static const turnCompleted = 'Tamamlandı';
  static const turnCancelled = 'Durduruldu';
  static const turnFailed = 'Hata';
  static String stopReason(String? reason) => switch (reason) {
    'max_tokens' => 'yanıt uzunluk sınırına ulaştı',
    'max_turn_requests' => 'adım sınırına ulaştı',
    'refusal' => 'agent reddetti',
    _ => '',
  };
  static String seconds(int value) => '$value sn';
  static String minutesSeconds(int minutes, int seconds) => '$minutes dk $seconds sn';

  // -------------------------------------------------------- tool calls
  static const toolAwaitingApproval = 'Onay bekliyor';
  static const toolRunning = 'Çalışıyor';
  static const toolCompleted = 'Tamamlandı';
  static const toolFailed = 'Başarısız';
  static const input = 'Girdi';
  static const output = 'Çıktı';
  static const subagent = 'Alt agent';
  static String note(String text) => 'Not: $text';
  static String decision(String optionId) => switch (optionId) {
    'allow' => 'Onaylandı',
    'deny' => 'Reddedildi',
    'deny_and_stop' => 'Reddedildi ve durduruldu',
    _ => optionId,
  };
  static String decidedBy(String decidedBy) => switch (decidedBy) {
    'client' => '',
    'timeout' => 'süre doldu',
    'cancel' => 'durduruldu',
    'session_closed' => 'oturum kapandı',
    'bridge_restart' => 'köprü yeniden başladı',
    'aborted' => 'iptal edildi',
    _ => decidedBy,
  };
  static String moreLines(int count) => '… $count satır daha';
  static const showAll = 'Tamamını göster';

  // ---------------------------------------------------------- approvals
  static const approvalNeeded = 'Onay gerekiyor';
  static const approve = 'Onayla';
  static const deny = 'Reddet';
  static const denyAndStop = 'Reddet ve durdur';
  static const denyNoteHint = "Not (isteğe bağlı, Reddet ile agent'a iletilir)";
  static const expired = 'Süre doldu';
  static String timeLeft(String time) => 'Kalan süre: $time';
  static String answerSent(String optionId) => '${decision(optionId)}. Köprüye iletildi, sonuç bekleniyor…';
  static const answerNeedsConnection = 'Cevap göndermek için köprüye bağlı olmalısınız.';
  static String blockedPath(String path) => 'İzin dışı yol: $path';
  static String decisionReason(String reason) => 'Gerekçe: $reason';

  // ----------------------------------------------------- approval modes
  static String approvalModeName(String mode) => switch (mode) {
    'ask' => 'Her şeyi sor',
    'edits' => 'Düzenlemeleri otomatik onayla',
    'all' => 'Hepsini otomatik onayla',
    _ => mode,
  };
  static String approvalModeHelp(String mode) => switch (mode) {
    'ask' => 'Her onay isteği telefona gelir.',
    'edits' => 'Oturum klasöründeki dosya düzenlemeleri ve okumalar sorulmadan onaylanır; komutlar sorulur.',
    'all' => 'Her şey sorulmadan onaylanır; tehlikeli işlemler yine de sorulur.',
    _ => '',
  };
  static String approvalDuration(String duration) => switch (duration) {
    'turn' => 'Bu turn',
    '30m' => '30 dk',
    'session' => 'Oturum boyunca',
    _ => duration,
  };
  static const approvalModeTitle = 'Onay modu';
  static const approvalModeDurationLabel = 'Süre';
  static const alwaysAskedNote =
      'Her modda yine sorulanlar: oturum klasörü dışındaki yollar, gizli dosyalar (.env, .ssh, anahtarlar), '
      'toplu silme, git push --force, git reset --hard, format/diskpart, registry, kapatma, indirip çalıştırma.';
  static const modeNotOffered = 'Bu agent ya da köprü ayarı bu modu sunmuyor.';
  static const codexNoAll = "Codex sandbox'sız çalıştığı için 'Hepsini otomatik onayla' sunulmuyor.";
  static const backToAsk = 'Her şeyi sor';
  static const apply = 'Uygula';
  static String modeStrip(String mode, String? duration, String? left) => [
    approvalModeName(mode),
    if (duration == 'turn') 'bu turn',
    if (duration == 'session') 'oturum boyunca',
    ?left,
  ].join(' · ');
  static String minutesLeft(int minutes) => minutes < 1 ? '1 dk\'dan az kaldı' : '$minutes dk kaldı';
  static String modeChangedNotice(String mode, String? reason) => switch (reason) {
    'turn_end' => 'Turn bitti; onay modu: ${approvalModeName(mode)}',
    'expired' => 'Süre doldu; onay modu: ${approvalModeName(mode)}',
    _ => 'Onay modu: ${approvalModeName(mode)}',
  };
  static String autoDecision(String reason) => 'Otomatik onaylandı · $reason';
  static const autoBadge = 'Otomatik';
  static String autoBlocked(String reason) => 'Otomatik onaylanmadı: $reason';
  static String moreApprovals(int count) => '$count onay daha bekliyor';

  // ---------------------------------------------------------------- git
  static const notARepository = 'Bu klasör bir git deposu değil.';
  static const gitLoadFailed = 'Git bilgisi alınamadı.';
  static String uncommittedChanges(int count) => "Commit'lenmemiş değişiklikler ($count)";
  static const noUncommittedChanges = "Commit'lenmemiş değişiklik yok.";
  static const commitsTitle = "Commit'ler";
  static const noCommits = "Henüz commit yok.";
  static const olderCommits = "Daha eski commit'ler";
  static String fileCount(int count) => '$count dosya';
  static String aheadBehind(int ahead, int behind) => [
    if (ahead > 0) '$ahead ileride',
    if (behind > 0) '$behind geride',
  ].join(', ');
  static const detachedHead = 'ayrık HEAD';
  static const staged = 'hazırlanmış';
  static const thisSession = 'bu oturum';
  static String madeDuring(String agents) => '$agents oturumunda';
  static const statusTruncated = 'Çok fazla değişiklik var; ilk 1000 dosya gösteriliyor.';
  static const diffTruncated = 'Diff büyük olduğu için kısaltıldı.';
  static const patchOmitted = 'Bu dosyanın içeriği diff çok büyük olduğu için gönderilmedi.';
  static const loadPatch = 'Dosyanın diff\'ini getir';
  static const binaryFile = 'İkili dosya; içerik gösterilmiyor.';
  static const noTextChanges = 'Metin değişikliği yok (yalnızca ad ya da mod değişti).';
  static const workingTree = 'Çalışma ağacı';
  static String renamedFrom(String path) => 'Eski adı: $path';
  static const mergeCommit = 'merge';
  static String changeKind(String kind) => switch (kind) {
    'modified' => 'Değişti',
    'added' => 'Eklendi',
    'deleted' => 'Silindi',
    'renamed' => 'Taşındı',
    'copied' => 'Kopyalandı',
    'typechange' => 'Türü değişti',
    'conflicted' => 'Çakışma',
    'untracked' => 'Yeni (takip edilmiyor)',
    _ => kind,
  };

  // ------------------------------------------------------------- errors
  static const errorNotConnected = 'Köprüye bağlı değil.';
  static const errorTimeout = 'Köprü zamanında cevap vermedi.';
  static const errorSessionBusy = 'Oturum meşgul: önceki istek hâlâ çalışıyor.';
  static const errorSessionNotFound = 'Oturum bulunamadı ya da kapalı.';
  static const errorPathNotAllowed = 'Bu klasör izinli klasörlerin dışında.';
  static String errorAgentStart(String detail) => 'Agent başlatılamadı: $detail';
  static String errorIde(String detail) => 'IDE açılamadı: $detail';
  static String errorGeneric(String detail) => 'Hata: $detail';

  // ---------------------------------------- notifications & settings
  static const settingsTitle = 'Ayarlar';
  static const notificationsSection = 'Bildirimler';
  static const notificationsEnabledTitle = 'Arka plan bildirimleri';
  static const notificationsEnabledSubtitle =
      'Uygulama arka plandayken bağlantıyı açık tutar; onay isteklerini ve tur sonlarını bildirir.';
  static const turnNotificationsTitle = 'Tur sonu ve hata bildirimleri';
  static const turnNotificationsSubtitle =
      'Agent işini bitirdiğinde ya da hata olduğunda düşük öncelikli bildirim göster.';
  static const notificationPermissionTitle = 'Bildirim izni';
  static const notificationPermissionGranted = 'İzin verildi';
  static const notificationPermissionMissing = 'Android 13+ cihazlarda bildirimler için izin gerekir.';
  static const requestPermission = 'İzin iste';
  static const openSystemSettings = 'Ayarları aç';
  static const batteryOptimizationTitle = 'Pil optimizasyonu';
  static const batteryOptimizationExempt = 'Kısıtlama yok (muaf)';
  static const batteryOptimizationRestricted =
      'Arka plan bağlantısının kesilmemesi için uygulamayı pil optimizasyonundan muaf tutun.';
  static const openBatterySettings = 'Pil ayarlarını aç';

  static const notifServiceConnected = 'Kumanda bağlı';
  static const notifServiceListening = 'Arka planda dinleniyor';
  static const notifServiceDisconnected = 'Bağlantı yok';
  static const notifServiceReconnecting = 'Yeniden bağlanılıyor…';
  static const notifServiceAuthFailed = 'Token reddedildi; yeniden eşleştirin.';
  static const notifStop = 'Durdur';

  static const notifSecretFile = 'gizli dosya';
  static const notifRedacted = '[GİZLİ]';
  static const notifLockscreenApproval = 'Onay bekliyor';
  static const notifLockscreenTurn = 'Tur bildirimi';
  static const notifReviewInApp = 'Uygulamada incele';
  static const notifTurnCompleted = 'Tur tamamlandı';
  static const notifTurnFailed = 'Tur hata ile bitti';
  static const notifAgentError = 'Agent hatası';
}
