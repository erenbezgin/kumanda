import 'dart:convert';
import 'dart:typed_data';

import 'package:flutter_test/flutter_test.dart';
import 'package:kumanda/protocol/bridge_client.dart';
import 'package:kumanda/protocol/terminal_models.dart';

import '../support/fake_bridge.dart';

void main() {
  final sampleKey = Uint8List.fromList(List<int>.generate(32, (i) => i));
  final sampleKeyB64Unpadded = base64Url.encode(sampleKey).replaceAll('=', '');
  final sampleKeyB64Padded = base64Url.encode(sampleKey);

  group('terminal QR key parsing', () {
    test('accepts valid padded and unpadded kumanda-terminal:1: payloads', () {
      expect(parseTerminalKeyQr('kumanda-terminal:1:$sampleKeyB64Unpadded'), sampleKey);
      expect(parseTerminalKeyQr('  kumanda-terminal:1:$sampleKeyB64Padded\n'), sampleKey);
      expect(parseTerminalKeyInput('kumanda-terminal:1:$sampleKeyB64Unpadded'), sampleKey);
      expect(parseTerminalKeyInput(sampleKeyB64Unpadded), sampleKey);
    });

    for (final (name, value) in [
      ('wrong prefix', 'http://127.0.0.1:8765/#token=abc'),
      ('wrong version', 'kumanda-terminal:2:$sampleKeyB64Unpadded'),
      ('short key', 'kumanda-terminal:1:${base64Url.encode(Uint8List(16))}'),
      ('long key', 'kumanda-terminal:1:${base64Url.encode(Uint8List(33))}'),
      ('empty key', 'kumanda-terminal:1:'),
      ('spaces inside', 'kumanda-terminal:1:abcd efgh'),
      ('non-base64url chars', 'kumanda-terminal:1:${sampleKeyB64Unpadded.substring(0, 42)}+'),
      ('too much padding', 'kumanda-terminal:1:$sampleKeyB64Unpadded==='),
    ]) {
      test('rejects $name without echoing input', () {
        expect(
          () => parseTerminalKeyQr(value),
          throwsA(
            isA<FormatException>().having((e) => e.message, 'message', isNot(contains(sampleKeyB64Unpadded))),
          ),
        );
      });
    }

    test('builds exact unlock message and unpadded base64url MAC', () {
      final msg = terminalUnlockMessage('nonce-123');
      expect(utf8.decode(msg), 'kumanda-terminal-unlock-v1\x00nonce-123');
      final mac = Uint8List.fromList(List<int>.generate(32, (i) => 255 - i));
      final encoded = encodeTerminalProofMac(mac);
      expect(encoded, isNot(contains('=')));
      expect(encoded, isNot(contains('+')));
      expect(encoded, isNot(contains('/')));
    });

    test('splitUtf8Chunks never splits multi-byte runes', () {
      final text = 'şğıöüç😀abc';
      final chunks = splitUtf8Chunks(text, maxBytes: 5);
      expect(chunks.join(), text);
      for (final chunk in chunks) {
        expect(utf8.encode(chunk).length, lessThanOrEqualTo(5));
      }
    });

    test('containsLineBreak detects LF and CR', () {
      expect(containsLineBreak('echo ok'), isFalse);
      expect(containsLineBreak('echo a\necho b'), isTrue);
      expect(containsLineBreak('echo a\recho b'), isTrue);
      expect(containsLineBreak('echo a\r\n'), isTrue);
    });
  });

  group('BridgeClient terminal RPCs and notifications', () {
    late FakeBridge bridge;
    late BridgeClient client;
    late List<BridgeEvent> events;

    setUp(() {
      bridge = FakeBridge();
      client = BridgeClient(connector: bridge.connect, backoff: const [Duration.zero]);
      events = [];
      client.events.listen(events.add);
    });

    tearDown(() => client.dispose());

    Future<FakeSocket> connected() async {
      client.connect(pairing);
      await settle();
      final socket = bridge.sockets.last;
      socket.welcome();
      await settle();
      return socket;
    }

    test('sends terminal/ack as a notification with no id', () async {
      final socket = await connected();
      expect(client.terminalAck('term_1', 65536), isTrue);
      final frame = socket.lastRequest('terminal/ack');
      expect(frame.containsKey('id'), isFalse);
      expect(frame['params'], {'terminalId': 'term_1', 'offset': 65536});
    });

    test('sends all terminal/* requests and parses results', () async {
      final socket = await connected();

      final challengeFuture = client.terminalChallenge();
      await settle();
      socket.reply(socket.lastRequest('terminal/challenge'), {
        'nonce': 'n1',
        'expiresInSeconds': 60,
      });
      final challenge = await challengeFuture;
      expect(challenge.nonce, 'n1');
      expect(challenge.expiresInSeconds, 60);

      final unlockFuture = client.terminalUnlock(nonce: 'n1', mac: 'mac1');
      await settle();
      final unlockReq = socket.lastRequest('terminal/unlock');
      expect(unlockReq['params'], {'nonce': 'n1', 'mac': 'mac1'});
      socket.reply(unlockReq, {'grant': 'secret-grant', 'idleSeconds': 600});
      final unlocked = await unlockFuture;
      expect(unlocked.grant, 'secret-grant');
      expect(unlocked.toString(), isNot(contains('secret-grant')));

      final resumeFuture = client.terminalUnlockWithGrant('secret-grant');
      await settle();
      final resumeReq = socket.lastRequest('terminal/unlock');
      expect(resumeReq['params'], {'grant': 'secret-grant'});
      socket.reply(resumeReq, {'grant': 'secret-grant', 'idleSeconds': 600});
      await resumeFuture;

      final openFuture = client.terminalOpen(cwd: r'C:\proj', cols: 80, rows: 24);
      await settle();
      final openReq = socket.lastRequest('terminal/open');
      expect(openReq['params'], {'cwd': r'C:\proj', 'cols': 80, 'rows': 24});
      socket.reply(openReq, {
        'terminalId': 'term_1',
        'shell': 'powershell',
        'cwd': r'C:\proj',
        'cols': 80,
        'rows': 24,
      });
      expect((await openFuture).terminalId, 'term_1');

      final listFuture = client.terminalList();
      await settle();
      socket.reply(socket.lastRequest('terminal/list'), {
        'terminals': [
          {
            'terminalId': 'term_1',
            'cwd': r'C:\proj',
            'createdAt': '2026-12-30T00:00:00.000Z',
            'state': 'running',
            'exitCode': null,
            'start': 0,
            'end': 42,
          },
        ],
      });
      expect((await listFuture).single.end, 42);

      final attachFuture = client.terminalAttach('term_1', fromOffset: 42);
      await settle();
      final attachReq = socket.lastRequest('terminal/attach');
      expect(attachReq['params'], {'terminalId': 'term_1', 'fromOffset': 42});
      socket.reply(attachReq, {'start': 0, 'end': 42, 'cols': 80, 'rows': 24});
      expect((await attachFuture).cols, 80);

      final detachFuture = client.terminalDetach('term_1');
      await settle();
      socket.reply(socket.lastRequest('terminal/detach'), <String, Object?>{});
      await detachFuture;

      final inputFuture = client.terminalInput('term_1', 'ls\r');
      await settle();
      final inputReq = socket.lastRequest('terminal/input');
      expect(inputReq['params'], {'terminalId': 'term_1', 'data': 'ls\r'});
      socket.reply(inputReq, <String, Object?>{});
      await inputFuture;

      final resizeFuture = client.terminalResize(terminalId: 'term_1', cols: 100, rows: 30);
      await settle();
      final resizeReq = socket.lastRequest('terminal/resize');
      expect(resizeReq['params'], {'terminalId': 'term_1', 'cols': 100, 'rows': 30});
      socket.reply(resizeReq, <String, Object?>{});
      await resizeFuture;

      final closeFuture = client.terminalClose('term_1');
      await settle();
      socket.reply(socket.lastRequest('terminal/close'), <String, Object?>{});
      await closeFuture;
    });

    test('emits terminal/output, terminal/exited, and terminal/locked events', () async {
      final socket = await connected();
      socket
        ..push({
          'jsonrpc': '2.0',
          'method': 'terminal/output',
          'params': {'terminalId': 'term_1', 'offset': 0, 'end': 5, 'data': 'hello', 'gap': 0},
        })
        ..push({
          'jsonrpc': '2.0',
          'method': 'terminal/exited',
          'params': {'terminalId': 'term_1', 'exitCode': 0, 'reason': 'exited'},
        })
        ..push({
          'jsonrpc': '2.0',
          'method': 'terminal/locked',
          'params': {'reason': 'idle'},
        });
      await settle();

      final output = events.whereType<TerminalOutputReceived>().single.event;
      expect(output.offset, 0);
      expect(output.end, 5);
      expect(output.data, 'hello');
      expect(output.gap, 0);

      final exited = events.whereType<TerminalExitedReceived>().single.event;
      expect(exited.exitCode, 0);
      expect(exited.reason, 'exited');

      final locked = events.whereType<TerminalLockedReceived>().single.event;
      expect(locked.reason, 'idle');
    });
  });
}
