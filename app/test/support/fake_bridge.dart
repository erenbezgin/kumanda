/// A scripted stand-in for the bridge: one [FakeSocket] per connection attempt.
library;

import 'dart:async';
import 'dart:convert';

import 'package:kumanda/protocol/json.dart';
import 'package:kumanda/protocol/pairing.dart';
import 'package:kumanda/protocol/transport.dart';

const token = 'test-token-0123456789-abcdefghijklmnopqrstuv';
const pairing = Pairing(addresses: [BridgeAddress(host: '127.0.0.1', port: 8765)], token: token);

/// The pairing a Tailscale QR code gives: wss on the tailnet first, then local.
const tailscalePairing = Pairing(
  addresses: [
    BridgeAddress(host: 'pc.tail1234.ts.net', port: 443, secure: true),
    BridgeAddress(host: '127.0.0.1', port: 8765),
  ],
  token: token,
);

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

/// Hands out a new [FakeSocket] per connection attempt, or fails while [refuse]
/// is set or for hosts in [unreachable].
class FakeBridge {
  final List<FakeSocket> sockets = [];
  final List<Uri> attempts = [];
  final Set<String> unreachable = {};
  bool refuse = false;

  Future<BridgeSocket> connect(Uri uri) async {
    attempts.add(uri);
    if (refuse || unreachable.contains(uri.host)) throw StateError('connection refused');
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
