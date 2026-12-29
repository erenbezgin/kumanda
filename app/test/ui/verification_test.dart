import 'dart:async';

import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:kumanda/l10n/strings.dart';
import 'package:kumanda/protocol/bridge_client.dart';
import 'package:kumanda/protocol/json.dart';
import 'package:kumanda/protocol/models.dart';
import 'package:kumanda/state/bridge_store.dart';
import 'package:kumanda/state/notification_settings.dart';
import 'package:kumanda/state/pairing_storage.dart';
import 'package:kumanda/state/providers.dart';
import 'package:kumanda/state/session_choices.dart';
import 'package:kumanda/state/timeline.dart';
import 'package:kumanda/ui/session_screen.dart';
import 'package:kumanda/ui/widgets/timeline_tiles.dart';

import '../support/fake_bridge.dart';
import '../support/fake_notification_platform.dart';

Future<void> _pumpTicks(WidgetTester tester, [int count = 8]) async {
  for (var i = 0; i < count; i++) {
    await tester.pump(const Duration(milliseconds: 10));
  }
}

Json _session(String id, String state, {required bool verificationDefined}) => {
  'sessionId': id,
  'agent': 'claude',
  'cwd': r'C:\projeler\app',
  'state': state,
  'createdAt': '2026-11-30T15:00:00.000Z',
  'verification': {'defined': verificationDefined},
};

