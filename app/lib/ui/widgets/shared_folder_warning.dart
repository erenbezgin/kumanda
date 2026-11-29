/// Warns that other agents have open sessions in the same folder.
library;

import 'package:flutter/material.dart';

import '../../l10n/strings.dart';

class SharedFolderWarning extends StatelessWidget {
  const SharedFolderWarning({super.key, required this.agents});

  /// Display names of the agents of the other open sessions there.
  final List<String> agents;

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    final colors = theme.colorScheme;
    return Container(
      padding: const EdgeInsets.symmetric(horizontal: 12, vertical: 8),
      decoration: BoxDecoration(color: colors.tertiaryContainer, borderRadius: BorderRadius.circular(8)),
      child: Row(
        children: [
          Icon(Icons.warning_amber_rounded, color: colors.onTertiaryContainer, size: 20),
          const SizedBox(width: 8),
          Expanded(
            child: Text(
              S.sharedFolderWarning(agents),
              style: theme.textTheme.bodySmall?.copyWith(color: colors.onTertiaryContainer),
            ),
          ),
        ],
      ),
    );
  }
}
