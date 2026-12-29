/// Typed views of the bridge's file methods and feature flags (TASARIM.md §3).
library;

import 'dart:convert';
import 'dart:typed_data';

import 'json.dart';
import 'jsonrpc.dart';

// ------------------------------------------------------------------ features

class FileFeatures {
  const FileFeatures({
    this.write = false,
    this.maxEditBytes = defaultMaxEditBytes,
    this.maxTransferBytes = defaultMaxTransferBytes,
    this.chunkBytes = defaultChunkBytes,
  });

  static const defaultMaxEditBytes = 524288;
  static const defaultMaxTransferBytes = 104857600;
  static const defaultChunkBytes = 262144;
  static const defaults = FileFeatures();

  factory FileFeatures.fromJson(Json? json) {
    if (json == null) return defaults;
    final maxEdit = optInt(json, 'maxEditBytes') ?? defaultMaxEditBytes;
    final maxTransfer = optInt(json, 'maxTransferBytes') ?? defaultMaxTransferBytes;
    final chunk = optInt(json, 'chunkBytes') ?? defaultChunkBytes;
    return FileFeatures(
      write: optBool(json, 'write') ?? false,
      maxEditBytes: maxEdit > 0 ? maxEdit : defaultMaxEditBytes,
      maxTransferBytes: maxTransfer > 0 ? maxTransfer : defaultMaxTransferBytes,
      chunkBytes: chunk > 0 ? chunk : defaultChunkBytes,
    );
  }

  final bool write;
  final int maxEditBytes;
  final int maxTransferBytes;
  final int chunkBytes;

  @override
  bool operator ==(Object other) =>
      other is FileFeatures &&
      other.write == write &&
      other.maxEditBytes == maxEditBytes &&
      other.maxTransferBytes == maxTransferBytes &&
      other.chunkBytes == chunkBytes;

  @override
  int get hashCode => Object.hash(write, maxEditBytes, maxTransferBytes, chunkBytes);
}

class TerminalFeatures {
  const TerminalFeatures({
    this.enabled = false,
    this.paired = false,
    this.idleSeconds = defaultIdleSeconds,
    this.maxTabs = defaultMaxTabs,
  });

  static const defaultIdleSeconds = 600;
  static const defaultMaxTabs = 4;
  static const defaults = TerminalFeatures();

  factory TerminalFeatures.fromJson(Json? json) {
    if (json == null) return defaults;
    final idle = optInt(json, 'idleSeconds') ?? defaultIdleSeconds;
    final tabs = optInt(json, 'maxTabs') ?? defaultMaxTabs;
    return TerminalFeatures(
      enabled: optBool(json, 'enabled') ?? false,
      paired: optBool(json, 'paired') ?? false,
      idleSeconds: idle > 0 ? idle : defaultIdleSeconds,
      maxTabs: tabs > 0 ? tabs : defaultMaxTabs,
    );
  }

  final bool enabled;
  final bool paired;
  final int idleSeconds;
  final int maxTabs;

  @override
  bool operator ==(Object other) =>
      other is TerminalFeatures &&
      other.enabled == enabled &&
      other.paired == paired &&
      other.idleSeconds == idleSeconds &&
      other.maxTabs == maxTabs;

  @override
  int get hashCode => Object.hash(enabled, paired, idleSeconds, maxTabs);
}

/// Capabilities sent in `initialize.features` and `features/changed`.
class BridgeFeatures {
  const BridgeFeatures({
    this.files = FileFeatures.defaults,
    this.terminal = TerminalFeatures.defaults,
  });

  static const defaults = BridgeFeatures();

  factory BridgeFeatures.fromJson(Json? json) => json == null
      ? defaults
      : BridgeFeatures(
          files: FileFeatures.fromJson(optJson(json, 'files')),
          terminal: TerminalFeatures.fromJson(optJson(json, 'terminal')),
        );

  final FileFeatures files;
  final TerminalFeatures terminal;

  @override
  bool operator ==(Object other) =>
      other is BridgeFeatures && other.files == files && other.terminal == terminal;

