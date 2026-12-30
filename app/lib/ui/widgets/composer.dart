/// The box where the user tells an agent something, by typing or by speaking.
library;

import 'package:flutter/material.dart';

import '../../l10n/strings.dart';
import 'voice_button.dart';

class Composer extends StatelessWidget {
  const Composer({
    super.key,
    required this.controller,
    required this.hint,
    required this.canSend,
    required this.onSend,
    this.busy = false,
    this.above,
  });

  final TextEditingController controller;
  final String hint;
  final bool canSend;
  final VoidCallback onSend;

  /// Sending: shows progress instead of the arrow.
  final bool busy;
  final Widget? above;

  @override
  Widget build(BuildContext context) => Material(
    color: Theme.of(context).colorScheme.surfaceContainer,
    child: SafeArea(
      top: false,
      child: Column(
        mainAxisSize: MainAxisSize.min,
        children: [
          ?above,
          Padding(
            padding: const EdgeInsets.fromLTRB(12, 8, 8, 8),
            child: Row(
              crossAxisAlignment: CrossAxisAlignment.end,
              children: [
                Expanded(
                  child: TextField(
                    controller: controller,
                    minLines: 1,
                    maxLines: 6,
                    textCapitalization: TextCapitalization.sentences,
                    decoration: InputDecoration(hintText: hint, isDense: true),
                  ),
                ),
                DictateButton(controller: controller, enabled: !busy),
                IconButton.filled(
                  tooltip: S.send,
                  onPressed: canSend && !busy ? onSend : null,
                  icon: busy
                      ? const SizedBox.square(dimension: 18, child: CircularProgressIndicator(strokeWidth: 2))
                      : const Icon(Icons.send),
                ),
              ],
            ),
          ),
        ],
      ),
    ),
  );
}
