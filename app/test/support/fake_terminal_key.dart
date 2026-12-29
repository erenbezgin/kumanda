/// Fake [TerminalKeyPlatform] and socket helpers for terminal unit/widget tests.
library;

import 'dart:async';
import 'dart:typed_data';

import 'package:kumanda/state/terminal_key_platform.dart';

import 'fake_bridge.dart';

class FakeTerminalKeyPlatform implements TerminalKeyPlatform {
  FakeTerminalKeyPlatform({
    this.supported = true,
    this.hasStoredKey = true,
    Uint8List? macToReturn,
  }) : macToReturn = macToReturn ?? Uint8List.fromList(List<int>.generate(32, (i) => i + 1));

  final _screenOff = StreamController<void>.broadcast();

  bool supported;
  bool hasStoredKey;
  Uint8List macToReturn;
  TerminalKeyException? importError;
  TerminalKeyException? signError;

  int signCalls = 0;
  int deleteKeyCalls = 0;
  int importKeyCalls = 0;
  Uint8List? lastImportedKey;
  Uint8List? lastSignedMessage;

  @override
  Stream<void> get screenOff => _screenOff.stream;

  void emitScreenOff() => _screenOff.add(null);

  @override
  Future<bool> isSupported() async => supported;

  @override
  Future<bool> hasKey() async => supported && hasStoredKey;

  @override
  Future<void> importKey(Uint8List key) async {
    if (!supported) {
      throw const TerminalKeyException(
        TerminalKeyErrorKind.unsupported,
        'Terminal için Android 11 gerekir',
      );
    }
    final error = importError;
    if (error != null) throw error;
    importKeyCalls++;
    lastImportedKey = Uint8List.fromList(key);
    hasStoredKey = true;
  }

  @override
  Future<void> deleteKey() async {
    deleteKeyCalls++;
    hasStoredKey = false;
  }

  @override
  Future<Uint8List> sign(Uint8List message, {String? title, String? subtitle}) async {
    if (!supported) {
      throw const TerminalKeyException(
        TerminalKeyErrorKind.unsupported,
        'Terminal için Android 11 gerekir',
      );
    }
    signCalls++;
    lastSignedMessage = Uint8List.fromList(message);
    final error = signError;
    if (error != null) throw error;
    if (!hasStoredKey) {
      throw const TerminalKeyException(
        TerminalKeyErrorKind.notPaired,
        'Terminal anahtarı eşleştirilmemiş',
      );
    }
    return Uint8List.fromList(macToReturn);
  }

  @override
  void dispose() {
    unawaited(_screenOff.close());
  }
}

void welcomeWithTerminal(
  FakeSocket socket, {
  bool enabled = true,
  bool paired = true,
  int idleSeconds = 600,
  int maxTabs = 4,
  int latestSeq = 0,
}) => socket.push({
  'jsonrpc': '2.0',
  'id': socket.initialize['id'],
  'result': {
    'protocolVersion': 1,
    'agentInfo': {'name': 'kumanda-bridge', 'title': 'kumanda bridge', 'version': '0.1.0'},
    'agents': ['claude'],
    'sessions': const <Object>[],
    'latestSeq': latestSeq,
    'replay': {'count': 0, 'truncated': false},
    'pendingPermissions': 0,
    'permissionTimeoutSeconds': 600,
    'features': {
      'files': {
        'write': false,
        'maxEditBytes': 524288,
        'maxTransferBytes': 104857600,
        'chunkBytes': 262144,
      },
      'terminal': {
        'enabled': enabled,
        'paired': paired,
        'idleSeconds': idleSeconds,
        'maxTabs': maxTabs,
      },
    },
  },
});
