/// Widgets for the items of a session timeline.
library;

import 'package:flutter/material.dart';

import '../../l10n/strings.dart';
import '../../protocol/models.dart';
import '../../state/timeline.dart';
import '../conversation_screen.dart';
import '../format.dart';
import '../theme.dart';
import 'chat_bubble.dart';
import 'edit_preview.dart';

class TimelineTile extends StatelessWidget {
  const TimelineTile({super.key, required this.item, this.showNoTest = false});

  final TimelineItem item;

  /// Show a small "test yok" marker on completed turns when no check is defined.
  final bool showNoTest;

  @override
  Widget build(BuildContext context) => switch (item) {
    final MessageItem message when message.role == MessageRole.thought => _ThoughtTile(message),
    final MessageItem message => ChatBubble(
      id: 'm${message.seq}',
      text: message.text,
      mine: message.role == MessageRole.user,
    ),
    final ToolCallItem tool => ToolCallTile(item: tool),
    final TurnEndItem end => _TurnEndTile(end.end, showNoTest: showNoTest),
    final VerificationItem check => VerificationTile(item: check),
    final NoticeItem notice => _NoticeTile(notice),
  };
}

/// What the session screen shows as one row: an item, or an agent's steps in a row.
sealed class TimelineRow {
  const TimelineRow();
  int get seq;
}

final class ItemRow extends TimelineRow {
  const ItemRow(this.item, {this.changedFiles});

  final TimelineItem item;

  /// For the turn end the user should notice: how many files that turn changed.
  final int? changedFiles;

  @override
  int get seq => item.seq;
}

final class StepsRow extends TimelineRow {
  const StepsRow(this.steps);
  final List<TimelineItem> steps;

  @override
  int get seq => steps.first.seq;
}

bool _isStep(TimelineItem item) =>
    item is ToolCallItem || (item is MessageItem && item.role == MessageRole.thought);

/// Folds the tool calls and thoughts between two messages into one row.
/// A single step stays as it is.
List<TimelineRow> timelineRows(List<TimelineItem> items) {
  final rows = <TimelineRow>[];
  var steps = <TimelineItem>[];
  void flush() {
    if (steps.isEmpty) return;
    rows.add(steps.length == 1 ? ItemRow(steps.single) : StepsRow(steps));
    steps = [];
  }

  final lastEnd = items.lastIndexWhere((item) => item is TurnEndItem);
  final askedAgain = items.lastIndexWhere((item) => item is MessageItem && item.role == MessageRole.user) > lastEnd;
  final files = <String>{};
  for (final (index, item) in items.indexed) {
    if (item is MessageItem && item.role == MessageRole.user) files.clear();
    if (item is ToolCallItem && item.call.changesFiles) {
      files.addAll(item.call.locations.map((path) => path.replaceAll(r'\', '/').toLowerCase()));
    }
    if (_isStep(item)) {
      steps.add(item);
      continue;
    }
    flush();
    rows.add(ItemRow(item, changedFiles: index == lastEnd && !askedAgain ? files.length : null));
  }
  flush();
  return rows;
}

/// "12 adım: 5 okudu, 3 değiştirdi", opening to the steps themselves.
class StepsTile extends StatelessWidget {
  const StepsTile({super.key, required this.steps});

  final List<TimelineItem> steps;

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    final tools = steps.whereType<ToolCallItem>().toList();
    bool of(ToolCallItem t, Set<ToolKind> kinds) => kinds.contains(t.call.kind);
    final running = tools.where((t) => t.status == ToolCallStatus.inProgress || t.status == ToolCallStatus.pending);
    final waiting = tools.any((t) => t.awaitingApproval);
    final failed = tools.where((t) => t.status == ToolCallStatus.failed).length;
    final colors = StatusColors.of(context);
    return ExpansionTile(
      dense: true,
      shape: const Border(),
      collapsedShape: const Border(),
      leading: waiting
          ? Icon(Icons.hourglass_top, size: 20, color: colors.waiting.text)
          : running.isNotEmpty
          ? SizedBox.square(dimension: 18, child: CircularProgressIndicator(strokeWidth: 2, color: colors.working.text))
          : const Icon(Icons.checklist, size: 20),
      title: Text(
        S.steps(
          steps.length,
          read: tools.where((t) => of(t, {ToolKind.read, ToolKind.search, ToolKind.fetch})).length,
          changed: tools.where((t) => of(t, {ToolKind.edit})).length,
          ran: tools.where((t) => of(t, {ToolKind.execute})).length,
          failed: failed,
        ),
        style: theme.textTheme.bodySmall,
      ),
      subtitle: running.isEmpty
          ? null
          : Text(
              running.last.call.title,
              maxLines: 1,
              overflow: TextOverflow.ellipsis,
              style: theme.textTheme.bodySmall?.copyWith(color: theme.colorScheme.outline),
            ),
      children: [for (final step in steps) TimelineTile(key: ValueKey(step.seq), item: step)],
    );
  }
}

/// The end of the newest turn, big enough to notice from across the room.
class DoneCard extends StatelessWidget {
  const DoneCard({super.key, required this.end, required this.changedFiles, this.showNoTest = false, this.onChanges});

  final TurnEnded end;
  final int changedFiles;
  final bool showNoTest;
  final VoidCallback? onChanges;

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    final done = StatusColors.of(context).done;
    final facts = [
      if (changedFiles > 0) S.turnSummary(files: changedFiles, passed: false, failed: false),
      if (end.durationMs != null) formatDuration(end.durationMs!),
      if (S.stopReason(end.stopReason).isNotEmpty) S.stopReason(end.stopReason),
      if (showNoTest) S.noVerificationTest,
    ].join(' · ');
    return Card(
      margin: const EdgeInsets.symmetric(horizontal: 8, vertical: 6),
      elevation: 0,
      color: done.surface,
      child: Padding(
        padding: const EdgeInsets.fromLTRB(16, 8, 8, 8),
        child: Row(
          children: [
            Icon(Icons.check_circle, color: done.text),
            const SizedBox(width: 12),
            Expanded(
              child: Column(
                crossAxisAlignment: CrossAxisAlignment.start,
                children: [
                  Text(S.finished, style: theme.textTheme.titleSmall?.copyWith(color: done.text)),
                  if (facts.isNotEmpty) Text(facts, style: theme.textTheme.bodySmall),
                ],
              ),
            ),
            if (changedFiles > 0 && onChanges != null)
              TextButton(onPressed: onChanges, child: Text(S.seeChanges)),
          ],
        ),
      ),
    );
  }
}

class _ThoughtTile extends StatelessWidget {
  const _ThoughtTile(this.message);

  final MessageItem message;

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    return Padding(
      padding: const EdgeInsets.symmetric(horizontal: 8),
      child: ExpansionTile(
        dense: true,
        visualDensity: VisualDensity.compact,
        leading: const Icon(Icons.psychology_outlined, size: 20),
        title: Text(S.thinking, style: theme.textTheme.bodySmall),
        childrenPadding: const EdgeInsets.fromLTRB(16, 0, 16, 8),
        expandedAlignment: Alignment.centerLeft,
        children: [
          SelectableText(message.text, style: theme.textTheme.bodySmall?.copyWith(fontStyle: FontStyle.italic)),
        ],
      ),
    );
  }
}

