import 'dart:async';
import 'dart:convert';

import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:kumanda/l10n/strings.dart';
import 'package:kumanda/protocol/bridge_client.dart';
import 'package:kumanda/protocol/terminal_models.dart';
import 'package:kumanda/state/bridge_store.dart';
import 'package:kumanda/state/pairing_storage.dart';
import 'package:kumanda/state/providers.dart';
import 'package:kumanda/state/terminal_controller.dart';
import 'package:kumanda/state/terminal_settings.dart';
import 'package:kumanda/ui/home_shell.dart';
import 'package:kumanda/ui/terminal/terminal_screen.dart';
import 'package:xterm/xterm.dart';

import '../support/fake_bridge.dart';
import '../support/fake_terminal_key.dart';

Future<void> _pumpTicks(WidgetTester tester, [int count = 8]) async {
  for (var i = 0; i < count; i++) {
    await tester.pump(const Duration(milliseconds: 10));
  }
}

void main() {
  late FakeBridge bridge;
  late BridgeClient client;
  late FakeTerminalKeyPlatform fakeKey;
  late MemoryTerminalSettingsStorage settingsStorage;

  setUp(() {
    bridge = FakeBridge();
    client = BridgeClient(connector: bridge.connect, backoff: const [Duration.zero]);
    fakeKey = FakeTerminalKeyPlatform();
    settingsStorage = MemoryTerminalSettingsStorage();
  });

  tearDown(() => fakeKey.dispose());

  /// The open connection keeps a timer, so it is closed before the test ends.
  void terminalTest(String name, WidgetTesterCallback body) => testWidgets(name, (tester) async {
    await body(tester);
    await tester.pumpWidget(const SizedBox());
    unawaited(client.dispose());
    await _pumpTicks(tester);
    // Cancelling the socket subscription completes outside the fake clock.
    await tester.runAsync(() => Future<void>.delayed(Duration.zero));
    await _pumpTicks(tester);
  });

  Future<ProviderContainer> pumpTerminal(
    WidgetTester tester, {
    bool enabled = true,
    bool paired = true,
    bool supported = true,
    bool hasKey = true,
    Future<String?> Function()? readClipboard,
  }) async {
    fakeKey
      ..supported = supported
      ..hasStoredKey = hasKey;
    final container = ProviderContainer(
      overrides: [
        bridgeClientProvider.overrideWithValue(client),
        pairingStorageProvider.overrideWithValue(MemoryPairingStorage(pairing)),
        terminalKeyPlatformProvider.overrideWithValue(fakeKey),
        terminalSettingsStorageProvider.overrideWithValue(settingsStorage),
        terminalAckIdleDelayProvider.overrideWithValue(const Duration(milliseconds: 20)),
      ],
    );
    addTearDown(container.dispose);
    container.listen(bridgeStoreProvider, (_, _) {});
    await _pumpTicks(tester);
    welcomeWithTerminal(bridge.sockets.last, enabled: enabled, paired: paired);
    await _pumpTicks(tester);

    await tester.pumpWidget(
      UncontrolledProviderScope(
        container: container,
        child: MaterialApp(home: TerminalScreen(readClipboard: readClipboard)),
      ),
    );
    await _pumpTicks(tester);
    return container;
  }

  Future<FakeSocket> unlockAndOpenTab(
    WidgetTester tester,
    ProviderContainer container,
  ) async {
    final socket = bridge.sockets.last;
    final unlockFuture = container.read(terminalControllerProvider.notifier).unlock();
    await _pumpTicks(tester);
    socket.reply(socket.lastRequest('terminal/challenge'), {
      'nonce': 'n1',
      'expiresInSeconds': 60,
    });
    await _pumpTicks(tester);
    socket.reply(socket.lastRequest('terminal/unlock'), {
      'grant': 'grant-ui',
      'idleSeconds': 600,
    });
    await _pumpTicks(tester);
    socket.reply(socket.lastRequest('terminal/list'), {'terminals': const <Object>[]});
    await unlockFuture;
    await _pumpTicks(tester);

    final openFuture = container.read(terminalControllerProvider.notifier).openTab(r'C:\proj');
    await _pumpTicks(tester);
    socket.reply(socket.lastRequest('terminal/open'), {
      'terminalId': 'term_1',
      'shell': 'powershell',
      'cwd': r'C:\proj',
      'cols': 80,
      'rows': 24,
    });
    await openFuture;
    await _pumpTicks(tester);
    return socket;
  }

  terminalTest('terminal_warning_text_visible before first open and one tap away always', (
    tester,
  ) async {
    await pumpTerminal(tester);
    expect(find.text(S.terminalWarningText), findsOneWidget);
    expect(find.text(S.terminalBiometricNotice), findsOneWidget);

    // Info button opens the warning dialog in one tap at any time.
    await tester.tap(find.byKey(const ValueKey('terminal-warning-button')));
    await _pumpTicks(tester, 35);
    expect(find.text(S.terminalWarningTitle), findsOneWidget);
    expect(find.text(S.terminalWarningText), findsWidgets);
    await tester.tap(find.text(S.done));
    await _pumpTicks(tester, 35);
  });

  terminalTest('terminal_asks_again_after_lock hides TerminalView and shows unlock button', (
    tester,
  ) async {
    final container = await pumpTerminal(tester);
    final socket = await unlockAndOpenTab(tester, container);
    expect(find.byType(TerminalView), findsOneWidget);

    socket.push({
      'jsonrpc': '2.0',
      'method': 'terminal/locked',
      'params': {'reason': 'idle'},
    });
    await _pumpTicks(tester);
    expect(find.byType(TerminalView), findsNothing);
    expect(find.byKey(const ValueKey('terminal-unlock-button')), findsOneWidget);
    expect(find.text(S.terminalLockIdle), findsOneWidget);
  });

  terminalTest('multi-line paste asks first; single-line sends directly', (tester) async {
    var clipboard = 'echo line1\necho line2';
    final container = await pumpTerminal(
      tester,
      readClipboard: () async => clipboard,
    );
    final socket = await unlockAndOpenTab(tester, container);

    // Cancel multi-line paste: nothing sent.
    await tester.tap(find.byTooltip(S.terminalKeyPaste));
    await _pumpTicks(tester, 35);
    expect(find.text(S.terminalPasteMultilineTitle), findsOneWidget);
    await tester.tap(find.text(S.cancel));
    await _pumpTicks(tester, 35);
    expect(socket.sent.where((m) => m['method'] == 'terminal/input'), isEmpty);

    // Confirm multi-line paste: text sent.
    await tester.tap(find.byTooltip(S.terminalKeyPaste));
    await _pumpTicks(tester, 35);
    await tester.tap(find.text(S.terminalPasteConfirm));
    await _pumpTicks(tester, 35);
    final sentAfterConfirm = socket.sent.where((m) => m['method'] == 'terminal/input').toList();
    expect(sentAfterConfirm, hasLength(1));
    expect(sentAfterConfirm.single['params'], {
      'terminalId': 'term_1',
      'data': 'echo line1\necho line2',
    });

    // Single-line paste skips the dialog.
    clipboard = 'echo ok';
    await tester.tap(find.byTooltip(S.terminalKeyPaste));
    await _pumpTicks(tester);
    expect(find.text(S.terminalPasteMultilineTitle), findsNothing);
    final sentAfterSingle = socket.sent.where((m) => m['method'] == 'terminal/input').toList();
    expect(sentAfterSingle, hasLength(2));
    expect(sentAfterSingle.last['params'], {
      'terminalId': 'term_1',
      'data': 'echo ok',
    });
  });

  terminalTest('quick command sends Enter only when sendEnter is set', (tester) async {
    settingsStorage.value = jsonEncode(
      const TerminalSettings(
        warningAccepted: true,
        quickCommands: [
          TerminalQuickCommand(
            id: 'q1',
            label: 'Durum',
            command: 'git status',
            sendEnter: true,
          ),
          TerminalQuickCommand(
            id: 'q2',
            label: 'Klasör',
            command: 'cd ',
            sendEnter: false,
          ),
        ],
      ).toJson(),
    );
    final container = await pumpTerminal(tester);
    final socket = await unlockAndOpenTab(tester, container);

    await tester.tap(find.byTooltip(S.terminalQuickCommands));
    await _pumpTicks(tester, 35);
    await tester.tap(find.text('Durum'));
    await _pumpTicks(tester, 35);

    await tester.tap(find.byTooltip(S.terminalQuickCommands));
    await _pumpTicks(tester, 35);
    await tester.tap(find.text('Klasör'));
    await _pumpTicks(tester, 35);

    final inputs = socket.sent.where((m) => m['method'] == 'terminal/input').toList();
    expect(inputs, hasLength(2));
    expect(inputs[0]['params'], {'terminalId': 'term_1', 'data': 'git status\r'});
    expect(inputs[1]['params'], {'terminalId': 'term_1', 'data': 'cd '});
  });

  terminalTest('feature off shows tray menu and CLI instructions', (tester) async {
    await pumpTerminal(tester, enabled: false, paired: false);
    expect(find.text(S.terminalFeatureOffTitle), findsOneWidget);
    expect(find.textContaining('Telefondan terminal'), findsOneWidget);
    expect(find.text('python -m kumanda_bridge switch terminal on'), findsOneWidget);
  });

  terminalTest('unsupported Android shows Android 11 requirement', (tester) async {
    await pumpTerminal(tester, supported: false, hasKey: false);
    expect(find.text('Terminal için Android 11 gerekir'), findsOneWidget);
  });

  terminalTest('the terminal is one tap away in the bottom bar', (
    tester,
  ) async {
    final container = ProviderContainer(
      overrides: [
        bridgeClientProvider.overrideWithValue(client),
        pairingStorageProvider.overrideWithValue(MemoryPairingStorage(pairing)),
        terminalKeyPlatformProvider.overrideWithValue(fakeKey),
      ],
    );
    addTearDown(container.dispose);
    container.listen(bridgeStoreProvider, (_, _) {});
    await _pumpTicks(tester);
    welcomeWithTerminal(bridge.sockets.last);
    await _pumpTicks(tester);

    await tester.pumpWidget(
      UncontrolledProviderScope(
        container: container,
        child: const MaterialApp(home: HomeShell()),
      ),
    );
    await _pumpTicks(tester);

    expect(find.text(S.navProjects), findsOneWidget);
    await tester.tap(find.text(S.terminalTitle));
    await _pumpTicks(tester);
    expect(find.byType(TerminalScreen), findsOneWidget);
  });
}
