import 'dart:async';
import 'dart:convert';
import 'dart:math' as math;
import 'dart:typed_data';

import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:kumanda/l10n/strings.dart';
import 'package:kumanda/protocol/bridge_client.dart';
import 'package:kumanda/protocol/json.dart';
import 'package:kumanda/protocol/jsonrpc.dart';
import 'package:kumanda/protocol/transport.dart';
import 'package:kumanda/state/bridge_store.dart';
import 'package:kumanda/state/pairing_storage.dart';
import 'package:kumanda/state/providers.dart';
import 'package:kumanda/ui/theme.dart';
import 'package:kumanda/ui/files/file_editor_screen.dart';
import 'package:kumanda/ui/files/file_transfer.dart';
import 'package:kumanda/ui/files/files_screen.dart';

import '../../support/fake_bridge.dart';

Json _featuresJson({bool write = false, int chunkBytes = 262144, int maxTransferBytes = 104857600}) => {
  'files': {
    'write': write,
    'maxEditBytes': 524288,
    'maxTransferBytes': maxTransferBytes,
    'chunkBytes': chunkBytes,
  },
  'terminal': {
    'enabled': false,
    'paired': false,
    'idleSeconds': 600,
    'maxTabs': 4,
  },
};

class _ScriptedFileSocket implements BridgeSocket {
  _ScriptedFileSocket(this._bridge);

  final _ScriptedFileBridge _bridge;
  final _incoming = StreamController<String>();
  final List<Json> sent = [];
  bool closed = false;
  int? _closeCode;

  @override
  Stream<String> get messages => _incoming.stream;

  @override
  int? get closeCode => _closeCode;

  @override
  Future<void> close([int? code, String? reason]) async {
    if (closed) return;
    closed = true;
    _closeCode ??= code;
    unawaited(_incoming.close());
  }

  void push(Json message) {
    if (!closed) _incoming.add(jsonEncode(message));
  }

  void pushFeaturesChanged({bool write = false, int chunkBytes = 262144}) => push({
    'jsonrpc': '2.0',
    'method': 'features/changed',
    'params': {'features': _featuresJson(write: write, chunkBytes: chunkBytes)},
  });

  @override
  void send(String text) {
    if (closed) throw StateError('socket closed');
    final request = jsonDecode(text) as Json;
    sent.add(request);
    final id = request['id'];
    final method = request['method'];
    final params = (request['params'] as Json?) ?? const {};
    if (id == null || method is! String) return;
    Future.microtask(() {
      if (closed) return;
      if (method == 'initialize') {
        push({
          'jsonrpc': '2.0',
          'id': id,
          'result': {
            'protocolVersion': 1,
            'agentInfo': {'name': 'kumanda-bridge', 'title': 'kumanda bridge', 'version': '0.1.0'},
            'agents': ['claude'],
            'sessions': const <Json>[],
            'latestSeq': 0,
            'replay': {'count': 0, 'truncated': false},
            'pendingPermissions': 0,
            'permissionTimeoutSeconds': 600,
            'features': _bridge.features,
          },
        });
        return;
      }
      final handler = _bridge.handlers[method];
      if (handler == null) {
        push({
          'jsonrpc': '2.0',
          'id': id,
          'error': {'code': RpcErrorCode.methodNotFound, 'message': 'unhandled: $method'},
        });
        return;
      }
      try {
        final result = handler(params);
        push({'jsonrpc': '2.0', 'id': id, 'result': result});
      } on RpcException catch (e) {
        push({
          'jsonrpc': '2.0',
          'id': id,
          'error': {
            'code': e.code,
            'message': e.message,
            if (e.data != null) 'data': e.data,
          },
        });
      }
    });
  }
}

class _ScriptedFileBridge {
  _ScriptedFileBridge({Json? features}) : features = features ?? _featuresJson();

  Json features;
  final Map<String, Object? Function(Json params)> handlers = {};
  final List<_ScriptedFileSocket> sockets = [];

  Future<BridgeSocket> connect(Uri uri) async {
    final socket = _ScriptedFileSocket(this);
    sockets.add(socket);
    return socket;
  }

