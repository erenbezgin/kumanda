/// Display helpers shared by the screens.
library;

import 'dart:async';
import 'dart:convert';

import 'package:flutter/material.dart';

import '../l10n/strings.dart';
import '../protocol/bridge_client.dart';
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

String prettyJson(Object? value) => const JsonEncoder.withIndent('  ').convert(value);

/// The most telling part of a tool's input: the command, the new file content, the edit.
String toolInputPreview(ToolCall call) {
  final input = call.rawInput;
  // Claude, Codex and Gemini CLI say `command`; agy says `CommandLine`.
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
