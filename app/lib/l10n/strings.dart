/// Every user-visible text of the app, in one place (Turkish for now).
///
/// Widgets never contain literal UI text; they read it from [S]. To add
/// languages later, move these entries into ARB files (flutter gen-l10n)
/// under the same names.
library;

import '../protocol/connection_diagnosis.dart'
    show CertainFinding, ConnectionDiagnosis, DiagnosisCause, DiagnosisStepId, PossibleCause, StepState;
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
  static String get wantsCommit =>
      _t('Değişiklikleri kaydetmek istiyor (commit)', 'Wants to save the changes (commit)');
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
  static String get wantsDeleteHelp => _t(
    'Silinen dosyalar geri gelmeyebilir. Hangileri olduğuna bak.',
    'Deleted files may be gone for good. Check which ones.',
  );
  static String get wantsSeveral => _t('Birkaç komut çalıştırmak istiyor', 'Wants to run several commands');
  static String get wantsSeveralHelp => _t(
    'Komutları sırayla çalıştırır. Hepsini okumadan onaylama.',
    'Runs them one after another. Read them all first.',
  );
  static String get wantsCommand => _t('Bir komut çalıştırmak istiyor', 'Wants to run a command');
  static String get wantsCommandHelp => _t(
    'Komut bilgisayarında senin yetkilerinle çalışır. Ne yaptığını bilmiyorsan reddet ve ajana sor.',
    'It runs on your PC with your rights. If you are not sure what it does, deny it and ask the agent.',
  );
  static String wantsEdit(String file) => file.isEmpty
      ? _t('Dosya değiştirmek istiyor', 'Wants to change a file')
      : _t('$file dosyasını değiştirmek istiyor', 'Wants to change $file');
  static String get wantsEditHelp =>
      _t('Yeşil satırlar eklenecek, kırmızı satırlar silinecek.', 'Green lines are added, red lines are removed.');
  static String wantsRead(String file) => file.isEmpty
      ? _t('Dosya okumak istiyor', 'Wants to read a file')
      : _t('$file dosyasını okumak istiyor', 'Wants to read $file');
  static String get wantsReadHelp => _t('Yalnızca bakar, bir şey değiştirmez.', 'Only looks, changes nothing.');
  static String get wantsWeb => _t('İnternete bakmak istiyor', 'Wants to look something up online');
  static String get wantsWebHelp => _t('Bir sayfayı okur ya da arama yapar.', 'Reads a page or runs a search.');
  static String wantsOther(String tool) => _t('$tool aracını kullanmak istiyor', 'Wants to use the $tool tool');
  static String get wantsOtherHelp => _t(
    'Bu aracı tanımıyorum. Ayrıntısına bakıp öyle karar ver.',
    'This tool is unknown to the app. Look at the details first.',
  );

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
  static String get voiceNothingHeard =>
      _t('Bir şey duyamadım, tekrar söyler misin?', 'I heard nothing. Please try again.');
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
  static String get noTasksInProject => _t(
    'Bu projede henüz iş yok. Aşağıya yaz ya da hazır işlerden birine dokun.',
    'No tasks here yet. Write one below or tap a ready-made one.',
  );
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
  static String get cancel => _t('Vazgeç', 'Cancel');
  static String get retry => _t('Tekrar dene', 'Try again');
  static String get retryNow => _t('Şimdi dene', 'Try now');
  static String get close => _t('Kapat', 'Close');

  // -------------------------------------------------------- connection
  static String get statusIdle => _t('Eşleşmiş köprü yok.', 'No PC paired.');
  static String get statusConnecting => _t('Bilgisayara bağlanılıyor…', 'Connecting to the PC…');
  static String get statusWaiting =>
      _t('Bilgisayara bağlı değil. Tekrar denenecek.', 'Not connected to the PC. Trying again shortly.');
  static String get statusAuthFailed =>
      _t("Köprü bu token'ı kabul etmedi. Yeniden eşleştirin.", 'The PC did not accept this token. Pair again.');
  static String get connectionHelp => _t(
    'Köprü çalışıyor mu? USB ile bağlıysanız bilgisayarda '
        '"adb reverse tcp:8765 tcp:8765" komutunu yeniden çalıştırın.',
    'Is kumanda running on the PC? If you use USB, run "adb reverse tcp:8765 tcp:8765" on the PC again.',
  );
  static String get tailscaleHint => _t(
    'Telefonda Tailscale açık mı? Tailscale uygulamasında bağlı olduğunuzu ve bilgisayardakiyle '
        'aynı hesabı kullandığınızı kontrol edin.',
    'Is Tailscale on? Check in the Tailscale app that the phone is connected and uses the same account as the PC.',
  );
  static String get tailscaleForbidden => _t(
    "Köprü bu Tailscale hesabına izin vermedi. Telefonda bilgisayardakiyle aynı hesapla giriş yapın "
        "ya da hesabı config.toml'daki [tailscale] allowed_logins listesine ekleyin.",
    'The PC did not allow this Tailscale account. Sign in on the phone with the same account as on the PC, or add the account to [tailscale] allowed_logins in config.toml.',
  );
  static String get repair => _t('Yeniden eşleştir', 'Pair again');
  static String get whyButton => _t('Neden?', 'Why?');
  static String technicalDetail(String detail) => _t('Ayrıntı: $detail', 'Detail: $detail');

  // ------------------------------------------------ connection diagnosis
  static String get diagTitle => _t('Bağlantı tanısı', 'Connection check');
  static String get diagConnectedTitle => _t('Köprüye bağlı', 'Connected to the PC');
  static String get diagConnectedBody =>
      _t('Bağlantı zincirindeki tüm adımlar çalışıyor.', 'Every step of the connection works.');
  static String get diagConnectingNote => _t('Bağlantı tekrar deneniyor…', 'Trying to connect again…');
  static String get diagIdleTitle => _t('Eşleşmiş köprü yok', 'No PC paired');
  static String get diagIdleBody => _t('Önce bir köprü ile eşleştirin.', 'Pair with a PC first.');
  static String get diagChainTitle => _t('Bağlantı zinciri', 'Connection steps');
  static String get diagStepOk => _t('tamam', 'ok');
  static String get diagStepProblem => _t('sorun', 'problem');
  static String get diagStepUnknown => _t('bilinmiyor', 'unknown');
  static String get diagCertainLabel => _t('Kesin olan:', 'What is certain:');
  static String get diagPossibleLabel => _t('Olası nedenler (sırayla):', 'Possible causes (in order):');
  static String get diagWhatToDoLabel => _t('Ne yapmalı?', 'What to do');
  static String get diagTechnicalTitle => _t('Teknik ayrıntı', 'Technical detail');
  static String get diagNoTechnicalDetail =>
      _t('Kaydedilmiş teknik hata ayrıntısı yok.', 'No technical error detail was recorded.');
  static String diagAttempt(int attempt) => _t('Deneme: $attempt', 'Attempt: $attempt');

  static String diagStepName(DiagnosisStepId id) => switch (id) {
    DiagnosisStepId.phoneInternet => _t('Telefonun interneti', "The phone's internet"),
    DiagnosisStepId.phoneTailscale => _t('Telefonda Tailscale', 'Tailscale on the phone'),
    DiagnosisStepId.computer => _t('Bilgisayar', 'PC'),
    DiagnosisStepId.bridge => _t('Köprü', 'kumanda on the PC'),
    DiagnosisStepId.accountAndToken => _t('Hesap ve token', 'Account and token'),
  };

  static String diagStepState(StepState state) => switch (state) {
    StepState.ok => diagStepOk,
    StepState.problem => diagStepProblem,
    StepState.unknown => diagStepUnknown,
  };

  static String diagCauseTitle(DiagnosisCause cause) => switch (cause) {
    DiagnosisCause.connected => diagConnectedTitle,
    DiagnosisCause.noNetwork => _t('Telefonda ağ bağlantısı yok', 'The phone has no network'),
    DiagnosisCause.tailscaleOffOnPhone => _t(
      'Telefonda Tailscale kapalı olabilir',
      'Tailscale may be off on the phone',
    ),
    DiagnosisCause.pcUnreachable => _t('Bilgisayara ulaşılamadı', 'The PC could not be reached'),
    DiagnosisCause.bridgeNotRunning => _t('Köprü çalışmıyor', 'kumanda is not running on the PC'),
    DiagnosisCause.accountRefused => _t(
      'Bu Tailscale hesabına izin verilmedi',
      'This Tailscale account is not allowed',
    ),
    DiagnosisCause.tokenChanged => _t("Token değişmiş ya da kabul edilmedi", 'The token changed or was not accepted'),
    DiagnosisCause.certificateUntrusted => _t(
      'Güvenlik sertifikası doğrulanamadı',
      'The security certificate could not be verified',
    ),
    DiagnosisCause.handshakeTimeout => _t(
      'Köprü el sıkışmaya zamanında yanıt vermedi',
      'The PC did not answer in time',
    ),
    DiagnosisCause.unknown => _t('Bağlantı hatasının nedeni kesinleşmedi', 'The cause is not certain'),
  };

  static String diagCertainFinding(CertainFinding finding, ConnectionDiagnosis diagnosis) {
    final httpStatus = diagnosis.primaryFailure?.httpStatus;
    return switch (finding) {
      CertainFinding.connected => _t('Köprüye başarıyla bağlanıldı.', 'Connected to the PC.'),
      CertainFinding.networkUnavailable => _t(
        'Telefonun işletim sistemi kullanılabilir ağ olmadığını bildirdi.',
        'The phone reports that it has no usable network.',
      ),
      CertainFinding.tailscaleNameNotResolved => _t(
        'Bilgisayarın .ts.net adı çözülemedi (DNS yanıtı alınamadı).',
        "The PC's .ts.net name was not found (no DNS answer).",
      ),
      CertainFinding.hostNameNotResolved => _t(
        'Köprü adresi çözülemedi (DNS yanıtı alınamadı).',
        "The PC's address was not found (no DNS answer).",
      ),
      CertainFinding.connectTimedOut => _t(
        'Bağlantı isteği zaman aşımına uğradı; bilgisayardan yanıt gelmedi.',
        'The connection timed out; the PC did not answer.',
      ),
      CertainFinding.nameResolvedConnectFailed => _t(
        'Adres çözüldü ancak TCP bağlantısı kurulamadı.',
        'The address was found but no TCP connection could be made.',
      ),
      CertainFinding.noRouteToPc => _t(
        'Bilgisayara giden bir ağ yolu bulunamadı.',
        'There is no network route to the PC.',
      ),
      CertainFinding.tailscaleServeBadGateway =>
        'Bilgisayardaki ağ geçidi (tailscale serve) yanıt verdi ama köprüye ulaşamadı'
            '${httpStatus == null ? '.' : ' (HTTP $httpStatus).'}',
      CertainFinding.connectionRefused => _t(
        'Bağlantı aktif olarak reddedildi (connection refused).',
        'The connection was refused.',
      ),
      CertainFinding.tailscaleAccountRejected => _t(
        'El sıkışma HTTP 403 ile reddedildi.',
        'The connection was refused with HTTP 403.',
      ),
      CertainFinding.tokenRejected => _t("Köprü bu token'ı kabul etmedi.", 'The PC did not accept this token.'),
      CertainFinding.certificateVerificationFailed => _t(
        'TLS/HTTPS sertifika doğrulaması başarısız oldu; uygulama güvenilmeyen sertifikayı kabul etmez.',
        'The TLS/HTTPS certificate could not be verified; the app does not accept untrusted certificates.',
      ),
      CertainFinding.handshakeTimedOut => _t(
        'WebSocket bağlantısı açıldı ancak initialize el sıkışması zamanında tamamlanmadı.',
        'The WebSocket opened but the initialize step did not finish in time.',
      ),
      CertainFinding.connectionClosed => _t(
        'Bağlantı el sıkışma tamamlanmadan ya da beklenmedik şekilde kapandı.',
        'The connection closed unexpectedly or before it was ready.',
      ),
      CertainFinding.localFallbackAlsoFailed => _t(
        'Yedek yerel adres de bağlantıyı reddetti; köprü yerel adreste de dinlemiyor olabilir.',
        'The local fallback address refused too; kumanda may not be listening there either.',
      ),
      CertainFinding.noFailureRecorded => _t(
        'Henüz ayrıntılı bir hata kaydı yok.',
        'No detailed error has been recorded yet.',
      ),
    };
  }

  static String diagPossibleCause(PossibleCause cause) => switch (cause) {
    PossibleCause.phoneNoNetwork => _t(
      'Telefonun interneti kapalı olabilir (uçak modu, Wi-Fi veya mobil veri yok).',
      'The phone may be offline (airplane mode, no Wi-Fi or mobile data).',
    ),
    PossibleCause.phoneTailscaleOff => _t(
      'Telefonda Tailscale kapalı ya da bağlantısı kopmuş olabilir.',
      'Tailscale may be off or disconnected on the phone.',
    ),
    PossibleCause.phoneTailscaleStalled => _t(
      'Telefondaki Tailscale bağlantısı takılmış olabilir.',
      'Tailscale on the phone may be stuck.',
    ),
    PossibleCause.networkBlocksTailscale => _t(
      'Bulunduğunuz ağ Tailscale trafiğini engelliyor olabilir (ör. kısıtlı Wi-Fi, okul/şirket ağı veya DNS engeli).',
      'Your network may block Tailscale (restricted Wi-Fi, a school or company network, or DNS blocking).',
    ),
    PossibleCause.pcOffOrAsleep => _t('Bilgisayar kapalı ya da uyku modunda olabilir.', 'The PC may be off or asleep.'),
    PossibleCause.pcTailscaleOff => _t(
      'Bilgisayarda Tailscale kapalı ya da oturumu kapanmış olabilir.',
      'Tailscale may be off or signed out on the PC.',
    ),
    PossibleCause.bridgeNotRunning => _t(
      'Bilgisayarda kumanda köprüsü çalışmıyor olabilir.',
      'kumanda may not be running on the PC.',
    ),
    PossibleCause.usbReverseMissing => _t(
      'USB ile bağlıysanız "adb reverse tcp:8765 tcp:8765" yönlendirmesi kapanmış olabilir.',
      'If you use USB, the "adb reverse tcp:8765 tcp:8765" forwarding may have ended.',
    ),
    PossibleCause.firewallOrDifferentNetwork => _t(
      'Telefon ve bilgisayar farklı ağlarda olabilir ya da güvenlik duvarı bağlantıyı engelliyor olabilir.',
      'The phone and PC may be on different networks, or a firewall may block the connection.',
    ),
    PossibleCause.wrongAddressOrDns => _t(
      'Eşleştirmedeki adres yanlış yazılmış olabilir.',
      'The address in the pairing may be wrong.',
    ),
    PossibleCause.certificateOrClock => _t(
      'Telefonun tarih/saati yanlış olabilir ya da bilgisayarın HTTPS sertifikası geçersiz/süresi dolmuş olabilir.',
      "The phone's date or time may be wrong, or the PC's HTTPS certificate may be invalid or expired.",
    ),
    PossibleCause.captivePortalOrProxy => _t(
      'Ağdaki bir oturum açma sayfası (captive portal) veya aracı sunucu HTTPS bağlantısını kesiyor olabilir.',
      'A sign-in page (captive portal) or proxy on the network may be interrupting HTTPS.',
    ),
    PossibleCause.accountNotAllowed => _t(
      "Telefonda farklı bir Tailscale hesabı açık olabilir ya da hesap config.toml içindeki allowed_logins listesinde değildir.",
      'The phone may use another Tailscale account, or the account is not in allowed_logins in config.toml.',
    ),
    PossibleCause.tokenChanged => _t(
      "Köprünün token'ı yenilenmiş veya sıfırlanmış olabilir.",
      'The token on the PC may have been renewed or reset.',
    ),
    PossibleCause.bridgeSlowOrRestarting => _t(
      'Köprü meşgul, donmuş ya da yeniden başlıyor olabilir.',
      'kumanda on the PC may be busy, frozen or restarting.',
    ),
    PossibleCause.connectionDropped => _t(
      'Bağlantı ağ değişimi veya anlık kesinti nedeniyle düşmüş olabilir.',
      'The connection may have dropped because the network changed or was interrupted.',
    ),
  };

  static String diagWhatToDo(ConnectionDiagnosis diagnosis) {
    final isTailscale = diagnosis.primaryFailure?.address.isTailscale ?? false;
    final isLoopback = diagnosis.primaryFailure?.isLoopback ?? false;
    return switch (diagnosis.cause) {
      DiagnosisCause.connected => diagConnectedBody,
      DiagnosisCause.noNetwork => _t(
        'Wi-Fi veya mobil veriyi açıp uçak modunun kapalı olduğundan emin olun, ardından Tekrar dene düğmesine dokunun.',
        'Turn on Wi-Fi or mobile data, make sure airplane mode is off, then tap Try again.',
      ),
      DiagnosisCause.tailscaleOffOnPhone => _t(
        'Telefonda Tailscale uygulamasını açıp bağlı olduğunu kontrol edin. '
            'İnternetiniz yoksa önce internet bağlantısını açın; kısıtlı bir ağdaysanız mobil veriyle deneyin.',
        'Open the Tailscale app on the phone and check that it is connected. If you are offline, connect to the internet first; on a restricted network, try mobile data.',
      ),
      DiagnosisCause.pcUnreachable =>
        isTailscale
            ? _t(
                "Bilgisayarın açık ve uyanık olduğundan, bilgisayarda Tailscale'in bağlı olduğundan emin olun. "
                    "Hâlâ olmuyorsa bulunduğunuz ağ Tailscale'i engelliyor olabilir; mobil veriyle tekrar deneyin.",
                'Make sure the PC is on and awake and Tailscale is connected there. If it still fails, your network may block Tailscale; try mobile data.',
              )
            : _t(
                'Bilgisayarın açık olduğundan ve telefonla aynı ağda bulunduğundan emin olun. '
                    'Güvenlik duvarının köprü portuna izin verdiğini kontrol edin.',
                "Make sure the PC is on and on the same network as the phone. Check that the firewall allows kumanda's port.",
              ),
      DiagnosisCause.bridgeNotRunning =>
        isLoopback
            ? _t(
                'Bilgisayarda kumanda köprüsünü başlatın. USB ile bağlıysanız bilgisayarda '
                    '"adb reverse tcp:8765 tcp:8765" komutunu tekrar çalıştırın.',
                'Start kumanda on the PC. If you use USB, run "adb reverse tcp:8765 tcp:8765" on the PC again.',
              )
            : isTailscale
            ? _t(
                'Bilgisayarda kumanda köprüsünü Tailscale ile (--tailscale) başlatın ya da çalışıp çalışmadığını kontrol edin.',
                'Start kumanda on the PC with Tailscale (--tailscale), or check whether it is running.',
              )
            : _t('Bilgisayarda kumanda köprüsünün çalıştığından emin olun.', 'Make sure kumanda is running on the PC.'),
      DiagnosisCause.accountRefused => _t(
        'Telefonda bilgisayardakiyle aynı Tailscale hesabıyla giriş yapın ya da bu hesabı '
            'bilgisayardaki config.toml dosyasının [tailscale] allowed_logins listesine ekleyin.',
        'Sign in to Tailscale on the phone with the same account as on the PC, or add this account to [tailscale] allowed_logins in config.toml on the PC.',
      ),
      DiagnosisCause.tokenChanged => _t(
        'Bilgisayarda köprünün QR kodunu (--qr) açıp "Yeniden eşleştir" ile telefonu tekrar eşleştirin.',
        'Open kumanda\'s QR code on the PC and pair the phone again with "Pair again".',
      ),
      DiagnosisCause.certificateUntrusted => _t(
        'Telefonun tarih ve saatinin doğru olduğunu kontrol edin. Bilgisayarda "tailscale serve" HTTPS '
            "sertifikasının hazır olduğundan emin olun. Kısıtlı bir Wi-Fi'daysanız oturum açma sayfasını tamamlayın "
            'ya da mobil veriyle deneyin.',
        'Check that the phone\'s date and time are right and that the "tailscale serve" HTTPS certificate is ready on the PC. On a restricted Wi-Fi, complete its sign-in page or try mobile data.',
      ),
      DiagnosisCause.handshakeTimeout => _t(
        'Birkaç saniye bekleyip Tekrar dene düğmesine dokunun. Sorun sürerse bilgisayarda köprüyü yeniden başlatın.',
        'Wait a few seconds and tap Try again. If it keeps failing, restart kumanda on the PC.',
      ),
      DiagnosisCause.unknown => _t(
        'Tekrar dene düğmesine dokunun. Sorun sürerse aşağıdaki teknik ayrıntıyı kontrol edin ve '
            'bilgisayarda köprü ile Tailscale durumuna bakın.',
        'Tap Try again. If it keeps failing, check the technical detail below, and kumanda and Tailscale on the PC.',
      ),
    };
  }

  // ----------------------------------------------------------- pairing
  static String get pairingTitle => _t('Köprüye bağlan', 'Connect to your PC');
  static String get pairingIntro => _t(
    "Bilgisayarda saatin yanındaki kumanda simgesine sağ tıklayıp 'QR göster'i seçin ve çıkan QR kodu okutun. "
        'Köprüyü terminalden çalıştırıyorsanız: python -m kumanda_bridge --qr (Tailscale ile --tailscale).',
    "On the PC, right-click the kumanda icon next to the clock, choose 'QR göster' (show QR) and scan the code. If you run the bridge from a terminal: python -m kumanda_bridge --qr (with Tailscale, --tailscale).",
  );
  static String get scanQr => _t('QR kodu okut', 'Scan the QR code');
  static String get orTypeIt => _t('ya da elle girin', 'or type it in');
  static String get addressLabel => _t('Adres', 'Address');
  static const addressHint = '127.0.0.1:8765';
  static String get addressHelper => _t(
    'USB (adb reverse): 127.0.0.1:8765 · Tailscale: https://<makine>.<tailnet>.ts.net',
    'USB (adb reverse): 127.0.0.1:8765 · Tailscale: https://<machine>.<tailnet>.ts.net',
  );
  static const tokenLabel = 'Token';
  static String get tokenHelper => _t('bridge/.data/token dosyasının içeriği', 'the content of bridge/.data/token');
  static String get showToken => _t("Token'ı göster", 'Show the token');
  static String get hideToken => _t("Token'ı gizle", 'Hide the token');
  static String get connect => _t('Bağlan', 'Connect');
  static String get invalidAddress =>
      _t('Adres geçersiz. Örnek: 127.0.0.1:8765', 'This address is not valid. Example: 127.0.0.1:8765');
  static String get invalidToken => _t(
    'Token geçersiz görünüyor: en az 32 karakter olmalı, boşluk içermemeli.',
    'This token does not look right: it must have at least 32 characters and no spaces.',
  );
  static String get notAPairingCode =>
      _t('Bu bir kumanda eşleştirme kodu değil.', 'This is not a kumanda pairing code.');
  static String get pairingSaveFailed => _t('Eşleştirme kaydedilemedi.', 'The pairing could not be saved.');

  // ----------------------------------------------------------- scanner
  static String get scannerTitle => _t('QR kodu okut', 'Scan the QR code');
  static String get scannerHint =>
      _t('Köprünün terminalindeki QR kodu çerçeveye getirin.', 'Point the camera at the QR code on the PC.');
  static String get cameraDenied => _t(
    'Kamera izni verilmedi. Ayarlardan izin verin ya da adresi elle girin.',
    'Camera permission was not given. Allow it in the settings or type the address in.',
  );
  static String cameraFailed(String detail) =>
      _t('Kamera açılamadı: $detail', 'The camera could not be opened: $detail');
  static String get torch => _t('Fener', 'Light');

  // ---------------------------------------------------------- sessions
  static String get sessionsTitle => _t('Oturumlar', 'Sessions');
  static String get activeSessions => _t('Aktif', 'Active');
  static String get finishedSessions => _t('Bitmiş', 'Finished');
  static String get noSessions =>
      _t('Henüz oturum yok.\nYeni bir oturum başlatmak için aşağıdaki düğmeye dokunun.', 'No sessions yet.');
  static String get newSession => _t('Yeni oturum', 'New session');
  static String get refresh => _t('Yenile', 'Refresh');
  static String get forgetPairing => _t('Eşleştirmeyi kaldır', 'Remove the pairing');
  static String get forgetPairingQuestion => _t(
    "Bu telefondaki köprü adresi ve token silinsin mi? Tekrar bağlanmak için QR kodu yeniden okutmanız gerekir.",
    "Delete the PC's address and token from this phone? To connect again you will have to scan the QR code.",
  );
  static String get forget => _t('Kaldır', 'Remove');
  static String pendingApprovals(int count) => _t('$count onay bekliyor', '$count waiting for approval');
  static String connectedTo(String address, String version, {bool tailscale = false}) {
    final via = tailscale ? ' (Tailscale)' : '';
    return version.isEmpty
        ? _t('Köprü: $address$via', 'PC: $address$via')
        : _t('Köprü: $address$via · sürüm $version', 'PC: $address$via · version $version');
  }

  static String sessionState(String state) => switch (state) {
    'starting' => _t('Başlıyor', 'Starting'),
    'idle' => _t('Hazır', 'Ready'),
    'running' => _t('Çalışıyor', 'Working'),
    'closed' => _t('Kapalı', 'Closed'),
    _ => _t('Bilinmiyor', 'Unknown'),
  };

  static String closeReason(String? reason) => switch (reason) {
    'client' => _t('kapatıldı', 'closed'),
    'agent_exited' => _t('agent kapandı', 'the agent ended'),
    'bridge_shutdown' => _t('köprü kapandı', 'kumanda closed on the PC'),
    'bridge_restart' => _t('köprü yeniden başladı', 'kumanda restarted on the PC'),
    'start_failed' => _t('başlatılamadı', 'could not start'),
    null => _t('kapandı', 'closed'),
    _ => reason,
  };

  static String agentName(String agent) => switch (agent) {
    'claude' => 'Claude Code',
    'gemini' => 'Gemini',
    'codex' => 'Codex',
    _ => agent,
  };

  static String agentAvailability(AgentAvailability availability) => switch (availability) {
    AgentAvailability.available => _t('Hazır', 'Ready'),
    AgentAvailability.notInstalled => _t('Kurulu değil', 'Not installed'),
    AgentAvailability.notLoggedIn => _t('Giriş yapılmamış', 'Not signed in'),
    AgentAvailability.unknown => _t('Kullanılamıyor', 'Not available'),
  };

  static String get noAgents =>
      _t('Köprü henüz agent listesini göndermedi.', 'The PC has not sent its list of agents yet.');
  static String get noAgentAvailable =>
      _t('Bu köprüde şu an kullanılabilir agent yok.', 'No agent can be used on this PC right now.');

  /// [agents] are the display names of agents with other open sessions in the folder.
  static String sharedFolderWarning(List<String> agents) {
    final names = agents.toSet().toList();
    if (language == AppLanguage.en) {
      return '${names.join(', ')} ${names.length == 1 ? 'is' : 'are'} also working in this folder and may change the same files.';
    }
    final joined = names.length == 1
        ? names.single
        : '${names.sublist(0, names.length - 1).join(', ')} ve ${names.last}';
    final noun = names.length == 1 ? "agent'ı" : "agent'ları";
    return 'Bu klasörde $joined $noun da çalışıyor, aynı dosyaları değiştirebilirler.';
  }

  static String get justNow => _t('az önce', 'just now');
  static String minutesAgo(int minutes) => _t('$minutes dk önce', '$minutes min ago');
  static String hoursAgo(int hours) => _t('$hours sa önce', '$hours h ago');
  static String daysAgo(int days) => _t('$days gün önce', '$days d ago');

  // ------------------------------------------------------- new session
  static String get newSessionTitle => _t('Yeni oturum', 'New session');
  static String get agentLabel => _t('Agent', 'Agent');
  static String get folderLabel => _t('Klasör', 'Folder');
  static String get allowedFolders => _t('İzinli klasörler', 'Allowed folders');
  static String get noAllowedRoots => _t(
    'Köprüde izinli klasör yok. Bilgisayarda bridge/config.toml dosyasındaki allowed_roots '
        'listesine bir klasör ekleyip köprüyü yeniden başlatın.',
    'There is no allowed folder on the PC. Add one to allowed_roots in config.toml on the PC and restart kumanda.',
  );
  static String get noSubfolders => _t(
    'Bu klasörde alt klasör yok. Oturumu burada başlatabilirsiniz.',
    'There are no folders in here. You can start in this one.',
  );
  static String get foldersTruncated =>
      _t('Liste uzun olduğu için kısaltıldı.', 'The list was shortened because it is long.');
  static String get upOneFolder => _t('Üst klasör', 'Up one folder');
  static String get backToRoots => _t('İzinli klasörlere dön', 'Back to the allowed folders');
  static String get startHere => _t('Bu klasörde başlat', 'Start in this folder');
  static String get pickFolderFirst =>
      _t('Önce izinli klasörlerden birini açın.', 'Open one of the allowed folders first.');
  static String get startingSession => _t('Oturum başlatılıyor…', 'Starting the session…');
  static String get foldersFailed => _t('Klasörler alınamadı.', 'The folders could not be loaded.');

  // --------------------------------------------------- session options
  static String get optionsLabel => _t('Seçenekler', 'Options');
  static String get optionsTitle => _t('Oturum seçenekleri', 'Session options');
  static String get backendLabel => _t('Çalıştıran CLI', 'Runs with');
  static const modelLabel = 'Model';
  static String get effortLabel => _t('Düşünme seviyesi (effort)', 'Thinking level (effort)');
  static String get defaultChoice => _t('Varsayılan', 'Default');
  static String get modelsFromKnownList => _t(
    "Liste köprünün bilinen listesinden; CLI'ın kendi listesi henüz alınamadı.",
    "This is kumanda's own list; the CLI's list is not available yet.",
  );
  static String get refreshModels => _t('Modelleri yenile', 'Refresh the models');
  static String get modelsRefreshFailed => _t('Model listesi yenilenemedi.', 'The model list could not be refreshed.');
  static String get startInIde => _t("Başlarken IDE'de aç", 'Open in an IDE at the start');
  static String get noIdeChoice => _t('Açma', 'Do not open');
  static String get noIdesFound => _t(
    'Köprü bu bilgisayarda VS Code, Antigravity IDE ya da Cursor bulamadı.',
    'VS Code, Antigravity IDE or Cursor was not found on this PC.',
  );
  static String get done => _t('Tamam', 'Done');
  static String effortName(String effort) => switch (effort) {
    'none' => _t('Kapalı', 'Closed'),
    'minimal' => _t('En az', 'Minimal'),
    'low' => _t('Düşük', 'Low'),
    'medium' => _t('Orta', 'Medium'),
    'high' => _t('Yüksek', 'High'),
    'xhigh' => _t('Çok yüksek', 'Very high'),
    'max' => _t('En yüksek', 'Highest'),
    'ultra' => 'Ultra',
    _ => effort,
  };
  static String ideOpenFailedAfterStart(String detail) =>
      _t("Oturum başladı ama IDE açılamadı: $detail", 'The session started, but the IDE could not be opened: $detail');

  // ----------------------------------------------------------- session
  static String get tabSession => _t('Oturum', 'Session');
  static String get tabChanges => _t('Değişiklikler', 'Changes');
  static String get openOnPc => _t("PC'de aç", 'Open on the PC');
  static String openingInIde(String ide) => _t('$ide açılıyor…', 'Opening $ide…');
  static String promptHint(String agent) => _t('$agent ne yapsın?', 'What should $agent do?');
  static String get send => _t('Gönder', 'Send');
  static String get stop => _t('Durdur', 'Stop');
  static String get closeSession => _t('Oturumu kapat', 'Close the session');
  static String get closeSessionQuestion => _t(
    'Oturum kapatılsın mı? Çalışan iş durdurulur, agent ve başlattığı tüm süreçler sonlandırılır.',
    'Close the session? Running work is stopped, and the agent and everything it started is ended.',
  );
  static String get sessionIsClosed => _t(
    'Bu oturum kapalı. Yeni bir istek için yeni oturum başlatın.',
    'This session is closed. Start a new one for another request.',
  );
  static String agentWorking(String agent) => _t('$agent çalışıyor…', '$agent is working…');
  static String get loadOlder => _t('Daha eski olayları yükle', 'Load older messages');
  static String get loadingHistory => _t('Geçmiş yükleniyor…', 'Loading the history…');
  static String get historyFailed => _t('Geçmiş alınamadı.', 'The history could not be loaded.');
  static String get emptyTimeline =>
      _t('Henüz mesaj yok. Aşağıya bir istek yazın.', 'No messages yet. Write a request below.');
  static String get you => _t('Siz', 'You');
  static String get thinking => _t('Düşünme', 'Thinking');
  static String sessionStarted(String cwd) => _t('Oturum başladı · $cwd', 'Session started · $cwd');
  static String sessionClosedNotice(String? reason) =>
      _t('Oturum kapandı (${closeReason(reason)})', 'Session closed (${closeReason(reason)})');
  static String agentErrorNotice(String message) => _t('Agent hatası: $message', 'Agent error: $message');

  static String get turnCompleted => _t('Tamamlandı', 'Finished');
  static String get turnCancelled => _t('Durduruldu', 'Stopped');
  static String get turnFailed => _t('Hata', 'Error');
  static String stopReason(String? reason) => switch (reason) {
    'max_tokens' => _t('yanıt uzunluk sınırına ulaştı', 'the answer reached its length limit'),
    'max_turn_requests' => _t('adım sınırına ulaştı', 'the step limit was reached'),
    'refusal' => _t('agent reddetti', 'the agent refused'),
    _ => '',
  };
  static String seconds(int value) => _t('$value sn', '$value s');
  static String minutesSeconds(int minutes, int seconds) => _t('$minutes dk $seconds sn', '$minutes min $seconds s');

  // ------------------------------------------------------- verification
  static String get verificationRunning => _t('Test çalışıyor…', 'The test is running…');
  static String get verificationPassed => _t('Kanıtlandı: testler geçti', 'Proven: the tests passed');
  static String verificationFailed(int? exitCode) => exitCode == null
      ? _t('Testler geçmedi', 'The tests did not pass')
      : _t('Testler geçmedi (çıkış kodu $exitCode)', 'The tests did not pass (exit code $exitCode)');
  static String get verificationTimeout => _t('Test zaman aşımına uğradı', 'The test took too long');
  static String get verificationCancelled => _t('Test iptal edildi', 'The test was cancelled');
  static String get verificationError => _t('Test çalıştırılamadı', 'The test could not be run');
  static String get verificationUnknown => _t('Test durumu: bilinmiyor', 'Test state: unknown');
  static String get verificationNoOutput => _t('Çıktı yok.', 'No output.');
  static String get noVerificationTest => _t('test yok', 'no test');
  static String get rerunVerification => _t('Testi yeniden çalıştır', 'Run the test again');

  // -------------------------------------------------------- tool calls
  static String get toolAwaitingApproval => _t('Onay bekliyor', 'Waiting for approval');
  static String get toolRunning => _t('Çalışıyor', 'Running');
  static String get toolCompleted => _t('Tamamlandı', 'Finished');
  static String get toolFailed => _t('Başarısız', 'Failed');
  static String get input => _t('Girdi', 'Input');
  static String get output => _t('Çıktı', 'Output');
  static String get subagent => _t('Alt agent', 'Subagent');
  static String note(String text) => _t('Not: $text', 'Note: $text');
  static String decision(String optionId) => switch (optionId) {
    'allow' => _t('Onaylandı', 'Approved'),
    'deny' => _t('Reddedildi', 'Denied'),
    'deny_and_stop' => _t('Reddedildi ve durduruldu', 'Denied and stopped'),
    _ => optionId,
  };
  static String decidedBy(String decidedBy) => switch (decidedBy) {
    'client' => '',
    'timeout' => _t('süre doldu', 'time ran out'),
    'cancel' => _t('durduruldu', 'stopped'),
    'session_closed' => _t('oturum kapandı', 'session closed'),
    'bridge_restart' => _t('köprü yeniden başladı', 'kumanda restarted on the PC'),
    'aborted' => _t('iptal edildi', 'cancelled'),
    'rule:bridge_files' => _t(
      'köprü ayarı yalnız bilgisayardan değiştirilir',
      "kumanda's settings can only be changed on the PC",
    ),
    _ => decidedBy,
  };
  static String moreLines(int count) => _t('… $count satır daha', '… $count more lines');
  static String get showAll => _t('Tamamını göster', 'Show all');

  // ---------------------------------------------------------- approvals
  static String get approvalNeeded => _t('Onay gerekiyor', 'Approval needed');
  static String get approve => _t('Onayla', 'Approve');
  static String get deny => _t('Reddet', 'Deny');
  static String get denyAndStop => _t('Reddet ve durdur', 'Deny and stop');
  static String get denyNoteHint =>
      _t("Not (isteğe bağlı, Reddet ile agent'a iletilir)", 'Note (optional, sent to the agent with Deny)');
  static String get expired => _t('Süre doldu', 'Time is up');
  static String timeLeft(String time) => _t('Kalan süre: $time', 'Time left: $time');
  static String answerSent(String optionId) => _t(
    '${decision(optionId)}. Köprüye iletildi, sonuç bekleniyor…',
    '${decision(optionId)}. Sent to the PC, waiting for the result…',
  );
  static String get answerNeedsConnection =>
      _t('Cevap göndermek için bilgisayara bağlı olmalısınız.', 'You must be connected to the PC to answer.');
  static String blockedPath(String path) => _t('İzin dışı yol: $path', 'Path not allowed: $path');
  static String decisionReason(String reason) => _t('Gerekçe: $reason', 'Reason: $reason');

  // ----------------------------------------------------- approval modes
  static String approvalModeName(String mode) => switch (mode) {
    'ask' => _t('Her şeyi sor', 'Ask about everything'),
    'edits' => _t('Düzenlemeleri otomatik onayla', 'Approve edits automatically'),
    'all' => _t('Hepsini otomatik onayla', 'Approve everything automatically'),
    _ => mode,
  };
  static String approvalModeHelp(String mode) => switch (mode) {
    'ask' => _t('Her onay isteği telefona gelir.', 'Every request comes to the phone.'),
    'edits' => _t(
      'Oturum klasöründeki dosya düzenlemeleri ve okumalar sorulmadan onaylanır; komutlar sorulur.',
      "Editing and reading files in the session's folder is approved without asking; commands are asked.",
    ),
    'all' => _t(
      'Her şey sorulmadan onaylanır; tehlikeli işlemler yine de sorulur.',
      'Everything is approved without asking; dangerous actions are still asked.',
    ),
    _ => '',
  };
  static String approvalDuration(String duration) => switch (duration) {
    'turn' => _t('Bu turn', 'This turn'),
    '30m' => _t('30 dk', '30 min'),
    'session' => _t('Oturum boyunca', 'For the whole session'),
    _ => duration,
  };
  static String get approvalModeTitle => _t('Onay modu', 'Approval mode');
  static String get approvalModeDurationLabel => _t('Süre', 'How long');
  static String get alwaysAskedNote => _t(
    'Her modda yine sorulanlar: oturum klasörü dışındaki yollar, gizli dosyalar (.env, .ssh, anahtarlar), '
        'toplu silme, git push --force, git reset --hard, format/diskpart, registry, kapatma, indirip çalıştırma.',
    "Always asked, in every mode: paths outside the session's folder, secret files (.env, .ssh, keys), mass deletion, git push --force, git reset --hard, format/diskpart, the registry, shutdown, download-and-run.",
  );
  static String get modeNotOffered =>
      _t('Bu agent ya da köprü ayarı bu modu sunmuyor.', "This agent or the PC's settings do not offer this mode.");
  static String get codexNoAll => _t(
    "Codex sandbox'sız çalıştığı için 'Hepsini otomatik onayla' sunulmuyor.",
    'Codex runs without a sandbox, so "Approve everything automatically" is not offered.',
  );
  static String get backToAsk => _t('Her şeyi sor', 'Ask about everything');
  static String get apply => _t('Uygula', 'Apply');
  static String modeStrip(String mode, String? duration, String? left) => [
    approvalModeName(mode),
    if (duration == 'turn') _t('bu turn', 'this turn'),
    if (duration == 'session') _t('oturum boyunca', 'for the whole session'),
    ?left,
  ].join(' · ');
  static String minutesLeft(int minutes) =>
      minutes < 1 ? _t('1 dk\'dan az kaldı', 'less than 1 min left') : _t('$minutes dk kaldı', '$minutes min left');
  static String modeChangedNotice(String mode, String? reason) => switch (reason) {
    'turn_end' => _t(
      'Turn bitti; onay modu: ${approvalModeName(mode)}',
      'The turn ended; approval mode: ${approvalModeName(mode)}',
    ),
    'expired' => _t(
      'Süre doldu; onay modu: ${approvalModeName(mode)}',
      'Time ran out; approval mode: ${approvalModeName(mode)}',
    ),
    _ => _t('Onay modu: ${approvalModeName(mode)}', 'Approval mode: ${approvalModeName(mode)}'),
  };
  static String autoDecision(String reason) => _t('Otomatik onaylandı · $reason', 'Approved automatically · $reason');
  static String get autoBadge => _t('Otomatik', 'Automatic');
  static String autoBlocked(String reason) =>
      _t('Otomatik onaylanmadı: $reason', 'Not approved automatically: $reason');
  static String moreApprovals(int count) => _t('$count onay daha bekliyor', '$count more waiting for approval');

  // ---------------------------------------------------------------- git
  static String get notARepository => _t('Bu klasör bir git deposu değil.', 'This folder is not a git repository.');
  static String get gitLoadFailed => _t('Git bilgisi alınamadı.', 'The git information could not be loaded.');
  static String uncommittedChanges(int count) =>
      _t("Commit'lenmemiş değişiklikler ($count)", 'Uncommitted changes ($count)');
  static String get noUncommittedChanges => _t("Commit'lenmemiş değişiklik yok.", 'No uncommitted changes.');
  static String get commitsTitle => _t("Commit'ler", 'Commits');
  static String get noCommits => _t("Henüz commit yok.", 'No commits yet.');
  static String get olderCommits => _t("Daha eski commit'ler", 'Older commits');
  static String fileCount(int count) => _t('$count dosya', '$count files');
  static String aheadBehind(int ahead, int behind) => [
    if (ahead > 0) _t('$ahead ileride', '$ahead ahead'),
    if (behind > 0) _t('$behind geride', '$behind behind'),
  ].join(', ');
  static String get detachedHead => _t('ayrık HEAD', 'detached HEAD');
  static String get staged => _t('hazırlanmış', 'staged');
  static String get thisSession => _t('bu oturum', 'this session');
  static String madeDuring(String agents) => _t('$agents oturumunda', 'during $agents');
  static String get statusTruncated => _t(
    'Çok fazla değişiklik var; ilk 1000 dosya gösteriliyor.',
    'There are too many changes; showing the first 1000 files.',
  );
  static String get diffTruncated =>
      _t('Diff büyük olduğu için kısaltıldı.', 'The diff was shortened because it is large.');
  static String get patchOmitted => _t(
    'Bu dosyanın içeriği diff çok büyük olduğu için gönderilmedi.',
    "This file's content was not sent because the diff is too large.",
  );
  static String get loadPatch => _t('Dosyanın diff\'ini getir', "Load this file's diff");
  static String get secretFileHidden => _t(
    'Gizli dosya (şifre ya da anahtar içerebilir); içerik telefona gönderilmez.',
    'Secret file (may hold a password or key); its content is not sent to the phone.',
  );
  static String get binaryFile => _t('İkili dosya; içerik gösterilmiyor.', 'Binary file; its content is not shown.');
  static String get noTextChanges =>
      _t('Metin değişikliği yok (yalnızca ad ya da mod değişti).', 'No text changes (only the name or mode changed).');
  static String get workingTree => _t('Çalışma ağacı', 'Working tree');
  static String renamedFrom(String path) => _t('Eski adı: $path', 'Old name: $path');
  static const mergeCommit = 'merge';
  static String changeKind(String kind) => switch (kind) {
    'modified' => _t('Değişti', 'Changed'),
    'added' => _t('Eklendi', 'Added'),
    'deleted' => _t('Silindi', 'Deleted'),
    'renamed' => _t('Taşındı', 'Moved'),
    'copied' => _t('Kopyalandı', 'Copied'),
    'typechange' => _t('Türü değişti', 'Type changed'),
    'conflicted' => _t('Çakışma', 'Conflict'),
    'untracked' => _t('Yeni (takip edilmiyor)', 'New (untracked)'),
    _ => kind,
  };

  // ------------------------------------------------------------- errors
  static String get errorNotConnected => _t('Bilgisayara bağlı değil.', 'Not connected to the PC.');
  static String get errorTimeout => _t('Bilgisayar zamanında cevap vermedi.', 'The PC did not answer in time.');
  static String get errorSessionBusy =>
      _t('Oturum meşgul: önceki istek hâlâ çalışıyor.', 'The session is busy: the previous request is still running.');
  static String get errorSessionNotFound =>
      _t('Oturum bulunamadı ya da kapalı.', 'The session was not found or is closed.');
  static String get errorPathNotAllowed =>
      _t('Bu klasör izinli klasörlerin dışında.', 'This folder is outside the allowed folders.');
  static String errorAgentStart(String detail) =>
      _t('Agent başlatılamadı: $detail', 'The agent could not be started: $detail');
  static String errorIde(String detail) => _t('IDE açılamadı: $detail', 'The IDE could not be opened: $detail');
  static String errorGeneric(String detail) => _t('Hata: $detail', 'Error: $detail');

  // ---------------------------------------- notifications & settings
  static String get settingsTitle => _t('Ayarlar', 'Settings');
  static String get appearanceSection => _t('Görünüm', 'Appearance');
  static String get themeSystem => _t('Telefonla aynı', 'Same as phone');
  static String get themeLight => _t('Açık', 'Light');
  static String get themeDark => _t('Koyu', 'Dark');
  static String get notificationsSection => _t('Bildirimler', 'Notifications');
  static String get notificationsEnabledTitle => _t('Arka plan bildirimleri', 'Background notifications');
  static String get notificationsEnabledSubtitle => _t(
    'Uygulama arka plandayken bağlantıyı açık tutar; onay isteklerini ve tur sonlarını bildirir.',
    'Keeps the connection open in the background and tells you about approvals and finished work.',
  );
  static String get turnNotificationsTitle => _t('Tur sonu ve hata bildirimleri', 'Finished work and errors');
  static String get turnNotificationsSubtitle => _t(
    'Agent işini bitirdiğinde ya da hata olduğunda düşük öncelikli bildirim göster.',
    'Show a quiet notification when an agent finishes or fails.',
  );
  static String get notificationPermissionTitle => _t('Bildirim izni', 'Notification permission');
  static String get notificationPermissionGranted => _t('İzin verildi', 'Allowed');
  static String get notificationPermissionMissing => _t(
    'Android 13+ cihazlarda bildirimler için izin gerekir.',
    'Android 13 and later need permission for notifications.',
  );
  static String get requestPermission => _t('İzin iste', 'Allow');
  static String get openSystemSettings => _t('Ayarları aç', 'Open settings');
  static String get batteryOptimizationTitle => _t('Pil optimizasyonu', 'Battery optimization');
  static String get batteryOptimizationExempt => _t('Kısıtlama yok (muaf)', 'Not restricted');
  static String get batteryOptimizationRestricted => _t(
    'Arka plan bağlantısının kesilmemesi için uygulamayı pil optimizasyonundan muaf tutun.',
    'Exempt the app from battery optimization so the background connection is not cut.',
  );
  static String get openBatterySettings => _t('Pil ayarlarını aç', 'Open battery settings');

  static String get notifServiceConnected => _t('Kumanda bağlı', 'kumanda connected');
  static String get notifServiceListening => _t('Arka planda dinleniyor', 'Listening in the background');
  static String get notifServiceDisconnected => _t('Bağlantı yok', 'No connection');
  static String get notifServiceReconnecting => _t('Yeniden bağlanılıyor…', 'Reconnecting…');
  static String get notifServiceAuthFailed =>
      _t('Token reddedildi; yeniden eşleştirin.', 'The token was refused; pair again.');
  static String get notifStop => _t('Durdur', 'Stop');

  static String get notifSecretFile => _t('gizli dosya', 'secret file');
  static String get notifRedacted => _t('[GİZLİ]', '[HIDDEN]');
  static String get notifLockscreenApproval => _t('Onay bekliyor', 'Waiting for approval');
  static String get notifLockscreenTurn => _t('Tur bildirimi', 'Work update');
  static String get notifLockscreenVerification => _t('Test bildirimi', 'Test update');
  static String get notifReviewInApp => _t('Uygulamada incele', 'Look in the app');
  static String get notifTurnCompleted => _t('Tur tamamlandı', 'Work finished');
  static String get notifTurnFailed => _t('Tur hata ile bitti', 'Work ended with an error');
  static String get notifAgentError => _t('Agent hatası', 'Agent error');
  static String notifVerificationFailed(int? exitCode) => verificationFailed(exitCode);
  static String get notifVerificationTimeout => verificationTimeout;
  static String get notifVerificationError => verificationError;

  // -------------------------------------------------------------- files
  static String get filesTitle => _t('Dosyalar', 'Files');
  static String get filesWriteDisabledNote => _t(
    'Dosya değiştirme kapalı; yalnızca bilgisayardan açılabilir.',
    'Changing files is off; it can only be turned on at the PC.',
  );
  static String get filesTruncated =>
      _t('Liste uzun olduğu için kısaltıldı (ilk 2000 öğe).', 'The list was shortened (first 2000 items).');
  static String get emptyFolder => _t('Bu klasör boş.', 'This folder is empty.');
  static String get newFile => _t('Yeni dosya', 'New file');
  static String get newFolder => _t('Yeni klasör', 'New folder');
  static String get fileNameLabel => _t('Dosya adı', 'File name');
  static String get folderNameLabel => _t('Klasör adı', 'Folder name');
  static String get create => _t('Oluştur', 'Create');
  static String get save => _t('Kaydet', 'Save');
  static String get saved => _t('Kaydedildi.', 'Saved.');
  static String get delete => _t('Sil', 'Delete');
  static String get download => _t('İndir', 'Download');
  static String get upload => _t('Yükle', 'Upload');
  static String get hiddenEntry => _t('gizli', 'hidden');
  static String get linkEntry => _t('bağlantı', 'link');
  static String get fileReadOnlyNote => _t(
    'Bu dosya doğrudan düzenlenemiyor; salt okunur açıldı.',
    'This file cannot be edited directly; it was opened read-only.',
  );
  static String get fileMixedEolNote => _t(
    'Bu dosyada karışık satır sonları (LF ve CRLF) var. Düzenlemek için birini seçin.',
    'This file has mixed line endings (LF and CRLF). Pick one to edit it.',
  );
  static String get chooseEol => _t('Satır sonu seç', 'Pick the line ending');
  static String get chooseEolTitle => _t('Satır sonu seçin', 'Pick the line ending');
  static String get chooseEolBody => _t(
    'Kaydederken tüm satır sonları seçtiğiniz biçime çevrilir.',
    'All line endings are changed to the one you pick when saving.',
  );
  static const eolLf = 'LF';
  static const eolCrlf = 'CRLF';
  static String get unsavedChangesTitle => _t('Kaydedilmemiş değişiklikler', 'Unsaved changes');
  static String get unsavedChangesBody =>
      _t('Çıkarsanız yaptığınız değişiklikler kaybolacak.', 'If you leave, your changes are lost.');
  static String get discardChanges => _t('Değişiklikleri at', 'Discard the changes');
  static String get deleteFileTitle => _t('Dosyayı sil', 'Delete the file');
  static String get deleteFolderTitle => _t('Klasörü sil', 'Delete the folder');
  static String deleteFileQuestion(String name) => _t(
    '"$name" dosyası bilgisayarda Geri Dönüşüm Kutusu\'na gönderilsin mi?',
    'Send the file "$name" to the PC\'s Recycle Bin?',
  );
  static String deleteFolderQuestion(String name, int? items) => items == null
      ? _t(
          '"$name" klasörü bilgisayarda Geri Dönüşüm Kutusu\'na gönderilsin mi?',
          'Send the folder "$name" to the PC\'s Recycle Bin?',
        )
      : _t(
          '"$name" klasörü ($items öğe) bilgisayarda Geri Dönüşüm Kutusu\'na gönderilsin mi?',
          'Send the folder "$name" ($items items) to the PC\'s Recycle Bin?',
        );
  static String get deleteFolderTooManyItems => _t(
    "Bu klasörde 2000'den fazla öğe var; buradan silinemez.",
    'This folder has more than 2000 items; it cannot be deleted from here.',
  );
  static String get deletedToRecycleBin => _t("Geri Dönüşüm Kutusu'na gönderildi.", 'Sent to the Recycle Bin.');
  static String get fileConflictTitle => _t('Bu dosya bilgisayarda değişti', 'This file changed on the PC');
  static String get fileUploadExistsTitle =>
      _t('Bu adda bir dosya zaten var', 'There is already a file with this name');
  static String fileConflictBody({String? size, String? modifiedAt}) {
    final info = [?size, ?modifiedAt].join(' · ');
    return info.isEmpty
        ? _t(
            'Bilgisayardaki dosya siz düzenlerken değişti. Ne yapmak istersiniz?',
            'The file changed on the PC while you were editing. What would you like to do?',
          )
        : _t(
            'Bilgisayardaki dosya siz düzenlerken değişti ($info). Ne yapmak istersiniz?',
            'The file changed on the PC while you were editing ($info). What would you like to do?',
          );
  }

  static String fileUploadExistsBody({String? size, String? modifiedAt}) {
    final info = [?size, ?modifiedAt].join(' · ');
    return info.isEmpty
        ? _t(
            'Bilgisayarda bu adda bir dosya zaten var. Ne yapmak istersiniz?',
            'There is already a file with this name on the PC. What would you like to do?',
          )
        : _t(
            'Bilgisayarda bu adda bir dosya zaten var ($info). Ne yapmak istersiniz?',
            'There is already a file with this name on the PC ($info). What would you like to do?',
          );
  }

  static String get conflictOpenRemote => _t('Bilgisayardakini aç', 'Open the one on the PC');
  static String get conflictWriteMine => _t('Benimkini yaz', 'Write mine');
  static String get encodingErrorTitle => _t('Karakter kodlaması hatası', 'Character encoding problem');
  static String encodingErrorBody(String encoding) => _t(
    'Yazdığınız karakterlerden bazıları $encoding kodlamasıyla kaydedilemiyor. '
        'UTF-8 olarak kaydedilsin mi?',
    'Some of the characters cannot be saved in $encoding. Save as UTF-8?',
  );
  static String get saveAsUtf8 => _t('UTF-8 ile kaydet', 'Save as UTF-8');
  static String get fileSearchTitle => _t('Dosya ara', 'Search files');
  static String get searchHint => _t('Aranacak metin', 'Text to find');
  static String get searchInName => _t('Ad', 'Name');
  static String get searchInContent => _t('İçerik', 'Content');
  static String get searchCaseSensitive => _t('Büyük/küçük harf duyarlı', 'Match case');
  static String get searchAction => _t('Ara', 'Search');
  static String get searchPromptEmpty =>
      _t('Aramak için 1–200 karakter arası bir metin girin.', 'Enter 1–200 characters to search.');
  static String get searchNoMatches => _t('Eşleşme bulunamadı.', 'No matches.');
  static String get searchTruncated =>
      _t('Arama sınırı nedeniyle sonuçlar kısaltıldı.', 'The results were cut at the search limit.');
  static String searchTruncatedWithReason(String reason) => switch (reason) {
    'max_matches' => _t(
      'Çok fazla sonuç var; yalnızca ilk 200 tanesi gösteriliyor.',
      'There are too many results; showing the first 200.',
    ),
    'max_files' => _t(
      'Klasör çok büyük; yalnızca bir kısmı arandı.',
      'The folder is very large; only part of it was searched.',
    ),
    'timeout' => _t('Arama uzun sürdüğü için yarıda kesildi.', 'The search took too long and was cut short.'),
    'cancelled' => _t('Arama iptal edildi.', 'The search was cancelled.'),
    _ => _t(
      'Arama sınırı nedeniyle sonuçlar kısaltıldı ($reason).',
      'The results were cut at the search limit ($reason).',
    ),
  };
  static String get searchOpenFolderFirst =>
      _t('Arama yapmak için önce bir klasör açın.', 'Open a folder first to search.');
  static String searchLine(int line) => _t('Satır $line', 'Line $line');
  static String get downloadingTitle => _t('İndiriliyor', 'Downloading');
  static String get uploadingTitle => _t('Yükleniyor', 'Uploading');
  static String get downloadRestarting =>
      _t('Dosya indirilirken değişti, baştan başlanıyor…', 'The file changed while downloading; starting over…');
  static String downloadCompleted(String name) => _t('İndirildi: $name', 'Downloaded: $name');
  static String uploadCompleted(String name) => _t('Yüklendi: $name', 'Uploaded: $name');
  static String get transferCancelled => _t('Aktarım iptal edildi.', 'The transfer was cancelled.');
  static String get transferFailedRestartLimit => _t(
    'Dosya indirme sırasında sürekli değiştiği için indirilemedi.',
    'The file kept changing and could not be downloaded.',
  );
  static String get transferSizeChanged => _t(
    'Dosya yükleme sırasında değiştiği için aktarım iptal edildi.',
    'The transfer was cancelled because the file changed while uploading.',
  );
  static String get transferUnexpectedEof =>
      _t('Aktarım beklenmedik şekilde erken bitti.', 'The transfer ended too early.');
  static String get fileTransferUnsupported => _t(
    'Dosya indir/yükle yalnızca Android cihazlarda desteklenir.',
    'Downloading and uploading only work on Android.',
  );
  static String get fileTransferFailed => _t('Dosya aktarımı başarısız oldu.', 'The file transfer failed.');
  static String get fileTooLargeOfferDownload => _t(
    'Bu dosya düzenleyici için çok büyük. İndirerek açabilirsiniz.',
    'This file is too large for the editor. You can download it instead.',
  );
  static String get fileNotTextOfferDownload => _t(
    'Bu bir metin dosyası değil (ikili dosya). İndirerek açabilirsiniz.',
    'This is not a text file. You can download it instead.',
  );
  static String get fileNameEmpty => _t('Bir ad girin.', 'Enter a name.');
  static String get fileNameTooLong =>
      _t('Ad en fazla 255 karakter olabilir.', 'A name can have at most 255 characters.');
  static String get fileNameInvalidChars =>
      _t('Ad şu karakterleri içeremez: \\ / : < > " | ? *', 'A name cannot contain: \\ / : < > " | ? *');
  static String get fileNameControlChars =>
      _t('Ad kontrol karakteri içeremez.', 'A name cannot contain control characters.');
  static String get fileNameDotOrSpace => _t(
    'Ad nokta veya boşlukla bitemez; "." ve ".." olamaz.',
    'A name cannot end with a dot or space, and cannot be "." or "..".',
  );
  static String get errorFeatureSwitchedOff =>
      _t('Bu işlem kapalı; yalnızca bilgisayardan açılabilir.', 'This is off; it can only be turned on at the PC.');
  static String get errorFeatureInsecure => _t(
    'Bu işlem yalnızca güvenli bağlantıda (Tailscale HTTPS veya USB) kullanılabilir.',
    'This only works over a secure connection (Tailscale HTTPS or USB).',
  );
  static String get errorFeatureElevated => _t(
    'Köprü yönetici olarak çalıştığı için bu işlem kapalı.',
    'This is off because kumanda runs as administrator on the PC.',
  );
  static String get errorFileNotFound => _t('Dosya veya klasör bulunamadı.', 'The file or folder was not found.');
  static String get errorFileExists =>
      _t('Bu adda bir dosya veya klasör zaten var.', 'There is already a file or folder with this name.');
  static String get errorFileGone =>
      _t('Dosya bilgisayardan silinmiş veya taşınmış.', 'The file was deleted or moved on the PC.');
  static String get errorFileInUse => _t(
    'Dosya bilgisayarda başka bir program tarafından kullanılıyor.',
    'Another program on the PC is using the file.',
  );
  static String get errorFileReadOnly => _t('Dosya salt okunur.', 'The file is read-only.');
  static String get errorFileAccessDenied => _t('Erişim reddedildi.', 'Access denied.');
  static String get errorDiskFull =>
      _t('Bilgisayarda yeterli disk alanı yok.', 'There is not enough disk space on the PC.');
  static String get errorFileEncoding =>
      _t('Metin seçili karakter kodlamasıyla kaydedilemiyor.', 'The text cannot be saved in the chosen encoding.');
  static String get errorNoRecycleBin => _t(
    'Geri Dönüşüm Kutusu bunu alamıyor (kutu kapalı, öğe büyük veya yolu çok uzun); kalıcı silinmemesi için işlem durduruldu.',
    'The Recycle Bin cannot take this (it is off, the item is too large or its path too long); stopped so nothing is deleted for good.',
  );
  static String get errorNotInBin => _t(
    'Öğe silindi ama Geri Dönüşüm Kutusu\'nda bulunamadı; kalıcı silinmiş olabilir.',
    'The item was deleted but is not in the Recycle Bin; it may be gone for good.',
  );
  static String get errorBadOffset => _t('Aktarım sırası uyuşmadı.', 'The parts of the transfer did not line up.');
  static String get errorBadHash => _t(
    'Yüklenen dosyanın doğrulama özeti (SHA-256) uyuşmadı.',
    'The checksum (SHA-256) of the uploaded file did not match.',
  );
  static String get errorFileBusy =>
      _t('Köprü meşgul; biraz sonra tekrar deneyin.', 'The PC is busy; try again in a moment.');
  static String get errorFileIo => _t('Dosya işlemi başarısız oldu.', 'The file operation failed.');
  static String errorFileTooLarge(String size, String max) =>
      _t('Dosya çok büyük ($size / en fazla $max).', 'The file is too large ($size / at most $max).');
  static String blockedReason(String reason) => switch (reason) {
    'secret_file' => _t('Gizli dosya (.env, anahtar, kimlik bilgisi)', 'Secret file (.env, key, credentials)'),
    'git_internals' => _t('Git iç dosyası (.git)', 'Internal git file (.git)'),
    'outside' => _t('İzinli klasörlerin dışına çıkan bağlantı', 'A link that leads outside the allowed folders'),
    'temp' => _t('Geçici klasör (TEMP)', 'Temporary folder (TEMP)'),
    'bridge_files' => _t(
      'Köprü veya yapılandırma dosyası (korumalı)',
      "kumanda's own or configuration file (protected)",
    ),
    'hard_link' => _t(
      'Sert bağlantı korumalı ya da dış bir dosyayı gösteriyor',
      'A hard link to a protected or outside file',
    ),
    _ => _t('Erişim engellendi ($reason)', 'Access blocked ($reason)'),
  };

  // ----------------------------------------------------------- terminal
  static const terminalTitle = 'Terminal';
  static String get terminalNeedsAndroid11 => _t('Terminal için Android 11 gerekir', 'The terminal needs Android 11');
  static String get terminalWarningTitle => _t('Terminal yetki uyarısı', 'What the terminal can do');
  static String get terminalWarningText => _t(
    'Terminal klasör sınırı tanımaz. İzinli klasörler yalnızca başlangıç yerini belirler; '
        'buradaki komutlar bilgisayarda sizin yapabildiğiniz her şeyi yapabilir: her dosyayı okur, '
        'siler, program kurar. Bilgisayar kilitliyken de çalışır.',
    'The terminal knows no folder limits. The allowed folders only decide where it starts; commands here can do anything you can do on the PC: read and delete any file, install programs. It works even while the PC is locked.',
  );
  static String get terminalBiometricNotice => _t(
    'Parmak izini telefonunuz denetler; köprü yalnızca telefonun terminal anahtarını bildiğini görür.',
    'Your phone checks the fingerprint; the PC only sees that the phone knows its terminal key.',
  );
  static String get terminalWarningAccept => _t('Anladım, devam et', 'I understand, continue');
  static String get terminalOutputSkipped => _t('… çıktı atlandı', '… output skipped');
  static String get terminalFeatureOffTitle => _t('Terminal bilgisayarda kapalı', 'The terminal is off on the PC');
  static String get terminalFeatureOffBody => _t(
    'Açmak için bilgisayarda sistem tepsisi menüsünden "Telefondan terminal" seçeneğini '
        'açın ya da şu komutu çalıştırın:',
    'To turn it on, choose "Telefondan terminal" in kumanda\'s tray menu on the PC, or run this command:',
  );
  static const terminalFeatureOffCommand = 'python -m kumanda_bridge switch terminal on';
  static String get terminalNotPairedTitle => _t('Terminal eşleştirilmemiş', 'The terminal is not paired');
  static String get terminalNotPairedBody => _t(
    'Bilgisayarda terminal QR kodunu açıp ("Telefondan terminal" veya '
        'python -m kumanda_bridge switch terminal on) okutun.',
    'Open the terminal QR code on the PC ("Telefondan terminal", or python -m kumanda_bridge switch terminal on) and scan it.',
  );
  static String get terminalKeyInvalidated => _t(
    'Terminal anahtarı geçersiz oldu (biyometrik kayıt veya ekran kilidi değişmiş olabilir). '
        'Lütfen terminali yeniden eşleştirin.',
    'The terminal key is no longer valid (a fingerprint or the screen lock may have changed). Pair the terminal again.',
  );
  static String get terminalNoScreenLock => _t(
    'Terminal anahtarını korumak için telefonda parmak izi veya ekran kilidi (PIN/desen/şifre) ayarlı olmalı.',
    'To protect the terminal key, the phone needs a fingerprint or screen lock (PIN, pattern or password).',
  );
  static String get terminalAuthCancelled => _t('Kimlik doğrulama iptal edildi.', 'The check was cancelled.');
  static String get terminalAuthBusy => _t('Kimlik doğrulama zaten açık.', 'The check is already open.');
  static String get terminalKeyError => _t('Terminal anahtarı kullanılamadı.', 'The terminal key could not be used.');
  static String get terminalScanQrTitle => _t('Terminal QR kodu', 'Terminal QR code');
  static String get terminalScanQrHint => _t(
    'Bilgisayarda gösterilen terminal QR kodunu çerçeveye getirin.',
    'Point the camera at the terminal QR code on the PC.',
  );
  static String get terminalInvalidQrCode =>
      _t('Bu bir kumanda terminal anahtarı kodu değil.', 'This is not a kumanda terminal key.');
  static String get terminalKeyLabel => _t('Terminal anahtarı', 'Terminal key');
  static const terminalKeyHelper = 'kumanda-terminal:1:...';
  static String get terminalShowKey => _t('Anahtarı göster', 'Show the key');
  static String get terminalHideKey => _t('Anahtarı gizle', 'Hide the key');
  static String get terminalSaveKey => _t('Anahtarı kaydet', 'Save the key');
  static String get terminalRepairKey => _t('Terminal anahtarını yeniden eşleştir', 'Pair the terminal key again');
  static String get terminalDeleteKey => _t('Terminal anahtarını sil', 'Delete the terminal key');
  static String get terminalDeleteKeyQuestion => _t(
    'Bu telefondaki terminal anahtarı silinsin mi? Tekrar kullanmak için bilgisayardaki terminal QR kodunu yeniden okutmanız gerekir.',
    'Delete the terminal key from this phone? To use it again you will have to scan the terminal QR code on the PC.',
  );
  static String get terminalPromptTitle => _t('Terminali aç', 'Open the terminal');
  static String get terminalPromptSubtitle =>
      _t('Terminal kilidini açmak için doğrulayın', 'Confirm it is you to unlock the terminal');
  static String get terminalUnlock => _t('Kilidi aç', 'Unlock');
  static String get terminalUnlocking => _t('Doğrulanıyor…', 'Checking…');
  static String get terminalLockTitle => _t('Terminal kilitli', 'Terminal locked');
  static String get terminalLockUnlockRequired => _t(
    'Devam etmek için parmak izi veya ekran kilidiyle doğrulayın.',
    'Confirm with your fingerprint or screen lock to continue.',
  );
  static String get terminalLockIdle => _t(
    'Uzun süre kullanılmadığı için kilitlendi. Tekrar doğrulayın.',
    'Locked because it was not used for a while. Confirm again.',
  );
  static String get terminalLockBackground => _t(
    'Uygulama 60 saniyeden fazla arka planda kaldığı için kilitlendi.',
    'Locked because the app was in the background for more than 60 seconds.',
  );
  static String get terminalLockScreenOff =>
      _t('Ekran kapandığı için kilitlendi.', 'Locked because the screen went off.');
  static String get terminalLockSwitchedOff =>
      _t('Terminal bilgisayardan kapatıldı.', 'The terminal was turned off on the PC.');
  static String get terminalLockTokenRotated => _t(
    "Köprü token'ı yenilendiği için terminal kapatıldı; yeniden eşleştirin.",
    'The terminal was closed because the token was renewed; pair again.',
  );
  static String get terminalLockTooManyAttempts => _t(
    'Çok fazla hatalı deneme: 10 dakika sonra tekrar deneyin.',
    'Too many wrong attempts: try again in 10 minutes.',
  );
  static String get terminalLockBadProof => _t(
    'Terminal kilidi açılamadı. Anahtarı yeniden eşleştirmeniz gerekebilir.',
    'The terminal could not be unlocked. You may need to pair the key again.',
  );
  static String get terminalErrorStart => _t('Terminal başlatılamadı.', 'The terminal could not be started.');
  static String get terminalErrorMaxTabs => _t(
    'En fazla sekme sayısına ulaşıldı; önce bir sekmeyi kapatın.',
    'You have reached the most tabs allowed; close one first.',
  );
  static String get terminalErrorInputFull => _t(
    'Program girdiyi okumuyor; biraz sonra tekrar deneyin.',
    'The program is not reading input; try again in a moment.',
  );
  static String get terminalErrorNotFound =>
      _t('Terminal sekmesi bulunamadı veya kapandı.', 'The terminal tab was not found or has closed.');
  static String get terminalNewTab => _t('Yeni sekme', 'New tab');
  static String get terminalNoTabs => _t('Açık terminal sekmesi yok.', 'No terminal tab is open.');
  static String get terminalCloseTabTitle => _t('Sekmeyi kapat', 'Close the tab');
  static String get terminalCloseTabQuestion => _t(
    'Bu terminal sekmesi ve içinde çalışan süreçler sonlandırılsın mı?',
    'End this terminal tab and everything running in it?',
  );
  static String get terminalTabExited => _t('Kabuk kapandı', 'The shell closed');
  static String terminalTabExitedCode(int code) =>
      _t('Kabuk kapandı (çıkış kodu: $code)', 'The shell closed (exit code: $code)');
  static String get terminalPickFolderTitle => _t('Başlangıç klasörü seç', 'Pick the starting folder');
  static String get terminalPickFolderNote => _t(
    'Seçtiğiniz klasör yalnızca terminalin başlangıç yeridir; komutlar klasör sınırı tanımaz.',
    'The folder is only where the terminal starts; commands know no folder limits.',
  );
  static String get terminalOpenHere => _t('Bu klasörde aç', 'Open in this folder');
  static const terminalKeyEsc = 'Esc';
  static const terminalKeyTab = 'Tab';
  static const terminalKeyCtrl = 'Ctrl';
  static const terminalKeyCtrlC = 'Ctrl+C';
  static String get terminalKeyPaste => _t('Yapıştır', 'Paste');
  static String get terminalKeyUp => _t('Yukarı ok', 'Up arrow');
  static String get terminalKeyDown => _t('Aşağı ok', 'Down arrow');
  static String get terminalKeyLeft => _t('Sol ok', 'Left arrow');
  static String get terminalKeyRight => _t('Sağ ok', 'Right arrow');
  static String get terminalQuickCommands => _t('Hızlı komutlar', 'Quick commands');
  static String get terminalNoQuickCommands => _t('Henüz hızlı komut eklenmedi.', 'No quick commands yet.');
  static String get terminalAddQuickCommand => _t('Komut ekle', 'Add a command');
  static String get terminalEditQuickCommand => _t('Komutu düzenle', 'Edit the command');
  static String get terminalQuickCommandLabel => _t('Etiket', 'Label');
  static String get terminalQuickCommandText => _t('Komut', 'Command');
  static String get terminalQuickCommandEnter => _t("Enter'a da bas", 'Press Enter too');
  static String get terminalQuickCommandValidation =>
      _t('Etiket ve komut boş olamaz.', 'The label and command cannot be empty.');
  static String get terminalPasteMultilineTitle => _t('Çok satırlı yapıştırma', 'Pasting several lines');
  static String terminalPasteMultilineBody(int lines) => _t(
    'Panodaki metin $lines satır içeriyor; satır sonları komutları hemen çalıştırabilir. Yapıştırılsın mı?',
    'The clipboard text has $lines lines; line breaks can run commands right away. Paste it?',
  );
  static String get terminalPasteConfirm => _t('Yapıştır', 'Paste');
  static String get terminalClipboardEmpty => _t('Pano boş.', 'The clipboard is empty.');
}
