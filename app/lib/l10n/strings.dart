/// Every user-visible text of the app, in one place (Turkish for now).
///
/// Widgets never contain literal UI text; they read it from [S]. To add
/// languages later, move these entries into ARB files (flutter gen-l10n)
/// under the same names.
library;

import '../protocol/connection_diagnosis.dart'
    show
        CertainFinding,
        ConnectionDiagnosis,
        DiagnosisCause,
        DiagnosisStepId,
        PossibleCause,
        StepState;
import '../protocol/models.dart' show AgentAvailability;

enum AppLanguage {
  tr('Türkçe', 'tr-TR'),
  en('English', 'en-US');

  const AppLanguage(this.title, this.speechTag);

  final String title;

  /// For the phone's speech recognition and reading aloud.
  final String speechTag;
}

abstract final class S {
  /// The language every text below is given in; set by the app before it builds.
  static AppLanguage language = AppLanguage.tr;

  static String _t(String tr, String en) => language == AppLanguage.tr ? tr : en;

  static const appTitle = 'kumanda';

  // -------------------------------------------------------------- home
  static String get navNow => _t('Şimdi', 'Now');
  static String get navProjects => _t('Projeler', 'Projects');
  static String get pcOnline => _t('Bilgisayar açık', 'PC connected');
  static String get pcConnecting => _t('Bağlanıyor…', 'Connecting…');
  static String get pcOffline => _t('Bilgisayara ulaşılamıyor', 'PC not reachable');
  static String get waitingForYou => _t('Seni bekliyor', 'Waiting for you');
  static String get workingNow => _t('Çalışıyor', 'Working');
  static String get doneToday => _t('Bugün bitenler', 'Finished today');
  static String get readyToContinue => _t('Açık işler', 'Open tasks');
  static String get onThePc => _t('Bilgisayardaki konuşmalar', 'Conversations on the PC');
  static String get allOfThem => _t('Hepsi', 'All');
  static String get nothingYetTitle => _t('Henüz bir iş yok', 'Nothing here yet');
  static String get nothingYetBody => _t(
    'Aşağıdaki "Yeni iş" ile bilgisayarındaki ajana ne yapmasını istediğini söyle. '
        'İzin gerektiğinde burada görürsün.',
    'Tap "New task" below and tell the agent on your PC what to do. '
        'When it needs permission, you will see it here.',
  );
  static String get newTask => _t('Yeni iş', 'New task');
  static String get untitledTask => _t('Yeni oturum', 'New session');
  static String get seeDetails => _t('Ayrıntıya bak', 'See details');
  static String get lookFirst => _t(
    'Bu işlem riskli olabilir. Onaylamadan önce ayrıntısına bak.',
    'This could be risky. Look at the details before approving.',
  );
  static String get liveNow => _t('şu an yazılıyor', 'being written now');
  static String get history => _t('Bütün oturumlar', 'All sessions');
  static String get justStarted => _t('Başlıyor…', 'Starting…');

  static String turnSummary({required int files, required bool passed, required bool failed}) => [
    if (files > 0) _t('$files dosya değişti', files == 1 ? '1 file changed' : '$files files changed'),
    if (passed) _t('testler geçti', 'tests passed'),
    if (failed) _t('testler geçmedi', 'tests did not pass'),
  ].join(', ');

  // --------------------------------------------- what the agent wants, plainly
  static String get wantsInstall => _t('Paket kurmak istiyor', 'Wants to install a package');
  static String get wantsInstallHelp => _t(
    'İnternetten hazır kod indirip projeye ya da bilgisayara kurar.',
    'Downloads ready-made code from the internet and installs it.',
  );
  static String get wantsTests => _t('Testleri çalıştırmak istiyor', 'Wants to run the tests');
  static String get wantsTestsHelp =>
      _t('Projenin doğru çalışıp çalışmadığını kontrol eder.', 'Checks whether the project works correctly.');
  static String get wantsBuild => _t('Projeyi derlemek istiyor', 'Wants to build the project');
  static String get wantsBuildHelp =>
      _t('Koddan çalışan bir program üretir.', 'Turns the code into a working program.');
  static String get wantsCommit => _t('Değişiklikleri kaydetmek istiyor (commit)', 'Wants to save the changes (commit)');
  static String get wantsCommitHelp => _t(
    'Yapılanları projenin geçmişine ekler. Bilgisayarında kalır, internete gitmez.',
    "Adds the work to the project's history. It stays on your PC.",
  );
  static String get wantsPush => _t('İnternete göndermek istiyor (push)', 'Wants to send it online (push)');
  static String get wantsPushHelp => _t(
    'Commitleri GitHub gibi bir siteye yollar; depo herkese açıksa herkes görebilir.',
    'Sends the commits to a site like GitHub; if the repository is public, anyone can see them.',
  );
  static String get wantsDelete => _t('Dosya silmek istiyor', 'Wants to delete files');
  static String get wantsDeleteHelp =>
      _t('Silinen dosyalar geri gelmeyebilir. Hangileri olduğuna bak.', 'Deleted files may be gone for good. Check which ones.');
  static String get wantsSeveral => _t('Birkaç komut çalıştırmak istiyor', 'Wants to run several commands');
  static String get wantsSeveralHelp =>
      _t('Komutları sırayla çalıştırır. Hepsini okumadan onaylama.', 'Runs them one after another. Read them all first.');
  static String get wantsCommand => _t('Bir komut çalıştırmak istiyor', 'Wants to run a command');
  static String get wantsCommandHelp => _t(
    'Komut bilgisayarında senin yetkilerinle çalışır. Ne yaptığını bilmiyorsan reddet ve ajana sor.',
    'It runs on your PC with your rights. If you are not sure what it does, deny it and ask the agent.',
  );
  static String wantsEdit(String file) =>
      file.isEmpty ? _t('Dosya değiştirmek istiyor', 'Wants to change a file') : _t('$file dosyasını değiştirmek istiyor', 'Wants to change $file');
  static String get wantsEditHelp =>
      _t('Yeşil satırlar eklenecek, kırmızı satırlar silinecek.', 'Green lines are added, red lines are removed.');
  static String wantsRead(String file) =>
      file.isEmpty ? _t('Dosya okumak istiyor', 'Wants to read a file') : _t('$file dosyasını okumak istiyor', 'Wants to read $file');
  static String get wantsReadHelp => _t('Yalnızca bakar, bir şey değiştirmez.', 'Only looks, changes nothing.');
  static String get wantsWeb => _t('İnternete bakmak istiyor', 'Wants to look something up online');
  static String get wantsWebHelp =>
      _t('Bir sayfayı okur ya da arama yapar.', 'Reads a page or runs a search.');
  static String wantsOther(String tool) => _t('$tool aracını kullanmak istiyor', 'Wants to use the $tool tool');
  static String get wantsOtherHelp =>
      _t('Bu aracı tanımıyorum. Ayrıntısına bakıp öyle karar ver.', 'This tool is unknown to the app. Look at the details first.');

