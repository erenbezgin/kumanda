import 'dart:convert';

import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:kumanda/l10n/strings.dart';
import 'package:kumanda/protocol/bridge_client.dart';
import 'package:kumanda/protocol/jsonrpc.dart';
import 'package:kumanda/protocol/terminal_models.dart';
import 'package:kumanda/state/bridge_store.dart';
import 'package:kumanda/state/pairing_storage.dart';
import 'package:kumanda/state/providers.dart';
import 'package:kumanda/state/terminal_controller.dart';
import 'package:kumanda/state/terminal_key_platform.dart';

import '../support/fake_bridge.dart';
import '../support/fake_terminal_key.dart';

void main() {
  late FakeBridge bridge;
  late FakeTerminalKeyPlatform fakeKey;
  late ProviderContainer container;
  late DateTime clock;

  TerminalController controller() => container.read(terminalControllerProvider.notifier);
  TerminalState state() => container.read(terminalControllerProvider);

  setUp(() async {
    bridge = FakeBridge();
    fakeKey = FakeTerminalKeyPlatform();
    clock = DateTime.utc(2026, 12, 30, 1, 0, 0);
    container = ProviderContainer(
      overrides: [
        bridgeClientProvider.overrideWithValue(
          BridgeClient(connector: bridge.connect, backoff: const [Duration.zero]),
        ),
        pairingStorageProvider.overrideWithValue(MemoryPairingStorage(pairing)),
        terminalKeyPlatformProvider.overrideWithValue(fakeKey),
        terminalClockProvider.overrideWithValue(() => clock),
        terminalAckIdleDelayProvider.overrideWithValue(const Duration(milliseconds: 20)),
      ],
    );
    addTearDown(container.dispose);
    container.listen(bridgeStoreProvider, (_, _) {});
    container.listen(terminalControllerProvider, (_, _) {});
    await settle();
  });

  Future<FakeSocket> unlockAndOpen({
    String grant = 'grant-1',
    String terminalId = 'term_1',
    String cwd = r'C:\proj',
  }) async {
    final socket = bridge.sockets.last;
    welcomeWithTerminal(socket, enabled: true, paired: true);
    await settle();

    final unlockFuture = controller().unlock();
    await settle();
    socket.reply(socket.lastRequest('terminal/challenge'), {
      'nonce': 'nonce-abc',
      'expiresInSeconds': 60,
    });
    await settle();
    final unlockReq = socket.lastRequest('terminal/unlock');
    expect(unlockReq['params'], {
      'nonce': 'nonce-abc',
      'mac': encodeTerminalProofMac(fakeKey.macToReturn),
    });
    expect(
      utf8.decode(fakeKey.lastSignedMessage!),
      'kumanda-terminal-unlock-v1\x00nonce-abc',
    );
    socket.reply(unlockReq, {'grant': grant, 'idleSeconds': 600});
    await settle();
    socket.reply(socket.lastRequest('terminal/list'), {'terminals': const <Object>[]});
    expect(await unlockFuture, isTrue);

    final openFuture = controller().openTab(cwd);
    await settle();
    socket.reply(socket.lastRequest('terminal/open'), {
      'terminalId': terminalId,
      'shell': 'powershell',
      'cwd': cwd,
      'cols': 80,
      'rows': 24,
    });
    expect(await openFuture, isNotNull);
    return socket;
  }

  test('terminal_asks_again_after_lock', () async {
    final socket = await unlockAndOpen();
    expect(state().unlocked, isTrue);
    expect(fakeKey.signCalls, 1);

    // 1. Bridge sends terminal/locked.
    socket.push({
      'jsonrpc': '2.0',
      'method': 'terminal/locked',
      'params': {'reason': 'idle'},
    });
    await settle();
    expect(state().unlocked, isFalse);
    expect(state().lockReason, TerminalLockReason.idle);

    // Reconnecting while locked must NOT send unlock with a cached grant.
    socket.drop();
    await settle();
    final second = bridge.sockets.last;
    welcomeWithTerminal(second, enabled: true, paired: true);
    await settle();
    expect(second.sent.where((m) => m['method'] == 'terminal/unlock'), isEmpty);

    // Unlocking again requires a fresh biometric sign.
    final unlock2 = controller().unlock();
    await settle();
    second.reply(second.lastRequest('terminal/challenge'), {
      'nonce': 'nonce-2',
      'expiresInSeconds': 60,
    });
    await settle();
    second.reply(second.lastRequest('terminal/unlock'), {
      'grant': 'grant-2',
      'idleSeconds': 600,
    });
    await settle();
    second.reply(second.lastRequest('terminal/list'), {'terminals': const <Object>[]});
    await unlock2;
    expect(fakeKey.signCalls, 2);
    expect(state().unlocked, isTrue);

    // 2. Background <= 60 s keeps unlocked.
    controller().onAppPaused();
    clock = clock.add(const Duration(seconds: 60));
    controller().onAppResumed();
    expect(state().unlocked, isTrue);

    // 3. Background > 60 s locks and asks again.
    controller().onAppPaused();
    clock = clock.add(const Duration(seconds: 61));
    controller().onAppResumed();
    expect(state().unlocked, isFalse);
    expect(state().lockReason, TerminalLockReason.background);

    // 4. Screen off locks immediately.
    final unlock3 = controller().unlock();
    await settle();
    second.reply(second.lastRequest('terminal/challenge'), {
      'nonce': 'nonce-3',
      'expiresInSeconds': 60,
    });
    await settle();
    second.reply(second.lastRequest('terminal/unlock'), {
      'grant': 'grant-3',
      'idleSeconds': 600,
    });
    await settle();
    second.reply(second.lastRequest('terminal/list'), {'terminals': const <Object>[]});
    await unlock3;
    expect(state().unlocked, isTrue);

    fakeKey.emitScreenOff();
    await settle();
    expect(state().unlocked, isFalse);
    expect(state().lockReason, TerminalLockReason.screenOff);
  });

  test('resume follows initialize -> unlock{grant} -> list -> attach without loss or repeat', () async {
    final first = await unlockAndOpen(grant: 'grant-resume');
    first.push({
      'jsonrpc': '2.0',
      'method': 'terminal/output',
      'params': {'terminalId': 'term_1', 'offset': 0, 'end': 6, 'data': 'hello ', 'gap': 0},
    });
    await settle();
    expect(state().activeTab!.lastEnd, 6);

    first.drop();
    await settle();
    final second = bridge.sockets.last;
    welcomeWithTerminal(second, enabled: true, paired: true);
    await settle();

    // Order step 2: unlock {grant}.
    final unlockReq = second.lastRequest('terminal/unlock');
    expect(unlockReq['params'], {'grant': 'grant-resume'});
    second.reply(unlockReq, {'grant': 'grant-resume', 'idleSeconds': 600});
    await settle();

    // Order step 3: terminal/list.
    final listReq = second.lastRequest('terminal/list');
    second.reply(listReq, {
      'terminals': [
        {
          'terminalId': 'term_1',
          'cwd': r'C:\proj',
          'createdAt': '2026-12-30T00:00:00.000Z',
          'state': 'running',
          'exitCode': null,
          'start': 0,
          'end': 11,
        },
      ],
    });
    await settle();

    // A size seen before attaching waits: the bridge would refuse it now.
    state().activeTab!.terminal.resize(60, 30);
    await settle();

    // Order step 4: terminal/attach with last received end.
    final attachReq = second.lastRequest('terminal/attach');
    expect(attachReq['params'], {'terminalId': 'term_1', 'fromOffset': 6});
    second.reply(attachReq, {'start': 0, 'end': 11, 'cols': 80, 'rows': 24});
    await settle();

    expect(
      second.sent.map((m) => m['method']).toList(),
      ['initialize', 'terminal/unlock', 'terminal/list', 'terminal/attach', 'terminal/resize'],
    );
    expect(second.lastRequest('terminal/resize')['params'], {
      'terminalId': 'term_1',
      'cols': 60,
      'rows': 30,
    });
    expect(fakeKey.signCalls, 1);

    // Duplicate chunk is skipped; continuation chunk is appended once.
    second
      ..push({
        'jsonrpc': '2.0',
        'method': 'terminal/output',
        'params': {'terminalId': 'term_1', 'offset': 0, 'end': 6, 'data': 'hello ', 'gap': 0},
      })
      ..push({
        'jsonrpc': '2.0',
        'method': 'terminal/output',
        'params': {'terminalId': 'term_1', 'offset': 6, 'end': 11, 'data': 'world', 'gap': 0},
      });
    await settle();

    final text = state().activeTab!.terminal.buffer.getText();
    expect(text, contains('hello world'));
    expect('hello '.allMatches(text).length, 1);
    expect(state().activeTab!.lastEnd, 11);
  });

  test('gap resets the emulator and shows skipped output notice', () async {
    final socket = await unlockAndOpen();
    final beforeTerminal = state().activeTab!.terminal;
    socket.push({
      'jsonrpc': '2.0',
      'method': 'terminal/output',
      'params': {'terminalId': 'term_1', 'offset': 0, 'end': 10, 'data': 'OLD_OUTPUT', 'gap': 0},
    });
    await settle();
    expect(beforeTerminal.buffer.getText(), contains('OLD_OUTPUT'));

    socket.push({
      'jsonrpc': '2.0',
      'method': 'terminal/output',
      'params': {
        'terminalId': 'term_1',
        'offset': 1000,
        'end': 1010,
        'data': 'NEW_OUTPUT',
        'gap': 990,
      },
    });
    await settle();

    final afterTerminal = state().activeTab!.terminal;
    expect(identical(afterTerminal, beforeTerminal), isFalse);
    final text = afterTerminal.buffer.getText();
    expect(text, isNot(contains('OLD_OUTPUT')));
    expect(text, contains(S.terminalOutputSkipped));
    expect(text, contains('NEW_OUTPUT'));
    expect(state().activeTab!.lastEnd, 1010);
  });

  test('acks every 64 KB and when idle using received offsets only', () async {
    final socket = await unlockAndOpen();

    // Multi-byte Turkish text: string length is small, received offset is 40000.
    socket.push({
      'jsonrpc': '2.0',
      'method': 'terminal/output',
      'params': {'terminalId': 'term_1', 'offset': 0, 'end': 40000, 'data': 'şğıöüç', 'gap': 0},
    });
    await settle();
    expect(socket.sent.where((m) => m['method'] == 'terminal/ack'), isEmpty);

    // Reaching 64 KB triggers an immediate notification ack (no id).
    socket.push({
      'jsonrpc': '2.0',
      'method': 'terminal/output',
      'params': {'terminalId': 'term_1', 'offset': 40000, 'end': 65536, 'data': 'a', 'gap': 0},
    });
    await settle();
    final acks = socket.sent.where((m) => m['method'] == 'terminal/ack').toList();
    expect(acks, hasLength(1));
    expect(acks.single.containsKey('id'), isFalse);
    expect(acks.single['params'], {'terminalId': 'term_1', 'offset': 65536});

    // Smaller chunk acks once idle.
    socket.push({
      'jsonrpc': '2.0',
      'method': 'terminal/output',
      'params': {'terminalId': 'term_1', 'offset': 65536, 'end': 65600, 'data': 'b', 'gap': 0},
    });
    await settle();
    expect(socket.sent.where((m) => m['method'] == 'terminal/ack'), hasLength(1));
    await Future<void>.delayed(const Duration(milliseconds: 40));
    await settle();
    final afterIdle = socket.sent.where((m) => m['method'] == 'terminal/ack').toList();
    expect(afterIdle, hasLength(2));
    expect(afterIdle.last.containsKey('id'), isFalse);
    expect(afterIdle.last['params'], {'terminalId': 'term_1', 'offset': 65600});
  });

  test('sticky Ctrl transforms next char once and ignores emulator query replies', () async {
    final socket = await unlockAndOpen();
    controller().toggleCtrlSticky();
    expect(state().ctrlSticky, isTrue);

    // Device attributes query triggers synchronous reply during write(); must not consume Ctrl.
    socket.push({
      'jsonrpc': '2.0',
      'method': 'terminal/output',
      'params': {'terminalId': 'term_1', 'offset': 0, 'end': 3, 'data': '\x1b[c', 'gap': 0},
    });
    await settle();
    expect(state().ctrlSticky, isTrue);

    // Three queries xterm answers by itself: none may postpone the idle lock.
    socket.push({
      'jsonrpc': '2.0',
      'method': 'terminal/output',
      'params': {'terminalId': 'term_1', 'offset': 3, 'end': 11, 'data': '\x1b[=c\x1b[18t', 'gap': 0},
    });
    await settle();
    final replies = socket.sent.where((m) => m['method'] == 'terminal/input').toList();
    expect(replies, isNotEmpty);
    expect(replies.every((m) => (m['params'] as Map)['auto'] == true), isTrue);

    final inputsBefore = socket.sent.where((m) => m['method'] == 'terminal/input').length;
    state().activeTab!.terminal.textInput('c');
    await settle();
    expect(state().ctrlSticky, isFalse);

    state().activeTab!.terminal.textInput('c');
    await settle();

    final inputs = socket.sent.where((m) => m['method'] == 'terminal/input').toList();
    expect(inputs.length, inputsBefore + 2);
    expect(inputs[inputsBefore]['params'], {'terminalId': 'term_1', 'data': '\u0003'});
    expect(inputs[inputsBefore + 1]['params'], {'terminalId': 'term_1', 'data': 'c'});
  });

  test('deleting bridge pairing deletes the terminal key and clears tabs', () async {
    await unlockAndOpen();
    await container.read(pairingProvider.notifier).forget();
    await settle();
    expect(fakeKey.deleteKeyCalls, 1);
    expect(state().unlocked, isFalse);
    expect(state().tabs, isEmpty);
  });

  test('OSC 52 sequence is ignored without emitting input', () async {
    final socket = await unlockAndOpen();
    socket.push({
      'jsonrpc': '2.0',
      'method': 'terminal/output',
      'params': {
        'terminalId': 'term_1',
        'offset': 0,
        'end': 24,
        'data': '\x1b]52;c;aGVsbG8=\x07visible',
        'gap': 0,
      },
    });
    await settle();
    expect(state().activeTab!.terminal.buffer.getText(), contains('visible'));
    expect(socket.sent.where((m) => m['method'] == 'terminal/input'), isEmpty);
  });

  test('key invalidated error asks to pair again', () async {
    final socket = bridge.sockets.last;
    welcomeWithTerminal(socket, enabled: true, paired: true);
    await settle();
    fakeKey.signError = const TerminalKeyException(
      TerminalKeyErrorKind.invalidated,
      S.terminalKeyInvalidated,
    );

    final unlockFuture = controller().unlock();
    await settle();
    socket.reply(socket.lastRequest('terminal/challenge'), {
      'nonce': 'nonce-inv',
      'expiresInSeconds': 60,
    });
    expect(await unlockFuture, isFalse);
    expect(state().lockReason, TerminalLockReason.keyInvalidated);
    expect(state().hasKey, isFalse);
    expect(state().lastError, S.terminalKeyInvalidated);
  });

  test('unlock refuses when bridge reports feature switched off or unsupported', () async {
    final socket = bridge.sockets.last;
    welcomeWithTerminal(socket, enabled: false, paired: true);
    await settle();
    expect(await controller().unlock(), isFalse);
    expect(state().lockReason, TerminalLockReason.switchedOff);

    fakeKey.supported = false;
    await controller().ensureKeyStatus(force: true);
    expect(await controller().unlock(), isFalse);
    expect(state().lastError, S.terminalNeedsAndroid11);
  });

  test('unlocked grant does not survive invalid RPC -32015', () async {
    final socket = await unlockAndOpen();
    controller().sendCtrlC();
    await settle();
    socket.push({
      'jsonrpc': '2.0',
      'id': socket.lastRequest('terminal/input')['id'],
      'error': {
        'code': RpcErrorCode.terminalLocked,
        'message': 'locked',
        'data': {'reason': 'idle'},
      },
    });
    await settle();
    expect(state().unlocked, isFalse);
    expect(state().lockReason, TerminalLockReason.idle);
  });
}
