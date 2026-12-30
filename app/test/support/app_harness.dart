/// A connected app for widget tests: fake bridge, fake phone services, in-memory storage.
library;

import 'dart:async';

import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:kumanda/protocol/bridge_client.dart';
import 'package:kumanda/protocol/json.dart';
import 'package:kumanda/state/app_settings.dart';
import 'package:kumanda/state/bridge_store.dart';
import 'package:kumanda/state/notification_settings.dart';
import 'package:kumanda/state/pairing_storage.dart';
import 'package:kumanda/state/providers.dart';
import 'package:kumanda/state/session_choices.dart';
import 'package:kumanda/state/voice.dart';
import 'package:kumanda/ui/theme.dart';

import 'fake_bridge.dart';
import 'fake_notification_platform.dart';
import 'fake_voice.dart';

class AppHarness {
  AppHarness(this.tester);

  final WidgetTester tester;
  final bridge = FakeBridge();
  final phone = FakeVoice();
  final notifications = FakeNotificationPlatform();
  late final client = BridgeClient(connector: bridge.connect, backoff: const [Duration.zero]);
  late final ProviderContainer container;
  late final FakeSocket socket;
  int _seq = 0;

  Future<void> ticks([int count = 8]) async {
    for (var i = 0; i < count; i++) {
      await tester.pump(const Duration(milliseconds: 10));
    }
  }

  /// Long enough for a page to slide in.
  Future<void> settlePage() async {
    await ticks();
    await tester.pump(const Duration(milliseconds: 600));
    await ticks();
  }

  Future<void> connect({List<Json> sessions = const []}) async {
    container = ProviderContainer(
      overrides: [
        bridgeClientProvider.overrideWithValue(client),
        pairingStorageProvider.overrideWithValue(MemoryPairingStorage(pairing)),
        choicesStorageProvider.overrideWithValue(MemoryChoicesStorage()),
        appSettingsStorageProvider.overrideWithValue(MemoryAppSettingsStorage()),
        notificationSettingsStorageProvider.overrideWithValue(MemoryNotificationSettingsStorage()),
        notificationPlatformProvider.overrideWithValue(notifications),
        voicePlatformProvider.overrideWithValue(phone),
      ],
    );
    container.listen(bridgeStoreProvider, (_, _) {});
    await ticks();
    socket = bridge.sockets.last;
    socket.welcome(sessions: sessions);
    await ticks();
  }

  Future<void> show(Widget screen) async {
    await tester.pumpWidget(
      UncontrolledProviderScope(
        container: container,
        child: MaterialApp(theme: buildTheme(Brightness.light), home: screen),
      ),
    );
    await ticks();
  }

  /// One `session/update` event.
  Future<void> event(String sessionId, Json update, {DateTime? at}) async {
    socket.push({
      'jsonrpc': '2.0',
      'method': 'session/update',
      'params': {
        'sessionId': sessionId,
        'seq': ++_seq,
        'ts': (at ?? DateTime.now()).toUtc().toIso8601String(),
        'update': update,
      },
    });
    await ticks();
  }

  Future<void> state(String id, String state) => event(id, {'sessionUpdate': 'session_state', 'state': state});
  Future<void> userSays(String id, String text) => event(id, {
    'sessionUpdate': 'user_message_chunk',
    'content': {'type': 'text', 'text': text},
  });
  Future<void> agentSays(String id, String text) => event(id, {
    'sessionUpdate': 'agent_message_chunk',
    'content': {'type': 'text', 'text': text},
  });

  Future<void> askToRun(String sessionId, String permissionId, String command) async {
    socket.push({
      'jsonrpc': '2.0',
      'id': permissionId,
      'method': 'session/request_permission',
      'params': {
        'sessionId': sessionId,
        'permissionId': permissionId,
        'toolCall': {
          'toolCallId': 'tool_$permissionId',
          'toolName': 'Bash',
          'title': command,
          'kind': 'execute',
          'rawInput': {'command': command},
        },
        'options': [
          {'optionId': 'allow', 'name': 'Allow', 'kind': 'allow_once'},
        ],
        'expiresAt': DateTime.now().add(const Duration(minutes: 9)).toUtc().toIso8601String(),
      },
    });
    await ticks();
  }

  Future<void> close() async {
    await tester.pumpWidget(const SizedBox());
    unawaited(client.dispose());
    await ticks();
    // Cancelling the socket subscription completes outside the fake clock.
    await tester.runAsync(() => Future<void>.delayed(Duration.zero));
    await ticks();
    container.dispose();
    await ticks();
  }
}

Json fakeSession(
  String id, {
  String state = 'idle',
  String? title,
  String cwd = r'C:\projeler\app',
  Json? lastTurn,
  DateTime? createdAt,
}) => {
  'sessionId': id,
  'agent': 'claude',
  'cwd': cwd,
  'state': state,
  'createdAt': (createdAt ?? DateTime.now()).toUtc().toIso8601String(),
  'title': ?title,
  'lastTurn': ?lastTurn,
};

void appTest(String name, Future<void> Function(AppHarness app) body) => testWidgets(name, (tester) async {
  tester.view.physicalSize = const Size(1080, 2280);
  tester.view.devicePixelRatio = 2.75;
  addTearDown(tester.view.reset);
  final app = AppHarness(tester);
  await body(app);
  await app.close();
});