  // ------------------------------------------------------ PC conversations
  static String get conversationsEmpty => _t(
    'Bu bilgisayarda izinli klasörlerde başlamış bir Claude konuşması yok.',
    'No Claude conversation has been started in the allowed folders on this PC.',
  );
  static String get conversationsOld => _t(
    'Bilgisayardaki kumanda eski bir sürüm; konuşmaları göstermek için onu güncelle.',
    'kumanda on the PC is an older version; update it to see conversations.',
  );
  static String get conversationReadOnly => _t(
    'Bu konuşma bilgisayarda sürüyor, burada canlı izliyorsun. Buradan yazarsan konuşmanın bir kopyası '
        'telefonda devam eder; bilgisayardaki olduğu gibi kalır.',
    'This conversation runs on the PC and you are following it live. If you write here, a copy of it '
        'continues on the phone; the one on the PC stays as it is.',
  );
  static String get continueHere => _t('Buradan devam et…', 'Continue from here…');
  static String get continueActiveTitle => _t('Bilgisayarda hâlâ çalışıyor', 'Still working on the PC');
  static String get continueActiveBody => _t(
    'Buradan başlatırsan aynı klasörde iki ajan birden çalışır ve birbirinin dosyasını değiştirebilir. '
        'En iyisi bilgisayardaki işin bitmesini beklemek.',
    'If you continue now, two agents work in the same folder and may change the same files. '
        'It is best to wait until the PC is done.',
  );
  static String get continueAnyway => _t('Yine de devam et', 'Continue anyway');
  static String get openEarlierConversation => _t('Önceki konuşmayı aç', 'Open the earlier conversation');
  static String get jumpToEnd => _t('En sona git', 'Jump to the end');

  // ------------------------------------------------------------- chat
  static String steps(int total, {required int read, required int changed, required int ran, required int failed}) {
    final parts = [
      if (read > 0) _t('$read okudu', '$read read'),
      if (changed > 0) _t('$changed değiştirdi', '$changed changed'),
      if (ran > 0) _t('$ran komut', ran == 1 ? '1 command' : '$ran commands'),
      if (failed > 0) _t('$failed başarısız', '$failed failed'),
    ].join(', ');
    final head = _t('$total adım', total == 1 ? '1 step' : '$total steps');
    return parts.isEmpty ? head : '$head: $parts';
  }

  static String get finished => _t('Bitti', 'Done');
  static String get seeChanges => _t('Değişenlere bak', 'See changes');
  static String get copy => _t('Kopyala', 'Copy');
  static String get copied => _t('Kopyalandı.', 'Copied.');
  static String get continueHint => _t('Devam et…', 'Continue…');

  // ------------------------------------------------------------- voice
  static String get speak => _t('Konuşarak yaz', 'Dictate');
  static String get stopListening => _t('Dinlemeyi bitir', 'Stop listening');
  static String get readAloud => _t('Sesli oku', 'Read aloud');
  static String get stopReading => _t('Okumayı durdur', 'Stop reading');
  static String get talk => _t('Karşılıklı konuş', 'Talk');
  static String get talkListening => _t('Seni dinliyorum…', 'Listening…');
  static String get talkWorking => _t('Çalışıyor. Bitince söyleyecek.', 'Working. It will tell you when done.');
  static String get talkSpeaking => _t('Anlatıyor…', 'Speaking…');
  static String get talkPaused => _t('Konuşmak için mikrofona dokun.', 'Tap the microphone to speak.');
  static String get talkEnd => _t('Konuşmayı bitir', 'End talk');
  static String get talkNeedsApproval =>
      _t('İzin gerekiyor. Ekrana bakıp onaylaman lazım.', 'It needs permission. Please look at the screen and decide.');
  static String get talkApprovalNote =>
      _t('İzinler sesle verilmez, buradan dokunarak karar ver.', 'Permission is never given by voice; decide here.');
  static String get voiceUnavailable =>
      _t('Bu telefonda konuşma tanıma yok. Google uygulamasını kurup aç.', 'No speech recognition on this phone.');
  static String get voiceDenied =>
      _t('Mikrofon izni verilmedi. Telefon ayarlarından izin verebilirsin.', 'Microphone permission was not given.');
  static String get voiceNothingHeard => _t('Bir şey duyamadım, tekrar söyler misin?', 'I heard nothing. Please try again.');
  static String get voiceNetwork =>
      _t('Konuşma tanıma için internet gerekiyor.', 'Speech recognition needs the internet.');
  static String get voiceFailed => _t('Ses özelliği çalışmadı, tekrar dene.', 'Voice did not work, try again.');