  @override
  int get hashCode => Object.hash(files, terminal);
}

// ------------------------------------------------------------------- entries

enum FileEntryKind {
  file,
  folder;

  static FileEntryKind parse(Object? value) => value == 'folder' ? folder : file;
}

class FileEntry {
  const FileEntry({
    required this.name,
    required this.path,
    required this.type,
    this.size,
    this.modifiedAt,
    this.hidden = false,
    this.link = false,
    this.blocked,
  });

  factory FileEntry.fromJson(Json json) => FileEntry(
    name: optString(json, 'name') ?? '',
    path: reqString(json, 'path'),
    type: FileEntryKind.parse(json['type']),
    size: optInt(json, 'size'),
    modifiedAt: optTime(json, 'modifiedAt'),
    hidden: optBool(json, 'hidden') ?? false,
    link: optBool(json, 'link') ?? false,
    blocked: optString(json, 'blocked'),
  );

  final String name;
  final String path;
  final FileEntryKind type;
  final int? size;
  final DateTime? modifiedAt;
  final bool hidden;
  final bool link;

  /// Reason from TASARIM.md §4.4, or null when accessible.
  final String? blocked;

  bool get isFolder => type == FileEntryKind.folder;
  bool get isBlocked => blocked != null;
}

/// `files/list` result: the allowed roots ([path] null) or a folder's entries.
class FileListing {
  const FileListing({
    required this.entries,
    this.path,
    this.parent,
    this.truncated = false,
  });

  factory FileListing.fromJson(Json json) => FileListing(
    path: optString(json, 'path'),
    parent: optString(json, 'parent'),
    entries: [
      for (final entry in optList(json, 'entries')) FileEntry.fromJson(asJson(entry, 'entry')),
    ],
    truncated: optBool(json, 'truncated') ?? false,
  );

  final String? path;
  final String? parent;
  final List<FileEntry> entries;
  final bool truncated;

  bool get isRootList => path == null;
}

/// `files/stat` result.
class FileStat {
  const FileStat({
    required this.path,
    required this.type,
    this.size,
    this.modifiedAt,
    this.version,
    this.items,
  });

  factory FileStat.fromJson(Json json) => FileStat(
    path: reqString(json, 'path'),
    type: FileEntryKind.parse(json['type']),
    size: optInt(json, 'size'),
    modifiedAt: optTime(json, 'modifiedAt'),
    version: optString(json, 'version'),
    items: optInt(json, 'items'),
  );

  final String path;
  final FileEntryKind type;
  final int? size;
  final DateTime? modifiedAt;
  final String? version;

  /// Number of items inside a folder (capped at 2001 by the bridge).
  final int? items;

  bool get isFolder => type == FileEntryKind.folder;
}

/// `files/read` result.
class FileReadResult {
  const FileReadResult({
    required this.path,
    required this.text,
    required this.encoding,
    required this.eol,
    required this.editable,
    required this.size,
    required this.version,
  });

  factory FileReadResult.fromJson(Json json) => FileReadResult(
    path: reqString(json, 'path'),
    text: optString(json, 'text') ?? '',
    encoding: optString(json, 'encoding') ?? 'utf-8',
    eol: optString(json, 'eol') ?? 'lf',
    editable: optBool(json, 'editable') ?? false,
    size: optInt(json, 'size') ?? 0,
    version: reqString(json, 'version'),
  );

  final String path;

  /// Decoded text normalized to LF only.
  final String text;
  final String encoding;

  /// `lf`, `crlf` or `mixed`.
  final String eol;
  final bool editable;
  final int size;
  final String version;
}

// -------------------------------------------------------------------- search

enum FileSearchScope {
  name('name'),
  content('content');

  const FileSearchScope(this.wireValue);
  final String wireValue;
}

class FileSearchMatch {
  const FileSearchMatch({required this.path, this.line, this.preview});

  factory FileSearchMatch.fromJson(Json json) => FileSearchMatch(
    path: reqString(json, 'path'),
    line: optInt(json, 'line'),
    preview: optString(json, 'preview'),
  );