class ToolCallTile extends StatelessWidget {
  const ToolCallTile({super.key, required this.item});

  final ToolCallItem item;

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    final colors = theme.colorScheme;
    final call = item.call;
    final edits = editPreviews(call);
    final preview = edits.isEmpty ? toolInputPreview(call) : '';
    final resolution = item.resolution;
    final (Widget statusIcon, String statusText) = switch (item.status) {
      _ when item.awaitingApproval => (Icon(Icons.hourglass_top, color: colors.tertiary), S.toolAwaitingApproval),
      ToolCallStatus.completed => (Icon(Icons.check_circle_outline, color: colors.primary), S.toolCompleted),
      ToolCallStatus.failed => (Icon(Icons.error_outline, color: colors.error), S.toolFailed),
      _ => (
        const SizedBox.square(dimension: 18, child: CircularProgressIndicator(strokeWidth: 2)),
        S.toolRunning,
      ),
    };
    return Card(
      margin: EdgeInsets.fromLTRB(call.parentToolCallId == null ? 8 : 24, 4, 8, 4),
      color: colors.surfaceContainerLow,
      clipBehavior: Clip.antiAlias,
      child: ExpansionTile(
        shape: const Border(),
        collapsedShape: const Border(),
        leading: Icon(toolIcon(call.kind)),
        title: Text(call.name, style: theme.textTheme.titleSmall),
        subtitle: Column(
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            if (call.title != call.name)
              Text(call.title, maxLines: 2, overflow: TextOverflow.ellipsis, style: theme.textTheme.bodySmall),
            if (resolution != null) _Resolution(resolution),
            if (call.parentToolCallId != null) Text(S.subagent, style: theme.textTheme.labelSmall),
          ],
        ),
        trailing: Tooltip(message: statusText, child: statusIcon),
        childrenPadding: const EdgeInsets.fromLTRB(16, 0, 16, 12),
        expandedCrossAxisAlignment: CrossAxisAlignment.start,
        children: [
          if (edits.isNotEmpty) ...[
            Text(S.input, style: theme.textTheme.labelMedium),
            const SizedBox(height: 4),
            CompactDiff(previews: edits),
          ],
          if (preview.isNotEmpty) ...[
            Text(S.input, style: theme.textTheme.labelMedium),
            const SizedBox(height: 4),
            CollapsibleCode(preview),
          ],
          if (item.output case final output? when output.isNotEmpty) ...[
            const SizedBox(height: 8),
            Text(S.output, style: theme.textTheme.labelMedium),
            const SizedBox(height: 4),
            CollapsibleCode(output),
          ],
        ],
      ),
    );
  }
}

