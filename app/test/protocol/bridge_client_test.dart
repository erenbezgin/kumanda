import 'dart:async';
import 'dart:convert';

import 'package:flutter_test/flutter_test.dart';
import 'package:kumanda/protocol/bridge_client.dart';
import 'package:kumanda/protocol/json.dart';
import 'package:kumanda/protocol/jsonrpc.dart';
import 'package:kumanda/protocol/models.dart';
import 'package:kumanda/protocol/pairing.dart';
import 'package:kumanda/protocol/transport.dart';

const token = 'test-token-0123456789-abcdefghijklmnopqrstuv';
const pairing = Pairing(host: '127.0.0.1', port: 8765, token: token);

/// The bridge's end of one WebSocket.
class FakeSocket implements BridgeSocket {
  final _incoming = StreamController<String>();
  final List<Json> sent = [];
  bool closed = false;
  int? _closeCode;

  @override
  Stream<String> get messages => _incoming.stream;

  @override
  void send(String text) {
    if (closed) throw StateError('socket closed');
    sent.add(jsonDecode(text) as Json);
  }

  @override
  Future<void> close([int? code, String? reason]) async => _shut(code);

  @override
  int? get closeCode => _closeCode;

  void _shut(int? code) {
    if (closed) return;
    closed = true;
    _closeCode ??= code;
    unawaited(_incoming.close());
  }

  // ---- what the bridge does
  void push(Json message) => _incoming.add(jsonEncode(message));
  void drop([int code = 1006]) => _shut(code);

  Json get initialize => sent.firstWhere((m) => m['method'] == 'initialize');

  void welcome({int latestSeq = 0, int replay = 0, int pending = 0, List<Json> sessions = const []}) => push({
    'jsonrpc': '2.0',
    'id': initialize['id'],
    'result': {
      'protocolVersion': 1,
      'agentInfo': {'name': 'kumanda-bridge', 'title': 'kumanda bridge', 'version': '0.1.0'},
      'agents': ['claude'],
      'sessions': sessions,
      'latestSeq': latestSeq,
      'replay': {'count': replay, 'truncated': false},
      'pendingPermissions': pending,
      'permissionTimeoutSeconds': 600,
    },
  });

  void update(int seq, {String sessionId = 'sess_1', String text = 'merhaba'}) => push({
    'jsonrpc': '2.0',
    'method': 'session/update',
    'params': {
      'sessionId': sessionId,
      'seq': seq,
      'ts': '2026-11-29T15:18:04.511Z',
      'update': {
        'sessionUpdate': 'agent_message_chunk',
        'content': {'type': 'text', 'text': text},
      },
    },
  });

  void askPermission(String id, {String sessionId = 'sess_1'}) => push({
    'jsonrpc': '2.0',
    'id': id,
    'method': 'session/request_permission',
    'params': {
      'sessionId': sessionId,
      'permissionId': id,
      'toolCall': {'toolCallId': 'toolu_$id', 'toolName': 'Write', 'title': 'Write hello.txt', 'kind': 'edit'},
      'options': [
        {'optionId': 'allow', 'name': 'Allow', 'kind': 'allow_once'},
      ],
      'expiresAt': '2026-11-29T15:28:07.000Z',
    },
  });

  Json lastRequest(String method) => sent.lastWhere((m) => m['method'] == method);

  void reply(Json request, Object? result) =>
      push({'jsonrpc': '2.0', 'id': request['id'], 'result': result});

  void replyError(Json request, int code, String message) => push({
    'jsonrpc': '2.0',
    'id': request['id'],
    'error': {'code': code, 'message': message},
  });
}

/// Hands out a new [FakeSocket] per connection attempt, or fails while [refuse] is set.
class FakeBridge {
  final List<FakeSocket> sockets = [];
  bool refuse = false;

  Future<BridgeSocket> connect(Uri uri) async {
    if (refuse) throw StateError('connection refused');
    final socket = FakeSocket();
    sockets.add(socket);
    return socket;
  }
}

/// Lets queued microtasks and zero-length timers run.
Future<void> settle() async {
  for (var i = 0; i < 30; i++) {
    await Future<void>.delayed(Duration.zero);
  }
}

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
}