  _ScriptedFileSocket get socket => sockets.last;

  List<Json> calls(String method) => [
    for (final s in sockets)
      for (final m in s.sent)
        if (m['method'] == method) m,
  ];
}

class _FakeFileTransfer implements FileTransferPlatform {
  SaveTarget? nextSaveTarget = const SaveTarget(id: 'save-1', name: 'saved.bin');
  UploadSource? nextUploadSource;
  Uint8List uploadBytes = Uint8List(0);
  String uploadDigest = 'deadbeef';
  int _uploadOffset = 0;

  final List<int> savedBytes = [];
  int resetCount = 0;
  bool finished = false;
  bool deleted = false;
  bool uploadClosed = false;

  @override
  Future<SaveTarget?> pickSaveTarget({
    required String suggestedName,
    String mimeType = 'application/octet-stream',
  }) async => nextSaveTarget;

  @override
  Future<void> resetSaveTarget(String id) async {
    resetCount++;
    savedBytes.clear();
  }

  @override
  Future<void> writeSaveChunk(String id, Uint8List bytes) async {
    savedBytes.addAll(bytes);
  }

  @override
  Future<void> finishSaveTarget(String id, {required bool delete}) async {
    finished = true;
    deleted = delete;
  }

  @override
  Future<UploadSource?> pickUploadSource() async {
    _uploadOffset = 0;
    return nextUploadSource;
  }

  @override
  Future<Uint8List> readUploadChunk(String id, int maxBytes) async {
    if (_uploadOffset >= uploadBytes.length) return Uint8List(0);
    final end = math.min(_uploadOffset + maxBytes, uploadBytes.length);
    final chunk = Uint8List.fromList(uploadBytes.sublist(_uploadOffset, end));
    _uploadOffset = end;
    return chunk;
  }

  @override
  Future<String> finishUploadDigest(String id) async => uploadDigest;

  @override
  Future<void> closeUploadSource(String id) async {
    uploadClosed = true;
  }
}

Future<void> _flush(WidgetTester tester) async {
  for (var i = 0; i < 16; i++) {
    await tester.runAsync(() => Future<void>.delayed(Duration.zero));
    await tester.pump(const Duration(milliseconds: 20));
  }
}

BridgeClient? _client;

/// [testWidgets] that disconnects the client before the pending-timer check.
void _filesTest(String description, WidgetTesterCallback body) => testWidgets(description, (tester) async {
  await body(tester);
  await _client?.disconnect();
  _client = null;
  await _flush(tester);
});

Future<void> _pumpFiles(
  WidgetTester tester, {
  required _ScriptedFileBridge bridge,
  _FakeFileTransfer? transfer,
  Widget home = const FilesScreen(),
}) async {
  tester.view.physicalSize = const Size(1200, 4000);
  addTearDown(tester.view.resetPhysicalSize);
  final client = _client = BridgeClient(
    connector: bridge.connect,
    backoff: const [Duration(hours: 1)],
  );
  await tester.pumpWidget(
    ProviderScope(
      overrides: [
        bridgeClientProvider.overrideWithValue(client),
        pairingStorageProvider.overrideWithValue(MemoryPairingStorage(pairing)),
        fileTransferPlatformProvider.overrideWithValue(transfer ?? _FakeFileTransfer()),
      ],
      child: MaterialApp(
        theme: buildTheme(Brightness.dark),
        home: Consumer(
          builder: (context, ref, _) {
            ref.watch(bridgeStoreProvider);
            return home;
          },
        ),
      ),
    ),
  );
  await _flush(tester);
}

Json _entry(
  String name,
  String path, {
  String type = 'file',
  int? size,
  bool hidden = false,
  bool link = false,
  String? blocked,
}) => {
  'name': name,
  'path': path,
  'type': type,
  'size': blocked == null && type == 'file' ? (size ?? 12) : null,
  'modifiedAt': blocked == null ? '2026-12-29T12:00:00.000Z' : null,
  'hidden': hidden,
  'link': link,
  'blocked': blocked,
};