class _Resolution extends StatelessWidget {
  const _Resolution(this.resolution);

  final PermissionResolved resolution;

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    final allowed = resolution.decision == PermissionDecision.allow;
    if (resolution.isAuto) {
      // Decided by the bridge's rules under an approval mode: its own badge.
      return Padding(
        padding: const EdgeInsets.only(top: 2),
        child: Row(
          key: const ValueKey('auto-decision'),
          children: [
            Container(
              padding: const EdgeInsets.symmetric(horizontal: 6, vertical: 1),
              decoration: BoxDecoration(
                color: theme.colorScheme.tertiaryContainer,
                borderRadius: BorderRadius.circular(6),
              ),
              child: Row(
                mainAxisSize: MainAxisSize.min,
                children: [
                  Icon(Icons.bolt, size: 14, color: theme.colorScheme.onTertiaryContainer),
                  Text(S.autoBadge,
                      style: theme.textTheme.labelSmall?.copyWith(color: theme.colorScheme.onTertiaryContainer)),
                ],
              ),
            ),
            const SizedBox(width: 6),
            Expanded(
              child: Text(
                S.autoDecision(resolution.reason ?? resolution.decidedBy.substring('auto:'.length)),
                maxLines: 2,
                overflow: TextOverflow.ellipsis,
                style: theme.textTheme.bodySmall,
              ),
            ),
          ],
        ),
      );
    }
    final by = S.decidedBy(resolution.decidedBy);
    final note = resolution.note;
    final parts = [S.decision(resolution.optionId), if (by.isNotEmpty) by, if (note != null) S.note(note)];
    return Text(
      parts.join(' · '),
      style: theme.textTheme.bodySmall?.copyWith(color: allowed ? theme.colorScheme.primary : theme.colorScheme.error),
    );
  }
}

class _TurnEndTile extends StatelessWidget {
  const _TurnEndTile(this.end, {this.showNoTest = false});

  final TurnEnded end;
  final bool showNoTest;

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    final colors = theme.colorScheme;
    final duration = end.durationMs == null ? null : formatDuration(end.durationMs!);
    final reason = S.stopReason(end.stopReason);
    final (IconData icon, String label, Color color) = switch (end.status) {
      TurnStatus.cancelledByUser => (Icons.stop_circle_outlined, S.turnCancelled, colors.tertiary),
      TurnStatus.error => (Icons.error_outline, S.turnFailed, colors.error),
      _ => (Icons.done_all, S.turnCompleted, colors.outline),
    };
    final text = [
      label,
      if (reason.isNotEmpty) reason,
      ?duration,
      if (end.status == TurnStatus.error) ?end.errorMessage,
    ].join(' · ');
    return Padding(
      padding: const EdgeInsets.symmetric(horizontal: 16, vertical: 8),
      child: Row(
        children: [
          const Expanded(child: Divider()),
          Padding(padding: const EdgeInsets.symmetric(horizontal: 8), child: Icon(icon, size: 16, color: color)),
          Flexible(
            flex: 4,
            child: Wrap(
              alignment: WrapAlignment.center,
              crossAxisAlignment: WrapCrossAlignment.center,
              spacing: 6,
              runSpacing: 2,
              children: [
                Text(text, textAlign: TextAlign.center, style: theme.textTheme.bodySmall?.copyWith(color: color)),
                if (end.status == TurnStatus.completed && showNoTest)
                  Container(
                    padding: const EdgeInsets.symmetric(horizontal: 6, vertical: 1),
                    decoration: BoxDecoration(
                      color: colors.surfaceContainerHighest,
                      borderRadius: BorderRadius.circular(6),
                    ),
                    child: Text(
                      S.noVerificationTest,
                      style: theme.textTheme.labelSmall?.copyWith(color: colors.outline),
                    ),
                  ),
              ],
            ),
          ),
          const SizedBox(width: 8),
          const Expanded(child: Divider()),
        ],
      ),
    );
  }
}

