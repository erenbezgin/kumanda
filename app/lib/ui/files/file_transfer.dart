/// Platform interface, Android MethodChannel implementation, and chunked
/// download/upload loops for files (TASARIM.md §4.5).
library;

import 'dart:convert';
import 'dart:math' as math;

import 'package:flutter/foundation.dart';
import 'package:flutter/services.dart';

import '../../l10n/strings.dart';
import '../../protocol/file_models.dart';
import '../../protocol/jsonrpc.dart';
import '../../state/bridge_store.dart';

class SaveTarget {
  const SaveTarget({required this.id, required this.name});

  final String id;
  final String name;
}

class UploadSource {
  const UploadSource({required this.id, required this.name, required this.size});

  final String id;
  final String name;
  final int size;
}

class FileTransferException implements Exception {
  const FileTransferException(this.message);

  final String message;

  @override
  String toString() => message;
}

class TransferCancelToken {
  bool _cancelled = false;

  bool get cancelled => _cancelled;

  void cancel() => _cancelled = true;
}

class TransferProgress {
  const TransferProgress({
    required this.done,
    required this.total,
    this.restarting = false,
  });

  final int done;
  final int total;
  final bool restarting;

  double? get fraction => total > 0 ? (done / total).clamp(0.0, 1.0) : null;
}

/// Minimal Storage Access Framework surface (`ACTION_CREATE_DOCUMENT` / `ACTION_OPEN_DOCUMENT`).
abstract interface class FileTransferPlatform {
  Future<SaveTarget?> pickSaveTarget({
    required String suggestedName,
    String mimeType = 'application/octet-stream',
  });

  /// Discards any bytes written so far and prepares to overwrite from offset 0.
  Future<void> resetSaveTarget(String id);

  Future<void> writeSaveChunk(String id, Uint8List bytes);

  Future<void> finishSaveTarget(String id, {required bool delete});

  Future<UploadSource?> pickUploadSource();

  /// Reads up to [maxBytes] sequentially; returns an empty list at EOF.
  Future<Uint8List> readUploadChunk(String id, int maxBytes);

  /// Lowercase hex SHA-256 of the bytes returned by [readUploadChunk] so far.
  Future<String> finishUploadDigest(String id);

  Future<void> closeUploadSource(String id);
}

class MethodChannelFileTransferPlatform implements FileTransferPlatform {
  const MethodChannelFileTransferPlatform();

  static const _channel = MethodChannel('io.github.erenbezgin.kumanda/files');

  bool get _isAndroid => !kIsWeb && defaultTargetPlatform == TargetPlatform.android;

  Future<T?> _invoke<T>(String method, [Object? arguments]) async {
    if (!_isAndroid) {
      throw const FileTransferException(S.fileTransferUnsupported);
    }
    try {
      return await _channel.invokeMethod<T>(method, arguments);
    } on MissingPluginException {
      throw const FileTransferException(S.fileTransferUnsupported);
    } on PlatformException catch (e) {
      throw FileTransferException(e.message ?? S.fileTransferFailed);
    }
  }

  @override
  Future<SaveTarget?> pickSaveTarget({
    required String suggestedName,
    String mimeType = 'application/octet-stream',
  }) async {
    final result = await _invoke<Map<Object?, Object?>>('pickSaveTarget', {
      'suggestedName': suggestedName,
      'mimeType': mimeType,
    });
    if (result == null) return null;
    final id = result['id'];
    final name = result['name'];
    if (id is! String || id.isEmpty) {
      throw const FileTransferException(S.fileTransferFailed);
    }
    return SaveTarget(id: id, name: name is String && name.isNotEmpty ? name : suggestedName);
  }

  @override
  Future<void> resetSaveTarget(String id) => _invoke<void>('resetSaveTarget', {'id': id});

  @override
  Future<void> writeSaveChunk(String id, Uint8List bytes) =>
      _invoke<void>('writeSaveChunk', {'id': id, 'bytes': bytes});

  @override
  Future<void> finishSaveTarget(String id, {required bool delete}) =>
      _invoke<void>('finishSaveTarget', {'id': id, 'delete': delete});

  @override
  Future<UploadSource?> pickUploadSource() async {
    final result = await _invoke<Map<Object?, Object?>>('pickUploadSource');
    if (result == null) return null;
    final id = result['id'];
    final name = result['name'];
    final size = result['size'];
    if (id is! String || id.isEmpty || name is! String || name.isEmpty || size is! int || size < 0) {
      throw const FileTransferException(S.fileTransferFailed);
    }
    return UploadSource(id: id, name: name, size: size);
  }

  @override
  Future<Uint8List> readUploadChunk(String id, int maxBytes) async {
    final result = await _invoke<Uint8List>('readUploadChunk', {
      'id': id,
      'maxBytes': maxBytes,
    });
    return result ?? Uint8List(0);
  }

  @override
  Future<String> finishUploadDigest(String id) async {
    final digest = await _invoke<String>('finishUploadDigest', {'id': id});
    if (digest == null || digest.isEmpty) {
      throw const FileTransferException(S.fileTransferFailed);
    }
    return digest;
  }

