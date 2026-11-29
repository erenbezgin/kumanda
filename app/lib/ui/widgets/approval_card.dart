/// The card for a tool approval: what the agent wants to do, how long is
/// left before the bridge denies it automatically, and the three answers.
library;

import 'dart:async';

import 'package:flutter/material.dart';

import '../../l10n/strings.dart';
import '../../protocol/models.dart';
import '../format.dart';

class ApprovalCard extends StatefulWidget {
  const ApprovalCard({
    super.key,
    required this.request,
    required this.onAnswer,
    this.sent,
    this.enabled = true,
    this.now = DateTime.now,
  });

  final PermissionRequest request;

  /// The chosen answer; the note is passed only with a denial and only when written.
  final void Function(PermissionDecision decision, String? note) onAnswer;

  /// An answer already sent and waiting for the bridge to confirm it.
  final PermissionDecision? sent;

  /// False while there is no connection to send an answer on.
  final bool enabled;

  /// Clock for the countdown (replaceable in tests).
  final DateTime Function() now;

  static const allowKey = Key('approval-allow');
  static const denyKey = Key('approval-deny');
  static const denyAndStopKey = Key('approval-deny-and-stop');
  static const noteKey = Key('approval-note');

  @override
  State<ApprovalCard> createState() => _ApprovalCardState();
}

class _ApprovalCardState extends State<ApprovalCard> {
  final _note = TextEditingController();
  late final Timer _ticker;

  @override
  void initState() {
    super.initState();
    _ticker = Timer.periodic(const Duration(seconds: 1), (_) {
      if (mounted) setState(() {});
    });
  }

  @override
  void dispose() {
    _ticker.cancel();
    _note.dispose();
    super.dispose();
  }

  void _answer(PermissionDecision decision) {
    final note = _note.text.trim();
    widget.onAnswer(decision, decision == PermissionDecision.allow || note.isEmpty ? null : note);
  }

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    final colors = theme.colorScheme;
    final request = widget.request;
    final call = request.toolCall;
    final expiresAt = request.expiresAt;
    final remaining = expiresAt?.difference(widget.now().toUtc());
    final expired = remaining != null && remaining <= Duration.zero;
    final canAnswer = widget.enabled && widget.sent == null && !expired;
    final preview = toolInputPreview(call);
    final description = request.description;

    return Card(
      color: colors.secondaryContainer,
      margin: const EdgeInsets.symmetric(horizontal: 8, vertical: 4),
      child: Padding(
        padding: const EdgeInsets.all(12),
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.stretch,
          mainAxisSize: MainAxisSize.min,
          children: [
            Row(
              children: [
                Icon(toolIcon(call.kind), color: colors.onSecondaryContainer),
                const SizedBox(width: 8),
                Expanded(
                  child: Column(
                    crossAxisAlignment: CrossAxisAlignment.start,
                    children: [
                      Text(S.approvalNeeded, style: theme.textTheme.labelSmall),
                      Text(request.toolLabel, style: theme.textTheme.titleMedium),
                    ],
                  ),
                ),
                if (remaining != null) _Countdown(remaining: remaining),
              ],
            ),
            const SizedBox(height: 8),
            Text(call.title, style: theme.textTheme.bodyMedium),
            if (description != null && description.isNotEmpty && description != call.title)
              Text(description, style: theme.textTheme.bodySmall),
            if (request.blockedPath case final path?)
              Text(S.blockedPath(path), style: theme.textTheme.bodySmall?.copyWith(color: colors.error)),
            if (request.decisionReason case final reason?)
              Text(S.decisionReason(reason), style: theme.textTheme.bodySmall),
            if (preview.isNotEmpty) ...[const SizedBox(height: 8), CollapsibleCode(preview, maxLines: 8)],
            const SizedBox(height: 8),
            TextField(
              key: ApprovalCard.noteKey,
              controller: _note,
              enabled: canAnswer,
              minLines: 1,
              maxLines: 3,
              maxLength: 2000,
              decoration: const InputDecoration(hintText: S.denyNoteHint, isDense: true, counterText: ''),
            ),
            if (widget.sent case final sent?)
              Padding(
                padding: const EdgeInsets.only(top: 8),
                child: Text(S.answerSent(sent.optionId), style: theme.textTheme.bodySmall),
              )
            else if (expired)
              Padding(
                padding: const EdgeInsets.only(top: 8),
                child: Text(S.expired, style: theme.textTheme.bodySmall?.copyWith(color: colors.error)),
              )
            else if (!widget.enabled)
              Padding(
                padding: const EdgeInsets.only(top: 8),
                child: Text(S.answerNeedsConnection, style: theme.textTheme.bodySmall),
              ),
            const SizedBox(height: 8),
            Wrap(
              alignment: WrapAlignment.end,
              spacing: 8,
              runSpacing: 8,
              children: [
                OutlinedButton.icon(
                  key: ApprovalCard.denyAndStopKey,
                  onPressed: canAnswer ? () => _answer(PermissionDecision.denyAndStop) : null,
                  style: OutlinedButton.styleFrom(foregroundColor: colors.error),
                  icon: const Icon(Icons.stop_circle_outlined),
                  label: const Text(S.denyAndStop),
                ),
                FilledButton.tonalIcon(
                  key: ApprovalCard.denyKey,
                  onPressed: canAnswer ? () => _answer(PermissionDecision.deny) : null,
                  icon: const Icon(Icons.block),
                  label: const Text(S.deny),
                ),
                FilledButton.icon(
                  key: ApprovalCard.allowKey,
                  onPressed: canAnswer ? () => _answer(PermissionDecision.allow) : null,
                  icon: const Icon(Icons.check),
                  label: const Text(S.approve),
                ),
              ],
            ),
          ],
        ),
      ),
    );
  }
}

class _Countdown extends StatelessWidget {
  const _Countdown({required this.remaining});

  final Duration remaining;

  @override
  Widget build(BuildContext context) {
    final colors = Theme.of(context).colorScheme;
    final expired = remaining <= Duration.zero;
    final urgent = remaining < const Duration(minutes: 1);
    final text = expired ? S.expired : formatCountdown(remaining);
    return Semantics(
      label: expired ? S.expired : S.timeLeft(text),
      excludeSemantics: true,
      child: Chip(
        visualDensity: VisualDensity.compact,
        avatar: Icon(Icons.timer_outlined, size: 18, color: urgent ? colors.error : null),
        label: Text(text, style: TextStyle(color: urgent ? colors.error : null)),
      ),
    );
  }
}
