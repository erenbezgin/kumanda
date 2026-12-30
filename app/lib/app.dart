/// The app shell: theme, and pairing vs. sessions as home.
library;

import 'dart:async';

import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

import 'l10n/strings.dart';
import 'notifications/notification_platform.dart';
import 'state/app_settings.dart';
import 'state/bridge_store.dart';
import 'state/providers.dart';
import 'state/terminal_controller.dart';
import 'ui/guide_screen.dart';
import 'ui/home_shell.dart';
import 'ui/pairing_screen.dart';
import 'ui/session_screen.dart';
import 'ui/theme.dart';

class KumandaApp extends ConsumerStatefulWidget {
  const KumandaApp({super.key});

  @override
  ConsumerState<KumandaApp> createState() => _KumandaAppState();
}

class _KumandaAppState extends ConsumerState<KumandaApp> {
  final _navigatorKey = GlobalKey<NavigatorState>();
  late final AppLifecycleListener _lifecycle;
  StreamSubscription<NotificationTapTarget>? _tapSubscription;

  @override
  void initState() {
    super.initState();
    ref.read(bridgeStoreProvider); // starts following the saved pairing
    final notifications = ref.read(notificationControllerProvider);
    _tapSubscription = notifications.navigationTargets.listen(_openNotificationTarget);
    WidgetsBinding.instance.addPostFrameCallback((_) async {
      final initial = await notifications.takeInitialLaunchTarget();
      if (initial != null && mounted) _openNotificationTarget(initial);
    });
    // Android drops sockets of apps in the background; reconnect right away on return.
    _lifecycle = AppLifecycleListener(
      onResume: () {
        notifications.setForeground(true);
        ref.read(bridgeClientProvider).retryNow();
        ref.read(terminalControllerProvider.notifier).onAppResumed();
      },
      onPause: () {
        notifications.setForeground(false);
        ref.read(terminalControllerProvider.notifier).onAppPaused();
      },
      onHide: () {
        notifications.setForeground(false);
        ref.read(terminalControllerProvider.notifier).onAppPaused();
      },
    );
  }

  void _openNotificationTarget(NotificationTapTarget target) {
    if (!mounted || ref.read(pairingProvider).value == null) return;
    final navigator = _navigatorKey.currentState;
    if (navigator == null) return;
    navigator.popUntil((route) => route.isFirst);
    unawaited(
      navigator.push(
        MaterialPageRoute<void>(
          builder: (_) => SessionScreen(sessionId: target.sessionId, initialPermissionId: target.permissionId),
        ),
      ),
    );
  }

  @override
  void dispose() {
    unawaited(_tapSubscription?.cancel());
    _lifecycle.dispose();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) {
    final pairing = ref.watch(pairingProvider);
    final settings = ref.watch(appSettingsProvider).value;
    final themeMode = settings?.themeMode ?? ThemeMode.system;
    S.language =
        settings?.language ??
        (WidgetsBinding.instance.platformDispatcher.locale.languageCode == 'tr' ? AppLanguage.tr : AppLanguage.en);
    return MaterialApp(
      navigatorKey: _navigatorKey,
      title: S.appTitle,
      debugShowCheckedModeBanner: false,
      theme: buildTheme(Brightness.light),
      darkTheme: buildTheme(Brightness.dark),
      themeMode: themeMode,
      // Texts are read while building, so a new language builds the screens again.
      home: KeyedSubtree(
        key: ValueKey(S.language),
        child: switch (pairing) {
          _ when settings == null => const Scaffold(body: Center(child: CircularProgressIndicator())),
          _ when !settings.guideSeen => const GuideScreen(),
          AsyncData(value: null) || AsyncError() => const PairingScreen(),
          AsyncData() => const HomeShell(),
          _ => const Scaffold(body: Center(child: CircularProgressIndicator())),
        },
      ),
    );
  }
}
