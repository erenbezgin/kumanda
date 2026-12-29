/// Typed views of the bridge's `terminal/*` methods, notifications, QR key
/// parsing, and unlock proof encoding (TASARIM.md §3.2, §3.3, §5).
///
/// Plain Dart: no Flutter imports, so it can be unit tested directly.
/// Keys, nonces, proofs, grants, and terminal output are never included in
/// `toString()` or error messages.
library;

import 'dart:convert';
import 'dart:typed_data';

import 'json.dart';

const terminalQrPrefix = 'kumanda-terminal:1:';
const terminalUnlockMacPrefix = 'kumanda-terminal-unlock-v1\x00';
const terminalKeyBytes = 32;
const terminalMinCols = 20;
const terminalMaxCols = 500;
const terminalMinRows = 5;
const terminalMaxRows = 200;
const terminalMaxInputBytes = 64 * 1024;
const terminalAckBytes = 64 * 1024;
const terminalBackgroundLockAfter = Duration(seconds: 60);

final _base64UrlBody = RegExp(r'^[A-Za-z0-9_-]+$');

/// Parses a `kumanda-terminal:1:<base64url key>` QR payload into raw key bytes.
///
/// Strictly requires the prefix, version `1`, URL-safe base64 (at most 2 `=`
/// padding characters), and exactly [terminalKeyBytes] decoded bytes.
/// Throws [FormatException] without echoing the input.
Uint8List parseTerminalKeyQr(String raw) {
  final text = raw.trim();
  if (!text.startsWith(terminalQrPrefix)) {
    throw const FormatException('not a kumanda terminal key code');
  }
  return _decodeTerminalKeyBase64Url(text.substring(terminalQrPrefix.length));
}

/// Parses either a full `kumanda-terminal:1:<key>` payload or a bare base64url
/// key typed manually by the user.
Uint8List parseTerminalKeyInput(String raw) {
  final text = raw.trim();
  if (text.startsWith(terminalQrPrefix)) {
    return parseTerminalKeyQr(text);
  }
  if (text.contains(':')) {
    throw const FormatException('invalid terminal key prefix');
  }
  return _decodeTerminalKeyBase64Url(text);
}

Uint8List _decodeTerminalKeyBase64Url(String value) {
  if (value.isEmpty || value.length > 128) {
    throw const FormatException('invalid terminal key length');
  }
  var end = value.length;
  while (end > 0 && value.codeUnitAt(end - 1) == 0x3d /* '=' */) {
    end--;
  }
  final paddingCount = value.length - end;
  if (paddingCount > 2 || end == 0) {
    throw const FormatException('invalid terminal key padding');
  }
  final stripped = value.substring(0, end);
  if (!_base64UrlBody.hasMatch(stripped)) {
    throw const FormatException('invalid terminal key characters');
  }
  final pad = (4 - (stripped.length % 4)) % 4;
  final Uint8List bytes;
  try {
    bytes = Uint8List.fromList(base64Url.decode(stripped + ('=' * pad)));
  } on FormatException {
    throw const FormatException('invalid terminal key encoding');
  }
  if (bytes.length != terminalKeyBytes) {
    bytes.fillRange(0, bytes.length, 0);
    throw const FormatException('invalid terminal key byte length');
  }
  return bytes;
}

/// Builds the exact byte message signed with HMAC-SHA256 for `terminal/unlock`.
Uint8List terminalUnlockMessage(String nonce) =>
    Uint8List.fromList(utf8.encode('$terminalUnlockMacPrefix$nonce'));

/// Encodes raw HMAC-SHA256 bytes as unpadded base64url, matching `termauth.py`.
String encodeTerminalProofMac(Uint8List macBytes) =>
    base64Url.encode(macBytes).replaceAll('=', '');

int clampTerminalCols(int cols) => cols.clamp(terminalMinCols, terminalMaxCols);

int clampTerminalRows(int rows) => rows.clamp(terminalMinRows, terminalMaxRows);

bool containsLineBreak(String text) => text.contains('\n') || text.contains('\r');

/// Splits [text] into UTF-8 chunks of at most [maxBytes] without splitting a
/// Unicode scalar value (or surrogate pair).
List<String> splitUtf8Chunks(String text, {int maxBytes = terminalMaxInputBytes}) {
  if (text.isEmpty || maxBytes <= 0) return const [];
  final chunks = <String>[];
  final buffer = StringBuffer();
  var usedBytes = 0;

  for (final rune in text.runes) {
    final runeBytes = rune <= 0x7F
        ? 1
        : rune <= 0x7FF
        ? 2
        : rune <= 0xFFFF
        ? 3
        : 4;
    if (usedBytes > 0 && usedBytes + runeBytes > maxBytes) {
      chunks.add(buffer.toString());
      buffer.clear();
      usedBytes = 0;
    }
    buffer.writeCharCode(rune);
    usedBytes += runeBytes;
  }
  if (usedBytes > 0) chunks.add(buffer.toString());
  return chunks;
}

// ------------------------------------------------------------------ responses

class TerminalChallenge {
  const TerminalChallenge({required this.nonce, required this.expiresInSeconds});

  factory TerminalChallenge.fromJson(Json json) => TerminalChallenge(
    nonce: reqString(json, 'nonce'),
    expiresInSeconds: optInt(json, 'expiresInSeconds') ?? 60,
  );

  final String nonce;
  final int expiresInSeconds;

  @override
  String toString() => 'TerminalChallenge(expiresInSeconds: $expiresInSeconds)';
}

