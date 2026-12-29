import 'dart:async';

import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:kumanda/l10n/strings.dart';
import 'package:kumanda/notifications/notification_controller.dart';
import 'package:kumanda/protocol/bridge_client.dart';
import 'package:kumanda/protocol/json.dart';
import 'package:kumanda/protocol/models.dart';
import 'package:kumanda/state/notification_settings.dart';
import 'package:kumanda/state/pairing_storage.dart';
import 'package:kumanda/state/providers.dart';

import '../support/fake_bridge.dart';
import '../support/fake_notification_platform.dart';

Json _session(String id, String state, {String agent = 'claude', String cwd = r'C:\projeler\kumanda'}) => {
  'sessionId': id,
  'agent': agent,
  'cwd': cwd,
  'state': state,
  'createdAt': '2026-11-30T15:00:00.000Z',
};

Json _update(int seq, String sessionId, Json update) => {
  'jsonrpc': '2.0',
  'method': 'session/update',
  'params': {'sessionId': sessionId, 'seq': seq, 'ts': '2026-11-30T15:05:00.000Z', 'update': update},
};

class _FakeTimer implements Timer {
  _FakeTimer(this.at, this.callback, this._scheduler);

  final Duration at;
  final void Function() callback;
  final _FakeScheduler _scheduler;
  bool _active = true;
  int _tick = 0;

  @override
  void cancel() {
    _active = false;
    _scheduler._timers.remove(this);
  }

  @override
  bool get isActive => _active;

  @override
  int get tick => _tick;
}

class _FakeScheduler {
  Duration _elapsed = Duration.zero;
  final List<_FakeTimer> _timers = [];

  Timer create(Duration duration, void Function() callback) {
    final timer = _FakeTimer(_elapsed + duration, callback, this);
    _timers.add(timer);
    return timer;
  }

  void advance(Duration by) {
    final target = _elapsed + by;
    while (true) {
      _FakeTimer? next;
      for (final timer in _timers) {
        if (timer._active && timer.at <= target && (next == null || timer.at < next.at)) {
          next = timer;
        }
      }
      if (next == null) break;
      _elapsed = next.at;
      next._active = false;
      next._tick++;
      _timers.remove(next);
      next.callback();
    }
    _elapsed = target;
  }
}

