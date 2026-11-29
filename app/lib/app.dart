/// The app shell: dark Material 3 theme, and pairing vs. sessions as home.
library;

import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

import 'l10n/strings.dart';
import 'state/bridge_store.dart';
import 'state/providers.dart';
import 'ui/pairing_screen.dart';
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
  late final AppLifecycleListener _lifecycle;

  @override
  void initState() {
    super.initState();
    ref.read(bridgeStoreProvider); // starts following the saved pairing
    // Android drops sockets of apps in the background; reconnect right away on return.
    _lifecycle = AppLifecycleListener(onResume: () => ref.read(bridgeClientProvider).retryNow());
  }

  @override
  void dispose() {
    _lifecycle.dispose();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) {
    final pairing = ref.watch(pairingProvider);
    final theme = buildTheme();
    return MaterialApp(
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