  // ---------------------------------------------------------- projects
  static String get projectsEmpty => _t(
    'Bilgisayarda izinli klasör yok. Bilgisayardaki kumanda ayarlarından bir klasör ekle.',
    'No allowed folder on the PC. Add one in the kumanda settings there.',
  );
  static String get otherFolder => _t('Başka klasör seç', 'Pick another folder');
  static String get pickThisFolder => _t('Bu klasörü seç', 'Pick this folder');
  static String get pickFolderTitle => _t('Klasör seç', 'Pick a folder');
  static String get tabAgents => _t('Ajanlar', 'Agents');
  static String get tabFiles => _t('Dosyalar', 'Files');
  static String get tabChanged => _t('Değişen', 'Changed');
  static String openTasks(int count) => _t('$count açık iş', count == 1 ? '1 open task' : '$count open tasks');
  static String get noTasksInProject =>
      _t('Bu projede henüz iş yok. Aşağıya yaz ya da hazır işlerden birine dokun.', 'No tasks here yet. Write one below or tap a ready-made one.');
  static String get newTaskHint => _t('Ne yapılsın?', 'What should be done?');
  static String get readyJobs => _t('Hazır işler', 'Ready-made tasks');
  // ------------------------------------------------------------ commit
  static String get commitTitle => _t('Değişiklikleri kaydet (commit)', 'Save the changes (commit)');
  static String get commitExplain => _t(
    'İşaretli dosyalar projenin geçmişine eklenir. Yalnız bilgisayarında kalır, internete gönderilmez.',
    "The ticked files are added to the project's history. It stays on your PC; nothing is sent online.",
  );
  static String commitFiles(int chosen, int all) => _t('$all dosyadan $chosen tanesi', '$chosen of $all files');
  static String get commitMessageHint => _t('Ne değişti? Kısaca yaz', 'What changed? Keep it short');
  static String get commitNeedsMessage => _t('Önce ne değiştiğini kısaca yaz.', 'First write briefly what changed.');
  static String get commitButton => _t('Kaydet', 'Save');
  static String commitDone(String hash) => _t('Kaydedildi: $hash', 'Saved: $hash');
  static String get commitSwitchedOff => _t(
    'Buradan commit atmak için bilgisayardaki kumanda uygulamasında "dosya yazma" açık olmalı.',
    'To commit from here, turn on "file writing" in the kumanda app on the PC.',
  );

  // ----------------------------------------------------- separate copies
  static String get separateCopy => _t('Ayrı kopyada', 'Separate copy');
  static String get separateCopyHelp => _t(
    'Ajan projenin ayrı bir kopyasında çalışır; diğer ajanlarla ve senin açık işinle karışmaz. '
        'Commit edilmemiş değişiklikler kopyaya geçmez.',
    'The agent works in a separate copy, so it does not mix with other agents or your open work. '
        'Uncommitted changes are not in the copy.',
  );
  static String get copyExplain => _t(
    'Burası projenin ayrı bir kopyası. İş bitince ana projeye alabilir, sonra kopyayı silebilirsin.',
    'This is a separate copy of the project. When done, bring the work into the main project, then delete the copy.',
  );
  static String get copyDirty => _t(
    'Burası projenin ayrı bir kopyası. Ana projeye almak için önce değişiklikleri commit et.',
    'This is a separate copy of the project. Commit the changes before bringing them into the main project.',
  );
  static String get copyBringBack => _t('Ana projeye al', 'Bring into project');
  static String copyMergePrompt(String branch) => _t(
    '"$branch" dalındaki işi şu an açık olan dala birleştir. Çakışma çıkarsa durup bana sor. Push yapma.',
    'Merge the branch "$branch" into the branch that is checked out now. If there is a conflict, stop and ask me. '
        'Do not push.',
  );
  static String get copyRemove => _t('Kopyayı sil', 'Delete the copy');
  static String get copyRemoveQuestion => _t(
    'Kopyanın klasörü silinir. Commit edilen işler dalında kalır, kaybolmaz.',
    "The copy's folder is deleted. Committed work stays on its branch.",
  );
  static String get copyRemoved => _t('Kopya silindi.', 'Copy deleted.');

  // ------------------------------------------------------------- guide
  static String get guideSkip => _t('Geç', 'Skip');
  static String get guideNext => _t('Devam', 'Next');
  static String get guideStart => _t('Başla', 'Start');
  static String get guideAgain => _t('Tanıtımı tekrar göster', 'Show the introduction again');
  static String get guideWelcomeTitle => _t('Bilgisayarındaki ajan cebinde', 'The agent on your PC, in your pocket');
  static String get guideWelcomeBody => _t(
    'Evden çıktığında da bilgisayarındaki Claude, Codex ya da Gemini\'ye iş verir, ne yaptığını izler ve '
        'cevaplarını okursun. İşler bilgisayarında yapılır, telefon yalnız kumandadır.',
    'Give work to Claude, Codex or Gemini on your PC when you are out, watch what they do and read the answers. '
        'The work happens on your PC; the phone is only the remote.',
  );
  static String get guideConnectTitle => _t('Bir kere bağla, hep bağlı kalsın', 'Connect once');
  static String get guideConnectBody => _t(
    'Bilgisayarda kumanda uygulamasını aç, "Telefonu eşleştir"e bas ve çıkan kareyi okut. '
        'Evin dışında da çalışması için iki cihazda da aynı hesapla Tailscale açık olmalı.',
    'Open kumanda on the PC, choose to pair a phone and scan the code. To use it away from home, '
        'Tailscale must be on with the same account on both devices.',
  );
  static String get guideApproveTitle => _t('Son sözü sen söylersin', 'You have the last word');
  static String get guideApproveBody => _t(
    'Ajan bir şey yapmadan önce sana sorar ve ne istediğini düz bir dille görürsün. '
        'Sarı seni bekliyor, mavi çalışıyor, yeşil bitti demek. Emin değilsen "Reddet" her zaman güvenlidir.',
    'The agent asks before it acts, and you see what it wants in plain words. '
        'Yellow waits for you, blue is working, green is done. If you are not sure, "Deny" is always safe.',
  );
  static String get guideTalkTitle => _t('Yazmak zorunda değilsin', 'You do not have to type');
  static String get guideTalkBody => _t(
    'Mikrofona dokunup söyle, cevabı sesli dinle. Bilgisayarda süren Claude konuşmalarını da buradan canlı izle.',
    'Tap the microphone and speak, and listen to the answer. You can also follow Claude conversations running on the PC.',
  );
  static String get computerSection => _t('Bilgisayar', 'Computer');
  static String get moreOptions => _t('Diğer seçenekler…', 'More options…');
  static String get addJob => _t('Ekle', 'Add');
  static String get jobNameLabel => _t('Kısa ad', 'Short name');
  static String get jobTextLabel => _t('Ajana ne söylensin?', 'What should the agent be told?');
  static String get jobAddTitle => _t('Hazır iş ekle', 'Add a ready-made task');
  static String get jobDeleteQuestion => _t('Bu hazır iş silinsin mi?', 'Delete this ready-made task?');
  static String get openTerminalHere => _t('Bu klasörde terminal aç', 'Open a terminal here');
  static String get jobTests => _t('Testleri çalıştır', 'Run the tests');
  static String get jobTestsText => _t(
    'Projenin testlerini çalıştır. Geçmeyen varsa nedenini kısaca, düz bir dille anlat. Kodu değiştirme.',
    'Run the tests of this project. If any fail, explain why briefly in plain words. Do not change the code.',
  );
  static String get jobBugs => _t('Hataları bul', 'Find bugs');
  static String get jobBugsText => _t(
    'Projedeki en önemli hataları bul, en ciddiden başlayarak kısa bir liste yap. Kodu değiştirme.',
    'Find the most important bugs in this project and list them, worst first. Do not change the code.',
  );
  static String get jobWhat => _t('Ne değişti?', 'What changed?');
  static String get jobWhatText => _t(
    'Son değişiklikleri (commit edilmemiş olanlar ve son commitler) teknik bilmeyen birine anlatır gibi kısaca özetle.',
    'Sum up the recent changes (uncommitted ones and the latest commits) briefly, as if to a non-technical person.',
  );
  static String get jobExplain => _t('Projeyi anlat', 'Explain the project');
  static String get jobExplainText => _t(
    'Bu proje ne işe yarıyor, nasıl çalıştırılır ve nerede kaldı? Kısaca, düz bir dille anlat.',
    'What is this project for, how is it run, and where was it left off? Explain briefly in plain words.',
  );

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
  static const whyButton = 'Neden?';
  static String technicalDetail(String detail) => 'Ayrıntı: $detail';