void main() {
  late FakeBridge bridge;
  late FakeNotificationPlatform platform;
  late MemoryPairingStorage pairingStorage;
  late MemoryNotificationSettingsStorage settingsStorage;
  late ProviderContainer container;
  late DateTime fakeNow;
  late _FakeScheduler scheduler;

  NotificationController controller() => container.read(notificationControllerProvider);

  setUp(() async {
    bridge = FakeBridge();
    platform = FakeNotificationPlatform();
    pairingStorage = MemoryPairingStorage(pairing);
    settingsStorage = MemoryNotificationSettingsStorage();
    fakeNow = DateTime.utc(2026, 11, 29, 15, 20);
    scheduler = _FakeScheduler();
    container = ProviderContainer(
      overrides: [
        bridgeClientProvider.overrideWithValue(BridgeClient(connector: bridge.connect, backoff: const [Duration.zero])),
        pairingStorageProvider.overrideWithValue(pairingStorage),
        notificationSettingsStorageProvider.overrideWithValue(settingsStorage),
        notificationPlatformProvider.overrideWithValue(platform),
        notificationControllerProvider.overrideWith((ref) {
          final c = NotificationController(ref, now: () => fakeNow, createTimer: scheduler.create);
          ref.onDispose(c.dispose);
          return c;
        }),
      ],
    );
    addTearDown(container.dispose);
    container.read(notificationControllerProvider);
    await settle();
  });

  void askSafeWrite(FakeSocket socket, String id, {String sessionId = 's1', String expiresAt = '2026-11-29T15:28:07.000Z'}) {
    socket.push({
      'jsonrpc': '2.0',
      'id': id,
      'method': 'session/request_permission',
      'params': {
        'sessionId': sessionId,
        'permissionId': id,
        'toolCall': {
          'toolCallId': 'tc_$id',
          'toolName': 'Write',
          'title': 'Write hello.txt',
          'kind': 'edit',
          'rawInput': {'file_path': r'C:\projeler\kumanda\hello.txt', 'content': 'hi'},
        },
        'options': [
          {'optionId': 'allow', 'name': 'Allow', 'kind': 'allow_once'},
        ],
        'expiresAt': expiresAt,
      },
    });
  }

  Future<FakeSocket> welcomed({List<Json> sessions = const [], int latestSeq = 0, int replay = 0, int pending = 0}) async {
    final socket = bridge.sockets.last;
    socket.welcome(sessions: sessions, latestSeq: latestSeq, replay: replay, pending: pending);
    await settle();
    return socket;
  }

  test('foreground service tracks connection drops and reconnects without leaking token', () async {
    // Initially connecting: "Bağlantı yok".
    expect(platform.serviceUpdates.last.title, S.notifServiceDisconnected);
    expect(platform.serviceUpdates.every((u) => !u.title.contains(token) && !u.body.contains(token)), isTrue);

    final socket = await welcomed(sessions: [_session('s1', 'idle')]);
    expect(platform.serviceUpdates.last.title, S.notifServiceConnected);
    expect(platform.serviceUpdates.last.body, '127.0.0.1:8765');
    expect(platform.serviceUpdates.last.stopLabel, S.notifStop);
    expect(platform.serviceUpdates.every((u) => !u.title.contains(token) && !u.body.contains(token)), isTrue);

    // Drop the socket: service shows "Bağlantı yok", then reconnects and shows "Kumanda bağlı".
    socket.drop();
    await settle();
    expect(
      platform.serviceUpdates.any((u) => u.title == S.notifServiceDisconnected),
      isTrue,
    );
    expect(bridge.sockets, hasLength(2));
    bridge.sockets.last.welcome(sessions: [_session('s1', 'idle')]);
    await settle();
    expect(platform.serviceUpdates.last.title, S.notifServiceConnected);
  });

  test('approval notifications are deduplicated, redacted, and cancelled on resolve or sync', () async {
    final socket = await welcomed(sessions: [_session('s1', 'running')]);
    controller().setForeground(false);

    socket.push({
      'jsonrpc': '2.0',
      'id': 'perm_1',
      'method': 'session/request_permission',
      'params': {
        'sessionId': 's1',
        'permissionId': 'perm_1',
        'toolCall': {
          'toolCallId': 'tc_1',
          'toolName': 'Write',
          'title': 'Write .env',
          'kind': 'edit',
          'rawInput': {'file_path': r'C:\projeler\kumanda\.env', 'content': 'SECRET=123'},
        },
        'options': [
          {'optionId': 'allow', 'name': 'Allow', 'kind': 'allow_once'},
        ],
      },
    });
    await settle();

    expect(platform.shownApprovals, hasLength(1));
    final shown = platform.shownApprovals.single;
    expect(shown.title, 'claude · kumanda');
    expect(shown.body, 'Write · ${S.notifSecretFile}');
    expect(shown.body, isNot(contains('SECRET=123')));
    expect(shown.allowQuickApprove, isFalse);
    expect(shown.reviewLabel, S.notifReviewInApp);
    expect(shown.publicText, S.notifLockscreenApproval);

    // Resend after reconnect with the same permissionId: must not notify twice.
    socket.drop();
    await settle();
    final reconnected = bridge.sockets.last;
    reconnected.welcome(sessions: [_session('s1', 'running')], pending: 1);
    reconnected.askPermission('perm_1', sessionId: 's1');
    await settle();
    expect(platform.shownApprovals, hasLength(1));

    // Resolving in bridge cancels the notification.
    reconnected.push(
      _update(1, 's1', {
        'sessionUpdate': 'permission_resolved',
        'permissionId': 'perm_1',
        'optionId': 'allow',
        'decidedBy': 'client',
      }),
    );
    await settle();
    expect(platform.cancelledApprovals, contains('perm_1'));

    // Stale approval dropped by PendingPermissionsSynced (pending: 0) also cancels notification.
    reconnected.askPermission('perm_2', sessionId: 's1');
    await settle();
    expect(platform.shownApprovals, hasLength(2));
    reconnected.drop();
    await settle();
    bridge.sockets.last.welcome(sessions: [_session('s1', 'running')], latestSeq: 1, pending: 0);
    await settle();
    expect(platform.cancelledApprovals, contains('perm_2'));
  });

  test('notification is suppressed only when viewing that exact session in foreground', () async {
    final socket = await welcomed(sessions: [_session('s1', 'running'), _session('s2', 'running')]);
    controller()
      ..setForeground(true)
      ..setActiveSession('s1');

    // Same session in foreground: suppressed.
    socket.askPermission('perm_s1', sessionId: 's1');
    await settle();
    expect(platform.shownApprovals, isEmpty);

    // Different session while in foreground: shown.
    socket.askPermission('perm_s2', sessionId: 's2');
    await settle();
    expect(platform.shownApprovals.map((a) => a.permissionId), ['perm_s2']);
  });

  test('notification Allow and Deny actions answer ordinary in-folder approvals through BridgeStore', () async {
    final socket = await welcomed(sessions: [_session('s1', 'running')]);
    controller().setForeground(false);

    askSafeWrite(socket, 'perm_allow', sessionId: 's1');
    askSafeWrite(socket, 'perm_deny', sessionId: 's1');
    await settle();

    expect(platform.shownApprovals.every((a) => a.allowQuickApprove), isTrue);

    platform.emitAction('perm_allow', 's1', PermissionDecision.allow);
    platform.emitAction('perm_deny', 's1', PermissionDecision.deny);
    await settle();

    final allowReply = socket.sent.firstWhere((m) => m['id'] == 'perm_allow');
    expect((allowReply['result'] as Json)['outcome'], {'outcome': 'selected', 'optionId': 'allow'});

    final denyReply = socket.sent.firstWhere((m) => m['id'] == 'perm_deny');
    expect((denyReply['result'] as Json)['outcome'], {'outcome': 'selected', 'optionId': 'deny'});
    expect(platform.cancelledApprovals, containsAll(['perm_allow', 'perm_deny']));
  });

  test('dangerous, mismatched-session, resolved and expired actions are silently ignored', () async {
    final socket = await welcomed(sessions: [_session('s1', 'running')]);
    controller().setForeground(false);

    // 1. Dangerous command disables quick approve and rejects forged allow action.
    socket.push({
      'jsonrpc': '2.0',
      'id': 'perm_danger',
      'method': 'session/request_permission',
      'params': {
        'sessionId': 's1',
        'permissionId': 'perm_danger',
        'toolCall': {
          'toolCallId': 'tc_danger',
          'toolName': 'Bash',
          'title': 'Bash',
          'kind': 'execute',
          'rawInput': {'command': 'rm -rf build'},
        },
        'options': [
          {'optionId': 'allow', 'name': 'Allow', 'kind': 'allow_once'},
        ],
        'expiresAt': '2026-11-29T15:28:07.000Z',
      },
    });
    await settle();
    expect(platform.shownApprovals.single.allowQuickApprove, isFalse);
    platform.emitAction('perm_danger', 's1', PermissionDecision.allow);
    await settle();
    expect(socket.sent.where((m) => m['id'] == 'perm_danger'), isEmpty);

    // 2. Wrong sessionId on action does not answer perm_safe.
    askSafeWrite(socket, 'perm_safe', sessionId: 's1');
    await settle();
    platform.emitAction('perm_safe', 'other_session', PermissionDecision.allow);
    await settle();
    expect(socket.sent.where((m) => m['id'] == 'perm_safe'), isEmpty);
    expect(platform.cancelledApprovals, contains('perm_safe'));

    // 3. Expired approval is ignored silently and notification is cancelled.
    askSafeWrite(socket, 'perm_expired', sessionId: 's1', expiresAt: '2026-11-29T15:19:00.000Z');
    await settle();
    platform.emitAction('perm_expired', 's1', PermissionDecision.allow);
    await settle();
    expect(socket.sent.where((m) => m['id'] == 'perm_expired'), isEmpty);
    expect(platform.cancelledApprovals, contains('perm_expired'));

    // 4. Already resolved on another device is ignored silently and cancels notification.
    socket.push(
      _update(1, 's1', {
        'sessionUpdate': 'permission_resolved',
        'permissionId': 'perm_safe',
        'optionId': 'deny',
        'decidedBy': 'client',
      }),
    );
    await settle();
    platform.emitAction('perm_safe', 's1', PermissionDecision.allow);
    await settle();
    expect(socket.sent.where((m) => m['id'] == 'perm_safe'), isEmpty);
  });

  test('turn end and agent error notify only for live events when enabled', () async {
    final socket = await welcomed(sessions: [_session('s1', 'running')], latestSeq: 1, replay: 1);
    controller().setForeground(false);

    // Replayed turn end (counted against InitializeResult.replay.count) does not notify.
    socket.push(_update(1, 's1', {'sessionUpdate': 'turn_end', 'status': 'completed', 'isError': false, 'durationMs': 12000}));
    await settle();
    expect(platform.shownTurns, isEmpty);

    // Cancelled by user does not notify.
    socket.push(_update(2, 's1', {'sessionUpdate': 'turn_end', 'status': 'cancelled_by_user', 'isError': false}));
    await settle();
    expect(platform.shownTurns, isEmpty);

    // Live completed turn and agent error notify.
    socket.push(_update(3, 's1', {'sessionUpdate': 'turn_end', 'status': 'completed', 'isError': false, 'durationMs': 4000}));
    socket.push(_update(4, 's1', {'sessionUpdate': 'agent_error', 'message': 'TOKEN=abc123 failed'}));
    await settle();
    expect(platform.shownTurns, hasLength(2));
    expect(platform.shownTurns[0].body, '${S.notifTurnCompleted} · 4 sn');
    expect(platform.shownTurns[0].publicText, S.notifLockscreenTurn);
    expect(platform.shownTurns[1].body, '${S.notifAgentError}: TOKEN=${S.notifRedacted} failed');

    // Disable turn notifications: approvals still show, turns do not.
    await container.read(notificationSettingsProvider.notifier).setTurnNotifications(false);
    await settle();
    socket.push(_update(5, 's1', {'sessionUpdate': 'turn_end', 'status': 'error', 'isError': true, 'errorMessage': 'boom'}));
    socket.askPermission('perm_after_turn_off', sessionId: 's1');
    await settle();
    expect(platform.shownTurns, hasLength(2));
    expect(platform.shownApprovals.last.permissionId, 'perm_after_turn_off');
  });

  test('stop action disconnects in background and foreground resume restores service', () async {
    final socket = await welcomed(sessions: [_session('s1', 'idle')]);
    controller().setForeground(false);

    platform.emitServiceStopped();
    await settle();
    expect(socket.closed, isTrue);
    expect(container.read(bridgeStatusProvider).phase, BridgePhase.idle);

    // Returning to foreground reconnects and restarts the service.
    controller().setForeground(true);
    await settle();
    expect(bridge.sockets, hasLength(2));
    expect(platform.serviceUpdates.last.title, S.notifServiceDisconnected);
  });

  test('disabling master switch or forgetting pairing stops service and clears transient notifications', () async {
    await welcomed();
    final initialStops = platform.stopCount;

    await container.read(notificationSettingsProvider.notifier).setEnabled(false);
    await settle();
    expect(platform.stopCount, greaterThan(initialStops));
    expect(platform.cancelAllTransientCount, greaterThanOrEqualTo(1));

    await container.read(notificationSettingsProvider.notifier).setEnabled(true);
    await settle();
    final afterReenableStops = platform.stopCount;
    await container.read(pairingProvider.notifier).forget();
    await settle();
    expect(platform.stopCount, greaterThan(afterReenableStops));
  });

  test('verification notifications fire only for live failed/timeout/error without output text', () async {
    final socket = await welcomed(sessions: [_session('s1', 'idle')], latestSeq: 1, replay: 1);
    controller().setForeground(false);

    // Replayed failure does not notify.
    socket.push(
      _update(1, 's1', {
        'sessionUpdate': 'verification',
        'state': 'failed',
        'command': 'pytest --token secret-cmd',
        'exitCode': 1,
        'durationMs': 500,
        'tail': 'SECRET_OUTPUT',
      }),
    );
    await settle();
    expect(platform.shownTurns, isEmpty);

    // Running, passed, cancelled and unknown states produce no notification.
    for (final (seq, state) in [(2, 'running'), (3, 'passed'), (4, 'cancelled'), (5, 'mystery')]) {
      socket.push(
        _update(seq, 's1', {
          'sessionUpdate': 'verification',
          'state': state,
          'command': 'pytest',
          'exitCode': state == 'passed' ? 0 : null,
          'durationMs': 100,
          'tail': 'output-$state',
        }),
      );
    }
    await settle();
    expect(platform.shownTurns, isEmpty);

    // Failed, timeout and error notify without tail or command text.
    socket.push(
      _update(6, 's1', {
        'sessionUpdate': 'verification',
        'state': 'failed',
        'command': 'pytest --token secret-cmd',
        'exitCode': 2,
        'durationMs': 1000,
        'tail': 'LEAK=super-secret-tail',
      }),
    );
    socket.push(
      _update(7, 's1', {
        'sessionUpdate': 'verification',
        'state': 'timeout',
        'command': 'pytest',
        'exitCode': null,
        'durationMs': 600000,
        'tail': 'TIMEOUT_SECRET',
      }),
    );
    socket.push(
      _update(8, 's1', {
        'sessionUpdate': 'verification',
        'state': 'error',
        'command': 'pytest',
        'exitCode': null,
        'durationMs': 10,
        'tail': 'ERROR_SECRET',
      }),
    );
    await settle();
    expect(platform.shownTurns, hasLength(3));
    expect(platform.shownTurns[0].body, S.verificationFailed(2));
    expect(platform.shownTurns[0].publicText, S.notifLockscreenVerification);
    expect(platform.shownTurns[0].body, isNot(contains('super-secret-tail')));
    expect(platform.shownTurns[0].body, isNot(contains('secret-cmd')));
    expect(platform.shownTurns[1].body, S.verificationTimeout);
    expect(platform.shownTurns[1].body, isNot(contains('TIMEOUT_SECRET')));
    expect(platform.shownTurns[2].body, S.verificationError);
    expect(platform.shownTurns[2].body, isNot(contains('ERROR_SECRET')));

    // Suppressed when viewing that session in foreground.
    controller()
      ..setForeground(true)
      ..setActiveSession('s1');
    socket.push(
      _update(9, 's1', {
        'sessionUpdate': 'verification',
        'state': 'failed',
        'command': 'pytest',
        'exitCode': 1,
        'durationMs': 100,
        'tail': 'hidden',
      }),
    );
    await settle();
    expect(platform.shownTurns, hasLength(3));

    // Suppressed when turn notifications are disabled.
    controller()
      ..setForeground(false)
      ..setActiveSession(null);
    await container.read(notificationSettingsProvider.notifier).setTurnNotifications(false);
    await settle();
    socket.push(
      _update(10, 's1', {
        'sessionUpdate': 'verification',
        'state': 'failed',
        'command': 'pytest',
        'exitCode': 1,
        'durationMs': 100,
        'tail': 'hidden',
      }),
    );
    await settle();
    expect(platform.shownTurns, hasLength(3));
  });

  group('presence delays', () {
    Future<FakeSocket> welcomedAtPc({int pending = 0}) async {
      final socket = bridge.sockets.last;
      socket.push({
        'jsonrpc': '2.0',
        'id': socket.initialize['id'],
        'result': {
          'latestSeq': 0,
          'replay': {'count': 0, 'truncated': false},
          'pendingPermissions': pending,
          'presence': {'atPc': true},
          'sessions': [_session('s1', 'running')],
        },
      });
      await settle();
      return socket;
    }

    void setPresence(FakeSocket socket, bool atPc) {
      socket.push({'jsonrpc': '2.0', 'method': 'presence/changed', 'params': {'atPc': atPc}});
    }

    test('turn-finished notification is delayed 20 s and dropped if still at PC', () async {
      final socket = await welcomedAtPc();
      controller().setForeground(false);

      socket.push(_update(1, 's1', {'sessionUpdate': 'turn_end', 'status': 'completed', 'isError': false}));
      await settle();
      expect(platform.shownTurns, isEmpty);

      scheduler.advance(const Duration(seconds: 19));
      await settle();
      expect(platform.shownTurns, isEmpty);

      scheduler.advance(const Duration(seconds: 1));
      await settle();
      expect(platform.shownTurns, isEmpty);

      // Even turning presence off after the drop does not resurrect the dropped notification.
      setPresence(socket, false);
      await settle();
      expect(platform.shownTurns, isEmpty);
    });

    test('turn-finished notification shows at once when presence turns false before 20 s', () async {
      final socket = await welcomedAtPc();
      controller().setForeground(false);

      socket.push(_update(1, 's1', {'sessionUpdate': 'turn_end', 'status': 'completed', 'isError': false}));
      await settle();
      expect(platform.shownTurns, isEmpty);

      scheduler.advance(const Duration(seconds: 5));
      setPresence(socket, false);
      await settle();
      expect(platform.shownTurns, hasLength(1));

      // No duplicate when the remaining time passes.
      scheduler.advance(const Duration(seconds: 20));
      await settle();
      expect(platform.shownTurns, hasLength(1));
    });

    test('approval notification is delayed 20 s and still shown while at PC (never dropped)', () async {
      final socket = await welcomedAtPc();
      controller().setForeground(false);

      askSafeWrite(socket, 'perm_at_pc');
      await settle();
      expect(platform.shownApprovals, isEmpty);

      scheduler.advance(const Duration(seconds: 19));
      await settle();
      expect(platform.shownApprovals, isEmpty);

      // Presence is still true at 20 s, yet the approval is shown.
      scheduler.advance(const Duration(seconds: 1));
      await settle();
      expect(platform.shownApprovals.map((a) => a.permissionId), ['perm_at_pc']);
    });

    test('approval notification shows at once when presence turns false and skips resolved ones', () async {
      final socket = await welcomedAtPc();
      controller().setForeground(false);

      askSafeWrite(socket, 'perm_flush');
      askSafeWrite(socket, 'perm_resolved');
      await settle();
      expect(platform.shownApprovals, isEmpty);

      // Resolve one before presence clears.
      socket.push(
        _update(1, 's1', {
          'sessionUpdate': 'permission_resolved',
          'permissionId': 'perm_resolved',
          'optionId': 'allow',
          'decidedBy': 'client',
        }),
      );
      await settle();

      scheduler.advance(const Duration(seconds: 4));
      setPresence(socket, false);
      await settle();
      expect(platform.shownApprovals.map((a) => a.permissionId), ['perm_flush']);

      scheduler.advance(const Duration(seconds: 20));
      await settle();
      expect(platform.shownApprovals, hasLength(1));
    });

    test('pending approval dropped during reconnect sync is never shown', () async {
      final socket = await welcomedAtPc();
      controller().setForeground(false);

      askSafeWrite(socket, 'perm_stale');
      await settle();
      expect(platform.shownApprovals, isEmpty);

      socket.drop();
      await settle();
      bridge.sockets.last.push({
        'jsonrpc': '2.0',
        'id': bridge.sockets.last.initialize['id'],
        'result': {
          'latestSeq': 0,
          'replay': {'count': 0, 'truncated': false},
          'pendingPermissions': 0,
          'presence': {'atPc': true},
          'sessions': [_session('s1', 'running')],
        },
      });
      await settle();

      scheduler.advance(const Duration(seconds: 20));
      await settle();
      expect(platform.shownApprovals, isEmpty);
    });

    test('disabling turn notifications drops queued turn but still shows queued approval', () async {
      final socket = await welcomedAtPc();
      controller().setForeground(false);

      socket.push(_update(1, 's1', {'sessionUpdate': 'turn_end', 'status': 'completed', 'isError': false}));
      askSafeWrite(socket, 'perm_keep');
      await settle();

      await container.read(notificationSettingsProvider.notifier).setTurnNotifications(false);
      await settle();

      setPresence(socket, false);
      await settle();
      expect(platform.shownTurns, isEmpty);
      expect(platform.shownApprovals.map((a) => a.permissionId), ['perm_keep']);
    });
  });
}
