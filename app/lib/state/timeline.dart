/// What the session screen shows, derived from a session's events.
///
/// Pure Dart. ACP message chunks are joined into messages; tool calls, their
/// updates and their approvals are folded into one item per tool call.
library;

import '../protocol/models.dart';

enum MessageRole { user, agent, thought }

sealed class TimelineItem {
  const TimelineItem(this.seq, this.ts);

  /// `seq` of the event that started the item: stable, so usable as a key.
  final int seq;
  final DateTime ts;
}

final class MessageItem extends TimelineItem {
  const MessageItem(super.seq, super.ts, {required this.role, required this.text});

  final MessageRole role;
  final String text;
}

final class ToolCallItem extends TimelineItem {
  const ToolCallItem(
    super.seq,
    super.ts, {
    required this.call,
    required this.status,
    this.output,
    this.permission,
    this.resolution,
  });

  final ToolCall call;
  final ToolCallStatus status;
  final String? output;

  /// The approval asked for this call, if any.
  final PermissionRequested? permission;

  /// How that approval was answered.
  final PermissionResolved? resolution;

  bool get awaitingApproval => permission != null && resolution == null;

  ToolCallItem copyWith({
    ToolCall? call,
    ToolCallStatus? status,
    String? output,
    PermissionRequested? permission,
    PermissionResolved? resolution,
  }) => ToolCallItem(
    seq,
    ts,
    call: call ?? this.call,
    status: status ?? this.status,
    output: output ?? this.output,
    permission: permission ?? this.permission,
    resolution: resolution ?? this.resolution,
  );
}

final class TurnEndItem extends TimelineItem {
  const TurnEndItem(super.seq, super.ts, this.end);
  final TurnEnded end;
}

final class VerificationItem extends TimelineItem {
  const VerificationItem(super.seq, super.ts, this.verification);
  final VerificationUpdate verification;
}

enum NoticeKind { sessionStarted, sessionClosed, agentError, approvalMode }

final class NoticeItem extends TimelineItem {
  const NoticeItem(super.seq, super.ts, this.kind, {this.text, this.reason, this.approvalMode, this.resumedFrom});

  final NoticeKind kind;
  final String? text;
  final String? reason;

  /// For [NoticeKind.sessionStarted]: the PC conversation it goes on from.
  final String? resumedFrom;

  /// For [NoticeKind.approvalMode].
  final ApprovalModeInfo? approvalMode;
}

/// Builds the items for events sorted by `seq`.
List<TimelineItem> buildTimeline(Iterable<SessionNotification> events) {
  final items = <TimelineItem>[];
  final toolIndex = <String, int>{};
  final toolOfPermission = <String, String>{};
  int? activeVerificationIndex;

  void message(SessionNotification event, MessageRole role, String text) {
    final last = items.isEmpty ? null : items.last;
    if (last is MessageItem && last.role == role) {
      items[items.length - 1] = MessageItem(last.seq, last.ts, role: role, text: last.text + text);
    } else {
      items.add(MessageItem(event.seq, event.ts, role: role, text: text));
    }
  }

  ToolCallItem tool(SessionNotification event, ToolCall call) {
    final index = toolIndex[call.toolCallId];
    if (index != null) return items[index] as ToolCallItem;
    final item = ToolCallItem(event.seq, event.ts, call: call, status: call.status);
    toolIndex[call.toolCallId] = items.length;
    items.add(item);
    return item;
  }

  void replace(ToolCallItem item) => items[toolIndex[item.call.toolCallId]!] = item;

  for (final event in events) {
    switch (event.update) {
      case UserMessageChunk(:final text):
        message(event, MessageRole.user, text);
      case AgentMessageChunk(:final text):
        message(event, MessageRole.agent, text);
      case AgentThoughtChunk(:final text):
        message(event, MessageRole.thought, text);
      case ToolCallStarted(:final toolCall):
        final known = toolIndex.containsKey(toolCall.toolCallId);
        final item = tool(event, toolCall);
        if (known) replace(item.copyWith(call: toolCall));
      case final ToolCallProgress progress:
        final placeholder = ToolCall(
          toolCallId: progress.toolCallId,
          title: progress.title ?? progress.toolCallId,
          kind: ToolKind.other,
          status: ToolCallStatus.pending,
          parentToolCallId: progress.parentToolCallId,
        );
        final item = tool(event, placeholder);
        replace(
          item.copyWith(
            status: progress.status,
            output: progress.output,
            call: progress.title == null && progress.rawInput == null
                ? null
                : ToolCall(
                    toolCallId: item.call.toolCallId,
                    title: progress.title ?? item.call.title,
                    kind: item.call.kind,
                    status: item.call.status,
                    rawInput: progress.rawInput ?? item.call.rawInput,
                    locations: item.call.locations,
                    toolName: item.call.toolName,
                    parentToolCallId: item.call.parentToolCallId,
                    diffs: item.call.diffs,
                  ),
          ),
        );
      case final PermissionRequested requested:
        toolOfPermission[requested.permissionId] = requested.toolCall.toolCallId;
        final item = tool(event, requested.toolCall);
        replace(
          ToolCallItem(
            item.seq,
            item.ts,
            call: item.call,
            status: item.status,
            output: item.output,
            permission: requested, // a new request replaces an older answer
          ),
        );
      case final PermissionResolved resolved:
        final toolCallId = resolved.toolCallId ?? toolOfPermission[resolved.permissionId];
        final index = toolCallId == null ? null : toolIndex[toolCallId];
        if (index != null) replace((items[index] as ToolCallItem).copyWith(resolution: resolved));
      case final TurnEnded end:
        items.add(TurnEndItem(event.seq, event.ts, end));
      case SessionStateChanged(:final state, :final cwd, :final reason, :final message, :final resumedFrom):
        if (state == SessionState.closed) {
          items.add(NoticeItem(event.seq, event.ts, NoticeKind.sessionClosed, text: message, reason: reason));
        } else if (cwd != null) {
          items.add(NoticeItem(event.seq, event.ts, NoticeKind.sessionStarted, text: cwd, resumedFrom: resumedFrom));
        }
      case AgentError(:final message):
        items.add(NoticeItem(event.seq, event.ts, NoticeKind.agentError, text: message));
      case ApprovalModeChanged(:final mode, :final reason):
        items.add(NoticeItem(event.seq, event.ts, NoticeKind.approvalMode, text: mode.mode, reason: reason,
            approvalMode: mode));
      case final VerificationUpdate verification:
        if (verification.state == VerificationState.running) {
          activeVerificationIndex = items.length;
          items.add(VerificationItem(event.seq, event.ts, verification));
        } else if (activeVerificationIndex != null) {
          final existing = items[activeVerificationIndex] as VerificationItem;
          items[activeVerificationIndex] = VerificationItem(existing.seq, existing.ts, verification);
          activeVerificationIndex = null;
        } else {
          items.add(VerificationItem(event.seq, event.ts, verification));
        }
      case UnknownUpdate():
        break;
    }
  }
  return items;
}