class TerminalUnlockResult {
  const TerminalUnlockResult({required this.grant, required this.idleSeconds});

  factory TerminalUnlockResult.fromJson(Json json) {
    final idle = optInt(json, 'idleSeconds') ?? 600;
    return TerminalUnlockResult(
      grant: reqString(json, 'grant'),
      idleSeconds: idle > 0 ? idle : 600,
    );
  }

  final String grant;
  final int idleSeconds;

  @override
  String toString() => 'TerminalUnlockResult(idleSeconds: $idleSeconds)';
}

class TerminalOpenResult {
  const TerminalOpenResult({
    required this.terminalId,
    required this.shell,
    required this.cwd,
    required this.cols,
    required this.rows,
  });

  factory TerminalOpenResult.fromJson(Json json) => TerminalOpenResult(
    terminalId: reqString(json, 'terminalId'),
    shell: optString(json, 'shell') ?? 'powershell',
    cwd: optString(json, 'cwd') ?? '',
    cols: optInt(json, 'cols') ?? 80,
    rows: optInt(json, 'rows') ?? 24,
  );

  final String terminalId;
  final String shell;
  final String cwd;
  final int cols;
  final int rows;
}

class TerminalSummary {
  const TerminalSummary({
    required this.terminalId,
    required this.cwd,
    this.createdAt,
    required this.state,
    this.exitCode,
    required this.start,
    required this.end,
  });

  factory TerminalSummary.fromJson(Json json) => TerminalSummary(
    terminalId: reqString(json, 'terminalId'),
    cwd: optString(json, 'cwd') ?? '',
    createdAt: optTime(json, 'createdAt'),
    state: optString(json, 'state') ?? 'running',
    exitCode: optInt(json, 'exitCode'),
    start: optInt(json, 'start') ?? 0,
    end: optInt(json, 'end') ?? 0,
  );

  final String terminalId;
  final String cwd;
  final DateTime? createdAt;

  /// `running` or `exited`.
  final String state;
  final int? exitCode;
  final int start;
  final int end;

  bool get isExited => state == 'exited';
}

class TerminalAttachResult {
  const TerminalAttachResult({
    required this.start,
    required this.end,
    required this.cols,
    required this.rows,
  });

  factory TerminalAttachResult.fromJson(Json json) => TerminalAttachResult(
    start: optInt(json, 'start') ?? 0,
    end: optInt(json, 'end') ?? 0,
    cols: optInt(json, 'cols') ?? 80,
    rows: optInt(json, 'rows') ?? 24,
  );

  final int start;
  final int end;
  final int cols;
  final int rows;
}

// -------------------------------------------------------------- notifications

class TerminalOutputEvent {
  const TerminalOutputEvent({
    required this.terminalId,
    required this.offset,
    required this.end,
    required this.data,
    this.gap = 0,
  });

  factory TerminalOutputEvent.fromJson(Json json) => TerminalOutputEvent(
    terminalId: reqString(json, 'terminalId'),
    offset: reqInt(json, 'offset'),
    end: reqInt(json, 'end'),
    data: optString(json, 'data') ?? '',
    gap: optInt(json, 'gap') ?? 0,
  );

  final String terminalId;
  final int offset;
  final int end;
  final String data;

  /// Bytes lost between the requested offset and [offset]; 0 when contiguous.
  final int gap;

  @override
  String toString() =>
      'TerminalOutputEvent($terminalId, $offset..$end, gap: $gap)';
}

class TerminalExitedEvent {
  const TerminalExitedEvent({
    required this.terminalId,
    this.exitCode,
    required this.reason,
  });

  factory TerminalExitedEvent.fromJson(Json json) => TerminalExitedEvent(
    terminalId: reqString(json, 'terminalId'),
    exitCode: optInt(json, 'exitCode'),
    reason: optString(json, 'reason') ?? 'exited',
  );

  final String terminalId;
  final int? exitCode;

  /// `exited`, `client`, `unused`, `switched_off` or `token_rotated`.
  final String reason;
}

class TerminalLockedEvent {
  const TerminalLockedEvent({required this.reason});

  factory TerminalLockedEvent.fromJson(Json json) =>
      TerminalLockedEvent(reason: optString(json, 'reason') ?? 'idle');

  /// `idle`, `switched_off` or `token_rotated`.
  final String reason;
}

// ------------------------------------------------------------ quick commands

class TerminalQuickCommand {
  const TerminalQuickCommand({
    required this.id,
    required this.label,
    required this.command,
    this.sendEnter = true,
  });

  factory TerminalQuickCommand.fromJson(Json json) => TerminalQuickCommand(
    id: reqString(json, 'id'),
    label: optString(json, 'label') ?? '',
    command: optString(json, 'command') ?? '',
    sendEnter: optBool(json, 'sendEnter') ?? true,
  );

  final String id;
  final String label;
  final String command;
  final bool sendEnter;

  TerminalQuickCommand copyWith({
    String? id,
    String? label,
    String? command,
    bool? sendEnter,
  }) => TerminalQuickCommand(
    id: id ?? this.id,
    label: label ?? this.label,
    command: command ?? this.command,
    sendEnter: sendEnter ?? this.sendEnter,
  );

  Json toJson() => {
    'id': id,
    'label': label,
    'command': command,
    'sendEnter': sendEnter,
  };

  @override
  bool operator ==(Object other) =>
      other is TerminalQuickCommand &&
      other.id == id &&
      other.label == label &&
      other.command == command &&
      other.sendEnter == sendEnter;

  @override
  int get hashCode => Object.hash(id, label, command, sendEnter);
}