void main() {
  late FakeBridge bridge;
  late BridgeClient client;
  late FakeNotificationPlatform notificationPlatform;

  setUp(() {
    bridge = FakeBridge();
    client = BridgeClient(connector: bridge.connect, backoff: const [Duration.zero]);
    notificationPlatform = FakeNotificationPlatform();
  });

  tearDown(() => notificationPlatform.dispose());

  /// The open connection keeps a timer, so it is closed before the test ends.
  void sessionTest(String name, WidgetTesterCallback body) => testWidgets(name, (tester) async {
    await body(tester);
    await tester.pumpWidget(const SizedBox());
    unawaited(client.dispose());
    await _pumpTicks(tester);
    // Cancelling the socket subscription completes outside the fake clock.
    await tester.runAsync(() => Future<void>.delayed(Duration.zero));
    await _pumpTicks(tester);
  });

  Future<FakeSocket> pumpSession(
    WidgetTester tester, {
    required String state,
    required bool verificationDefined,
    List<Json> history = const [],
  }) async {
    final container = ProviderContainer(
      overrides: [
        bridgeClientProvider.overrideWithValue(client),
        pairingStorageProvider.overrideWithValue(MemoryPairingStorage(pairing)),
        choicesStorageProvider.overrideWithValue(MemoryChoicesStorage()),
        notificationSettingsStorageProvider.overrideWithValue(MemoryNotificationSettingsStorage()),
        notificationPlatformProvider.overrideWithValue(notificationPlatform),
      ],
    );
    addTearDown(container.dispose);
    container.listen(bridgeStoreProvider, (_, _) {});
    await _pumpTicks(tester);
    final socket = bridge.sockets.last;
    socket.welcome(sessions: [_session('s1', state, verificationDefined: verificationDefined)]);
    await _pumpTicks(tester);

    await tester.pumpWidget(
      UncontrolledProviderScope(
        container: container,
        child: const MaterialApp(home: SessionScreen(sessionId: 's1')),
      ),
    );
    await _pumpTicks(tester);
    socket.reply(socket.lastRequest('session/history'), {'events': history, 'hasMore': false});
    await _pumpTicks(tester);
    return socket;
  }

  testWidgets('VerificationTile shows icon, text, command, duration and selectable monospace tail on tap', (
    tester,
  ) async {
    final cases = [
      (VerificationState.running, null, Icons.pending_outlined, S.verificationRunning, false),
      (VerificationState.passed, 0, Icons.verified_outlined, S.verificationPassed, true),
      (VerificationState.failed, 2, Icons.cancel_outlined, S.verificationFailed(2), true),
      (VerificationState.timeout, null, Icons.timer_off_outlined, S.verificationTimeout, true),
      (VerificationState.cancelled, null, Icons.stop_circle_outlined, S.verificationCancelled, true),
      (VerificationState.error, null, Icons.error_outline, S.verificationError, true),
      (VerificationState.unknown, null, Icons.help_outline, S.verificationUnknown, true),
    ];

    for (final (state, exitCode, icon, label, expectDuration) in cases) {
      await tester.pumpWidget(
        MaterialApp(
          home: Scaffold(
            body: VerificationTile(
              key: ValueKey(state),
              item: VerificationItem(
                1,
                DateTime.utc(2026),
                VerificationUpdate(
                  state: state,
                  command: 'pytest -q',
                  exitCode: exitCode,
                  durationMs: state == VerificationState.running ? 0 : 12000,
                  tail: state == VerificationState.passed ? 'all good' : '',
                ),
              ),
            ),
          ),
        ),
      );
      expect(find.text(label), findsOneWidget);
      expect(find.byIcon(icon), findsOneWidget);
      expect(find.text('pytest -q'), findsOneWidget);
      expect(find.text('12 sn'), expectDuration ? findsOneWidget : findsNothing);
      if (state == VerificationState.unknown) {
        expect(label, contains('bilinmiyor'));
        expect(label, isNot(S.verificationPassed));
      }

      if (state == VerificationState.passed) {
        expect(find.text('all good'), findsNothing);
        await tester.tap(find.text(label));
        await tester.pumpAndSettle();
        final tail = tester.widget<SelectableText>(find.byType(SelectableText));
        expect(tail.data, 'all good');
        expect(tail.style?.fontFamily, 'monospace');
      } else if (state == VerificationState.failed) {
        await tester.tap(find.text(label));
        await tester.pumpAndSettle();
        expect(find.text(S.verificationNoOutput), findsOneWidget);
      }
    }
  });

  testWidgets('Turn-end tile shows "test yok" only when completed and no check is defined', (tester) async {
    Widget wrap(TurnStatus status, {required bool showNoTest}) => MaterialApp(
      home: Scaffold(
        body: TimelineTile(
          item: TurnEndItem(1, DateTime.utc(2026), TurnEnded(status: status, isError: status == TurnStatus.error)),
          showNoTest: showNoTest,
        ),
      ),
    );

    await tester.pumpWidget(wrap(TurnStatus.completed, showNoTest: true));
    expect(find.text(S.noVerificationTest), findsOneWidget);

    await tester.pumpWidget(wrap(TurnStatus.completed, showNoTest: false));
    expect(find.text(S.noVerificationTest), findsNothing);

    await tester.pumpWidget(wrap(TurnStatus.error, showNoTest: true));
    expect(find.text(S.noVerificationTest), findsNothing);

    await tester.pumpWidget(wrap(TurnStatus.cancelledByUser, showNoTest: true));
    expect(find.text(S.noVerificationTest), findsNothing);
  });

  sessionTest('menu shows rerun verification only when defined, idle and open, and sends no command', (
    tester,
  ) async {
    final socket = await pumpSession(tester, state: 'idle', verificationDefined: true);
    await tester.tap(find.byType(PopupMenuButton<String>));
    await _pumpTicks(tester, 35);
    expect(find.text(S.rerunVerification), findsOneWidget);

    await tester.tap(find.text(S.rerunVerification));
    await _pumpTicks(tester, 35);
    final req = socket.lastRequest('verification/run');
    expect(req['params'], {'sessionId': 's1'});
    socket.reply(req, {
      'state': 'passed',
      'command': 'pytest',
      'exitCode': 0,
      'durationMs': 1500,
      'tail': 'ok',
    });
    await _pumpTicks(tester);
  });

  sessionTest('menu hides rerun verification when not defined and turn end shows "test yok"', (tester) async {
    await pumpSession(
      tester,
      state: 'idle',
      verificationDefined: false,
      history: [
        {
          'sessionId': 's1',
          'seq': 1,
          'ts': '2026-11-30T15:01:00.000Z',
          'update': {'sessionUpdate': 'turn_end', 'status': 'completed', 'isError': false},
        },
      ],
    );
    expect(find.text(S.noVerificationTest), findsOneWidget);

    await tester.tap(find.byType(PopupMenuButton<String>));
    await _pumpTicks(tester, 35);
    expect(find.text(S.rerunVerification), findsNothing);
  });

  sessionTest('menu hides rerun verification while running and when closed', (tester) async {
    await pumpSession(tester, state: 'running', verificationDefined: true);
    await tester.tap(find.byType(PopupMenuButton<String>));
    await _pumpTicks(tester, 35);
    expect(find.text(S.rerunVerification), findsNothing);
    // Close the open popup menu before switching to a closed session.
    await tester.tapAt(Offset.zero);
    await _pumpTicks(tester, 35);

    bridge.sockets.last.push({
      'jsonrpc': '2.0',
      'method': 'session/update',
      'params': {
        'sessionId': 's1',
        'seq': 1,
        'ts': '2026-11-30T15:02:00.000Z',
        'update': {'sessionUpdate': 'session_state', 'state': 'closed', 'reason': 'client'},
      },
    });
    await _pumpTicks(tester);
    expect(find.byType(PopupMenuButton<String>), findsNothing);
    expect(find.text(S.rerunVerification), findsNothing);
  });

  sessionTest('completed turn shows nothing extra when verification is defined', (tester) async {
    await pumpSession(
      tester,
      state: 'idle',
      verificationDefined: true,
      history: [
        {
          'sessionId': 's1',
          'seq': 1,
          'ts': '2026-11-30T15:01:00.000Z',
          'update': {'sessionUpdate': 'turn_end', 'status': 'completed', 'isError': false},
        },
      ],
    );
    expect(find.text(S.turnCompleted), findsOneWidget);
    expect(find.text(S.noVerificationTest), findsNothing);
  });
}