  // ------------------------------------------------ connection diagnosis
  static const diagTitle = 'Bağlantı tanısı';
  static const diagConnectedTitle = 'Köprüye bağlı';
  static const diagConnectedBody = 'Bağlantı zincirindeki tüm adımlar çalışıyor.';
  static const diagConnectingNote = 'Bağlantı tekrar deneniyor…';
  static const diagIdleTitle = 'Eşleşmiş köprü yok';
  static const diagIdleBody = 'Önce bir köprü ile eşleştirin.';
  static const diagChainTitle = 'Bağlantı zinciri';
  static const diagStepOk = 'tamam';
  static const diagStepProblem = 'sorun';
  static const diagStepUnknown = 'bilinmiyor';
  static const diagCertainLabel = 'Kesin olan:';
  static const diagPossibleLabel = 'Olası nedenler (sırayla):';
  static const diagWhatToDoLabel = 'Ne yapmalı?';
  static const diagTechnicalTitle = 'Teknik ayrıntı';
  static const diagNoTechnicalDetail = 'Kaydedilmiş teknik hata ayrıntısı yok.';
  static String diagAttempt(int attempt) => 'Deneme: $attempt';

  static String diagStepName(DiagnosisStepId id) => switch (id) {
    DiagnosisStepId.phoneInternet => 'Telefonun interneti',
    DiagnosisStepId.phoneTailscale => 'Telefonda Tailscale',
    DiagnosisStepId.computer => 'Bilgisayar',
    DiagnosisStepId.bridge => 'Köprü',
    DiagnosisStepId.accountAndToken => 'Hesap ve token',
  };

  static String diagStepState(StepState state) => switch (state) {
    StepState.ok => diagStepOk,
    StepState.problem => diagStepProblem,
    StepState.unknown => diagStepUnknown,
  };

  static String diagCauseTitle(DiagnosisCause cause) => switch (cause) {
    DiagnosisCause.connected => diagConnectedTitle,
    DiagnosisCause.noNetwork => 'Telefonda ağ bağlantısı yok',
    DiagnosisCause.tailscaleOffOnPhone => 'Telefonda Tailscale kapalı olabilir',
    DiagnosisCause.pcUnreachable => 'Bilgisayara ulaşılamadı',
    DiagnosisCause.bridgeNotRunning => 'Köprü çalışmıyor',
    DiagnosisCause.accountRefused => 'Bu Tailscale hesabına izin verilmedi',
    DiagnosisCause.tokenChanged => "Token değişmiş ya da kabul edilmedi",
    DiagnosisCause.certificateUntrusted => 'Güvenlik sertifikası doğrulanamadı',
    DiagnosisCause.handshakeTimeout => 'Köprü el sıkışmaya zamanında yanıt vermedi',
    DiagnosisCause.unknown => 'Bağlantı hatasının nedeni kesinleşmedi',
  };

  static String diagCertainFinding(CertainFinding finding, ConnectionDiagnosis diagnosis) {
    final httpStatus = diagnosis.primaryFailure?.httpStatus;
    return switch (finding) {
      CertainFinding.connected => 'Köprüye başarıyla bağlanıldı.',
      CertainFinding.networkUnavailable =>
        'Telefonun işletim sistemi kullanılabilir ağ olmadığını bildirdi.',
      CertainFinding.tailscaleNameNotResolved =>
        'Bilgisayarın .ts.net adı çözülemedi (DNS yanıtı alınamadı).',
      CertainFinding.hostNameNotResolved => 'Köprü adresi çözülemedi (DNS yanıtı alınamadı).',
      CertainFinding.connectTimedOut =>
        'Bağlantı isteği zaman aşımına uğradı; bilgisayardan yanıt gelmedi.',
      CertainFinding.nameResolvedConnectFailed => 'Adres çözüldü ancak TCP bağlantısı kurulamadı.',
      CertainFinding.noRouteToPc => 'Bilgisayara giden bir ağ yolu bulunamadı.',
      CertainFinding.tailscaleServeBadGateway =>
        'Bilgisayardaki ağ geçidi (tailscale serve) yanıt verdi ama köprüye ulaşamadı'
            '${httpStatus == null ? '.' : ' (HTTP $httpStatus).'}',
      CertainFinding.connectionRefused => 'Bağlantı aktif olarak reddedildi (connection refused).',
      CertainFinding.tailscaleAccountRejected => 'El sıkışma HTTP 403 ile reddedildi.',
      CertainFinding.tokenRejected => "Köprü bu token'ı kabul etmedi.",
      CertainFinding.certificateVerificationFailed =>
        'TLS/HTTPS sertifika doğrulaması başarısız oldu; uygulama güvenilmeyen sertifikayı kabul etmez.',
      CertainFinding.handshakeTimedOut =>
        'WebSocket bağlantısı açıldı ancak initialize el sıkışması zamanında tamamlanmadı.',
      CertainFinding.connectionClosed =>
        'Bağlantı el sıkışma tamamlanmadan ya da beklenmedik şekilde kapandı.',
      CertainFinding.localFallbackAlsoFailed =>
        'Yedek yerel adres de bağlantıyı reddetti; köprü yerel adreste de dinlemiyor olabilir.',
      CertainFinding.noFailureRecorded => 'Henüz ayrıntılı bir hata kaydı yok.',
    };
  }

