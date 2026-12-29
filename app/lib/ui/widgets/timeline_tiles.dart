/// Widgets for the items of a session timeline.
library;

import 'package:flutter/material.dart';

import '../../l10n/strings.dart';
import '../../protocol/models.dart';
import '../../state/timeline.dart';
import '../format.dart';
import 'edit_preview.dart';

class TimelineTile extends StatelessWidget {
  const TimelineTile({super.key, required this.item, this.showNoTest = false});

  final TimelineItem item;

  /// Show a small "test yok" marker on completed turns when no check is defined.
  final bool showNoTest;

  @override
  Widget build(BuildContext context) => switch (item) {
    final MessageItem message when message.role == MessageRole.thought => _ThoughtTile(message),
    final MessageItem message => _MessageBubble(message),
    final ToolCallItem tool => ToolCallTile(item: tool),
    final TurnEndItem end => _TurnEndTile(end.end, showNoTest: showNoTest),
    final VerificationItem check => VerificationTile(item: check),
    final NoticeItem notice => _NoticeTile(notice),
  };
}

class _MessageBubble extends StatelessWidget {
  const _MessageBubble(this.message);

  final MessageItem message;

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    final colors = theme.colorScheme;
    final mine = message.role == MessageRole.user;
    return Align(
      alignment: mine ? Alignment.centerRight : Alignment.centerLeft,
      child: ConstrainedBox(
        constraints: BoxConstraints(maxWidth: MediaQuery.sizeOf(context).width * (mine ? 0.85 : 0.95)),
        child: Container(
          margin: const EdgeInsets.symmetric(horizontal: 8, vertical: 4),
          padding: const EdgeInsets.symmetric(horizontal: 12, vertical: 8),
          decoration: BoxDecoration(
            color: mine ? colors.primaryContainer : colors.surfaceContainerHigh,
            borderRadius: BorderRadius.circular(16),
          ),
          child: SelectableText(
            message.text,
            style: theme.textTheme.bodyMedium?.copyWith(color: mine ? colors.onPrimaryContainer : null),
          ),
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
      VerificationState.passed => (Icons.verified_outlined, S.verificationPassed, colors.primary),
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