/// One session's events, sorted by `seq` without duplicates, and their items.
class SessionTimeline {
  SessionTimeline(this.events, {this.historyLoaded = false, this.hasOlder = false});

  static final empty = SessionTimeline(const []);

  final List<SessionNotification> events;

  /// The bridge's stored history (`session/history`) has been merged in.
  final bool historyLoaded;

  /// The bridge has events older than [events].
  final bool hasOlder;

  late final List<TimelineItem> items = buildTimeline(events);

  /// Different files edited since the user's last message.
  int get filesChangedInLastTurn {
    final files = <String>{};
    for (final item in items.reversed) {
      if (item is MessageItem && item.role == MessageRole.user) break;
      if (item is ToolCallItem && item.call.changesFiles) {
        files.addAll(item.call.locations.map((path) => path.replaceAll(r'\', '/').toLowerCase()));
      }
    }
    return files.length;
  }

  /// When the user last asked for something.
  DateTime? get lastAskedAt {
    for (final item in items.reversed) {
      if (item is MessageItem && item.role == MessageRole.user) return item.ts;
    }
    return null;
  }

  /// The tool call the agent made last in this turn.
  ToolCallItem? get lastTool {
    for (final item in items.reversed) {
      if (item is ToolCallItem) return item;
      if (item is MessageItem && item.role == MessageRole.user) return null;
    }
    return null;
  }

  int? get firstSeq => events.isEmpty ? null : events.first.seq;

  SessionTimeline add(SessionNotification event) {
    if (events.isEmpty || event.seq > events.last.seq) {
      return SessionTimeline([...events, event], historyLoaded: historyLoaded, hasOlder: hasOlder);
    }
    return merge([event]);
  }

  SessionTimeline merge(Iterable<SessionNotification> more, {bool? historyLoaded, bool? hasOlder}) {
    final bySeq = {for (final event in events) event.seq: event};
    for (final event in more) {
      bySeq.putIfAbsent(event.seq, () => event);
    }
    final sorted = bySeq.values.toList()..sort((a, b) => a.seq.compareTo(b.seq));
    return SessionTimeline(
      sorted,
      historyLoaded: historyLoaded ?? this.historyLoaded,
      hasOlder: hasOlder ?? this.hasOlder,
    );
  }

  SessionTimeline withHistoryLoaded(bool loaded) =>
      SessionTimeline(events, historyLoaded: loaded, hasOlder: hasOlder);
}
