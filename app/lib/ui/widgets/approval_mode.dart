/// The session's approval mode: an always visible strip, and the sheet to change it.
///
/// With an automatic mode on, the strip is colored, says how long the mode
/// lasts, and has a one-tap way back to "Her şeyi sor".
library;

import 'dart:async';

import 'package:flutter/material.dart';

import '../../l10n/strings.dart';
import '../../protocol/models.dart';

const durations = ['turn', '30m', 'session'];

class ApprovalModeStrip extends StatefulWidget {
  const ApprovalModeStrip({
    super.key,
    required this.mode,
    required this.onChange,
    required this.onBackToAsk,
    this.now = DateTime.now,
  });

  final ApprovalModeInfo mode;

  /// Opens the mode sheet; null while it cannot be changed (offline, closed session).
  final VoidCallback? onChange;
  final VoidCallback? onBackToAsk;
  final DateTime Function() now;

  static const backToAskKey = Key('mode-back-to-ask');

  @override
  State<ApprovalModeStrip> createState() => _ApprovalModeStripState();
}

class _ApprovalModeStripState extends State<ApprovalModeStrip> {
  Timer? _ticker;

  @override
  void initState() {
    super.initState();
    _ticker = Timer.periodic(const Duration(seconds: 20), (_) {
      if (mounted && widget.mode.expiresAt != null) setState(() {});
    });
  }

  @override
  void dispose() {
    _ticker?.cancel();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    final colors = theme.colorScheme;
    final mode = widget.mode;
    final auto = mode.isAuto;
    String? left;
    if (mode.expiresAt case final expires?) {
      left = S.minutesLeft(expires.difference(widget.now().toUtc()).inMinutes);
    }
    final foreground = auto ? colors.onTertiaryContainer : colors.onSurfaceVariant;
    return Material(
      color: auto ? colors.tertiaryContainer : colors.surfaceContainerHigh,
      child: InkWell(
        key: const ValueKey('approval-mode-strip'),
        onTap: widget.onChange,
        child: Padding(
          padding: const EdgeInsets.fromLTRB(16, 4, 8, 4),
          child: Row(
            children: [
              Icon(auto ? Icons.bolt : Icons.verified_user_outlined, size: 18, color: foreground),
              const SizedBox(width: 8),
              Expanded(
                child: Text(
                  auto ? S.modeStrip(mode.mode, mode.duration, left) : '${S.approvalModeTitle}: ${S.approvalModeName(mode.mode)}',
                  maxLines: 2,
                  overflow: TextOverflow.ellipsis,
                  style: theme.textTheme.bodySmall?.copyWith(color: foreground, fontWeight: auto ? FontWeight.w600 : null),
                ),
              ),
              if (auto)
                TextButton(
                  key: ApprovalModeStrip.backToAskKey,
                  onPressed: widget.onBackToAsk,
                  child: const Text(S.backToAsk),
                )
              else
                Icon(Icons.chevron_right, color: foreground),
            ],
          ),
        ),
      ),
    );
  }
}

/// The choice the sheet returns.
typedef ModeChoice = ({String mode, String? duration});

/// Picks a mode (and, for automatic ones, how long it lasts). Pops with a [ModeChoice].
class ApprovalModeSheet extends StatefulWidget {
  const ApprovalModeSheet({super.key, required this.agent, required this.allowed, required this.current});

  final String agent;

  /// Modes the bridge offers for this agent.
  final List<String> allowed;
  final ApprovalModeInfo current;

  @override
  State<ApprovalModeSheet> createState() => _ApprovalModeSheetState();
}

class _ApprovalModeSheetState extends State<ApprovalModeSheet> {
  late String _mode = widget.current.mode;
  late String _duration = widget.current.duration ?? 'turn';

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    return SafeArea(
      child: SingleChildScrollView(
        padding: const EdgeInsets.fromLTRB(16, 0, 16, 16),
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.stretch,
          children: [
            Text(S.approvalModeTitle, style: theme.textTheme.titleMedium),
            const SizedBox(height: 8),
            for (final mode in const [ApprovalModeInfo.ask, ApprovalModeInfo.edits, ApprovalModeInfo.all])
              _ModeTile(
                mode: mode,
                selected: _mode == mode,
                enabled: widget.allowed.contains(mode),
                disabledReason: widget.agent == 'codex' && mode == ApprovalModeInfo.all ? S.codexNoAll : S.modeNotOffered,
                onTap: () => setState(() => _mode = mode),
              ),
            if (_mode != ApprovalModeInfo.ask) ...[
              const SizedBox(height: 12),
              Text(S.approvalModeDurationLabel, style: theme.textTheme.labelLarge),
              const SizedBox(height: 6),
              SegmentedButton<String>(
                segments: [
                  for (final duration in durations)
                    ButtonSegment(value: duration, label: Text(S.approvalDuration(duration))),
                ],
                selected: {_duration},
                showSelectedIcon: false,
                onSelectionChanged: (value) => setState(() => _duration = value.single),
              ),
            ],
            const SizedBox(height: 12),
            Text(S.alwaysAskedNote, style: theme.textTheme.bodySmall),
            const SizedBox(height: 16),
            FilledButton(
              key: const ValueKey('apply-mode'),
              onPressed: () => Navigator.of(context).pop<ModeChoice>(
                (mode: _mode, duration: _mode == ApprovalModeInfo.ask ? null : _duration),
              ),
              child: const Text(S.apply),
            ),
          ],
        ),
      ),
    );
  }
}

class _ModeTile extends StatelessWidget {
  const _ModeTile({
    required this.mode,
    required this.selected,
    required this.enabled,
    required this.disabledReason,
    required this.onTap,
  });

  final String mode;
  final bool selected;
  final bool enabled;
  final String disabledReason;
  final VoidCallback onTap;

  @override
  Widget build(BuildContext context) {
    final colors = Theme.of(context).colorScheme;
    return ListTile(
      key: ValueKey('mode-$mode'),
      enabled: enabled,
      contentPadding: EdgeInsets.zero,
      leading: Icon(selected ? Icons.radio_button_checked : Icons.radio_button_unchecked,
          color: selected ? colors.primary : null),
      title: Text(S.approvalModeName(mode)),
      subtitle: Text(enabled ? S.approvalModeHelp(mode) : disabledReason),
      onTap: enabled ? onTap : null,
    );
  }
}