void main() {
  _filesTest('listing starts at roots, shows folders first, and navigates up', (tester) async {
    final bridge = _ScriptedFileBridge();
    bridge.handlers['files/list'] = (params) {
      final path = params['path'] as String?;
      if (path == null) {
        return {
          'path': null,
          'parent': null,
          'entries': [
            _entry('projeler', r'C:\projeler', type: 'folder'),
            _entry('belgeler', r'C:\belgeler', type: 'folder'),
          ],
          'truncated': false,
        };
      }
      if (path == r'C:\projeler') {
        return {
          'path': r'C:\projeler',
          'parent': null,
          'entries': [
            // Intentionally send a file first to verify folders-first sorting.
            _entry('notes.txt', r'C:\projeler\notes.txt'),
            _entry('app', r'C:\projeler\app', type: 'folder'),
          ],
          'truncated': false,
        };
      }
      return {'path': path, 'parent': r'C:\projeler', 'entries': const <Json>[], 'truncated': false};
    };

    await _pumpFiles(tester, bridge: bridge);

    expect(find.text('projeler'), findsOneWidget);
    expect(find.text('belgeler'), findsOneWidget);
    expect(find.byKey(const ValueKey('files-up-button')), findsNothing);

    await tester.tap(find.text('projeler'));
    await _flush(tester);

    expect(find.byKey(const ValueKey('files-up-button')), findsOneWidget);
    final appY = tester.getTopLeft(find.text('app')).dy;
    final notesY = tester.getTopLeft(find.text('notes.txt')).dy;
    expect(appY, lessThan(notesY));

    await tester.tap(find.byKey(const ValueKey('files-up-button')));
    await _flush(tester);
    expect(find.text('belgeler'), findsOneWidget);
    expect(find.byKey(const ValueKey('files-up-button')), findsNothing);
  });

  _filesTest('blocked entry is greyed with Turkish reason and cannot be opened', (tester) async {
    final bridge = _ScriptedFileBridge();
    bridge.handlers['files/list'] = (params) {
      if (params['path'] == null) {
        return {
          'path': null,
          'parent': null,
          'entries': [_entry('projeler', r'C:\projeler', type: 'folder')],
          'truncated': false,
        };
      }
      return {
        'path': r'C:\projeler',
        'parent': null,
        'entries': [
          _entry('.env', r'C:\projeler\.env', blocked: 'secret_file'),
          _entry('.git', r'C:\projeler\.git', type: 'folder', blocked: 'git_internals'),
          _entry('escape', r'C:\projeler\escape', type: 'folder', blocked: 'outside'),
        ],
        'truncated': false,
      };
    };
    bridge.handlers['files/read'] = (_) => throw StateError('blocked file must not be read');

    await _pumpFiles(tester, bridge: bridge);
    await tester.tap(find.text('projeler'));
    await _flush(tester);

    expect(find.text(S.blockedReason('secret_file')), findsOneWidget);
    expect(find.text(S.blockedReason('git_internals')), findsOneWidget);
    expect(find.text(S.blockedReason('outside')), findsOneWidget);
    expect(find.byIcon(Icons.download_outlined), findsNothing);
    expect(find.byIcon(Icons.delete_outline), findsNothing);

    await tester.tap(find.text('.env'));
    await tester.tap(find.text('.git'));
    await tester.tap(find.text('escape'));
    await _flush(tester);

    expect(bridge.calls('files/read'), isEmpty);
    expect(bridge.calls('files/list'), hasLength(2));
  });

  _filesTest('write_buttons_hidden_when_switched_off', (tester) async {
    final bridge = _ScriptedFileBridge(features: _featuresJson(write: false));
    bridge.handlers['files/list'] = (_) => {
      'path': r'C:\projeler',
      'parent': null,
      'entries': [
        _entry('sub', r'C:\projeler\sub', type: 'folder'),
        _entry('notes.txt', r'C:\projeler\notes.txt'),
      ],
      'truncated': false,
    };
    bridge.handlers['files/read'] = (_) => {
      'path': r'C:\projeler\notes.txt',
      'text': 'merhaba',
      'encoding': 'utf-8',
      'eol': 'lf',
      'editable': true,
      'size': 7,
      'version': 'h:v1',
    };

    await _pumpFiles(tester, bridge: bridge, home: const FilesScreen(initialPath: r'C:\projeler'));

    expect(find.text(S.filesWriteDisabledNote), findsOneWidget);
    expect(find.byKey(const ValueKey('files-new-file-button')), findsNothing);
    expect(find.byKey(const ValueKey('files-new-folder-button')), findsNothing);
    expect(find.byKey(const ValueKey('files-upload-button')), findsNothing);
    expect(find.byIcon(Icons.delete_outline), findsNothing);

    // Turning write on live via features/changed exposes the write buttons and hides the banner.
    bridge.socket.pushFeaturesChanged(write: true);
    await _flush(tester);
    expect(find.text(S.filesWriteDisabledNote), findsNothing);
    expect(find.byKey(const ValueKey('files-new-file-button')), findsOneWidget);
    expect(find.byKey(const ValueKey('files-new-folder-button')), findsOneWidget);
    expect(find.byKey(const ValueKey('files-upload-button')), findsOneWidget);

    // Switching off again hides them in the editor too.
    bridge.socket.pushFeaturesChanged(write: false);
    await _flush(tester);
    await tester.tap(find.text('notes.txt'));
    await _flush(tester);
    expect(find.byType(FileEditorScreen), findsOneWidget);
    // The list below shows the same note while the page transition runs.
    expect(
      find.descendant(of: find.byType(FileEditorScreen), matching: find.text(S.filesWriteDisabledNote)),
      findsOneWidget,
    );
    expect(find.byKey(const ValueKey('file-save-button')), findsNothing);
    expect(find.byKey(const ValueKey('file-delete-button')), findsNothing);
    expect(find.byKey(const ValueKey('file-download-button')), findsOneWidget);
  });

  _filesTest('conflict_dialog_resends_error_version', (tester) async {
    final bridge = _ScriptedFileBridge(features: _featuresJson(write: true));
    bridge.handlers['files/read'] = (_) => {
      'path': r'C:\projeler\notes.txt',
      'text': 'eski',
      'encoding': 'utf-8',
      'eol': 'lf',
      'editable': true,
      'size': 4,
      'version': 'h:v1',
    };
    var writeCalls = 0;
    bridge.handlers['files/write'] = (params) {
      writeCalls++;
      if (writeCalls == 1) {
        throw const RpcException(
          RpcErrorCode.fileChanged,
          'Bu dosya bilgisayarda değişti.',
          data: {
            'reason': 'changed',
            'version': 'h:v2',
            'size': 12,
            'modifiedAt': '2026-12-29T12:05:00.000Z',
          },
        );
      }
      return {
        'path': params['path'],
        'size': (params['text'] as String).length,
        'version': 'h:v3',
      };
    };

    await _pumpFiles(
      tester,
      bridge: bridge,
      home: const FileEditorScreen(path: r'C:\projeler\notes.txt'),
    );

    await tester.enterText(find.byKey(const ValueKey('file-editor-field')), 'benim metnim');
    await _flush(tester);
    await tester.tap(find.byKey(const ValueKey('file-save-button')));
    await _flush(tester);

    expect(find.text(S.fileConflictTitle), findsOneWidget);
    expect(find.text(S.conflictOpenRemote), findsOneWidget);
    expect(find.text(S.conflictWriteMine), findsOneWidget);
    expect(find.text(S.cancel), findsOneWidget);

    await tester.tap(find.text(S.conflictWriteMine));
    await _flush(tester);

    final writes = bridge.calls('files/write');
    expect(writes, hasLength(2));
    expect((writes[0]['params'] as Json)['baseVersion'], 'h:v1');
    expect((writes[1]['params'] as Json)['baseVersion'], 'h:v2');
    expect((writes[1]['params'] as Json)['text'], 'benim metnim');
    expect(find.text(S.saved), findsOneWidget);
  });

  _filesTest('changed while downloading restarts from offset 0', (tester) async {
    final bridge = _ScriptedFileBridge(features: _featuresJson(write: false, chunkBytes: 4));
    final transfer = _FakeFileTransfer()
      ..nextSaveTarget = const SaveTarget(id: 'save-1', name: 'data.bin');
    var downloadStep = 0;
    bridge.handlers['files/list'] = (_) => {
      'path': r'C:\projeler',
      'parent': null,
      'entries': [_entry('data.bin', r'C:\projeler\data.bin', size: 8)],
      'truncated': false,
    };
    bridge.handlers['files/download'] = (params) {
      downloadStep++;
      if (downloadStep == 1) {
        return {
          'data': base64Encode(utf8.encode('ABCD')),
          'offset': 0,
          'size': 8,
          'version': 's:8:1',
          'eof': false,
        };
      }
      if (downloadStep == 2) {
        throw const RpcException(
          RpcErrorCode.fileChanged,
          'Dosya değişti.',
          data: {'reason': 'changed', 'version': 's:8:2'},
        );
      }
      if (downloadStep == 3) {
        return {
          'data': base64Encode(utf8.encode('abcd')),
          'offset': 0,
          'size': 8,
          'version': 's:8:2',
          'eof': false,
        };
      }
      return {
        'data': base64Encode(utf8.encode('efgh')),
        'offset': 4,
        'size': 8,
        'version': 's:8:2',
        'eof': true,
      };
    };

    await _pumpFiles(
      tester,
      bridge: bridge,
      transfer: transfer,
      home: const FilesScreen(initialPath: r'C:\projeler'),
    );

    await tester.tap(find.byIcon(Icons.download_outlined));
    await _flush(tester);

    final calls = bridge.calls('files/download');
    expect(calls, hasLength(4));
    expect((calls[0]['params'] as Json)['offset'], 0);
    expect((calls[1]['params'] as Json)['offset'], 4);
    expect((calls[1]['params'] as Json)['version'], 's:8:1');
    expect((calls[2]['params'] as Json)['offset'], 0);
    expect((calls[2]['params'] as Json)['version'], isNull);
    expect((calls[3]['params'] as Json)['offset'], 4);
    expect((calls[3]['params'] as Json)['version'], 's:8:2');
    expect(transfer.resetCount, 1);
    expect(utf8.decode(transfer.savedBytes), 'abcdefgh');
    expect(transfer.finished, isTrue);
    expect(transfer.deleted, isFalse);
  });

  _filesTest('search queries by name and content and opens matching file', (tester) async {
    final bridge = _ScriptedFileBridge();
    bridge.handlers['files/list'] = (_) => {
      'path': r'C:\projeler\app',
      'parent': r'C:\projeler',
      'entries': [_entry('main.dart', r'C:\projeler\app\main.dart')],
      'truncated': false,
    };
    bridge.handlers['files/search'] = (params) {
      if (params['in'] == 'name') {
        return {
          'matches': [
            {'path': r'C:\projeler\app\hello.dart'},
          ],
          'truncated': false,
        };
      }
      return {
        'matches': [
          {
            'path': r'C:\projeler\app\main.dart',
            'line': 42,
            'preview': '// TODO: fix later',
          },
        ],
        'truncated': true,
        'reason': 'limit',
      };
    };
    bridge.handlers['files/stat'] = (params) => {
      'path': params['path'],
      'type': 'file',
      'size': 20,
      'modifiedAt': '2026-12-29T12:00:00.000Z',
      'version': 's:20:1',
    };
    bridge.handlers['files/read'] = (params) => {
      'path': params['path'],
      'text': 'void main() {}',
      'encoding': 'utf-8',
      'eol': 'lf',
      'editable': true,
      'size': 14,
      'version': 'h:m1',
    };

    await _pumpFiles(tester, bridge: bridge, home: const FilesScreen(initialPath: r'C:\projeler\app'));
    await tester.tap(find.byKey(const ValueKey('files-search-button')));
    await _flush(tester);

    await tester.enterText(find.byKey(const ValueKey('file-search-input')), 'hello');
    await tester.tap(find.byKey(const ValueKey('file-search-submit')));
    await _flush(tester);
    expect(find.text('hello.dart'), findsOneWidget);

    await tester.tap(find.text(S.searchInContent));
    await tester.enterText(find.byKey(const ValueKey('file-search-input')), 'TODO');
    await tester.tap(find.byKey(const ValueKey('file-search-submit')));
    await _flush(tester);

    final searches = bridge.calls('files/search');
    expect(searches, hasLength(2));
    expect((searches[0]['params'] as Json)['in'], 'name');
    expect((searches[1]['params'] as Json)['in'], 'content');
    expect(find.textContaining('Satır 42'), findsOneWidget);
    expect(find.text('// TODO: fix later'), findsOneWidget);
    expect(find.text(S.searchTruncatedWithReason('limit')), findsOneWidget);

    await tester.tap(find.text('main.dart'));
    await _flush(tester);
    expect(find.byType(FileEditorScreen), findsOneWidget);
    expect(find.text('void main() {}'), findsOneWidget);
  });

  _filesTest('delete confirmation mentions Geri Donusum Kutusu', (tester) async {
    final bridge = _ScriptedFileBridge(features: _featuresJson(write: true));
    bridge.handlers['files/list'] = (_) => {
      'path': r'C:\projeler',
      'parent': null,
      'entries': [_entry('old.txt', r'C:\projeler\old.txt', size: 9)],
      'truncated': false,
    };
    bridge.handlers['files/read'] = (_) => {
      'path': r'C:\projeler\old.txt',
      'text': 'silinecek',
      'encoding': 'utf-8',
      'eol': 'lf',
      'editable': true,
      'size': 9,
      'version': 'h:d1',
    };
    bridge.handlers['files/delete'] = (_) => {'recycled': true};

    await _pumpFiles(
      tester,
      bridge: bridge,
      home: const FilesScreen(initialPath: r'C:\projeler'),
    );

    await tester.tap(find.text('old.txt'));
    await _flush(tester);
    await tester.tap(find.byKey(const ValueKey('file-delete-button')));
    await _flush(tester);

    expect(find.textContaining('Geri Dönüşüm Kutusu'), findsOneWidget);
    await tester.tap(find.text(S.delete));
    await _flush(tester);

    final deletes = bridge.calls('files/delete');
    expect(deletes, hasLength(1));
    expect((deletes.single['params'] as Json)['version'], 'h:d1');
    expect(find.byType(FilesScreen), findsOneWidget);
  });

  _filesTest('upload streams begin, chunk, and commit with digest', (tester) async {
    final bridge = _ScriptedFileBridge(features: _featuresJson(write: true, chunkBytes: 4));
    final transfer = _FakeFileTransfer()
      ..nextUploadSource = const UploadSource(id: 'up-1', name: 'up.txt', size: 6)
      ..uploadBytes = Uint8List.fromList(utf8.encode('123456'))
      ..uploadDigest = 'abc123';
    bridge.handlers['files/list'] = (_) => {
      'path': r'C:\projeler',
      'parent': null,
      'entries': const <Json>[],
      'truncated': false,
    };
    bridge.handlers['files/upload_begin'] = (_) => {'uploadId': 'u_1', 'chunkBytes': 4};
    bridge.handlers['files/upload_chunk'] = (params) {
      final offset = params['offset'] as int;
      final bytes = base64Decode(params['data'] as String);
      return {'received': offset + bytes.length};
    };
    bridge.handlers['files/upload_commit'] = (_) => {
      'path': r'C:\projeler\up.txt',
      'size': 6,
      'version': 'h:up1',
    };

    await _pumpFiles(
      tester,
      bridge: bridge,
      transfer: transfer,
      home: const FilesScreen(initialPath: r'C:\projeler'),
    );

    await tester.tap(find.byKey(const ValueKey('files-upload-button')));
    await _flush(tester);

    expect((bridge.calls('files/upload_begin').single['params'] as Json)['baseVersion'], isNull);
    expect(bridge.calls('files/upload_chunk'), hasLength(2));
    expect((bridge.calls('files/upload_commit').single['params'] as Json)['sha256'], 'abc123');
    expect(transfer.uploadClosed, isTrue);
  });
}
