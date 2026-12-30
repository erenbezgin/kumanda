/// Display helpers shared by the screens.
library;

import 'dart:async';
import 'dart:convert';

import 'package:flutter/material.dart';

import '../l10n/strings.dart';
import '../protocol/bridge_client.dart';
import '../protocol/file_models.dart';
import '../protocol/jsonrpc.dart';
import '../protocol/models.dart';
import '../state/bridge_store.dart';

/// Last component of a Windows or POSIX path: `C:\projeler\app` → `app`.
String folderName(String path) {
  final trimmed = path.replaceAll(RegExp(r'[\\/]+$'), '');
  final name = trimmed.substring(trimmed.lastIndexOf(RegExp(r'[\\/]')) + 1);
  return name.isEmpty ? path : name;
}

String relativeTime(DateTime? time, DateTime now) {
  if (time == null) return '';
  final elapsed = now.difference(time);
  if (elapsed.inMinutes < 1) return S.justNow;
  if (elapsed.inHours < 1) return S.minutesAgo(elapsed.inMinutes);
  if (elapsed.inDays < 1) return S.hoursAgo(elapsed.inHours);
  return S.daysAgo(elapsed.inDays);
}

/// What a session runs, for display: "Antigravity (agy) · Gemini 3.8 Flash · Düşük".
/// The CLI is named only for agents that have more than one.
String sessionOptionsText(BridgeState state, SessionInfo session) {
  final agent = state.agent(session.agent);
  final backend = session.backend == null ? null : agent?.backend(session.backend);
  final model = backend?.model(session.model)?.name ?? session.model;
  return [
    if (backend != null && (agent?.backends.length ?? 0) > 1) backend.title,
    ?model,
    if (session.effort != null) S.effortName(session.effort!),
  ].join(' · ');
}

/// Local date and time, e.g. "30.11.2026 06:55".
String formatTimestamp(DateTime time) {
  final local = time.toLocal();
  String two(int value) => value.toString().padLeft(2, '0');
  return '${two(local.day)}.${two(local.month)}.${local.year} ${two(local.hour)}:${two(local.minute)}';
}

/// `9:05`, or `1:02:03` past an hour. Negative durations read as `0:00`.
String formatCountdown(Duration remaining) {
  final total = remaining.isNegative ? 0 : remaining.inSeconds;
  final hours = total ~/ 3600;
  final minutes = (total % 3600) ~/ 60;
  final seconds = (total % 60).toString().padLeft(2, '0');
  return hours > 0 ? '$hours:${minutes.toString().padLeft(2, '0')}:$seconds' : '$minutes:$seconds';
}

String formatDuration(int milliseconds) {
  final seconds = (milliseconds / 1000).round();
  return seconds < 60 ? S.seconds(seconds) : S.minutesSeconds(seconds ~/ 60, seconds % 60);
}

String formatBytes(int? bytes) {
  if (bytes == null) return '';
  if (bytes < 1024) return '$bytes B';
  if (bytes < 1024 * 1024) {
    return '${(bytes / 1024).toStringAsFixed(1).replaceAll('.', ',')} KB';
  }
  if (bytes < 1024 * 1024 * 1024) {
    return '${(bytes / (1024 * 1024)).toStringAsFixed(1).replaceAll('.', ',')} MB';
  }
  return '${(bytes / (1024 * 1024 * 1024)).toStringAsFixed(2).replaceAll('.', ',')} GB';
}

String prettyJson(Object? value) => const JsonEncoder.withIndent('  ').convert(value);

/// The command a tool call runs, if it runs one.
/// Claude, Codex and Gemini CLI say `command`; agy says `CommandLine`.
String? toolCommand(ToolCall call) {
  final input = call.rawInput;
  final command = input['command'] ?? input['CommandLine'] ?? input['commandLine'];
  return switch (command) {
    final String text => text,
    final List<Object?> parts when parts.isNotEmpty => parts.join(' '),
    _ => null,
  };
}

/// The most telling part of a tool's input: the command, the new file content, the edit.
String toolInputPreview(ToolCall call) {
  final input = call.rawInput;
  final command = input['command'] ?? input['CommandLine'] ?? input['commandLine'];
  if (command is String) return command;
  final content = input['content'];
  if (content is String) return content;
  final newString = input['new_string'];
  if (newString is String) {
    final oldString = input['old_string'];
    final removed = oldString is String ? oldString.split('\n').map((line) => '- $line') : const <String>[];
    return [...removed, ...newString.split('\n').map((line) => '+ $line')].join('\n');
  }
  return input.isEmpty ? '' : prettyJson(input);
}

IconData toolIcon(ToolKind kind) => switch (kind) {
  ToolKind.read => Icons.description_outlined,
  ToolKind.edit => Icons.edit_note,
  ToolKind.search => Icons.search,
  ToolKind.execute => Icons.terminal,
  ToolKind.fetch => Icons.public,
  ToolKind.think => Icons.psychology_outlined,
  ToolKind.switchMode => Icons.swap_horiz,
  ToolKind.other => Icons.build_outlined,
};