class VerificationTile extends StatelessWidget {
  const VerificationTile({super.key, required this.item});

  final VerificationItem item;

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    final colors = theme.colorScheme;
    final check = item.verification;
    final running = check.state == VerificationState.running;
    final (IconData icon, String label, Color color) = switch (check.state) {
      VerificationState.running => (Icons.pending_outlined, S.verificationRunning, colors.primary),
      VerificationState.passed => (Icons.verified_outlined, S.verificationPassed, StatusColors.of(context).done.text),
      VerificationState.failed => (Icons.cancel_outlined, S.verificationFailed(check.exitCode), colors.error),
      VerificationState.timeout => (Icons.timer_off_outlined, S.verificationTimeout, colors.tertiary),
      VerificationState.cancelled => (Icons.stop_circle_outlined, S.verificationCancelled, colors.outline),
      VerificationState.error => (Icons.error_outline, S.verificationError, colors.error),
      VerificationState.unknown => (Icons.help_outline, S.verificationUnknown, colors.outline),
    };
    final duration = !running && check.durationMs != null ? formatDuration(check.durationMs!) : null;
    final hasSubtitle = check.command.isNotEmpty || duration != null;
    return Card(
      margin: const EdgeInsets.symmetric(horizontal: 8, vertical: 4),
      color: colors.surfaceContainerLow,
      clipBehavior: Clip.antiAlias,
      child: ExpansionTile(
        shape: const Border(),
        collapsedShape: const Border(),
        leading: Icon(icon, color: color),
        title: Text(label, style: theme.textTheme.titleSmall?.copyWith(color: color)),
        subtitle: hasSubtitle
            ? Column(
                crossAxisAlignment: CrossAxisAlignment.start,
                children: [
                  if (check.command.isNotEmpty)
                    Text(
                      check.command,
                      maxLines: 2,
                      overflow: TextOverflow.ellipsis,
                      style: theme.textTheme.bodySmall?.copyWith(fontFamily: 'monospace'),
                    ),
                  if (duration != null)
                    Text(duration, style: theme.textTheme.bodySmall?.copyWith(color: colors.outline)),
                ],
              )
            : null,
        trailing: running
            ? const SizedBox.square(dimension: 18, child: CircularProgressIndicator(strokeWidth: 2))
            : null,
        childrenPadding: const EdgeInsets.fromLTRB(16, 0, 16, 12),
        expandedCrossAxisAlignment: CrossAxisAlignment.start,
        children: [
          if (check.tail.isNotEmpty)
            Container(
              width: double.infinity,
              padding: const EdgeInsets.all(8),
              decoration: BoxDecoration(
                color: colors.surfaceContainerLowest,
                borderRadius: BorderRadius.circular(8),
              ),
              child: SelectableText(
                check.tail,
                style: theme.textTheme.bodySmall?.copyWith(fontFamily: 'monospace'),
              ),
            )
          else if (!running)
            Text(S.verificationNoOutput, style: theme.textTheme.bodySmall?.copyWith(color: colors.outline)),
        ],
      ),
    );
  }
}

class _NoticeTile extends StatelessWidget {
  const _NoticeTile(this.notice);

  final NoticeItem notice;

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    final colors = theme.colorScheme;
    final error = notice.kind == NoticeKind.agentError;
    final text = switch (notice.kind) {
      NoticeKind.sessionStarted => S.sessionStarted(notice.text ?? ''),
      NoticeKind.sessionClosed => S.sessionClosedNotice(notice.reason),
      NoticeKind.agentError => S.agentErrorNotice(notice.text ?? ''),
      NoticeKind.approvalMode => S.modeChangedNotice(notice.approvalMode?.mode ?? 'ask', notice.reason),
    };
    final resumedFrom = notice.resumedFrom;
    if (resumedFrom != null) {
      return Center(
        child: TextButton.icon(
          icon: const Icon(Icons.history),
          label: Text(S.openEarlierConversation),
          onPressed: () => Navigator.of(context).push(
            MaterialPageRoute<void>(builder: (_) => ConversationScreen(conversationId: resumedFrom)),
          ),
        ),
      );
    }
    return Padding(
      padding: const EdgeInsets.symmetric(horizontal: 16, vertical: 6),
      child: Container(
        padding: error ? const EdgeInsets.all(8) : EdgeInsets.zero,
        decoration: error
            ? BoxDecoration(color: colors.errorContainer, borderRadius: BorderRadius.circular(8))
            : null,
        child: Text(
          text,
          textAlign: TextAlign.center,
          style: theme.textTheme.bodySmall?.copyWith(color: error ? colors.onErrorContainer : colors.outline),
        ),
      ),
    );
  }
}
