import 'dart:async';

import 'package:flutter_test/flutter_test.dart';
import 'package:kumanda/protocol/bridge_client.dart';
import 'package:kumanda/protocol/jsonrpc.dart';
import 'package:kumanda/protocol/models.dart';
import 'package:kumanda/protocol/transport.dart';

import '../support/fake_bridge.dart';

void main() {
  late FakeBridge bridge;
  late BridgeClient client;
  late List<BridgeEvent> events;
  late List<BridgeStatus> statuses;

  setUp(() {
    bridge = FakeBridge();
    client = BridgeClient(connector: bridge.connect, backoff: const [Duration.zero]);
    events = [];
    statuses = [];
    client.events.listen(events.add);
    client.statusChanges.listen(statuses.add);
  });

  tearDown(() => client.dispose());

  Future<FakeSocket> connected({int latestSeq = 0, int replay = 0, int pending = 0}) async {
    client.connect(pairing);
    await settle();
    final socket = bridge.sockets.last;
    socket.welcome(latestSeq: latestSeq, replay: replay, pending: pending);
    await settle();
    return socket;
  }

  List<int> seqs() => [
    for (final e in events)
      if (e is SessionUpdateReceived) e.notification.seq,
  ];

  test('handshake sends the token first and reports the bridge state', () async {
    client.connect(pairing);
    await settle();
    final socket = bridge.sockets.single;
    expect(socket.sent, hasLength(1));
    expect(socket.initialize['params'], {
      'token': token,
      'lastSeq': null,
      'clientInfo': {'name': 'kumanda-android', 'version': clientVersion},
    });
    expect(client.status.phase, BridgePhase.connecting);

    socket.welcome(latestSeq: 57);
    await settle();
    expect(client.status.phase, BridgePhase.connected);
    expect(client.isConnected, isTrue);
    expect(events.first, isA<BridgeConnected>());
    expect((events.first as BridgeConnected).result.latestSeq, 57);
    expect(events[1], isA<PendingPermissionsSynced>());
    expect((events[1] as PendingPermissionsSynced).pendingIds, isEmpty);
  });

  test('replayed events are flagged, live ones are not, duplicates are dropped', () async {
    final socket = await connected(latestSeq: 2, replay: 2);
    socket
      ..update(1)
      ..update(2)
      ..update(3)
      ..update(2) // seen already
      ..update(3);
    await settle();
    final updates = events.whereType<SessionUpdateReceived>().toList();
    expect(updates.map((e) => e.notification.seq), [1, 2, 3]);
    expect(updates.map((e) => e.replayed), [true, true, false]);
    expect(client.lastSeq, 3);
  });

  test('after a drop it reconnects, resumes from the last seq and re-syncs approvals', () async {
    final first = await connected();
    first
      ..update(4)
      ..update(5)
      ..askPermission('perm_a')
      ..askPermission('perm_b');
    await settle();
    expect(
      events.whereType<PermissionRequestReceived>().map((e) => (e.request.permissionId, e.resent)),
      [('perm_a', false), ('perm_b', false)],
    );

    first.drop();
    await settle();
    expect(statuses.map((s) => s.phase), contains(BridgePhase.waiting));
    final second = bridge.sockets.last;
    expect(second, isNot(same(first)));
    expect(second.initialize['params']!, containsPair('lastSeq', 5));

    // perm_b was answered elsewhere meanwhile; only perm_a is still pending.
    events.clear();
    second
      ..welcome(latestSeq: 6, replay: 1, pending: 1)
      ..update(6)
      ..askPermission('perm_a');
    await settle();
    expect(events[0], isA<BridgeConnected>());
    expect((events[1] as SessionUpdateReceived).replayed, isTrue);
    final resent = events[2] as PermissionRequestReceived;
    expect(resent.request.permissionId, 'perm_a');
    expect(resent.resent, isTrue);
    expect((events[3] as PendingPermissionsSynced).pendingIds, {'perm_a'});
    expect(client.status.phase, BridgePhase.connected);
  });

  test('a refused token stops the reconnect loop', () async {
    client.connect(pairing);
    await settle();
    final socket = bridge.sockets.single;
    socket.replyError(socket.initialize, RpcErrorCode.authRequired, 'send initialize with a valid token first');
    await settle();
    expect(client.status.phase, BridgePhase.authFailed);
    expect(client.status.error, contains('valid token'));
    expect(bridge.sockets, hasLength(1));
  });

  test('a 4401 close without an error response also means a bad token', () async {
    client.connect(pairing);
    await settle();
    bridge.sockets.single.drop(BridgeCloseCode.unauthorized);
    await settle();
    expect(client.status.phase, BridgePhase.authFailed);
    expect(bridge.sockets, hasLength(1));
  });

  test('connection failures are retried with the status showing why', () async {
    bridge.refuse = true;
    client.connect(pairing);
    await settle();
    expect(client.status.phase, isIn([BridgePhase.waiting, BridgePhase.connecting]));
    expect(statuses.where((s) => s.phase == BridgePhase.waiting).first.error, contains('refused'));
    bridge.refuse = false;
    await settle();
    bridge.sockets.last.welcome();
    await settle();
    expect(client.status.phase, BridgePhase.connected);
  });

  test('a bridge with a new database starts the replay over', () async {
    final first = await connected();
    first.update(10);
    await settle();
    first.drop();
    await settle();
    final second = bridge.sockets.last;
    expect(second.initialize['params']!, containsPair('lastSeq', 10));
    second.welcome(latestSeq: 3); // counts from scratch
    await settle();
    expect(events.whereType<BridgeHistoryReset>(), hasLength(1));
    expect(second.closed, isTrue);
    final third = bridge.sockets.last;
    expect(third.initialize['params']!, containsPair('lastSeq', null));
    third
      ..welcome(latestSeq: 3, replay: 1)
      ..update(3);
    await settle();
    expect(seqs(), [10, 3]);
  });

  test('requests resolve with their result or fail with the JSON-RPC error', () async {
    final socket = await connected();
    final folders = client.listFolders(r'C:\projeler');
    await settle();
    final request = socket.lastRequest('folders/list');
    expect(request['params'], {'path': r'C:\projeler'});
    socket.reply(request, {
      'path': r'C:\projeler',
      'parent': null,
      'folders': [
        {'name': 'app', 'path': r'C:\projeler\app'},
      ],
      'truncated': false,
    });
    expect((await folders).folders.single.name, 'app');

    final created = client.newSession(cwd: r'C:\dışarı', agent: 'claude');
    await settle();
    final newRequest = socket.lastRequest('session/new');
    expect(newRequest['params'], {'cwd': r'C:\dışarı', 'agent': 'claude'});
    socket.replyError(newRequest, RpcErrorCode.pathNotAllowed, 'klasör izinli kökler dışında');
    await expectLater(
      created,
      throwsA(
        isA<RpcException>()
            .having((e) => e.code, 'code', RpcErrorCode.pathNotAllowed)
            .having((e) => e.method, 'method', 'session/new'),
      ),
    );
  });

  test('pending requests fail when the connection drops; none are sent while offline', () async {
    final socket = await connected();
    final prompt = client.prompt('sess_1', 'merhaba');
    await settle();
    expect(socket.lastRequest('session/prompt')['params'], {
      'sessionId': 'sess_1',
      'prompt': [
        {'type': 'text', 'text': 'merhaba'},
      ],
    });
    socket.drop();
    await expectLater(prompt, throwsA(isA<BridgeDisconnectedException>()));
    await expectLater(client.listSessions(), throwsA(isA<BridgeDisconnectedException>()));
  });

  test('approval answers go back under the request id', () async {
    final socket = await connected();
    socket.askPermission('perm_7a');
    await settle();
    final request = events.whereType<PermissionRequestReceived>().single.request;
    expect(client.answerPermission(request, PermissionDecision.deny, note: 'Önce testleri çalıştır.'), isTrue);
    expect(socket.sent.last, {
      'jsonrpc': '2.0',
      'id': 'perm_7a',
      'result': {
        'outcome': {'outcome': 'selected', 'optionId': 'deny'},
        'message': 'Önce testleri çalıştır.',
      },
    });
    socket.drop();
    await settle();
    expect(client.answerPermission(request, PermissionDecision.allow), isFalse);
  });

  test('unknown requests from the bridge get a method-not-found error', () async {
    final socket = await connected();
    socket.push({'jsonrpc': '2.0', 'id': 'x1', 'method': 'fs/read_text_file', 'params': <String, Object?>{}});
    await settle();
    expect(socket.sent.last['error'], containsPair('code', RpcErrorCode.methodNotFound));
  });

  test('presence/changed emits PresenceChanged and ignores invalid payloads', () async {
    final socket = await connected();
    socket.push({'jsonrpc': '2.0', 'method': 'presence/changed', 'params': {'atPc': true}});
    socket.push({'jsonrpc': '2.0', 'method': 'presence/changed', 'params': {'atPc': 'yes'}});
    socket.push({'jsonrpc': '2.0', 'method': 'presence/changed', 'params': {'atPc': false}});
    await settle();
    expect(events.whereType<PresenceChanged>().map((e) => e.atPc), [true, false]);
  });

  test('runVerification sends only sessionId and parses the result', () async {
    final socket = await connected();
    final running = client.runVerification('sess_1');
    await settle();
    final request = socket.lastRequest('verification/run');
    expect(request['params'], {'sessionId': 'sess_1'});
    socket.reply(request, {
      'state': 'passed',
      'command': 'pytest',
      'exitCode': 0,
      'durationMs': 4200,
      'tail': 'ok',
    });
    final outcome = await running;
    expect(outcome.state, VerificationState.passed);
    expect(outcome.command, 'pytest');
    expect(outcome.exitCode, 0);
    expect(outcome.durationMs, 4200);
    expect(outcome.tail, 'ok');
  });

  test('disconnect stops reconnecting and forgets the position', () async {
    final socket = await connected();
    socket.update(7);
    await settle();
    await client.disconnect();
    await settle();
    expect(socket.closed, isTrue);
    expect(client.status.phase, BridgePhase.idle);
    expect(client.lastSeq, isNull);
    expect(bridge.sockets, hasLength(1));
  });

  group('several addresses', () {
    test('tries the Tailscale address first and uses it when it answers', () async {
      client.connect(tailscalePairing);
      await settle();
      expect(bridge.attempts.map((u) => u.toString()), ['wss://pc.tail1234.ts.net/ws']);
      bridge.sockets.single.welcome();
      await settle();
      expect(client.status.address, tailscalePairing.addresses.first);
    });

    test('falls back to the local address when Tailscale does not answer', () async {
      bridge.unreachable.add('pc.tail1234.ts.net');
      client.connect(tailscalePairing);
      await settle();
      expect(bridge.attempts.map((u) => u.toString()), ['wss://pc.tail1234.ts.net/ws', 'ws://127.0.0.1:8765/ws']);
      bridge.sockets.single.welcome();
      await settle();
      expect(client.status.phase, BridgePhase.connected);
      expect(client.status.address, tailscalePairing.addresses.last);
    });

    test('when none answers, waits and starts again from the first', () async {
      bridge.unreachable.addAll(['pc.tail1234.ts.net', '127.0.0.1']);
      client = BridgeClient(connector: bridge.connect, backoff: const [Duration(hours: 1)]);
      client.connect(tailscalePairing);
      await settle();
      expect(client.status.phase, BridgePhase.waiting);
      expect(client.status.error, contains('https://pc.tail1234.ts.net: '));
      expect(client.status.error, contains('127.0.0.1:8765: '));
      expect(bridge.attempts, hasLength(2));

      bridge.unreachable.clear();
      client.retryNow();
      await settle();
      expect(bridge.attempts.map((u) => u.host).toList(), ['pc.tail1234.ts.net', '127.0.0.1', 'pc.tail1234.ts.net']);
      bridge.sockets.single.welcome();
      await settle();
      expect(client.status.address?.isTailscale, isTrue);
    });

    test('a token refusal is final; the other address has the same token', () async {
      client.connect(tailscalePairing);
      await settle();
      final socket = bridge.sockets.single;
      socket.push({
        'jsonrpc': '2.0',
        'id': socket.initialize['id'],
        'error': {'code': -32000, 'message': 'send initialize with a valid token first'},
      });
      socket.drop(4401);
      await settle();
      expect(client.status.phase, BridgePhase.authFailed);
      expect(bridge.attempts, hasLength(1));
    });
  });

  group('reconnect resilience', () {
    test('stop/start keeps retrying forever with backoff capped at 30 s and resets after reconnect', () async {
      var clock = DateTime.utc(2026, 12, 29, 20, 0);
      client = BridgeClient(connector: bridge.connect, now: () => clock);
      final recorded = <BridgeStatus>[];
      client.statusChanges.listen(recorded.add);

      client.connect(pairing);
      await settle();
      final first = bridge.sockets.last
        ..welcome(latestSeq: 9)
        ..update(9);
      await settle();
      expect(client.status.phase, BridgePhase.connected);

      // Stop the bridge and fail 10 times using the real defaultBackoff.
      bridge.refuse = true;
      first.drop();
      await settle();

      final waits = <Duration>[];
      for (var i = 0; i < 10; i++) {
        expect(client.status.phase, BridgePhase.waiting);
        final wait = client.status.retryAt!.difference(clock);
        waits.add(wait);
        clock = client.status.retryAt!;
        if (i < 9) {
          client.retryNow();
          await settle();
        }
      }
      expect(waits, const [
        Duration(seconds: 1),
        Duration(seconds: 2),
        Duration(seconds: 5),
        Duration(seconds: 10),
        Duration(seconds: 20),
        Duration(seconds: 30),
        Duration(seconds: 30),
        Duration(seconds: 30),
        Duration(seconds: 30),
        Duration(seconds: 30),
      ]);

      // Start the bridge again and resume (foreground retryNow wakes sleep immediately).
      bridge.refuse = false;
      client.retryNow();
      await settle();
      final restarted = bridge.sockets.last;
      expect(restarted.initialize['params'], containsPair('lastSeq', 9));
      restarted.welcome(latestSeq: 9);
      await settle();
      expect(client.status.phase, BridgePhase.connected);

      // Dropping again starts backoff from 1 s.
      bridge.refuse = true;
      restarted.drop();
      await settle();
      expect(client.status.phase, BridgePhase.waiting);
      expect(client.status.retryAt!.difference(clock), const Duration(seconds: 1));
      expect(recorded.any((s) => s.phase == BridgePhase.waiting), isTrue);
    });

    test('retryNow called while a connect attempt is in flight triggers an immediate retry when it fails', () async {
      final gate = Completer<void>();
      var calls = 0;
      Future<BridgeSocket> gatedConnect(Uri uri) async {
        calls++;
        if (calls == 1) {
          await gate.future;
          throw StateError('first attempt stalled and failed');
        }
        return FakeSocket();
      }

      var clock = DateTime.utc(2026, 12, 29, 20, 0);
      client = BridgeClient(
        connector: gatedConnect,
        backoff: const [Duration(hours: 1)],
        now: () => clock,
      );
      client.connect(pairing);
      await settle();
      expect(client.status.phase, BridgePhase.connecting);
      expect(calls, 1);

      // App resumes while the first attempt is still in flight.
      client.retryNow();
      gate.complete();
      await settle();

      expect(calls, 2);
      expect(client.status.phase, BridgePhase.connecting);
    });
  });
}