  final String path;
  final int? line;
  final String? preview;
}

class FileSearchResult {
  const FileSearchResult({
    required this.matches,
    this.truncated = false,
    this.reason,
  });

  factory FileSearchResult.fromJson(Json json) => FileSearchResult(
    matches: [
      for (final match in optList(json, 'matches'))
        FileSearchMatch.fromJson(asJson(match, 'match')),
    ],
    truncated: optBool(json, 'truncated') ?? false,
    reason: optString(json, 'reason'),
  );

  final List<FileSearchMatch> matches;
  final bool truncated;
  final String? reason;
}

// ------------------------------------------------------ transfer & mutation

class FileDownloadChunk {
  const FileDownloadChunk({
    required this.data,
    required this.offset,
    required this.size,
    required this.version,
    required this.eof,
  });

  factory FileDownloadChunk.fromJson(Json json) => FileDownloadChunk(
    data: optString(json, 'data') ?? '',
    offset: optInt(json, 'offset') ?? 0,
    size: optInt(json, 'size') ?? 0,
    version: reqString(json, 'version'),
    eof: optBool(json, 'eof') ?? true,
  );

  final String data;
  final int offset;
  final int size;
  final String version;
  final bool eof;

  Uint8List decodeBytes() => data.isEmpty ? Uint8List(0) : base64Decode(data);
}

class FileWriteResult {
  const FileWriteResult({
    required this.path,
    required this.size,
    required this.version,
  });

  factory FileWriteResult.fromJson(Json json) => FileWriteResult(
    path: reqString(json, 'path'),
    size: optInt(json, 'size') ?? 0,
    version: reqString(json, 'version'),
  );

  final String path;
  final int size;
  final String version;
}

class UploadBeginResult {
  const UploadBeginResult({required this.uploadId, required this.chunkBytes});

  factory UploadBeginResult.fromJson(Json json) {
    final chunk = optInt(json, 'chunkBytes') ?? FileFeatures.defaultChunkBytes;
    return UploadBeginResult(
      uploadId: reqString(json, 'uploadId'),
      chunkBytes: chunk > 0 ? chunk : FileFeatures.defaultChunkBytes,
    );
  }

  final String uploadId;
  final int chunkBytes;
}

class UploadChunkResult {
  const UploadChunkResult({required this.received});

  factory UploadChunkResult.fromJson(Json json) =>
      UploadChunkResult(received: optInt(json, 'received') ?? 0);

  final int received;
}

class FileDeleteResult {
  const FileDeleteResult({required this.recycled});

  factory FileDeleteResult.fromJson(Json json) =>
      FileDeleteResult(recycled: optBool(json, 'recycled') ?? false);

  final bool recycled;
}

// -------------------------------------------------------------------- errors

/// Structured payload of JSON-RPC `-32010` (`file changed`).
class FileChangedError {
  const FileChangedError({
    required this.reason,
    this.version,
    this.size,
    this.modifiedAt,
  });

  static FileChangedError? tryParse(Object error) {
    if (error is! RpcException || error.code != RpcErrorCode.fileChanged) return null;
    final data = error.data;
    if (data is Json) {
      return FileChangedError(
        reason: optString(data, 'reason') ?? 'changed',
        version: optString(data, 'version'),
        size: optInt(data, 'size'),
        modifiedAt: optTime(data, 'modifiedAt'),
      );
    }
    return const FileChangedError(reason: 'changed');
  }

  /// `changed`, `exists` or `gone`.
  final String reason;
  final String? version;
  final int? size;
  final DateTime? modifiedAt;
}

String? rpcDataReason(RpcException error) {
  final data = error.data;
  return data is Json ? optString(data, 'reason') : null;
}

({int? size, int? max}) rpcDataSizeLimit(RpcException error) {
  final data = error.data;
  if (data is! Json) return (size: null, max: null);
  return (size: optInt(data, 'size'), max: optInt(data, 'max'));
}
