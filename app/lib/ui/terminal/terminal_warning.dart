/// §5.4 full-access warning and §5.1 biometric honesty notice widgets/dialog.
library;

import 'package:flutter/material.dart';

import '../../l10n/strings.dart';

class TerminalWarningCard extends StatelessWidget {
  const TerminalWarningCard({super.key});

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    final colors = theme.colorScheme;
    return Card(
      color: colors.errorContainer,
      margin: EdgeInsets.zero,
      child: Padding(
        padding: const EdgeInsets.all(12),
        child: Row(
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            Icon(Icons.warning_amber_rounded, color: colors.onErrorContainer),
            const SizedBox(width: 12),
            Expanded(
              child: Text(
                S.terminalWarningText,
                style: theme.textTheme.bodyMedium?.copyWith(color: colors.onErrorContainer),
              ),
            ),
          ],
        ),
      ),
    );
  }
}

class TerminalBiometricNotice extends StatelessWidget {
  const TerminalBiometricNotice({super.key});

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    final colors = theme.colorScheme;
    return Row(
      crossAxisAlignment: CrossAxisAlignment.start,
      children: [
        Icon(Icons.info_outline, size: 18, color: colors.onSurfaceVariant),
        const SizedBox(width: 8),
        Expanded(
          child: Text(
            S.terminalBiometricNotice,
            style: theme.textTheme.bodySmall?.copyWith(color: colors.onSurfaceVariant),
          ),
        ),
      ],
    );
  }
}

Future<bool> showTerminalWarningDialog(
  BuildContext context, {
  bool requireAccept = false,
}) async {
  final accepted = await showDialog<bool>(
    context: context,
    barrierDismissible: !requireAccept,
    builder: (context) => AlertDialog(
      icon: const Icon(Icons.warning_amber_rounded),
      title: const Text(S.terminalWarningTitle),
      content: const SingleChildScrollView(
        child: Column(
          mainAxisSize: MainAxisSize.min,
          crossAxisAlignment: CrossAxisAlignment.stretch,
          children: [
            Text(S.terminalWarningText),
            SizedBox(height: 16),
            TerminalBiometricNotice(),
          ],
        ),
      ),
      actions: [
        if (requireAccept) ...[
          TextButton(
            onPressed: () => Navigator.pop(context, false),
            child: const Text(S.cancel),
          ),
          FilledButton(
            onPressed: () => Navigator.pop(context, true),
            child: const Text(S.terminalWarningAccept),
          ),
        ] else
          FilledButton(
            onPressed: () => Navigator.pop(context, true),
            child: const Text(S.done),
          ),
      ],
    ),
  );
  return accepted ?? false;
}
