/// The four places of the app behind one bottom bar.
library;

import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../l10n/strings.dart';
import '../state/bridge_store.dart';
import 'now_screen.dart';
import 'projects_screen.dart';
import 'settings_screen.dart';
import 'terminal/terminal_screen.dart';

class HomeShell extends ConsumerStatefulWidget {
  const HomeShell({super.key});

  @override
  ConsumerState<HomeShell> createState() => _HomeShellState();
}

class _HomeShellState extends ConsumerState<HomeShell> {
  int _index = 0;

  @override
  Widget build(BuildContext context) {
    final waiting = ref.watch(bridgeStoreProvider.select((s) => s.approvals.length));
    return PopScope(
      canPop: _index == 0,
      onPopInvokedWithResult: (didPop, _) {
        if (!didPop) setState(() => _index = 0);
      },
      child: Scaffold(
        body: switch (_index) {
          0 => const NowScreen(),
          1 => const ProjectsScreen(),
          2 => const TerminalScreen(),
          _ => const SettingsScreen(),
        },
        bottomNavigationBar: NavigationBar(
          selectedIndex: _index,
          onDestinationSelected: (index) => setState(() => _index = index),
          destinations: [
            NavigationDestination(
              icon: Badge(isLabelVisible: waiting > 0, label: Text('$waiting'), child: const Icon(Icons.bolt_outlined)),
              selectedIcon: Badge(isLabelVisible: waiting > 0, label: Text('$waiting'), child: const Icon(Icons.bolt)),
              label: S.navNow,
            ),
            NavigationDestination(
              icon: const Icon(Icons.folder_outlined),
              selectedIcon: const Icon(Icons.folder),
              label: S.navProjects,
            ),
            const NavigationDestination(icon: Icon(Icons.terminal), label: S.terminalTitle),
            const NavigationDestination(
              icon: Icon(Icons.settings_outlined),
              selectedIcon: Icon(Icons.settings),
              label: S.settingsTitle,
            ),
          ],
        ),
      ),
    );
  }
}
