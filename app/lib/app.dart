/// The app shell: dark Material 3 theme, and pairing vs. sessions as home.
library;

import 'dart:async';

import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

import 'l10n/strings.dart';
import 'notifications/notification_platform.dart';
import 'state/bridge_store.dart';
import 'state/providers.dart';
import 'state/terminal_controller.dart';
import 'ui/pairing_screen.dart';
import 'ui/session_screen.dart';
import 'ui/sessions_screen.dart';

ThemeData buildTheme() {
  final scheme = ColorScheme.fromSeed(seedColor: const Color(0xFF3D7BF7), brightness: Brightness.dark);
  return ThemeData(
    colorScheme: scheme,
    useMaterial3: true,
    inputDecorationTheme: const InputDecorationTheme(border: OutlineInputBorder()),
    snackBarTheme: const SnackBarThemeData(behavior: SnackBarBehavior.floating),
  );
}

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
    final theme = buildTheme();
    return MaterialApp(
      navigatorKey: _navigatorKey,
      title: S.appTitle,
      debugShowCheckedModeBanner: false,
      theme: theme,
      darkTheme: theme,
      themeMode: ThemeMode.dark,
      home: switch (pairing) {
        AsyncData(value: null) || AsyncError() => const PairingScreen(),
        AsyncData() => const SessionsScreen(),
        _ => const Scaffold(body: Center(child: CircularProgressIndicator())),
      },
    );
  }
}