  static String diagPossibleCause(PossibleCause cause) => switch (cause) {
    PossibleCause.phoneNoNetwork =>
      'Telefonun interneti kapalı olabilir (uçak modu, Wi-Fi veya mobil veri yok).',
    PossibleCause.phoneTailscaleOff => 'Telefonda Tailscale kapalı ya da bağlantısı kopmuş olabilir.',
    PossibleCause.phoneTailscaleStalled => 'Telefondaki Tailscale bağlantısı takılmış olabilir.',
    PossibleCause.networkBlocksTailscale =>
      'Bulunduğunuz ağ Tailscale trafiğini engelliyor olabilir (ör. kısıtlı Wi-Fi, okul/şirket ağı veya DNS engeli).',
    PossibleCause.pcOffOrAsleep => 'Bilgisayar kapalı ya da uyku modunda olabilir.',
    PossibleCause.pcTailscaleOff => 'Bilgisayarda Tailscale kapalı ya da oturumu kapanmış olabilir.',
    PossibleCause.bridgeNotRunning => 'Bilgisayarda kumanda köprüsü çalışmıyor olabilir.',
    PossibleCause.usbReverseMissing =>
      'USB ile bağlıysanız "adb reverse tcp:8765 tcp:8765" yönlendirmesi kapanmış olabilir.',
    PossibleCause.firewallOrDifferentNetwork =>
      'Telefon ve bilgisayar farklı ağlarda olabilir ya da güvenlik duvarı bağlantıyı engelliyor olabilir.',
    PossibleCause.wrongAddressOrDns => 'Eşleştirmedeki adres yanlış yazılmış olabilir.',
    PossibleCause.certificateOrClock =>
      'Telefonun tarih/saati yanlış olabilir ya da bilgisayarın HTTPS sertifikası geçersiz/süresi dolmuş olabilir.',
    PossibleCause.captivePortalOrProxy =>
      'Ağdaki bir oturum açma sayfası (captive portal) veya aracı sunucu HTTPS bağlantısını kesiyor olabilir.',
    PossibleCause.accountNotAllowed =>
      "Telefonda farklı bir Tailscale hesabı açık olabilir ya da hesap config.toml içindeki allowed_logins listesinde değildir.",
    PossibleCause.tokenChanged => "Köprünün token'ı yenilenmiş veya sıfırlanmış olabilir.",
    PossibleCause.bridgeSlowOrRestarting => 'Köprü meşgul, donmuş ya da yeniden başlıyor olabilir.',
    PossibleCause.connectionDropped => 'Bağlantı ağ değişimi veya anlık kesinti nedeniyle düşmüş olabilir.',
  };

  static String diagWhatToDo(ConnectionDiagnosis diagnosis) {
    final isTailscale = diagnosis.primaryFailure?.address.isTailscale ?? false;
    final isLoopback = diagnosis.primaryFailure?.isLoopback ?? false;
    return switch (diagnosis.cause) {
      DiagnosisCause.connected => diagConnectedBody,
      DiagnosisCause.noNetwork =>
        'Wi-Fi veya mobil veriyi açıp uçak modunun kapalı olduğundan emin olun, ardından Tekrar dene düğmesine dokunun.',
      DiagnosisCause.tailscaleOffOnPhone =>
        'Telefonda Tailscale uygulamasını açıp bağlı olduğunu kontrol edin. '
            'İnternetiniz yoksa önce internet bağlantısını açın; kısıtlı bir ağdaysanız mobil veriyle deneyin.',
      DiagnosisCause.pcUnreachable =>
        isTailscale
            ? "Bilgisayarın açık ve uyanık olduğundan, bilgisayarda Tailscale'in bağlı olduğundan emin olun. "
                  "Hâlâ olmuyorsa bulunduğunuz ağ Tailscale'i engelliyor olabilir; mobil veriyle tekrar deneyin."
            : 'Bilgisayarın açık olduğundan ve telefonla aynı ağda bulunduğundan emin olun. '
                  'Güvenlik duvarının köprü portuna izin verdiğini kontrol edin.',
      DiagnosisCause.bridgeNotRunning =>
        isLoopback
            ? 'Bilgisayarda kumanda köprüsünü başlatın. USB ile bağlıysanız bilgisayarda '
                  '"adb reverse tcp:8765 tcp:8765" komutunu tekrar çalıştırın.'
            : isTailscale
            ? 'Bilgisayarda kumanda köprüsünü Tailscale ile (--tailscale) başlatın ya da çalışıp çalışmadığını kontrol edin.'
            : 'Bilgisayarda kumanda köprüsünün çalıştığından emin olun.',
      DiagnosisCause.accountRefused =>
        'Telefonda bilgisayardakiyle aynı Tailscale hesabıyla giriş yapın ya da bu hesabı '
            'bilgisayardaki config.toml dosyasının [tailscale] allowed_logins listesine ekleyin.',
      DiagnosisCause.tokenChanged =>
        'Bilgisayarda köprünün QR kodunu (--qr) açıp "Yeniden eşleştir" ile telefonu tekrar eşleştirin.',
      DiagnosisCause.certificateUntrusted =>
        'Telefonun tarih ve saatinin doğru olduğunu kontrol edin. Bilgisayarda "tailscale serve" HTTPS '
            "sertifikasının hazır olduğundan emin olun. Kısıtlı bir Wi-Fi'daysanız oturum açma sayfasını tamamlayın "
            'ya da mobil veriyle deneyin.',
      DiagnosisCause.handshakeTimeout =>
        'Birkaç saniye bekleyip Tekrar dene düğmesine dokunun. Sorun sürerse bilgisayarda köprüyü yeniden başlatın.',
      DiagnosisCause.unknown =>
        'Tekrar dene düğmesine dokunun. Sorun sürerse aşağıdaki teknik ayrıntıyı kontrol edin ve '
            'bilgisayarda köprü ile Tailscale durumuna bakın.',
    };
  }