  @override
  Future<void> closeUploadSource(String id) => _invoke<void>('closeUploadSource', {'id': id});
}

/// Streams a remote file to [target] (or asks the platform to pick one).
///
/// If the file changes mid-download (`-32010`), resets the destination and
/// restarts from offset 0 up to [maxRestarts] times. Returns null when the
/// user cancels the save dialog.
Future<SaveTarget?> downloadFile({
  required BridgeStore store,
  required FileTransferPlatform platform,
  required String path,
  required String suggestedName,
  required FileFeatures features,
  SaveTarget? target,
  TransferCancelToken? cancel,
  void Function(TransferProgress progress)? onProgress,
  int maxRestarts = 3,
}) async {
  final dest = target ?? await platform.pickSaveTarget(suggestedName: suggestedName);
  if (dest == null) return null;

  var succeeded = false;
  try {
    var offset = 0;
    String? version;
    var restarts = 0;

    while (true) {
      if (cancel?.cancelled ?? false) {
        throw const FileTransferException(S.transferCancelled);
      }
      final FileDownloadChunk chunk;
      try {
        chunk = await store.filesDownload(
          path,
          offset: offset,
          length: features.chunkBytes,
          version: version,
        );
      } on RpcException catch (e) {
        if (e.code != RpcErrorCode.fileChanged) rethrow;
        final changed = FileChangedError.tryParse(e);
        if (changed?.reason == 'gone') rethrow;
        restarts++;
        if (restarts > maxRestarts) {
          throw const FileTransferException(S.transferFailedRestartLimit);
        }
        await platform.resetSaveTarget(dest.id);
        offset = 0;
        version = null;
        onProgress?.call(const TransferProgress(done: 0, total: 0, restarting: true));
        continue;
      }

      if (cancel?.cancelled ?? false) {
        throw const FileTransferException(S.transferCancelled);
      }
      if (chunk.size > features.maxTransferBytes) {
        throw RpcException(
          RpcErrorCode.fileTooLarge,
          '',
          data: {'size': chunk.size, 'max': features.maxTransferBytes},
        );
      }

      final bytes = chunk.decodeBytes();
      if (bytes.isEmpty && !chunk.eof) {
        throw const FileTransferException(S.transferUnexpectedEof);
      }
      if (bytes.isNotEmpty) {
        await platform.writeSaveChunk(dest.id, bytes);
      }
      version = chunk.version;
      offset += bytes.length;
      onProgress?.call(TransferProgress(done: offset, total: chunk.size));
      if (chunk.eof) {
        succeeded = true;
        return dest;
      }
    }
  } finally {
    await _safeFinishSave(platform, dest.id, delete: !succeeded);
  }
}

/// Stages and commits [source] to [targetPath].
///
/// The caller owns [source] and must call `platform.closeUploadSource(source.id)`
/// when done, so a `-32010` from `files/upload_begin` can be retried with the
/// version returned in the error.
Future<FileWriteResult> uploadFile({
  required BridgeStore store,
  required FileTransferPlatform platform,
  required UploadSource source,
  required String targetPath,
  required FileFeatures features,
  required String? baseVersion,
  TransferCancelToken? cancel,
  void Function(TransferProgress progress)? onProgress,
}) async {
  if (source.size > features.maxTransferBytes) {
    throw RpcException(
      RpcErrorCode.fileTooLarge,
      '',
      data: {'size': source.size, 'max': features.maxTransferBytes},
    );
  }

  final begin = await store.filesUploadBegin(
    path: targetPath,
    size: source.size,
    baseVersion: baseVersion,
  );
  var committed = false;
  try {
    final chunkSize = math.min(begin.chunkBytes, features.chunkBytes);
    var offset = 0;
    onProgress?.call(TransferProgress(done: 0, total: source.size));

    while (true) {
      if (cancel?.cancelled ?? false) {
        throw const FileTransferException(S.transferCancelled);
      }
      final bytes = await platform.readUploadChunk(source.id, chunkSize);
      if (bytes.isEmpty) break;
      if (offset + bytes.length > source.size) {
        throw const FileTransferException(S.transferSizeChanged);
      }
      final chunk = await store.filesUploadChunk(
        uploadId: begin.uploadId,
        offset: offset,
        data: base64Encode(bytes),
      );
      offset = chunk.received;
      onProgress?.call(TransferProgress(done: offset, total: source.size));
    }

    if (offset != source.size) {
      throw const FileTransferException(S.transferSizeChanged);
    }
    if (cancel?.cancelled ?? false) {
      throw const FileTransferException(S.transferCancelled);
    }
    final sha256 = await platform.finishUploadDigest(source.id);
    final result = await store.filesUploadCommit(
      uploadId: begin.uploadId,
      sha256: sha256,
    );
    committed = true;
    return result;
  } finally {
    if (!committed) {
      try {
        await store.filesUploadAbort(begin.uploadId);
      } catch (_) {}
    }
  }
}

Future<void> _safeFinishSave(
  FileTransferPlatform platform,
  String id, {
  required bool delete,
}) async {
  try {
    await platform.finishSaveTarget(id, delete: delete);
  } catch (_) {}
}