/// A user-facing sentence for a failed request.
String errorText(Object error) => switch (error) {
  BridgeDisconnectedException() => S.errorNotConnected,
  TimeoutException() => S.errorTimeout,
  RpcException(code: RpcErrorCode.sessionBusy) => S.errorSessionBusy,
  RpcException(code: RpcErrorCode.sessionNotFound) => S.errorSessionNotFound,
  // The bridge explains these in Turkish already, with the offending path.
  RpcException(code: RpcErrorCode.pathNotAllowed, :final message) =>
    message.isEmpty ? S.errorPathNotAllowed : message,
  RpcException(code: RpcErrorCode.agentStartFailed, :final message) => S.errorAgentStart(message),
  RpcException(code: RpcErrorCode.ideNotAvailable, :final message) => S.errorIde(message),
  RpcException(code: RpcErrorCode.notARepository) => S.notARepository,
  RpcException(code: RpcErrorCode.featureDisabled) && final e => switch (rpcDataReason(e)) {
    'switched_off' => S.errorFeatureSwitchedOff,
    'insecure_transport' => S.errorFeatureInsecure,
    'elevated' => S.errorFeatureElevated,
    _ => e.message.isEmpty ? S.errorFeatureSwitchedOff : e.message,
  },
  RpcException(code: RpcErrorCode.fileNotFound, :final message) =>
    message.isEmpty ? S.errorFileNotFound : message,
  RpcException(code: RpcErrorCode.fileChanged) && final e => switch (rpcDataReason(e)) {
    'exists' => S.errorFileExists,
    'gone' => S.errorFileGone,
    _ => e.message.isEmpty ? S.fileConflictTitle : e.message,
  },
  RpcException(code: RpcErrorCode.fileBlocked) && final e => switch (rpcDataReason(e)) {
    final reason? => S.blockedReason(reason),
    null => e.message.isEmpty ? S.errorFileAccessDenied : e.message,
  },
  RpcException(code: RpcErrorCode.fileTooLarge) && final e => switch (rpcDataSizeLimit(e)) {
    (size: final size?, max: final max?) => S.errorFileTooLarge(formatBytes(size), formatBytes(max)),
    _ => e.message.isEmpty ? S.fileTooLargeOfferDownload : e.message,
  },
  RpcException(code: RpcErrorCode.notText) => S.fileNotTextOfferDownload,
  RpcException(code: RpcErrorCode.terminalLocked) && final e => switch (rpcDataReason(e)) {
    'idle' => S.terminalLockIdle,
    'not_paired' => S.terminalNotPairedBody,
    'too_many_attempts' => S.terminalLockTooManyAttempts,
    'bad_proof' => S.terminalLockBadProof,
    _ => S.terminalLockUnlockRequired,
  },
  RpcException(code: RpcErrorCode.terminalNotFound) => S.terminalErrorNotFound,
  RpcException(code: RpcErrorCode.terminalFailed) && final e => switch (rpcDataReason(e)) {
    'max_tabs' => S.terminalErrorMaxTabs,
    'input_full' => S.terminalErrorInputFull,
    _ => S.terminalErrorStart,
  },
  RpcException(code: RpcErrorCode.fileOpFailed) && final e => switch (rpcDataReason(e)) {
    'in_use' => S.errorFileInUse,
    'read_only' => S.errorFileReadOnly,
    'access_denied' => S.errorFileAccessDenied,
    'disk_full' => S.errorDiskFull,
    'encoding' => S.errorFileEncoding,
    'no_recycle_bin' => S.errorNoRecycleBin,
    'not_in_bin' => S.errorNotInBin,
    'bad_offset' => S.errorBadOffset,
    'bad_hash' => S.errorBadHash,
    'busy' => S.errorFileBusy,
    'io' => e.message.isEmpty ? S.errorFileIo : e.message,
    _ => e.message.isEmpty ? S.errorFileIo : e.message,
  },
  RpcException(:final message) => S.errorGeneric(message),
  _ => S.errorGeneric('$error'),
};

void showError(BuildContext context, String text) {
  ScaffoldMessenger.of(context)
    ..hideCurrentSnackBar()
    ..showSnackBar(SnackBar(content: Text(text)));
}

/// Monospace text that shows at most [maxLines] lines until expanded.
class CollapsibleCode extends StatefulWidget {
  const CollapsibleCode(this.text, {super.key, this.maxLines = 12});

  final String text;
  final int maxLines;

  @override
  State<CollapsibleCode> createState() => _CollapsibleCodeState();
}

class _CollapsibleCodeState extends State<CollapsibleCode> {
  bool _expanded = false;

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    final lines = widget.text.split('\n');
    final hidden = _expanded ? 0 : lines.length - widget.maxLines;
    final shown = hidden > 0 ? lines.take(widget.maxLines).join('\n') : widget.text;
    return Container(
      width: double.infinity,
      padding: const EdgeInsets.all(8),
      decoration: BoxDecoration(
        color: theme.colorScheme.surfaceContainerLowest,
        borderRadius: BorderRadius.circular(8),
      ),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          SelectableText(shown, style: theme.textTheme.bodySmall?.copyWith(fontFamily: 'monospace')),
          if (hidden > 0)
            TextButton(
              onPressed: () => setState(() => _expanded = true),
              child: Text('${S.moreLines(hidden)} · ${S.showAll}'),
            ),
        ],
      ),
    );
  }
}