  // ----------------------------------------------------------- pairing
  static const pairingTitle = 'Köprüye bağlan';
  static const pairingIntro =
      "Bilgisayarda saatin yanındaki kumanda simgesine sağ tıklayıp 'QR göster'i seçin ve çıkan QR kodu okutun. "
      'Köprüyü terminalden çalıştırıyorsanız: python -m kumanda_bridge --qr (Tailscale ile --tailscale).';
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

  // ------------------------------------------------------- verification
  static const verificationRunning = 'Test çalışıyor…';
  static const verificationPassed = 'Kanıtlandı: testler geçti';
  static String verificationFailed(int? exitCode) =>
      exitCode == null ? 'Testler geçmedi' : 'Testler geçmedi (çıkış kodu $exitCode)';
  static const verificationTimeout = 'Test zaman aşımına uğradı';
  static const verificationCancelled = 'Test iptal edildi';
  static const verificationError = 'Test çalıştırılamadı';
  static const verificationUnknown = 'Test durumu: bilinmiyor';
  static const verificationNoOutput = 'Çıktı yok.';
  static const noVerificationTest = 'test yok';
  static const rerunVerification = 'Testi yeniden çalıştır';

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
    'rule:bridge_files' => 'köprü ayarı yalnız bilgisayardan değiştirilir',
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
  static const secretFileHidden = 'Gizli dosya (şifre ya da anahtar içerebilir); içerik telefona gönderilmez.';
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
  static const appearanceSection = 'Görünüm';
  static const themeSystem = 'Telefonla aynı';
  static const themeLight = 'Açık';
  static const themeDark = 'Koyu';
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
  static const notifLockscreenVerification = 'Test bildirimi';
  static const notifReviewInApp = 'Uygulamada incele';
  static const notifTurnCompleted = 'Tur tamamlandı';
  static const notifTurnFailed = 'Tur hata ile bitti';
  static const notifAgentError = 'Agent hatası';
  static String notifVerificationFailed(int? exitCode) => verificationFailed(exitCode);
  static const notifVerificationTimeout = verificationTimeout;
  static const notifVerificationError = verificationError;

  // -------------------------------------------------------------- files
  static const filesTitle = 'Dosyalar';
  static const filesWriteDisabledNote = 'Dosya değiştirme kapalı; yalnızca bilgisayardan açılabilir.';
  static const filesTruncated = 'Liste uzun olduğu için kısaltıldı (ilk 2000 öğe).';
  static const emptyFolder = 'Bu klasör boş.';
  static const newFile = 'Yeni dosya';
  static const newFolder = 'Yeni klasör';
  static const fileNameLabel = 'Dosya adı';
  static const folderNameLabel = 'Klasör adı';
  static const create = 'Oluştur';
  static const save = 'Kaydet';
  static const saved = 'Kaydedildi.';
  static const delete = 'Sil';
  static const download = 'İndir';
  static const upload = 'Yükle';
  static const hiddenEntry = 'gizli';
  static const linkEntry = 'bağlantı';
  static const fileReadOnlyNote = 'Bu dosya doğrudan düzenlenemiyor; salt okunur açıldı.';
  static const fileMixedEolNote =
      'Bu dosyada karışık satır sonları (LF ve CRLF) var. Düzenlemek için birini seçin.';
  static const chooseEol = 'Satır sonu seç';
  static const chooseEolTitle = 'Satır sonu seçin';
  static const chooseEolBody = 'Kaydederken tüm satır sonları seçtiğiniz biçime çevrilir.';
  static const eolLf = 'LF';
  static const eolCrlf = 'CRLF';
  static const unsavedChangesTitle = 'Kaydedilmemiş değişiklikler';
  static const unsavedChangesBody = 'Çıkarsanız yaptığınız değişiklikler kaybolacak.';
  static const discardChanges = 'Değişiklikleri at';
  static const deleteFileTitle = 'Dosyayı sil';
  static const deleteFolderTitle = 'Klasörü sil';
  static String deleteFileQuestion(String name) =>
      '"$name" dosyası bilgisayarda Geri Dönüşüm Kutusu\'na gönderilsin mi?';
  static String deleteFolderQuestion(String name, int? items) => items == null
      ? '"$name" klasörü bilgisayarda Geri Dönüşüm Kutusu\'na gönderilsin mi?'
      : '"$name" klasörü ($items öğe) bilgisayarda Geri Dönüşüm Kutusu\'na gönderilsin mi?';
  static const deleteFolderTooManyItems =
      "Bu klasörde 2000'den fazla öğe var; buradan silinemez.";
  static const deletedToRecycleBin = "Geri Dönüşüm Kutusu'na gönderildi.";
  static const fileConflictTitle = 'Bu dosya bilgisayarda değişti';
  static const fileUploadExistsTitle = 'Bu adda bir dosya zaten var';
  static String fileConflictBody({String? size, String? modifiedAt}) {
    final info = [?size, ?modifiedAt].join(' · ');
    return info.isEmpty
        ? 'Bilgisayardaki dosya siz düzenlerken değişti. Ne yapmak istersiniz?'
        : 'Bilgisayardaki dosya siz düzenlerken değişti ($info). Ne yapmak istersiniz?';
  }

  static String fileUploadExistsBody({String? size, String? modifiedAt}) {
    final info = [?size, ?modifiedAt].join(' · ');
    return info.isEmpty
        ? 'Bilgisayarda bu adda bir dosya zaten var. Ne yapmak istersiniz?'
        : 'Bilgisayarda bu adda bir dosya zaten var ($info). Ne yapmak istersiniz?';
  }

  static const conflictOpenRemote = 'Bilgisayardakini aç';
  static const conflictWriteMine = 'Benimkini yaz';
  static const encodingErrorTitle = 'Karakter kodlaması hatası';
  static String encodingErrorBody(String encoding) =>
      'Yazdığınız karakterlerden bazıları $encoding kodlamasıyla kaydedilemiyor. '
      'UTF-8 olarak kaydedilsin mi?';
  static const saveAsUtf8 = 'UTF-8 ile kaydet';
  static const fileSearchTitle = 'Dosya ara';
  static const searchHint = 'Aranacak metin';
  static const searchInName = 'Ad';
  static const searchInContent = 'İçerik';
  static const searchCaseSensitive = 'Büyük/küçük harf duyarlı';
  static const searchAction = 'Ara';
  static const searchPromptEmpty = 'Aramak için 1–200 karakter arası bir metin girin.';
  static const searchNoMatches = 'Eşleşme bulunamadı.';
  static const searchTruncated = 'Arama sınırı nedeniyle sonuçlar kısaltıldı.';
  static String searchTruncatedWithReason(String reason) => switch (reason) {
    'max_matches' => 'Çok fazla sonuç var; yalnızca ilk 200 tanesi gösteriliyor.',
    'max_files' => 'Klasör çok büyük; yalnızca bir kısmı arandı.',
    'timeout' => 'Arama uzun sürdüğü için yarıda kesildi.',
    'cancelled' => 'Arama iptal edildi.',
    _ => 'Arama sınırı nedeniyle sonuçlar kısaltıldı ($reason).',
  };
  static const searchOpenFolderFirst = 'Arama yapmak için önce bir klasör açın.';
  static String searchLine(int line) => 'Satır $line';
  static const downloadingTitle = 'İndiriliyor';
  static const uploadingTitle = 'Yükleniyor';
  static const downloadRestarting = 'Dosya indirilirken değişti, baştan başlanıyor…';
  static String downloadCompleted(String name) => 'İndirildi: $name';
  static String uploadCompleted(String name) => 'Yüklendi: $name';
  static const transferCancelled = 'Aktarım iptal edildi.';
  static const transferFailedRestartLimit =
      'Dosya indirme sırasında sürekli değiştiği için indirilemedi.';
  static const transferSizeChanged =
      'Dosya yükleme sırasında değiştiği için aktarım iptal edildi.';
  static const transferUnexpectedEof = 'Aktarım beklenmedik şekilde erken bitti.';
  static const fileTransferUnsupported =
      'Dosya indir/yükle yalnızca Android cihazlarda desteklenir.';
  static const fileTransferFailed = 'Dosya aktarımı başarısız oldu.';
  static const fileTooLargeOfferDownload =
      'Bu dosya düzenleyici için çok büyük. İndirerek açabilirsiniz.';
  static const fileNotTextOfferDownload =
      'Bu bir metin dosyası değil (ikili dosya). İndirerek açabilirsiniz.';
  static const fileNameEmpty = 'Bir ad girin.';
  static const fileNameTooLong = 'Ad en fazla 255 karakter olabilir.';
  static const fileNameInvalidChars = 'Ad şu karakterleri içeremez: \\ / : < > " | ? *';
  static const fileNameControlChars = 'Ad kontrol karakteri içeremez.';
  static const fileNameDotOrSpace = 'Ad nokta veya boşlukla bitemez; "." ve ".." olamaz.';
  static const errorFeatureSwitchedOff = 'Bu işlem kapalı; yalnızca bilgisayardan açılabilir.';
  static const errorFeatureInsecure =
      'Bu işlem yalnızca güvenli bağlantıda (Tailscale HTTPS veya USB) kullanılabilir.';
  static const errorFeatureElevated =
      'Köprü yönetici olarak çalıştığı için bu işlem kapalı.';
  static const errorFileNotFound = 'Dosya veya klasör bulunamadı.';
  static const errorFileExists = 'Bu adda bir dosya veya klasör zaten var.';
  static const errorFileGone = 'Dosya bilgisayardan silinmiş veya taşınmış.';
  static const errorFileInUse = 'Dosya bilgisayarda başka bir program tarafından kullanılıyor.';
  static const errorFileReadOnly = 'Dosya salt okunur.';
  static const errorFileAccessDenied = 'Erişim reddedildi.';
  static const errorDiskFull = 'Bilgisayarda yeterli disk alanı yok.';
  static const errorFileEncoding = 'Metin seçili karakter kodlamasıyla kaydedilemiyor.';
  static const errorNoRecycleBin =
      'Geri Dönüşüm Kutusu bunu alamıyor (kutu kapalı, öğe büyük veya yolu çok uzun); kalıcı silinmemesi için işlem durduruldu.';
  static const errorNotInBin =
      'Öğe silindi ama Geri Dönüşüm Kutusu\'nda bulunamadı; kalıcı silinmiş olabilir.';
  static const errorBadOffset = 'Aktarım sırası uyuşmadı.';
  static const errorBadHash = 'Yüklenen dosyanın doğrulama özeti (SHA-256) uyuşmadı.';
  static const errorFileBusy = 'Köprü meşgul; biraz sonra tekrar deneyin.';
  static const errorFileIo = 'Dosya işlemi başarısız oldu.';
  static String errorFileTooLarge(String size, String max) =>
      'Dosya çok büyük ($size / en fazla $max).';
  static String blockedReason(String reason) => switch (reason) {
    'secret_file' => 'Gizli dosya (.env, anahtar, kimlik bilgisi)',
    'git_internals' => 'Git iç dosyası (.git)',
    'outside' => 'İzinli klasörlerin dışına çıkan bağlantı',
    'temp' => 'Geçici klasör (TEMP)',
    'bridge_files' => 'Köprü veya yapılandırma dosyası (korumalı)',
    'hard_link' => 'Sert bağlantı korumalı ya da dış bir dosyayı gösteriyor',
    _ => 'Erişim engellendi ($reason)',
  };

  // ----------------------------------------------------------- terminal
  static const terminalTitle = 'Terminal';
  static const terminalNeedsAndroid11 = 'Terminal için Android 11 gerekir';
  static const terminalWarningTitle = 'Terminal yetki uyarısı';
  static const terminalWarningText =
      'Terminal klasör sınırı tanımaz. İzinli klasörler yalnızca başlangıç yerini belirler; '
      'buradaki komutlar bilgisayarda sizin yapabildiğiniz her şeyi yapabilir: her dosyayı okur, '
      'siler, program kurar. Bilgisayar kilitliyken de çalışır.';
  static const terminalBiometricNotice =
      'Parmak izini telefonunuz denetler; köprü yalnızca telefonun terminal anahtarını bildiğini görür.';
  static const terminalWarningAccept = 'Anladım, devam et';
  static const terminalOutputSkipped = '… çıktı atlandı';
  static const terminalFeatureOffTitle = 'Terminal bilgisayarda kapalı';
  static const terminalFeatureOffBody =
      'Açmak için bilgisayarda sistem tepsisi menüsünden "Telefondan terminal" seçeneğini '
      'açın ya da şu komutu çalıştırın:';
  static const terminalFeatureOffCommand = 'python -m kumanda_bridge switch terminal on';
  static const terminalNotPairedTitle = 'Terminal eşleştirilmemiş';
  static const terminalNotPairedBody =
      'Bilgisayarda terminal QR kodunu açıp ("Telefondan terminal" veya '
      'python -m kumanda_bridge switch terminal on) okutun.';
  static const terminalKeyInvalidated =
      'Terminal anahtarı geçersiz oldu (biyometrik kayıt veya ekran kilidi değişmiş olabilir). '
      'Lütfen terminali yeniden eşleştirin.';
  static const terminalNoScreenLock =
      'Terminal anahtarını korumak için telefonda parmak izi veya ekran kilidi (PIN/desen/şifre) ayarlı olmalı.';
  static const terminalAuthCancelled = 'Kimlik doğrulama iptal edildi.';
  static const terminalAuthBusy = 'Kimlik doğrulama zaten açık.';
  static const terminalKeyError = 'Terminal anahtarı kullanılamadı.';
  static const terminalScanQrTitle = 'Terminal QR kodu';
  static const terminalScanQrHint = 'Bilgisayarda gösterilen terminal QR kodunu çerçeveye getirin.';
  static const terminalInvalidQrCode = 'Bu bir kumanda terminal anahtarı kodu değil.';
  static const terminalKeyLabel = 'Terminal anahtarı';
  static const terminalKeyHelper = 'kumanda-terminal:1:...';
  static const terminalShowKey = 'Anahtarı göster';
  static const terminalHideKey = 'Anahtarı gizle';
  static const terminalSaveKey = 'Anahtarı kaydet';
  static const terminalRepairKey = 'Terminal anahtarını yeniden eşleştir';
  static const terminalDeleteKey = 'Terminal anahtarını sil';
  static const terminalDeleteKeyQuestion =
      'Bu telefondaki terminal anahtarı silinsin mi? Tekrar kullanmak için bilgisayardaki terminal QR kodunu yeniden okutmanız gerekir.';
  static const terminalPromptTitle = 'Terminali aç';
  static const terminalPromptSubtitle = 'Terminal kilidini açmak için doğrulayın';
  static const terminalUnlock = 'Kilidi aç';
  static const terminalUnlocking = 'Doğrulanıyor…';
  static const terminalLockTitle = 'Terminal kilitli';
  static const terminalLockUnlockRequired = 'Devam etmek için parmak izi veya ekran kilidiyle doğrulayın.';
  static const terminalLockIdle = 'Uzun süre kullanılmadığı için kilitlendi. Tekrar doğrulayın.';
  static const terminalLockBackground = 'Uygulama 60 saniyeden fazla arka planda kaldığı için kilitlendi.';
  static const terminalLockScreenOff = 'Ekran kapandığı için kilitlendi.';
  static const terminalLockSwitchedOff = 'Terminal bilgisayardan kapatıldı.';
  static const terminalLockTokenRotated = "Köprü token'ı yenilendiği için terminal kapatıldı; yeniden eşleştirin.";
  static const terminalLockTooManyAttempts = 'Çok fazla hatalı deneme: 10 dakika sonra tekrar deneyin.';
  static const terminalLockBadProof = 'Terminal kilidi açılamadı. Anahtarı yeniden eşleştirmeniz gerekebilir.';
  static const terminalErrorStart = 'Terminal başlatılamadı.';
  static const terminalErrorMaxTabs = 'En fazla sekme sayısına ulaşıldı; önce bir sekmeyi kapatın.';
  static const terminalErrorInputFull = 'Program girdiyi okumuyor; biraz sonra tekrar deneyin.';
  static const terminalErrorNotFound = 'Terminal sekmesi bulunamadı veya kapandı.';
  static const terminalNewTab = 'Yeni sekme';
  static const terminalNoTabs = 'Açık terminal sekmesi yok.';
  static const terminalCloseTabTitle = 'Sekmeyi kapat';
  static const terminalCloseTabQuestion =
      'Bu terminal sekmesi ve içinde çalışan süreçler sonlandırılsın mı?';
  static const terminalTabExited = 'Kabuk kapandı';
  static String terminalTabExitedCode(int code) => 'Kabuk kapandı (çıkış kodu: $code)';
  static const terminalPickFolderTitle = 'Başlangıç klasörü seç';
  static const terminalPickFolderNote =
      'Seçtiğiniz klasör yalnızca terminalin başlangıç yeridir; komutlar klasör sınırı tanımaz.';
  static const terminalOpenHere = 'Bu klasörde aç';
  static const terminalKeyEsc = 'Esc';
  static const terminalKeyTab = 'Tab';
  static const terminalKeyCtrl = 'Ctrl';
  static const terminalKeyCtrlC = 'Ctrl+C';
  static const terminalKeyPaste = 'Yapıştır';
  static const terminalKeyUp = 'Yukarı ok';
  static const terminalKeyDown = 'Aşağı ok';
  static const terminalKeyLeft = 'Sol ok';
  static const terminalKeyRight = 'Sağ ok';
  static const terminalQuickCommands = 'Hızlı komutlar';
  static const terminalNoQuickCommands = 'Henüz hızlı komut eklenmedi.';
  static const terminalAddQuickCommand = 'Komut ekle';
  static const terminalEditQuickCommand = 'Komutu düzenle';
  static const terminalQuickCommandLabel = 'Etiket';
  static const terminalQuickCommandText = 'Komut';
  static const terminalQuickCommandEnter = "Enter'a da bas";
  static const terminalQuickCommandValidation = 'Etiket ve komut boş olamaz.';
  static const terminalPasteMultilineTitle = 'Çok satırlı yapıştırma';
  static String terminalPasteMultilineBody(int lines) =>
      'Panodaki metin $lines satır içeriyor; satır sonları komutları hemen çalıştırabilir. Yapıştırılsın mı?';
  static const terminalPasteConfirm = 'Yapıştır';
  static const terminalClipboardEmpty = 'Pano boş.';
}
